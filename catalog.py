"""Folder inventory, export dimensions and read-only Unreal package links."""

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from hashlib import blake2b
from heapq import nlargest
from itertools import chain
import json
import math
import os
from pathlib import Path
import re
import stat
from urllib.parse import quote, urlencode

from review_rounds import public_review, round_state
from thumbnails import thumb_key

IMAGES = frozenset('.png .jpg .jpeg .webp .gif .bmp .avif'.split())
ATTACHMENT_IMAGES = frozenset(('.png', '.jpg', '.jpeg', '.webp'))
AUDIO = frozenset('.wav .ogg .mp3 .flac'.split())
VIDEO_TYPES = {'.mp4': 'video/mp4', '.webm': 'video/webm', '.mov': 'video/quicktime'}
TEXT = frozenset('.json .md .txt .py .ini .log .csv .yaml .yml'.split())
TEXT_NAMES = frozenset(('readme', 'license', 'licence', 'copying', 'notice'))
MODELS = frozenset('.glb .gltf .fbx .obj'.split())
MESH_SUPPORT = frozenset('.mtl .bin .tga .dds .ktx2 .hdr'.split())
INGEST = IMAGES | AUDIO | VIDEO_TYPES.keys() | MODELS | MESH_SUPPORT | {'.blend', '.zip', '.7z'}
IMAGE_SOURCES = {'.exr', '.tif', '.tiff'}
FILES = INGEST | TEXT | IMAGE_SOURCES
BROWSE_KINDS = {'blend': 'model', 'manifest': 'text'}
# Text sources are sent as downloads; the bounded JSON endpoint serves inline text.
BROWSER_MEDIA = IMAGES | AUDIO | VIDEO_TYPES.keys() | MODELS | MESH_SUPPORT
STAGES = ('concept', 'tripo', 'blender', 'render', 'audio', 'ue')
ART_CATEGORIES = frozenset(('Props', 'Monsters', 'Character', 'Environment', 'UI', 'Concept', 'Fx'))
SKIP = frozenset(('_assethub', '_shared', 'tools', '__pycache__', 'node_modules'))
PACKAGE = re.compile(r'/Game(?:/[\w-]+)+(?:\.[\w-]+)?\Z')
MESH_NAME = re.compile(r'(?:SM|SK)_[\w-]+\Z')
MANIFEST_NAME = re.compile(r'manifest|export[_. -]?report', re.I)
SIDECARS = (re.compile(r'licen[cs]e|copying|notice', re.I), re.compile(r'readme', re.I), MANIFEST_NAME)
LEGACY_LIBRARIES = {'source_art': 'SourceArt', 'source_audio': 'SourceAudio', 'art_docs': 'ArtDocs'}
REVIEW_RANK = {'unreviewed': 0, 'approved': 1, 'hold': 2, 'changes': 3}
FILE_KINDS = {ext: kind for kind, extensions in (
    ('model', MODELS), ('image', IMAGES), ('audio', AUDIO), ('video', VIDEO_TYPES), ('blend', ('.blend',)),
    ('text', TEXT), ('archive', ('.zip', '.7z')),
) for ext in extensions}
PHYSICAL_KINDS = frozenset(FILE_KINDS.values()) | {'other'}


def is_text(path):
    return path.suffix.lower() in TEXT or path.name.casefold() in TEXT_NAMES


def visible_ref(ref):
    return ref == '.' or all(not part.startswith('.') and part.casefold() not in SKIP for part in relative_parts(ref))


class HubError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def relative_parts(value):
    if not isinstance(value, str) or not value or '\\' in value or ':' in value:
        raise HubError(403, '프로젝트 상대 경로만 사용할 수 있습니다.')
    parts = value.split('/')
    if any(not part or part in ('.', '..') or part.endswith(('.', ' ')) or
           any(ord(c) < 32 or c in '<>"|?*' for c in part) for part in parts):
        raise HubError(403, '허용되지 않은 경로입니다.')
    return parts


class Paths:
    def __init__(self, repo, config=None):
        self.repo = Path(repo).resolve()
        config = {} if config is None else config
        if not isinstance(config, dict) or config.keys() - (LEGACY_LIBRARIES.keys() | {
                'roots', 'qa', 'content', 'title', 'state_dir', 'ai_dispatch'}):
            raise ValueError('Invalid hub_config.json keys.')
        legacy = config.keys() & LEGACY_LIBRARIES.keys()
        if 'roots' in config and legacy:
            raise ValueError('Configure roots or the legacy source keys, not both.')
        self.generic = not legacy
        if self.generic:
            default_name = self.repo.name or 'Assets'
            if not visible_ref(default_name):
                default_name = 'Assets'
            locations = config.get('roots', {default_name: '.'})
            if not isinstance(locations, dict) or not locations:
                raise ValueError('roots must be a non-empty object of library names and paths.')
            if any(len(relative_parts(name)) != 1 or not visible_ref(name) for name in locations):
                raise ValueError('Each library needs a visible name without path separators.')
            if len({name.casefold() for name in locations}) != len(locations):
                raise ValueError('Library names must be unique.')
            self.libraries = {name: (name, self.project_root(value)) for name, value in locations.items()}
        else:
            self.libraries = {key: (name, self.project_root(config[key])) for key, name in LEGACY_LIBRARIES.items()
                              if key in legacy}
        self.art_root = self.libraries['source_art'][1] if not self.generic and 'source_art' in legacy else None
        self.audio_root = self.libraries['source_audio'][1] if not self.generic and 'source_audio' in legacy else None
        self.qa_root = self.project_root(config['qa']) if 'qa' in config else None
        self.content_root = self.project_root(config['content']) if 'content' in config else None
        self.ue_enabled = self.qa_root is not None or self.content_root is not None
        self.edit_roots = tuple(root for _, root in self.libraries.values())
        optional = tuple(root for root in (self.qa_root, self.content_root) if root is not None)
        all_roots = (*self.edit_roots, *optional)
        for index, location in enumerate(all_roots):
            if any(other != index and location.is_relative_to(root) for other, root in enumerate(all_roots)):
                raise ValueError('Configured roots must not overlap.')
        self.read_roots = (*self.edit_roots, self.qa_root) if self.qa_root else self.edit_roots
        title = config.get('title', 'GameAssetHub')
        if not isinstance(title, str) or not title.strip() or any(ord(char) < 32 for char in title):
            raise ValueError('title must be non-empty text on one line.')
        self.title = title.strip()
        self.ai_dispatch = config.get('ai_dispatch')
        state = config.get('state_dir', '.assethub')
        if not isinstance(state, str) or not state.strip():
            raise ValueError('state_dir must be a directory path.')
        self.state_dir = Path(os.path.abspath(self.repo / state))
        if self.state_dir.resolve() != self.state_dir or any(root.is_relative_to(self.state_dir) for root in all_roots):
            raise ValueError('state_dir must be a real directory separate from the library roots.')
        source = self.art_root or self.edit_roots[0]
        self.legacy_review_dir = source / '_AssetHub'
        self.legacy_markup_dir = self.legacy_review_dir / 'markups'
        if self.state_dir.is_relative_to(self.legacy_review_dir) or self.legacy_review_dir.is_relative_to(self.state_dir):
            raise ValueError('state_dir must not overlap the legacy review folder.')
        self.markup_dir = self.state_dir / 'markups'
        self.markup_prefix = (self.rel(self.markup_dir) if self.state_dir.is_relative_to(self.repo)
                              else '.assethub/markups') + '/'
        relative_parts(self.markup_prefix[:-1])
        self.inbox = source / '_Tripo' / 'Inbox'

    def project_root(self, value):
        location = self.repo if value == '.' else self.repo.joinpath(*relative_parts(value))
        if location != location.resolve() or (value != '.' and not visible_ref(value)):
            raise HubError(403, '루트는 저장소 내부의 실제 폴더여야 합니다.')
        return location

    def rel(self, path):
        return path.relative_to(self.repo).as_posix()

    def raw_path(self, value, roots):
        if self.markup_dir in roots and isinstance(value, str) and value.startswith(self.markup_prefix):
            parts = relative_parts(value.removeprefix(self.markup_prefix))
            if len(parts) == 1:
                return self.markup_dir / parts[0]
        return self.repo if value == '.' else self.repo.joinpath(*relative_parts(value))

    def resolve(self, value, roots=None):
        roots = self.read_roots if roots is None else roots
        raw = self.raw_path(value, roots)
        try:
            target = raw.resolve()
        except (OSError, RuntimeError, ValueError) as exc:
            raise HubError(403, '경로를 확인할 수 없습니다.') from exc
        if (raw != target or not any(target.is_relative_to(root) for root in roots) or
                (roots == self.read_roots and not visible_ref(value)) or
                (target.is_relative_to(self.state_dir) and self.markup_dir not in roots) or
                (target.is_relative_to(self.legacy_review_dir) and self.legacy_markup_dir not in roots)):
            raise HubError(403, '허용된 프로젝트 폴더 밖의 경로입니다.')
        return target

    def attachment_root(self, value):
        if value == '.':
            return None
        parts = relative_parts(value)
        suffix = Path(parts[-1]).suffix.lower()
        parent = '/'.join(parts[:-1]) + '/'
        if parent == self.markup_prefix and suffix in ATTACHMENT_IMAGES:
            return self.markup_dir
        if parent == self.rel(self.legacy_markup_dir) + '/' and suffix == '.png':
            return self.legacy_markup_dir
        return None

    def media(self, value):
        attachment = self.attachment_root(value)
        path = self.resolve(value, (attachment,) if attachment else None)
        if is_text(path):
            if (not visible_ref(value) or not any(path.is_relative_to(root) for root in self.edit_roots)
                    and not (path.suffix.lower() == '.json' and self.qa_root and path.is_relative_to(self.qa_root))):
                raise HubError(403, '이 문서는 미리보기를 허용하지 않습니다.')
        return path

    def content_exists(self, package, kind):
        root = self.content_root
        if root is None:
            return False
        name = package.removeprefix('/Game/').split('.', 1)[0]
        try:
            if kind == 'directory':
                return self.resolve(self.rel(root / name), (root,)).is_dir()
            return any(self.resolve(self.rel(root / (name + suffix)), (root,)).is_file()
                       for suffix in ('.uasset', '.umap'))
        except (HubError, OSError):
            return False


def read_json(path):
    with path.open(encoding='utf-8-sig') as handle:
        return json.load(handle)


def dict_nodes(value):
    if isinstance(value, dict):
        yield value
        for key, child in value.items():
            if not key.startswith('_'):
                yield from dict_nodes(child)
    elif isinstance(value, list):
        for child in value:
            yield from dict_nodes(child)


def dimensions(value):
    if isinstance(value, dict):
        if 'size' in value:
            value = value['size']
        else:
            low, high = value.get('min'), value.get('max')
            if isinstance(low, list) and isinstance(high, list) and len(low) == len(high) == 3 and all(
                type(n) in (int, float) for n in (*low, *high)
            ):
                value = [b - a for a, b in zip(low, high)]
    if (isinstance(value, list) and len(value) == 3 and
            all(type(n) in (int, float) and 0 <= n < math.inf for n in value) and any(value)):
        return value
    return None


def primary_dimensions(node):
    for key in ('assembled_bounds_cm', 'bounds_cm', 'dimensions_cm', 'size_cm', 'fit_bounds'):
        if result := dimensions(node.get(key)):
            return result
    size = node.get('game_size_cm')
    if isinstance(size, dict):
        return dimensions(size.get('design')) or dimensions(size.get('data'))
    return dimensions(size)


def visible_entries(directory, state_dir):
    """Use DirEntry's cached metadata and reject links and Windows junctions."""
    if os.fspath(directory) == state_dir:
        return
    try:
        with os.scandir(directory) as listing:
            for entry in listing:
                if entry.name.startswith('.') or entry.name.casefold() in SKIP or entry.path == state_dir:
                    continue
                try:
                    info = entry.stat(follow_symlinks=False)
                    if not stat.S_ISLNK(info.st_mode) and not getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                        yield entry, info
                except FileNotFoundError:
                    continue
    except (FileNotFoundError, NotADirectoryError, PermissionError):
        return


def entries(directory, paths):
    for entry, info in visible_entries(directory, os.fspath(paths.state_dir)):
        yield Path(entry.path), info


def directory_tree(paths):
    """Cold tree requests only need names and counts, not manifests or browse metadata."""
    def visit(directory, library, name, ref):
        children = []
        direct = 0
        for entry, info in visible_entries(directory, os.fspath(paths.state_dir)):
            if stat.S_ISDIR(info.st_mode):
                children.append(visit(entry.path, library, entry.name, f'{ref}/{entry.name}' if ref != '.' else entry.name))
            elif stat.S_ISREG(info.st_mode):
                direct += 1
        children.sort(key=lambda node: node['name'].casefold())
        return dict(id=ref, name=name, path=ref, library=library,
                    file_count=direct + sum(child['file_count'] for child in children),
                    direct_files=direct, children=children)

    return [visit(root, library, name, paths.rel(root)) for library, (name, root) in paths.libraries.items()
            if root.resolve() == root]


def catalog_signature(paths):
    """Fingerprint watched directory entries, never open or decode asset files."""
    digest = blake2b(digest_size=16)
    files = directories = 0

    def visit(directory):
        nonlocal files, directories
        for path, info in sorted(entries(directory, paths), key=lambda entry: entry[0].name):
            if stat.S_ISDIR(info.st_mode):
                directories += 1
                digest.update(f'd\0{paths.rel(path)}\0{info.st_mtime_ns}\0'.encode('utf-8', 'surrogatepass'))
                visit(path)
            elif stat.S_ISREG(info.st_mode):
                files += 1
                digest.update(f'f\0{paths.rel(path)}\0{info.st_mtime_ns}\0{info.st_size}\0'.encode('utf-8', 'surrogatepass'))

    for root in paths.edit_roots:
        if root.resolve() == root:
            visit(root)
    return dict(signature=digest.hexdigest(), files=files, directories=directories)


@dataclass(slots=True)
class Asset:
    id: str
    name: str
    category: str
    folder: Path
    folder_ref: str
    tree: list[str]
    writable: bool
    files: list[dict]
    links: list[dict]
    folders: list[str] = field(default_factory=list)

    def summary(self, review):
        images = [f for f in self.files if f['kind'] == 'image']
        best = max(images, key=lambda f: (f['rank'], f['mtime'], f['path']), default=None)
        stages = {stage for f in self.files for stage in f['stages']}
        if self.category in ('Concept', 'ArtDocs') and images:
            stages.add('concept')
        if self.category == 'Tripo':
            stages.add('tripo')
        if self.links:
            stages.add('ue')
        return dict(id=self.id, name=self.name, category=self.category, folder=self.folder_ref, folders=self.folders,
                    file_count=len(self.files), types=sorted({f['ext'] for f in self.files
                                                              if f['kind'] != 'support' or f['ext'] in IMAGE_SOURCES}),
                    thumbnail=best['path'] if best else None, thumbnail_mtime=best['mtime'] if best else None,
                    thumbnail_version=best['version'] if best else None,
                    stages=[stage for stage in STAGES if stage in stages], status=review.get('status', 'unreviewed'),
                    tags=review.get('tags', []), starred=review.get('starred') is True, round_state=round_state(review),
                    kinds=sorted({'image' if f['ext'] in IMAGE_SOURCES else BROWSE_KINDS.get(f['kind'], f['kind'])
                                  for f in self.files if f['kind'] != 'support' or f['ext'] in IMAGE_SOURCES}),
                    total_size=sum(f['size'] for f in self.files), mtime=max(f['mtime'] for f in self.files))


@dataclass(slots=True)
class BrowserFolder:
    id: str
    name: str
    library: str
    asset_id: str | None
    parent: 'BrowserFolder | None'
    mtime: float
    files: list[dict] = field(default_factory=list)
    children: list['BrowserFolder'] = field(default_factory=list)
    file_count: int = 0
    size: int = 0
    image: dict | None = None
    hero: dict | None = None

    def tree(self):
        return dict(id=self.id, name=self.name, path=self.id, library=self.library,
                    file_count=self.file_count, direct_files=len(self.files), children=[child.tree() for child in self.children])

    def walk_files(self):
        yield from self.files
        for child in self.children:
            yield from child.walk_files()

    def sidecar(self):
        files = [f for f in self.files if f['kind'] == 'text']
        for pattern in SIDECARS:
            if match := next((f for f in files if pattern.search(f['name'])), None):
                return match['path']
        return None

    def summary(self, reviews, rolled_up, keys):
        hero = file_view(self.hero, reviews, keys) if self.hero else None
        preview = hero['thumb_url'] if hero and hero['has_thumb'] else self.image['thumb_url'] if self.image else None
        status = review_status(reviews, self.asset_id)
        return dict(name=self.name, path=self.id, file_count=self.file_count, folder_count=len(self.children),
                    mtime=self.mtime, size=self.size, asset_id=self.asset_id, preview_url=preview, hero=hero,
                    sidecar=self.sidecar(), round_state=round_state(reviews.get(self.asset_id, {})),
                    review_status=rolled_up.get(self.id, 'unreviewed') if status == 'unreviewed' else status)


def review_status(reviews, asset_id):
    status = reviews.get(asset_id, {}).get('status')
    return status if isinstance(status, str) and status in REVIEW_RANK else 'unreviewed'


def file_view(file, reviews, keys):
    return {**{k: v for k, v in file.items() if k != 'thumb_key'},
            'review_status': review_status(reviews, file['asset_id']),
            'round_state': round_state(reviews.get(file['asset_id'], {})),
            'has_thumb': file['kind'] == 'image' or file.get('thumb_key') in keys}


def newest(file):
    return file['mtime'], file['path']


def hero_score(file):
    return file['kind'] in ('model', 'blend', 'image'), *newest(file)


class FolderBrowser:
    """Physical folder snapshot, with ownership from the existing review catalogue."""

    def __init__(self, paths, assets):
        self.paths = paths
        self.assets = assets
        self.nodes = {}
        self.files = {}
        self.roots = []
        file_owners = {}
        folder_owners = {}
        for asset in assets.values():
            if asset.writable:
                folder_owners[asset.folder_ref] = asset.id
            for file in asset.files:
                file_owners.setdefault(file['path'], (asset.id, file))

        asset_labels = {asset.id: ' / '.join(asset.tree) for asset in assets.values()}

        def visit(path, library, name, mtime, parent=None, label=''):
            ref = paths.rel(path)
            node = BrowserFolder(ref, name, library, folder_owners.get(ref, parent.asset_id if parent else None), parent, mtime)
            self.nodes[ref] = node
            for item, info in sorted(entries(path, paths), key=lambda row: row[0].name.casefold()):
                if stat.S_ISDIR(info.st_mode):
                    child_label = f'{label} / {item.name}' if label else item.name
                    child = visit(item, library, item.name, info.st_mtime, node, child_label)
                    node.children.append(child)
                    node.file_count += child.file_count
                    node.size += child.size
                elif stat.S_ISREG(info.st_mode):
                    stamp = str(info.st_mtime_ns)
                    source = paths.rel(item)
                    asset_id, old = file_owners.get(source, (node.asset_id, {}))
                    ext = item.suffix.lower()
                    kind = FILE_KINDS.get(ext) or ('text' if is_text(item) else 'other')
                    previewable = kind in ('model', 'blend', 'audio', 'video', 'text', 'image')
                    version = {'v': stamp, 'size': info.st_size}
                    media = '/api/file/' + quote(source) + '?' + urlencode(version)
                    thumb = '/api/thumb?' + urlencode({'path': source, **version}) if kind in ('model', 'blend') else None
                    asset = assets.get(asset_id)
                    file = dict(name=item.name, path=source, folder=ref, ext=ext, kind=kind,
                                size=info.st_size, mtime=info.st_mtime, version=stamp, asset_id=asset_id,
                                asset_folder=asset.folder_ref if asset else ref, asset_name=asset.name if asset else name,
                                parent_label=asset_labels.get(asset_id, label or name),
                                media_url=media if ext in FILES or is_text(item) else None,
                                thumb_url=media if kind == 'image' else thumb,
                                previewable=previewable, stages=old.get('stages', []))
                    if thumb:
                        file['thumb_key'] = thumb_key(source, info.st_size, info.st_mtime_ns)
                    node.files.append(file)
                    node.size += file['size']
                    self.files[source] = file
            node.file_count += len(node.files)
            node.mtime = max(chain((file['mtime'] for file in node.files),
                                   (child.mtime for child in node.children if child.file_count)), default=mtime)
            node.image = max(chain((file for file in node.files if file['kind'] == 'image'),
                                   (child.image for child in node.children if child.image)), key=newest, default=None)
            node.hero = max(chain((file for file in node.files if file['previewable']),
                                  (child.hero for child in node.children if child.hero)), key=hero_score, default=None)
            return node

        for library, (name, root) in paths.libraries.items():
            if root.resolve() == root:
                self.roots.append(visit(root, library, name, root.stat().st_mtime if root.is_dir() else 0))

    def tree(self):
        return [root.tree() for root in self.roots]

    def rolled_up_reviews(self, reviews):
        result = {}
        for asset_id in reviews:
            if (asset := self.assets.get(asset_id)) is None:
                continue
            status = review_status(reviews, asset_id)
            node = self.nodes.get(asset.folder_ref)
            while node and REVIEW_RANK[status] > REVIEW_RANK[result.get(node.id, 'unreviewed')]:
                result[node.id] = status
                node = node.parent
        return result

    def recent(self, limit, kind, root, reviews, keys):
        if kind is not None and kind not in PHYSICAL_KINDS:
            raise HubError(400, '파일 종류를 확인하세요.')
        if root is not None and root not in self.paths.libraries:
            raise HubError(400, '보관함을 확인하세요.')
        files = (file for file in self.files.values() if (kind is None or file['kind'] == kind)
                 and (root is None or self.nodes[file['folder']].library == root))
        return dict(files=[file_view(file, reviews, keys) for file in nlargest(limit, files, key=newest)])

    def folder(self, ref, recursive, reviews, keys):
        if ref in ('', 'all'):
            nodes, node = self.roots, None
        else:
            target = self.paths.resolve(ref, self.paths.edit_roots)
            if not visible_ref(ref):
                raise HubError(403, '숨겨진 폴더는 열 수 없습니다.')
            node = self.nodes.get(ref)
            if node is None or not target.is_dir():
                raise HubError(404, '폴더가 없습니다. 새로고침하세요.')
            nodes = node.children
        breadcrumbs = []
        head = node
        while head:
            breadcrumbs.append(dict(name=head.name, path=head.id))
            head = head.parent
        files = (node.walk_files() if node else (f for root in nodes for f in root.walk_files())) if recursive else node.files if node else ()
        rolled_up = self.rolled_up_reviews(reviews) if nodes else {}
        return dict(path=node.id if node else '', library=node.library if node else None,
                    breadcrumbs=breadcrumbs[::-1], parent=(node.parent.id if node.parent else '') if node else None,
                    asset_id=node.asset_id if node else None, folders=[child.summary(reviews, rolled_up, keys) for child in nodes],
                    hero=file_view(node.hero, reviews, keys) if node and node.hero else None, sidecar=node.sidecar() if node else None,
                    files=[file_view(f, reviews, keys) for f in files])


class Catalog:
    def __init__(self, paths):
        self.paths = paths
        self.assets = {}
        self.sync_status = 'missing' if paths.qa_root else 'unconfigured' if paths.ue_enabled else 'disabled'
        self.warnings = []
        self.folder_tree = None
        self.signature = None
        self.browser = None

    def optional_json(self, path):
        try:
            return read_json(self.paths.resolve(self.paths.rel(path)))
        except FileNotFoundError:
            return None
        except (HubError, OSError, ValueError):
            self.warnings.append(f'{self.paths.rel(path)} 읽기 실패')
            return None

    def add(self, asset_id, title, category, folder, tree, writable=True):
        asset = Asset(asset_id, title, category, folder, self.paths.rel(folder), tree, writable, [], [])
        self.assets[asset_id] = asset
        return asset

    def add_file(self, asset, path, info):
        ext = path.suffix.lower()
        if ext not in FILES and not is_text(path):
            return
        parts = tuple(part.casefold() for part in path.relative_to(asset.folder).parts[:-1])
        stem = path.stem.casefold()
        render = any(p.startswith(('render', 'review', '_review')) for p in parts) or any(
            label in stem for label in ('_render', '_compare', '_review'))
        concept = any(p.startswith(('concept', 'reference', 'userref')) for p in parts) or 'concept' in stem
        rank = 0
        stages = []
        if ext in IMAGES:
            kind = 'image'
            surface = (any(p.startswith(('texture', 'material')) or p.endswith('.fbm') for p in parts) or stem.startswith('t_'))
            rank = (-1 if surface else 3 if render else 2 if concept else 1)
            if rank == 3:
                stages.append('render')
            if rank == 2:
                stages.append('concept')
        elif ext in MODELS:
            kind = 'model'
        elif ext in AUDIO:
            kind = 'audio'
            stages.append('audio')
        elif ext in VIDEO_TYPES:
            kind = 'video'
        elif ext == '.blend':
            kind = 'blend'
            stages.append('blender')
        elif is_text(path):
            kind = 'manifest' if ext == '.json' and MANIFEST_NAME.search(stem) else 'text'
        elif ext in ('.zip', '.7z'):
            kind = 'archive'
        else:
            kind = 'support'
        if 'tripo' in stem or any('tripo' in p for p in parts):
            stages.append('tripo')
        asset.files.append(dict(path=self.paths.rel(path), name=path.name, kind=kind, ext=ext,
                                size=info.st_size, mtime=info.st_mtime_ns // 1_000_000, version=str(info.st_mtime_ns),
                                rank=rank, stages=stages))

    def collect(self, asset, directory):
        for path, info in entries(directory, self.paths):
            if stat.S_ISDIR(info.st_mode):
                self.collect(asset, path)
            elif stat.S_ISREG(info.st_mode):
                self.add_file(asset, path, info)

    def groups(self, root, category, prefix, tree, loose=False):
        if root.resolve() != root:
            return
        direct = None
        for path, info in entries(root, self.paths):
            if stat.S_ISDIR(info.st_mode):
                if loose and path.suffix.casefold() == '.fbm':
                    continue
                asset = self.add(f'{prefix}/{path.name}', path.name, category, path, tree + [path.name])
                self.collect(asset, path)
            elif stat.S_ISREG(info.st_mode) and (path.suffix.lower() in FILES or is_text(path)):
                if loose:
                    asset_id = f'{prefix}/@{path.stem}'
                    group = self.assets.get(asset_id) or self.add(asset_id, path.stem, category, root, tree, False)
                    self.add_file(group, path, info)
                    if path.suffix.lower() in MODELS:
                        companion = path.with_suffix('.fbm')
                        if companion.resolve() == companion:
                            self.collect(group, companion)
                else:
                    direct = direct or self.add(prefix, root.name, category, root, tree, False)
                    self.add_file(direct, path, info)

    def scan_art(self, root, name, prefix, parents):
        if root.resolve() != root:
            return
        direct = None
        for folder, info in entries(root, self.paths):
            if not stat.S_ISDIR(info.st_mode):
                if stat.S_ISREG(info.st_mode) and (folder.suffix.lower() in FILES or is_text(folder)):
                    direct = direct or self.add(f'{prefix}@{name}', root.name or name, 'Other', root, parents or ['Other'], False)
                    self.add_file(direct, folder, info)
                continue
            category = folder.name
            if category in ART_CATEGORIES:
                self.groups(folder, category, prefix + category, [*parents, category])
            elif category == '_Tripo':
                self.groups(folder / 'Inbox', 'Tripo', prefix + '_Tripo/Inbox', [*parents, 'Tripo'], loose=True)
            else:
                self.collect(self.add(prefix + category, category, 'Other', folder,
                                      [*parents, 'Other', category]), folder)

    def scan(self):
        if self.paths.generic:
            multiple = len(self.paths.libraries) > 1
            for name, root in self.paths.libraries.values():
                self.scan_art(root, name, f'{name}/' if multiple else '', [name] if multiple else [])
        else:
            if self.paths.art_root:
                self.scan_art(self.paths.art_root, 'SourceArt', '', [])
            if self.paths.audio_root:
                self.groups(self.paths.audio_root, 'SourceAudio', 'SourceAudio', ['SourceAudio'])
            if library := self.paths.libraries.get('art_docs'):
                _, docs = library
                if docs.resolve() == docs:
                    direct = None
                    for folder, info in entries(docs, self.paths):
                        if stat.S_ISDIR(info.st_mode):
                            self.groups(folder, 'ArtDocs', f'DOCS/art/{folder.name}', ['ArtDocs', folder.name])
                        elif stat.S_ISREG(info.st_mode) and (folder.suffix.lower() in FILES or is_text(folder)):
                            direct = direct or self.add('@ArtDocs', 'ArtDocs', 'ArtDocs', docs, ['ArtDocs'], False)
                            self.add_file(direct, folder, info)
        self.assets = dict(sorted(((key, asset) for key, asset in self.assets.items() if asset.files),
                                  key=lambda pair: pair[0].casefold()))
        for asset in self.assets.values():
            asset.files.sort(key=lambda f: (-f['rank'], -f['mtime'], f['path'].casefold()))
        self.index_folders()
        if qa_root := self.paths.qa_root:
            self.sync(qa_root)
        return self

    def index_folders(self):
        # Keep review IDs and asset grouping intact. A component folder points to its owning asset.
        root = {'path': '', 'name': '', 'count': len(self.assets), 'children': []}
        nodes = {'': root}
        for asset in self.assets.values():
            folders = set()
            prefix_length = 0 if asset.folder_ref == '.' else len(asset.folder_ref) + 1
            base = '/'.join(asset.tree)
            for file in asset.files:
                parent = file['path'][prefix_length:].rpartition('/')[0]
                path = f'{base}/{parent}' if parent else base
                while path and path not in folders:
                    folders.add(path)
                    path = path.rpartition('/')[0]
            asset.folders = sorted(folders)
            for path in folders:
                nodes.setdefault(path, {'path': path, 'name': path.rpartition('/')[2], 'count': 0, 'children': []})['count'] += 1
        for path in sorted(nodes, key=lambda path: (path.casefold(), path)):
            if path:
                nodes[path.rpartition('/')[0]]['children'].append(nodes[path])
        self.folder_tree = root

    def asset(self, asset_id):
        if not isinstance(asset_id, str) or asset_id not in self.assets:
            raise HubError(404, '애셋을 찾을 수 없습니다. 보관함을 새로고침하세요.')
        return self.assets[asset_id]

    def counts(self):
        return dict(sorted(Counter(a.category for a in self.assets.values()).items()))

    def detail(self, asset_id, review):
        asset = self.asset(asset_id)
        files = [dict(f) for f in asset.files]
        models = {f['path']: f for f in files if f['kind'] == 'model'}
        assembled = None
        warnings = []
        for manifest in (f for f in files if f['kind'] == 'manifest'):
            try:
                data = read_json(self.paths.resolve(manifest['path']))
            except (HubError, OSError, ValueError):
                warnings.append(f'{manifest["name"]} 읽기 실패')
                continue
            if isinstance(data, dict) and not assembled and (size := primary_dimensions(data)):
                assembled = dict(cm=size, source=manifest['path'])
            for node in dict_nodes(data):
                ref = node.get('path') or node.get('fbx') or node.get('file')
                if not isinstance(ref, str):
                    continue
                if '/' not in ref and '\\' not in ref:
                    ref = manifest['path'].rsplit('/', 1)[0] + '/' + ref
                file = models.get(ref.replace('\\', '/'))
                if file is not None and 'dimensions' not in file:
                    size = primary_dimensions(node) or (dimensions(node.get('size')) if node.get('mesh') else None)
                    if size:
                        file['dimensions'] = dict(cm=size, source=manifest['path'])
        return {**asset.summary(review), 'writable': asset.writable,
                'files': files, 'review': public_review(review), 'links': asset.links, 'assembly': assembled, 'warnings': warnings}

    def sync(self, qa_root):
        r3 = qa_root / 'ContentPaths.json'
        registry = self.optional_json(r3)
        self.sync_status = 'ready' if isinstance(registry, (dict, list)) else 'invalid' if r3.exists() else 'missing'
        items = self.optional_json(qa_root / 'C3_ItemModels.json')
        devices = self.optional_json(qa_root / 'C4_DeviceModels.json')
        by_name = defaultdict(list)
        by_mesh = defaultdict(list)
        by_manifest = {}
        for asset in self.assets.values():
            by_name[asset.name.casefold()].append(asset)
            for file in asset.files:
                if file['kind'] in ('manifest', 'text') and file['ext'] == '.json':
                    by_manifest[file['path']] = asset
            for mesh in {Path(f['name']).stem.casefold() for f in asset.files if f['kind'] == 'model'}:
                by_mesh[mesh].append(asset)

        def add(asset, path, source, kind):
            if not isinstance(path, str) or not PACKAGE.fullmatch(path):
                return
            if any(link['path'] == path and link['kind'] == kind for link in asset.links):
                return
            exists = self.paths.content_exists(path, kind)
            asset.links.append(dict(path=path, source=source, kind=kind, exists=exists))

        legacy = []
        if isinstance(items, dict):
            declared = items.get('manifest_entries')
            paths = [p for p in declared if isinstance(p, str)] if isinstance(declared, list) else []
            entries_by_folder = defaultdict(list)
            for p in paths:
                entries_by_folder[Path(p).stem.split('.', 1)[0].casefold()].append(p)
            rows = items.get('items')
            if isinstance(rows, list):
                for row in rows:
                    if isinstance(row, dict) and isinstance(row.get('item'), str):
                        legacy.append((row['item'], row, 'C3_ItemModels.json', entries_by_folder[row['item'].casefold()]))
        if isinstance(devices, dict) and isinstance(devices.get('devices'), dict):
            for name, row in devices['devices'].items():
                if isinstance(row, dict):
                    legacy.append((name, row, 'C4_DeviceModels.json', [row.get('report')]))

        for name, row, source, manifests in legacy:
            folder = row.get('folder')
            if not isinstance(folder, str) or not PACKAGE.fullmatch(folder):
                continue
            candidates = {a.id: a for a in by_name[name.casefold()] if a.category == 'Props'}
            metadata = []
            for ref in manifests:
                if isinstance(ref, str):
                    try:
                        path = self.paths.resolve(ref)
                    except HubError:
                        continue
                    if asset := by_manifest.get(ref):
                        candidates[asset.id] = asset
                    if data := self.optional_json(path):
                        metadata.append(data)
            names = set()
            for data in [row, *metadata]:
                for node in dict_nodes(data):
                    for value in node.values():
                        if isinstance(value, str) and MESH_NAME.fullmatch(value):
                            names.add(value)
                    extra = node.get('extra_meshes')
                    if isinstance(extra, list):
                        names.update(v for v in extra if isinstance(v, str) and MESH_NAME.fullmatch(v))
            for asset in candidates.values():
                add(asset, folder, source, 'directory')
                for mesh in sorted(names):
                    add(asset, f'{folder}/{mesh}', source, 'package')

        # R3's key/kind/path registry is read-only; explicit source links win over exact-name inference.
        for node in dict_nodes(registry):
            path = node.get('path', node.get('value'))
            if not isinstance(path, str) or not PACKAGE.fullmatch(path):
                continue
            kind = node.get('kind', node.get('type', 'object' if '.' in path else 'package'))
            if kind not in ('directory', 'package', 'object', 'class'):
                continue
            source_ref = node.get('source_asset', node.get('asset_id', node.get('source')))
            candidates = {}
            if isinstance(source_ref, str):
                if asset := self.assets.get(source_ref):
                    candidates[asset.id] = asset
                else:
                    for asset in self.assets.values():
                        if source_ref == self.paths.rel(asset.folder) or any(f['path'] == source_ref for f in asset.files):
                            candidates[asset.id] = asset
            if not candidates:
                segments = path.split('.', 1)[0].casefold().split('/')[2:]
                if segments:
                    for asset in by_mesh[segments[-1]]:
                        candidates[asset.id] = asset
                    if not candidates:
                        for segment in reversed(segments):
                            matches = by_name[segment]
                            if len(matches) == 1:
                                candidates[matches[0].id] = matches[0]
                                break
            for asset in candidates.values():
                add(asset, path, 'ContentPaths.json', kind)
        for asset in self.assets.values():
            asset.links.sort(key=lambda x: (x['source'] != 'ContentPaths.json', x['path']))
