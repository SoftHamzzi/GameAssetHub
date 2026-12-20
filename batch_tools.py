"""Project-local organization and read-only catalog file operations."""

from collections import defaultdict
from contextlib import contextmanager
import hashlib
import io
import json
import os
from pathlib import Path
import stat
import tempfile
from threading import Lock
from uuid import uuid4
import zipfile

from catalog import ART_CATEGORIES, HubError, STAGES, relative_parts, visible_ref

ZIP_LIMIT = 128 * 1024**2
FILE_LIMIT = 10000
BLOCK = 256 * 1024
STATE_LIMIT = 4 * 1024**2
STATUS = frozenset(('', 'unreviewed', 'approved', 'changes', 'hold'))
SORTS = frozenset(('name-asc', 'name-desc', 'mtime-desc', 'mtime-asc', 'size-desc', 'size-asc', 'status'))
CATEGORIES = ART_CATEGORIES | {'', 'SourceAudio', 'ArtDocs', 'Tripo', 'Other'}
KINDS = frozenset(('', 'model', 'image', 'audio', 'video', 'text'))
ORGANIZATION_FILES = {'collections': 'collections.json', 'filters': 'saved_filters.json'}


def checked_path(paths, ref, roots, allow_missing=False):
    path = paths.resolve(ref, roots)
    anchor = paths.repo if path.is_relative_to(paths.repo) else paths.state_dir
    return checked_location(path, anchor, allow_missing)


def checked_location(path, anchor, allow_missing=False):
    if path.resolve() != path:
        raise HubError(403, '심볼릭 링크와 정션은 사용할 수 없습니다.')
    current = anchor
    info = None
    for part in ('', *path.relative_to(anchor).parts):
        current /= part
        try:
            info = current.lstat()
        except FileNotFoundError:
            if allow_missing:
                return path, None
            raise
        if stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise HubError(403, '심볼릭 링크와 정션은 사용할 수 없습니다.')
        if current != path and not stat.S_ISDIR(info.st_mode):
            raise HubError(403, '허용된 폴더 경로가 아닙니다.')
    return path, info


def ids_from(value):
    if not isinstance(value, list) or len(value) > FILE_LIMIT:
        raise HubError(400, '애셋 ID 목록을 확인하세요.')
    for asset_id in value:
        relative_parts(asset_id)
    return list(dict.fromkeys(value))


def name_from(value):
    if not isinstance(value, str) or not 0 < len(value.strip()) <= 80 or any(ord(c) < 32 for c in value):
        raise HubError(400, '이름은 1~80자로 입력하세요.')
    return value.strip()


def filter_from(value):
    if not isinstance(value, dict) or value.keys() - {'query', 'category', 'status', 'type', 'sort', 'starred', 'folder', 'stages', 'scope'}:
        raise HubError(400, '저장할 필터를 확인하세요.')
    result = dict(query='', category='', status='', type='', sort='mtime-desc', starred=False, folder='', stages=[])
    result.update(value)
    for key, allowed in (('category', CATEGORIES), ('status', STATUS), ('type', KINDS), ('sort', SORTS)):
        if not isinstance(result[key], str) or result[key] not in allowed:
            raise HubError(400, '필터 조건을 확인하세요.')
    if (not isinstance(result['query'], str) or len(result['query']) > 512 or type(result['starred']) is not bool or
            not isinstance(result['stages'], list) or any(stage not in STAGES for stage in result['stages'])):
        raise HubError(400, '검색, 작업 단계 또는 별표 조건을 확인하세요.')
    if result['folder'] not in ('', '.'):
        relative_parts(result['folder'])
    if 'scope' in result and result['scope'] not in ('current', 'recursive', 'all'):
        raise HubError(400, '검색 범위를 확인하세요.')
    result['stages'] = [stage for stage in STAGES if stage in result['stages']]
    return result


class Organization:
    def __init__(self, paths):
        self.root = paths.state_dir
        self.lock = Lock()

    def read_file(self, name):
        path, info = checked_location(self.root / name, self.root, allow_missing=True)
        if info is None:
            raise FileNotFoundError(path)
        if not stat.S_ISREG(info.st_mode):
            raise HubError(403, '모음 저장 위치는 일반 파일이어야 합니다.')
        with path.open('rb') as handle:
            raw = handle.read(STATE_LIMIT + 1)
        if len(raw) > STATE_LIMIT:
            raise ValueError('organization exceeds size limit')
        return json.loads(raw)

    def read(self, strict=False):
        empty = dict(collections=[], filters=[])
        data = {}
        legacy = None
        try:
            for key, name in ORGANIZATION_FILES.items():
                try:
                    data[key] = self.read_file(name)
                except FileNotFoundError:
                    if legacy is None:
                        try:
                            legacy = self.read_file('organization.json')
                        except FileNotFoundError:
                            legacy = empty
                        if not isinstance(legacy, dict) or legacy.keys() != empty.keys():
                            raise ValueError('organization shape')
                    data[key] = legacy[key]
            for key, entries in data.items():
                if not isinstance(entries, list):
                    raise ValueError('organization entries')
                seen_ids, seen_names = set(), set()
                for entry in entries:
                    if not isinstance(entry, dict) or not isinstance(entry.get('id'), str) or not entry['id']:
                        raise ValueError('organization id')
                    name = name_from(entry.get('name')).casefold()
                    if entry['id'] in seen_ids or name in seen_names:
                        raise ValueError('duplicate organization entry')
                    seen_ids.add(entry['id']); seen_names.add(name)
                    if key == 'collections':
                        entry['asset_ids'] = ids_from(entry.get('asset_ids'))
                    else:
                        entry['filter'] = filter_from(entry.get('filter'))
            return data
        except (ValueError, HubError, RecursionError) as exc:
            message = 'collections.json / saved_filters.json / organization.json 읽기 실패. 기존 파일은 보존했습니다.'
            if strict:
                raise HubError(409, message) from exc
            return {**empty, 'warning': message}

    def change(self, kind, data, catalog):
        op = data.get('op')
        with self.lock:
            state = self.read(strict=True)
            entries = state[kind]
            row = next((entry for entry in entries if entry['id'] == data.get('id')), None)
            if op == 'create':
                row = {'id': uuid4().hex, 'name': name_from(data.get('name'))}
                if kind == 'collections':
                    row['asset_ids'] = []
                else:
                    row['filter'] = filter_from(data.get('filter'))
                entries.append(row)
            elif op not in ('rename', 'delete', 'add', 'remove') or (kind == 'filters' and op in ('add', 'remove')):
                raise HubError(400, '지원하지 않는 모음 또는 필터 작업입니다.')
            elif row is None:
                raise HubError(404, '모음 또는 저장 필터를 찾을 수 없습니다.')
            elif op == 'delete':
                entries.remove(row)
            elif op == 'rename':
                row['name'] = name_from(data.get('name'))
            else:
                selected = ids_from(data.get('asset_ids'))
                if not selected:
                    raise HubError(400, '애셋을 하나 이상 선택하세요.')
                if op == 'add':
                    for asset_id in selected:
                        catalog.asset(asset_id)
                    row['asset_ids'] = list(dict.fromkeys((*row['asset_ids'], *selected)))
                    if len(row['asset_ids']) > FILE_LIMIT:
                        raise HubError(413, '모음의 애셋 수 제한을 넘었습니다.')
                else:
                    selected = set(selected)
                    row['asset_ids'] = [asset_id for asset_id in row['asset_ids'] if asset_id not in selected]
            if op in ('create', 'rename') and any(other is not row and other['name'].casefold() == row['name'].casefold()
                                                     for other in entries):
                raise HubError(409, '같은 이름이 이미 있습니다.')
            self.write(kind, entries)
            return state

    def write(self, kind, entries):
        encoded = (json.dumps(entries, ensure_ascii=False, indent=2) + '\n').encode('utf-8')
        if len(encoded) > STATE_LIMIT:
            raise HubError(413, '모음 및 저장 필터 용량을 넘었습니다.')
        path = self.root / ORGANIZATION_FILES[kind]
        self.root.mkdir(parents=True, exist_ok=True)
        checked_location(path, self.root, allow_missing=True)
        temp = None
        try:
            with tempfile.NamedTemporaryFile(dir=path.parent, prefix='.organization-', suffix='.tmp', delete=False) as handle:
                temp = Path(handle.name)
                handle.write(encoded)
                handle.flush()
                os.fsync(handle.fileno())
            temp.replace(path)
        finally:
            if temp is not None:
                temp.unlink(missing_ok=True)


def version(info):
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


@contextmanager
def open_record(paths, ref, expected, roots):
    path, info = checked_path(paths, ref, roots)
    if not stat.S_ISREG(info.st_mode) or version(info) != version(expected):
        raise HubError(409, '파일이 변경되었습니다. 다시 시도하세요.')
    flags = os.O_RDONLY | getattr(os, 'O_BINARY', 0) | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0)
    with os.fdopen(os.open(path, flags), 'rb') as handle:
        def unchanged():
            opened = os.fstat(handle.fileno())
            _, current = checked_path(paths, ref, roots)
            if not stat.S_ISREG(opened.st_mode) or version(opened) != version(expected) or version(current) != version(expected):
                raise HubError(409, '파일이 변경되었습니다. 다시 시도하세요.')
        unchanged()
        yield handle
        unchanged()


class FileTools:
    def __init__(self, paths, organization):
        self.paths = paths
        self.organization = organization
        # Only one archive buffer and one duplicate scan may be active per server.
        self.zip_busy = Lock()
        self.duplicate_busy = Lock()

    def inventory(self, catalog, data, *, duplicate=False):
        modes = {'asset_ids', 'collection_id', 'file_paths'}
        keys = modes | ({'folder'} if duplicate else {'preview'})
        if data.keys() - keys or len(data.keys() & modes) != 1 or ('file_paths' in data and 'folder' in data):
            raise HubError(400, '파일 목록, 애셋 ID 목록 또는 모음 하나를 지정하세요.')
        if 'collection_id' in data:
            collection = next((row for row in self.organization.read(strict=True)['collections']
                               if row['id'] == data['collection_id']), None)
            if collection is None:
                raise HubError(404, '모음을 찾을 수 없습니다.')
            ids = collection['asset_ids']
        else:
            ids = ids_from(data.get('asset_ids', []))
            if not (ids or 'file_paths' in data):
                raise HubError(400, '애셋을 하나 이상 선택하세요.')
        folder = data.get('folder', '')
        if folder not in ('', '.'):
            relative_parts(folder)
        files = {}
        missing, skipped = [], []
        for asset_id in ids:
            asset = catalog.assets.get(asset_id)
            if asset is None:
                missing.append({'asset_id': asset_id, 'reason': '애셋 없음'})
                continue
            base = '/'.join(asset.tree)
            for file in asset.files:
                ref = file['path']
                if folder not in ('', '.'):
                    sub = ref[len(asset.folder_ref) + 1:].rpartition('/')[0]
                    location = f'{base}/{sub}' if sub else base
                    if location != folder and not location.startswith(folder + '/'):
                        continue
                if ref not in files and len(files) >= FILE_LIMIT:
                    raise HubError(413, '한 번에 검사할 수 있는 파일 수를 넘었습니다.')
                files.setdefault(ref, []).append(asset_id)
        if 'file_paths' in data:
            refs = ids_from(data['file_paths'])
            if not refs:
                raise HubError(400, '파일을 하나 이상 선택하세요.')
            for ref in refs:
                self.paths.resolve(ref, self.paths.edit_roots)
                if not visible_ref(ref):
                    raise HubError(403, '숨겨진 파일은 내보낼 수 없습니다.')
                listed = catalog.browser.files.get(ref)
                if listed is None:
                    missing.append({'path': ref, 'reason': '파일 없음'})
                else:
                    files[ref] = [listed['asset_id']] if listed['asset_id'] else []
        records, archive_names = [], set()
        for ref, owners in sorted(files.items()):
            entry = dict(path=ref, asset_ids=sorted(owners))
            try:
                _, info = checked_path(self.paths, ref, self.paths.edit_roots)
                if not stat.S_ISREG(info.st_mode):
                    raise HubError(403, '일반 파일이 아닙니다.')
                if not duplicate and ref.casefold() in archive_names:
                    raise HubError(409, 'ZIP 경로 대소문자 충돌')
            except FileNotFoundError:
                missing.append({**entry, 'reason': '파일 없음'})
            except (HubError, OSError) as exc:
                skipped.append({**entry, 'reason': str(exc) if isinstance(exc, HubError) else '파일 접근 불가'})
            else:
                archive_names.add(ref.casefold())
                records.append(({**entry, 'size': info.st_size}, info))
        return records, missing, skipped

    def zip_plan(self, catalog, data):
        records, missing, skipped = self.inventory(catalog, data)
        total = sum(entry['size'] for entry, _ in records)
        # ZIP_STORED needs 76 bytes plus two path copies per entry and one 22-byte end record.
        archive_size = total + 22 + sum(76 + 2 * len(entry['path'].encode('utf-8')) for entry, _ in records)
        report = dict(files=[entry for entry, _ in records], missing=missing, skipped=skipped,
                      total_bytes=total, limit_bytes=ZIP_LIMIT, over_limit=archive_size > ZIP_LIMIT)
        snapshot = [report, [version(info) for _, info in records]]
        report['preview'] = hashlib.blake2b(json.dumps(snapshot, sort_keys=True).encode(), digest_size=16).hexdigest()
        return report, records

    def build_zip(self, catalog, data):
        report, records = self.zip_plan(catalog, data)
        if 'preview' in data and data['preview'] != report['preview']:
            raise HubError(409, '파일 목록이 변경되었습니다. 미리보기를 다시 확인하세요.')
        if report['over_limit']:
            raise HubError(413, 'ZIP 용량이 제한을 넘었습니다.')
        if not records:
            raise HubError(400, '내보낼 파일이 없습니다.')
        output = io.BytesIO()
        # Already compressed media are common; store bytes directly for a predictable memory bound.
        with zipfile.ZipFile(output, 'w', compression=zipfile.ZIP_STORED) as archive:
            for entry, info in records:
                name = entry['path']
                try:
                    with open_record(self.paths, name, info, self.paths.edit_roots) as source, archive.open(name, 'w') as target:
                        remaining = entry['size']
                        while remaining:
                            block = source.read(min(remaining, BLOCK))
                            if not block:
                                raise HubError(409, '파일이 변경되었습니다. 미리보기를 다시 확인하세요.')
                            target.write(block)
                            remaining -= len(block)
                except OSError as exc:
                    raise HubError(409, '파일을 열 수 없습니다. 미리보기를 다시 확인하세요.') from exc
        return output

    def duplicates(self, catalog, data):
        records, missing, skipped = self.inventory(catalog, data, duplicate=True)
        sizes = defaultdict(list)
        for entry, info in records:
            sizes[entry['size']].append((entry, info))
        groups = []
        for size, same_size in sorted(sizes.items(), reverse=True):
            if len(same_size) < 2:
                continue
            hashes = defaultdict(list)
            for entry, info in same_size:
                try:
                    with open_record(self.paths, entry['path'], info, self.paths.edit_roots) as handle:
                        digest = hashlib.file_digest(handle, 'sha256').hexdigest()
                except (HubError, OSError):
                    skipped.append({**entry, 'reason': '파일이 변경되었거나 읽을 수 없습니다.'})
                else:
                    hashes[digest].append(entry)
            groups.extend(dict(sha256=digest, size=size, files=files) for digest, files in hashes.items() if len(files) > 1)
        return dict(groups=groups, missing=missing, skipped=skipped)
