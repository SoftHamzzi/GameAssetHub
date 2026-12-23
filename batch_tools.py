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

from hub_i18n import msg
from catalog import ART_CATEGORIES, ENGINE_STAGE, HubError, STAGES, relative_parts, visible_ref

ZIP_LIMIT = 128 * 1024**2
FILE_LIMIT = 10000
BLOCK = 256 * 1024
STATE_LIMIT = 4 * 1024**2
STATUS = frozenset(('', 'unreviewed', 'approved', 'changes', 'hold'))
SORTS = frozenset(('name-asc', 'name-desc', 'mtime-desc', 'mtime-asc', 'size-desc', 'size-asc', 'status'))
CATEGORIES = ART_CATEGORIES | {'', 'SourceAudio', 'ArtDocs', 'Tripo', 'Other'}
KINDS = frozenset(('', 'model', 'effect', 'image', 'audio', 'video', 'text'))
ORGANIZATION_FILES = {'collections': 'collections.json', 'filters': 'saved_filters.json'}


def checked_path(paths, ref, roots, allow_missing=False):
    path = paths.resolve(ref, roots)
    anchor = paths.repo if path.is_relative_to(paths.repo) else paths.state_dir
    return checked_location(path, anchor, allow_missing)


def checked_location(path, anchor, allow_missing=False):
    if path.resolve() != path:
        raise HubError(403, msg('symbolic_links_and_junctions_are_not_supported'))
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
            raise HubError(403, msg('symbolic_links_and_junctions_are_not_supported'))
        if current != path and not stat.S_ISDIR(info.st_mode):
            raise HubError(403, msg('this_folder_path_is_not_allowed'))
    return path, info


def ids_from(value):
    if not isinstance(value, list) or len(value) > FILE_LIMIT:
        raise HubError(400, msg('check_the_list_of_asset_ids'))
    for asset_id in value:
        relative_parts(asset_id)
    return list(dict.fromkeys(value))


def name_from(value):
    if not isinstance(value, str) or not 0 < len(value.strip()) <= 80 or any(ord(c) < 32 for c in value):
        raise HubError(400, msg('enter_a_name_between_1_and_80'))
    return value.strip()


def filter_from(value):
    if not isinstance(value, dict) or value.keys() - {'query', 'category', 'status', 'type', 'sort', 'starred', 'folder', 'stages', 'scope'}:
        raise HubError(400, msg('check_which_filter_to_save'))
    result = dict(query='', category='', status='', type='', sort='mtime-desc', starred=False, folder='', stages=[])
    result.update(value)
    for key, allowed in (('category', CATEGORIES), ('status', STATUS), ('type', KINDS), ('sort', SORTS)):
        if not isinstance(result[key], str) or result[key] not in allowed:
            raise HubError(400, msg('check_the_filter_criteria'))
    if (not isinstance(result['query'], str) or len(result['query']) > 512 or type(result['starred']) is not bool or
            not isinstance(result['stages'], list) or any(stage not in STAGES for stage in result['stages'])):
        raise HubError(400, msg('check_the_search_workflow_stage_or_favorite'))
    if result['folder'] not in ('', '.'):
        relative_parts(result['folder'])
    if 'scope' in result and result['scope'] not in ('current', 'recursive', 'all'):
        raise HubError(400, msg('check_the_search_scope'))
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
            raise HubError(403, msg('collections_must_be_saved_to_a_regular'))
        with path.open('rb') as handle:
            raw = handle.read(STATE_LIMIT + 1)
        if len(raw) > STATE_LIMIT:
            raise ValueError('organization exceeds size limit')
        return json.loads(raw)

    def read(self, strict=False):
        with self.lock:
            return self._read(strict)

    def _read(self, strict):
        empty = dict(collections=[], filters=[])
        data = {}
        legacy = None
        migrated = False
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
                        preset = entry.get('filter')
                        stages = preset.get('stages') if isinstance(preset, dict) else None
                        if isinstance(stages, list) and 'ue' in stages:
                            preset = {**preset, 'stages': [ENGINE_STAGE if stage == 'ue' else stage for stage in stages]}
                            migrated = True
                        entry['filter'] = filter_from(preset)
            if migrated:
                self.write('filters', data['filters'])
            return data
        except (ValueError, HubError, RecursionError) as exc:
            message = msg('could_not_read_collections_json_saved_filters')
            if strict:
                raise HubError(409, message) from exc
            return {**empty, 'warning': message}

    def change(self, kind, data, catalog):
        op = data.get('op')
        with self.lock:
            state = self._read(strict=True)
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
                raise HubError(400, msg('this_collection_or_filter_action_is_not'))
            elif row is None:
                raise HubError(404, msg('could_not_find_the_collection_or_saved'))
            elif op == 'delete':
                entries.remove(row)
            elif op == 'rename':
                row['name'] = name_from(data.get('name'))
            else:
                selected = ids_from(data.get('asset_ids'))
                if not selected:
                    raise HubError(400, msg('select_at_least_one_asset'))
                if op == 'add':
                    for asset_id in selected:
                        catalog.asset(asset_id)
                    row['asset_ids'] = list(dict.fromkeys((*row['asset_ids'], *selected)))
                    if len(row['asset_ids']) > FILE_LIMIT:
                        raise HubError(413, msg('the_collection_exceeds_the_asset_limit'))
                else:
                    selected = set(selected)
                    row['asset_ids'] = [asset_id for asset_id in row['asset_ids'] if asset_id not in selected]
            if op in ('create', 'rename') and any(other is not row and other['name'].casefold() == row['name'].casefold()
                                                     for other in entries):
                raise HubError(409, msg('this_name_already_exists'))
            self.write(kind, entries)
            return state

    def write(self, kind, entries):
        encoded = (json.dumps(entries, ensure_ascii=False, indent=2) + '\n').encode('utf-8')
        if len(encoded) > STATE_LIMIT:
            raise HubError(413, msg('collections_and_saved_filters_exceed_the_storage'))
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
    expected_version = version(expected)

    def revalidate_path():
        path, info = checked_path(paths, ref, roots)
        if not stat.S_ISREG(info.st_mode) or version(info) != expected_version:
            raise HubError(409, msg('the_file_changed_try_again'))
        return path, info

    path, _ = revalidate_path()
    flags = os.O_RDONLY | getattr(os, 'O_BINARY', 0) | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0)
    with os.fdopen(os.open(path, flags), 'rb') as handle:
        fd = handle.fileno()
        before = os.fstat(fd)
        _, current = revalidate_path()
        # Windows pathname ctime can be creation time while descriptor ctime is change time.
        if (not stat.S_ISREG(before.st_mode) or not os.path.samestat(current, before)
                or current.st_size != before.st_size or current.st_mtime_ns != before.st_mtime_ns):
            raise HubError(409, msg('the_file_changed_try_again'))
        yield handle
        after = os.fstat(fd)
        revalidate_path()
        if not stat.S_ISREG(after.st_mode) or version(after) != version(before):
            raise HubError(409, msg('the_file_changed_try_again'))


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
            raise HubError(400, msg('specify_a_list_of_files_a_list'))
        if 'collection_id' in data:
            collection = next((row for row in self.organization.read(strict=True)['collections']
                               if row['id'] == data['collection_id']), None)
            if collection is None:
                raise HubError(404, msg('collection_not_found'))
            ids = collection['asset_ids']
        else:
            ids = ids_from(data.get('asset_ids', []))
            if not (ids or 'file_paths' in data):
                raise HubError(400, msg('select_at_least_one_asset'))
        folder = data.get('folder', '')
        if folder not in ('', '.'):
            relative_parts(folder)
        files = {}
        missing, skipped = [], []
        for asset_id in ids:
            asset = catalog.assets.get(asset_id)
            if asset is None:
                missing.append({'asset_id': asset_id, 'reason': msg('asset_not_found')})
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
                    raise HubError(413, msg('too_many_files_to_check_at_once'))
                files.setdefault(ref, []).append(asset_id)
        if 'file_paths' in data:
            refs = ids_from(data['file_paths'])
            if not refs:
                raise HubError(400, msg('select_at_least_one_file'))
            for ref in refs:
                self.paths.resolve(ref, self.paths.edit_roots)
                if not visible_ref(ref):
                    raise HubError(403, msg('hidden_files_cannot_be_exported'))
                listed = catalog.browser.files.get(ref)
                if listed is None:
                    missing.append({'path': ref, 'reason': msg('file_not_found')})
                else:
                    files[ref] = [listed['asset_id']] if listed['asset_id'] else []
        records, archive_names = [], set()
        for ref, owners in sorted(files.items()):
            entry = dict(path=ref, asset_ids=sorted(owners))
            try:
                _, info = checked_path(self.paths, ref, self.paths.edit_roots)
                if not stat.S_ISREG(info.st_mode):
                    raise HubError(403, msg('this_is_not_a_regular_file'))
                if not duplicate and ref.casefold() in archive_names:
                    raise HubError(409, msg('zip_paths_conflict_when_case_is_ignored'))
            except FileNotFoundError:
                missing.append({**entry, 'reason': msg('file_not_found')})
            except (HubError, OSError) as exc:
                skipped.append({**entry, 'reason': exc.message if isinstance(exc, HubError) else msg('file_is_inaccessible')})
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
            raise HubError(409, msg('the_file_list_changed_check_the_preview'))
        if report['over_limit']:
            raise HubError(413, msg('the_zip_exceeds_the_size_limit'))
        if not records:
            raise HubError(400, msg('there_are_no_files_to_export'))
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
                                raise HubError(409, msg('the_file_changed_check_the_preview_again'))
                            target.write(block)
                            remaining -= len(block)
                except OSError as exc:
                    raise HubError(409, msg('could_not_open_the_file_check_the')) from exc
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
                    skipped.append({**entry, 'reason': msg('the_file_changed_or_could_not_be')})
                else:
                    hashes[digest].append(entry)
            groups.extend(dict(sha256=digest, size=size, files=files) for digest, files in hashes.items() if len(files) > 1)
        return dict(groups=groups, missing=missing, skipped=skipped)
