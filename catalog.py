"""Folder inventory, export dimensions and read-only game engine links."""

from collections import Counter, defaultdict
from dataclasses import dataclass, field, replace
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

from hub_i18n import korean, msg
from review_rounds import public_review, round_state
from thumbnails import thumb_key

IMAGES = frozenset('.png .jpg .jpeg .webp .gif .bmp .avif'.split())
ATTACHMENT_IMAGES = frozenset(('.png', '.jpg', '.jpeg', '.webp'))
AUDIO = frozenset('.wav .ogg .mp3 .flac'.split())
VIDEO_TYPES = {'.mp4': 'video/mp4', '.webm': 'video/webm', '.mov': 'video/quicktime'}
TEXT = frozenset('.json .md .txt .py .ini .log .csv .yaml .yml'.split())
TEXT_NAMES = frozenset(('readme', 'license', 'licence', 'copying', 'notice'))
MODELS = frozenset('.glb .gltf .fbx .obj'.split())
EFFECTS = frozenset(('.fxrec',))
MESH_SUPPORT = frozenset('.mtl .bin .tga .dds .ktx2 .hdr'.split())
INGEST = IMAGES | AUDIO | VIDEO_TYPES.keys() | MODELS | EFFECTS | MESH_SUPPORT | {'.blend', '.zip', '.7z'}
IMAGE_SOURCES = {'.exr', '.tif', '.tiff'}
FILES = INGEST | TEXT | IMAGE_SOURCES
BROWSE_KINDS = {'blend': 'model', 'manifest': 'text'}
# Text sources are sent as downloads; the bounded JSON endpoint serves inline text.
BROWSER_MEDIA = IMAGES | AUDIO | VIDEO_TYPES.keys() | MODELS | EFFECTS | MESH_SUPPORT
ENGINE_STAGE = 'engine'
STAGES = ('concept', 'tripo', 'blender', 'render', 'audio', ENGINE_STAGE)
AI_GENERATORS = ('tripo', 'meshy')
AI_INBOX_DIR = '_Tripo'
AI_INBOX_LABEL = msg('ai_generation_inbox')
ART_CATEGORIES = frozenset(('Props', 'Monsters', 'Character', 'Environment', 'UI', 'Concept', 'Fx'))
LOCAL_ORIGIN = re.compile(r'http://(?:127\.0\.0\.1|localhost):([1-9][0-9]{0,4})')
WEB_ADDRESS = re.compile(r'https?://[^\s/][^\s]*')
SKIP = frozenset(('_assethub', '_shared', 'tools', '__pycache__', 'node_modules'))
UNREAL_PACKAGE = re.compile(r'/Game(?:/[\w-]+)+(?:\.[\w-]+)?\Z')
MESH_NAME = re.compile(r'(?:SM|SK)_[\w-]+\Z')
MANIFEST_NAME = re.compile(r'manifest|export[_. -]?report', re.I)
SIDECARS = (re.compile(r'licen[cs]e|copying|notice', re.I), re.compile(r'readme', re.I), MANIFEST_NAME)
LEGACY_LIBRARIES = {'source_art': 'SourceArt', 'source_audio': 'SourceAudio', 'art_docs': 'ArtDocs'}
REVIEW_RANK = {'unreviewed': 0, 'approved': 1, 'hold': 2, 'changes': 3}
FILE_KINDS = {ext: kind for kind, extensions in (
    ('model', MODELS), ('effect', EFFECTS), ('image', IMAGES), ('audio', AUDIO), ('video', VIDEO_TYPES), ('blend', ('.blend',)),
    ('text', TEXT), ('archive', ('.zip', '.7z')),
) for ext in extensions}
PHYSICAL_KINDS = frozenset(FILE_KINDS.values()) | {'other'}


@dataclass(frozen=True, slots=True)
class EngineAdapter:
    name: str
    extensions: frozenset[str] | None
    prefix: str = ''
    package_paths: bool = False
    project_marker: str = ''
    unreal_registry: bool = False

    def path_root(self, content, repo):
        if not self.project_marker:
            return content
        for folder in chain((content,), content.parents):
            if not folder.is_relative_to(repo):
                break
            if (folder / self.project_marker).is_file():
                return folder
        return None

    def display_path(self, relative):
        if self.package_paths:
            relative = relative.with_suffix('')
        return self.prefix + relative.as_posix()


ENGINE_ADAPTERS = {
    'unreal': EngineAdapter('Unreal Engine', frozenset(('.uasset', '.umap')), '/Game/',
                            package_paths=True, unreal_registry=True),
    'unity': EngineAdapter('Unity', frozenset((
        '.unity .prefab .asset .mat .anim .controller .fbx .obj .blend .dae '
        '.png .jpg .jpeg .tga .tif .tiff .bmp .gif .psd .exr .hdr .wav .ogg .mp3 .flac .mp4 .mov .webm'
    ).split()), 'Assets/'),
    'godot': EngineAdapter('Godot', frozenset((
        '.tscn .scn .tres .res .glb .gltf .fbx .obj .blend '
        '.png .jpg .jpeg .webp .svg .bmp .tga .exr .hdr .wav .ogg .mp3'
    ).split()), 'res://', project_marker='project.godot'),
    'custom': EngineAdapter('Custom', None),
}


def configure_engine(config):
    engine = config.get('engine', 'unreal' if 'content' in config or 'qa' in config else None)
    if engine is not None and (not isinstance(engine, str) or engine not in ENGINE_ADAPTERS):
        raise ValueError('engine must be one of ' + ', '.join(ENGINE_ADAPTERS) + ', or null.')
    adapter = ENGINE_ADAPTERS.get(engine)
    if adapter and adapter.extensions is None:
        extensions = config.get('engine_extensions')
        prefix = config.get('engine_prefix', '')
        if (not isinstance(extensions, list) or not extensions or
                any(not isinstance(ext, str) or not re.fullmatch(r'\.[a-zA-Z0-9_-]+', ext) for ext in extensions)):
            raise ValueError('engine_extensions must be a non-empty list of extensions starting with a dot.')
        if not isinstance(prefix, str) or any(ord(c) < 32 or c == '\\' for c in prefix):
            raise ValueError('engine_prefix must be one line with forward slashes.')
        if prefix and not prefix.endswith('/'):
            prefix += '/'
        adapter = replace(adapter, extensions=frozenset(ext.lower() for ext in extensions), prefix=prefix)
    elif config.keys() & {'engine_extensions', 'engine_prefix'}:
        raise ValueError('engine_extensions and engine_prefix are only for the custom engine.')
    if adapter and 'content' not in config and not (adapter.unreal_registry and 'qa' in config):
        raise ValueError('Configure content when selecting an engine.')
    return engine, adapter


def is_text(path):
    return path.suffix.lower() in TEXT or path.name.casefold() in TEXT_NAMES


def visible_ref(ref):
    return ref == '.' or all(not part.startswith('.') and part.casefold() not in SKIP for part in relative_parts(ref))


class HubError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status
        self.message = message

    def __str__(self):
        return korean(self.message)


def relative_parts(value):
    if not isinstance(value, str) or not value or '\\' in value or ':' in value:
        raise HubError(403, msg('only_project_relative_paths_are_allowed'))
    parts = value.split('/')
    if any(not part or part in ('.', '..') or part.endswith(('.', ' ')) or
           any(ord(c) < 32 or c in '<>"|?*' for c in part) for part in parts):
        raise HubError(403, msg('this_path_is_not_allowed'))
    return parts


class Paths:
    def __init__(self, repo, config=None):
        self.repo = Path(repo).resolve()
        config = {} if config is None else config
        if not isinstance(config, dict) or config.keys() - (LEGACY_LIBRARIES.keys() | {
                'roots', 'qa', 'content', 'engine', 'engine_extensions', 'engine_prefix', 'title', 'state_dir', 'ai_dispatch',
                'embed_origins', 'taste_url'}):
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
        self.engine, self.adapter = configure_engine(config)
        self.qa_root = self.project_root(config['qa']) if self.adapter and self.adapter.unreal_registry and 'qa' in config else None
        self.content_root = self.project_root(config['content']) if self.adapter and 'content' in config else None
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
        self.embed_origins = config.get('embed_origins', [])
        if not isinstance(self.embed_origins, list) or any(
                not isinstance(origin, str) or not (match := LOCAL_ORIGIN.fullmatch(origin)) or int(match[1]) > 65535
                for origin in self.embed_origins):
            raise ValueError('embed_origins accepts only http://127.0.0.1:<port> and http://localhost:<port>.')
        self.taste_url = config.get('taste_url', '')
        if not isinstance(self.taste_url, str) or self.taste_url and not WEB_ADDRESS.fullmatch(self.taste_url):
            raise ValueError('taste_url must be an http:// or https:// address.')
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
        self.inbox = source / AI_INBOX_DIR / 'Inbox'

    def project_root(self, value):
        location = self.repo if value == '.' else self.repo.joinpath(*relative_parts(value))
        if location != location.resolve() or (value != '.' and not visible_ref(value)):
            raise HubError(403, msg('the_root_must_be_a_real_folder'))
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
            raise HubError(403, msg('could_not_verify_the_path')) from exc
        if (raw != target or not any(target.is_relative_to(root) for root in roots) or
                (roots == self.read_roots and not visible_ref(value)) or
                (target.is_relative_to(self.state_dir) and self.markup_dir not in roots) or
                (target.is_relative_to(self.legacy_review_dir) and self.legacy_markup_dir not in roots)):
            raise HubError(403, msg('the_path_is_outside_the_allowed_project'))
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
                raise HubError(403, msg('this_document_cannot_be_previewed'))
        return path

    def unreal_package_exists(self, package, kind):
        root = self.content_root
        if root is None:
            return False
        name = package.removeprefix('/Game/').split('.', 1)[0]
        try:
            if kind == 'directory':
                return self.resolve(self.rel(root / name), (root,)).is_dir()
            return any(self.resolve(self.rel(root / (name + suffix)), (root,)).is_file()
                       for suffix in sorted(self.adapter.extensions))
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


def redirected(info):
    return stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT


def visible_entries(directory, excluded_name):
    """Use DirEntry metadata without following symlinks or Windows reparse points."""
    try:
        with os.scandir(directory) as listing:
            for entry in listing:
                name = entry.name
                if name.startswith('.'):
                    continue
                if name.casefold() in SKIP or (excluded_name is not None and os.path.normcase(name) == excluded_name):
                    continue
                try:
                    info = entry.stat(follow_symlinks=False)
                except FileNotFoundError:
                    continue
                if not redirected(info):
                    yield name, info
    except (FileNotFoundError, NotADirectoryError, PermissionError):
        return


def live_entries(path, paths):
    state = paths.state_dir
    excluded = os.path.normcase(state.name) if path == state.parent else None
    for name, info in visible_entries(os.fspath(path), excluded):
        yield path / name, info


def live_directory(paths, ref):
    path = paths.resolve(ref, paths.edit_roots)
    try:
        info = path.lstat()
    except (FileNotFoundError, NotADirectoryError):
        return path, None
    if redirected(info) or not stat.S_ISDIR(info.st_mode):
        return path, None
    return path, info


def directory_label(name, library_child):
    return AI_INBOX_LABEL if library_child and name == AI_INBOX_DIR else name


def legacy_registry_rows(items, devices):
    if isinstance(items, dict):
        entries_by_folder = defaultdict(list)
        if isinstance(declared := items.get('manifest_entries'), list):
            for ref in declared:
                if isinstance(ref, str):
                    entries_by_folder[Path(ref).stem.split('.', 1)[0].casefold()].append(ref)
        if isinstance(rows := items.get('items'), list):
            for row in rows:
                if isinstance(row, dict) and isinstance(row.get('item'), str):
                    name = row['item']
                    yield name, row, 'C3_ItemModels.json', entries_by_folder[name.casefold()]
    if isinstance(devices, dict) and isinstance(devices.get('devices'), dict):
        for name, row in devices['devices'].items():
            if isinstance(row, dict):
                yield name, row, 'C4_DeviceModels.json', [row.get('report')]


class RegistryInputs:
    """Fingerprint the files that contribute content, not just catalogue metadata."""

    def __init__(self, paths, digest):
        self.files = {}
        self.warnings = []
        self.ref = paths.rel(paths.qa_root / 'ContentPaths.json')

        def capture(ref, *, warn_blocked=False):
            if ref not in self.files:
                try:
                    path = paths.resolve(ref)
                    data = path.read_bytes()
                    state = 'present'
                except FileNotFoundError:
                    state, data = 'missing', b''
                except HubError:
                    state, data = ('invalid' if warn_blocked else 'blocked'), b''
                except (OSError, ValueError):
                    state, data = 'invalid', b''
                self.files[ref] = state, data
                digest.update(f'{ref}\0{state}\0{len(data)}\0'.encode('utf-8', 'surrogatepass'))
                digest.update(data)

        capture(self.ref, warn_blocked=True)
        tables = [paths.rel(paths.qa_root / name) for name in ('C3_ItemModels.json', 'C4_DeviceModels.json')]
        legacy = []
        for ref in tables:
            capture(ref, warn_blocked=True)
            state, value = self.decode(ref)
            if state == 'invalid':
                self.warnings.append(msg('could_not_read', p1=ref))
            legacy.append(value)
        self.legacy = [item for item in legacy_registry_rows(*legacy)
                       if isinstance(folder := item[1].get('folder'), str) and UNREAL_PACKAGE.fullmatch(folder)]
        for _, _, _, manifests in self.legacy:
            for ref in manifests:
                if isinstance(ref, str):
                    capture(ref)

    def decode(self, ref):
        state, data = self.files[ref]
        if state == 'present':
            try:
                return state, json.loads(data.decode('utf-8-sig'))
            except ValueError:
                state = 'invalid'
        return state, None


class DiskInventory:
    """One live walk supplies the signature and the inputs for both catalog views.

    The signature covers what the catalog shows: names, file sizes, modification times and
    registry contents. Other disk activity (metadata-only changes, a file rewritten in place
    by a tool that keeps both values) leaves it alone, so an open page has nothing to redraw.
    """

    def __init__(self, paths):
        self.paths = paths
        self.roots = {}
        self.folders = {}
        self.engine_files = []
        self.engine_state = None
        self.address_root = None
        self.registry = None
        state_parent = os.path.normcase(paths.state_dir.parent)
        state_name = os.path.normcase(paths.state_dir.name)
        sources = {root: paths.rel(root) for root in paths.edit_roots}
        adapter = paths.adapter
        config = (paths.generic, [(key, name, sources[root]) for key, (name, root) in paths.libraries.items()],
                  paths.rel(paths.content_root) if paths.content_root else None,
                  paths.rel(paths.qa_root) if paths.qa_root else None, paths.engine,
                  (adapter.prefix, sorted(adapter.extensions)) if adapter else None)
        layout = blake2b(json.dumps(config, ensure_ascii=True).encode('ascii'), digest_size=16)
        digest = blake2b(digest_size=16)
        files = directories = 0

        def add(value):
            layout.update(value.encode('utf-8', 'surrogatepass'))

        def visit(directory, ref, *, engine=False):
            nonlocal files, directories
            slot = os.path.normcase(directory)
            rows = dict(sorted(visible_entries(directory, state_name if slot == state_parent else None)))
            if not engine:
                self.folders[ref] = rows
            for name, info in rows.items():
                if stat.S_ISDIR(info.st_mode):
                    directories += not engine
                    child = os.path.join(directory, name)
                    add(f'd{name}\0')
                    visit(child, name if ref == '.' else f'{ref}/{name}', engine=engine)
                    layout.update(b'/')
                elif stat.S_ISREG(info.st_mode):
                    if engine:
                        if os.path.splitext(name)[1].lower() in adapter.extensions:
                            self.engine_files.append(os.path.join(directory, name))
                            add(f'e{name}\0')
                    else:
                        files += 1
                        add(f'f{name}\0')
                        digest.update(f'{info.st_mtime_ns}:{info.st_size}\0'.encode('ascii'))

        def root_info(root):
            if root.resolve() != root:
                return False, None
            try:
                info = root.lstat()
            except (FileNotFoundError, NotADirectoryError, PermissionError):
                return True, None
            return not redirected(info), info

        for root, ref in sources.items():
            safe, info = root_info(root)
            if safe:
                self.roots[root] = info.st_mtime if info and stat.S_ISDIR(info.st_mode) else 0
                add(f'r{ref}\0')
                if info and stat.S_ISDIR(info.st_mode):
                    visit(os.fspath(root), ref)
        if paths.qa_root:
            self.registry = RegistryInputs(paths, layout)
        elif root := paths.content_root:
            safe, info = root_info(root)
            if not safe or not info or not stat.S_ISDIR(info.st_mode):
                self.engine_state = 'unconfigured' if adapter.unreal_registry else 'missing'
            else:
                self.address_root = adapter.path_root(root, paths.repo)
                if self.address_root is None:
                    self.engine_state = 'invalid'
                else:
                    self.engine_state = 'unconfigured' if adapter.unreal_registry else 'ready'
                    add(f'a{paths.rel(self.address_root)}\0')
                    visit(os.fspath(root), paths.rel(root), engine=True)
            add(self.engine_state + '\0')
        self.layout = layout.hexdigest()
        digest.update(layout.digest())
        self.report = dict(signature=digest.hexdigest(), files=files, directories=directories)

    def folder_entries(self, ref):
        rows = self.folders.get(ref)
        if rows is None and os.name == 'nt':
            directory = self.paths.repo / ref
            resolved = directory.resolve()
            if resolved == directory:
                rows = self.folders.get(self.paths.rel(resolved))
                if rows is not None:
                    self.folders[ref] = rows
        return rows

    def entries(self, directory):
        rows = self.folder_entries(self.paths.rel(directory))
        if rows is not None:
            for name, info in rows.items():
                yield directory / name, info

    def file_info(self, ref):
        parent, _, name = ref.rpartition('/')
        rows = self.folder_entries(parent or '.')
        info = rows.get(name) if rows is not None else None
        if info is None or not stat.S_ISREG(info.st_mode):
            raise KeyError(ref)
        return info

    def tree(self):
        def visit(library, name, ref, root=False):
            children = []
            direct = 0
            rows = self.folders.get(ref)
            for item, info in rows.items() if rows is not None else ():
                if stat.S_ISDIR(info.st_mode):
                    child_ref = f'{ref}/{item}' if ref != '.' else item
                    children.append(visit(library, directory_label(item, root), child_ref))
                elif stat.S_ISREG(info.st_mode):
                    direct += 1
            children.sort(key=lambda node: node['path'].casefold())
            return dict(id=ref, name=name, path=ref, library=library,
                        file_count=direct + sum(child['file_count'] for child in children),
                        direct_files=direct, children=children)

        paths = self.paths
        return [visit(library, name, paths.rel(root), root=True)
                for library, (name, root) in paths.libraries.items() if root in self.roots]


def match_engine_name(by_stem, by_name, segments):
    matches = by_stem.get(segments[-1])
    if matches:
        return matches
    for segment in reversed(segments):
        matches = by_name.get(segment)
        if matches and len(matches) == 1:
            return matches
    return ()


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
    listing: dict = field(init=False, repr=False)

    def prepare_listing(self):
        best = max((f for f in self.files if f['kind'] == 'image'),
                   key=lambda f: (f['rank'], f['mtime'], f['path']), default=None)
        stages = {stage for f in self.files for stage in f['stages']}
        if self.category in ('Concept', 'ArtDocs') and best:
            stages.add('concept')
        if self.category == 'Tripo':
            stages.add('tripo')
        if self.links:
            stages.add(ENGINE_STAGE)
        self.listing = dict(id=self.id, name=self.name, category=self.category, folder=self.folder_ref, folders=self.folders,
                            file_count=len(self.files), types=sorted({f['ext'] for f in self.files
                                                                      if f['kind'] != 'support' or f['ext'] in IMAGE_SOURCES}),
                            thumbnail=best['path'] if best else None, thumbnail_mtime=best['mtime'] if best else None,
                            thumbnail_version=best['version'] if best else None,
                            stages=[stage for stage in STAGES if stage in stages],
                            kinds=sorted({'image' if f['ext'] in IMAGE_SOURCES else BROWSE_KINDS.get(f['kind'], f['kind'])
                                          for f in self.files if f['kind'] != 'support' or f['ext'] in IMAGE_SOURCES}),
                            total_size=sum(f['size'] for f in self.files), mtime=max(f['mtime'] for f in self.files))

    def summary(self, review):
        return dict(self.listing, status=review.get('status', 'unreviewed'), tags=review.get('tags', []),
                    starred=review.get('starred') is True, round_state=round_state(review))


@dataclass(slots=True)
class BrowserFolder:
    id: str
    name: str | dict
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
    return file['kind'] in ('model', 'effect', 'blend', 'image'), *newest(file)


class FolderBrowser:
    """Physical folder snapshot, with ownership from the existing review catalogue."""

    def __init__(self, paths, assets, inventory):
        self.paths = paths
        self.assets = assets
        self.nodes = {}
        self.files = {}
        self.roots = []
        self.file_owners = {}
        self.folder_owners = {}
        for asset in assets.values():
            if asset.writable:
                self.folder_owners[asset.folder_ref] = asset.id
            for file in asset.files:
                self.file_owners.setdefault(file['path'], (asset.id, file))

        group_index = int(paths.generic and len(paths.libraries) > 1)

        def asset_label(asset):
            tree = asset.tree
            if asset.category == 'Tripo':
                tree = [*tree[:group_index], AI_INBOX_LABEL, *tree[group_index + 1:]]
            return tree if asset.category == 'Tripo' else ' / '.join(tree)

        self.asset_labels = {asset.id: asset_label(asset) for asset in assets.values()}
        for library, (name, root) in paths.libraries.items():
            if root in inventory.roots:
                self.roots.append(self.visit(root, library, name, inventory.roots[root], inventory=inventory))

    def visit(self, path, library, name, mtime, parent=None, label=(), *, inventory=None, recursive=True):
        paths = self.paths
        ref = paths.rel(path)
        node = BrowserFolder(ref, name, library, self.folder_owners.get(ref, parent.asset_id if parent else None),
                             parent, mtime)
        if inventory is not None:
            self.nodes[ref] = node
        entries = inventory.entries(path) if inventory is not None else live_entries(path, paths)
        for item, info in sorted(entries, key=lambda row: (row[0].name.casefold(), row[0].name)):
            if stat.S_ISDIR(info.st_mode):
                child_name = directory_label(item.name, parent is None)
                if recursive:
                    child = self.visit(item, library, child_name, info.st_mtime, node, (*label, child_name),
                                       inventory=inventory)
                else:
                    child_ref = paths.rel(item)
                    child = self.nodes.get(child_ref)
                    if child is None:
                        child = BrowserFolder(child_ref, child_name, library, node.asset_id, node, info.st_mtime)
                    elif not child.file_count:
                        child = replace(child, mtime=info.st_mtime)
                node.children.append(child)
                node.file_count += child.file_count
                node.size += child.size
            elif stat.S_ISREG(info.st_mode):
                file = self.describe_file(node, label, item, info)
                node.files.append(file)
                node.size += file['size']
                if inventory is not None:
                    self.files[file['path']] = file
        node.file_count += len(node.files)
        node.mtime = max(chain((file['mtime'] for file in node.files),
                               (child.mtime for child in node.children if child.file_count)), default=mtime)
        node.image = max(chain((file for file in node.files if file['kind'] == 'image'),
                               (child.image for child in node.children if child.image)), key=newest, default=None)
        node.hero = max(chain((file for file in node.files if file['previewable']),
                              (child.hero for child in node.children if child.hero)), key=hero_score, default=None)
        return node

    def describe_file(self, node, label, path, info):
        source = self.paths.rel(path)
        stamp = str(info.st_mtime_ns)
        ext = path.suffix.lower()
        kind = FILE_KINDS.get(ext) or ('text' if is_text(path) else 'other')
        previewable = kind in ('model', 'effect', 'blend', 'audio', 'video', 'text', 'image')
        version = {'v': stamp, 'size': info.st_size}
        media = '/api/file/' + quote(source) + '?' + urlencode(version)
        thumb = '/api/thumb?' + urlencode({'path': source, **version}) if kind in ('model', 'effect', 'blend', 'audio') else None
        asset_id, old = self.file_owners.get(source, (node.asset_id, None))
        asset = self.assets.get(asset_id)
        if old is None and asset is not None:
            old = Catalog.file_record(self.paths, asset.folder, path, info)
        file = dict(name=path.name, path=source, folder=node.id, ext=ext, kind=kind,
                    size=info.st_size, mtime=info.st_mtime, version=stamp, asset_id=asset_id,
                    asset_folder=asset.folder_ref if asset else node.id, asset_name=asset.name if asset else node.name,
                    parent_label=self.asset_labels.get(asset_id, label or node.name),
                    media_url=media if ext in FILES or is_text(path) else None,
                    thumb_url=media if kind == 'image' else thumb, previewable=previewable,
                    stages=old['stages'] if old else [])
        if thumb:
            file['thumb_key'] = thumb_key(source, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
        return file

    def folder_location(self, path):
        # Newly arrived subfolders might not be present in the last full snapshot.
        ref = self.paths.rel(path)
        if (node := self.nodes.get(ref)) is not None:
            return node
        for library, (name, root) in self.paths.libraries.items():
            if path == root:
                return BrowserFolder(ref, name, library, None, None, 0)
        parent = self.folder_location(path.parent)
        return BrowserFolder(ref, directory_label(path.name, parent.parent is None), parent.library,
                             parent.asset_id, parent, 0)

    def live_folder(self, ref, recursive):
        if not visible_ref(ref):
            raise HubError(403, msg('hidden_folders_cannot_be_opened'))
        target, info = live_directory(self.paths, ref)
        if info is None:
            raise HubError(404, msg('folder_not_found_refresh_and_try_again'))
        location = self.folder_location(target)
        label = []
        parent = location
        while parent.parent is not None:
            label.append(parent.name)
            parent = parent.parent
        return self.visit(target, location.library, location.name, info.st_mtime, location.parent,
                          tuple(reversed(label)), recursive=recursive)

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
            raise HubError(400, msg('check_the_file_type'))
        if root is not None and root not in self.paths.libraries:
            raise HubError(400, msg('check_the_library'))
        files = (file for file in self.files.values() if (kind is None or file['kind'] == kind)
                 and (root is None or self.nodes[file['folder']].library == root))
        return dict(files=[file_view(file, reviews, keys) for file in nlargest(limit, files, key=newest)])

    def folder(self, ref, recursive, reviews, keys):
        if ref in ('', 'all'):
            nodes, node = self.roots, None
        else:
            node = self.live_folder(ref, recursive)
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
        self.engine_sync = None
        self.warnings = []
        self.folder_tree = None
        self.signature = None
        self.layout = None
        self.browser = None

    def add(self, asset_id, title, category, folder, tree, writable=True):
        asset = Asset(asset_id, title, category, folder, self.paths.rel(folder), tree, writable, [], [])
        self.assets[asset_id] = asset
        return asset

    @staticmethod
    def file_record(paths, folder, path, info):
        ext = path.suffix.lower()
        if ext not in FILES and not is_text(path):
            return
        parts = tuple(part.casefold() for part in path.relative_to(folder).parts[:-1])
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
        elif ext in EFFECTS:
            kind = 'effect'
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
        ref = paths.rel(path)
        folded_ref = ref.casefold()
        if any(generator in folded_ref for generator in AI_GENERATORS):
            stages.append('tripo')
        return dict(path=ref, name=path.name, kind=kind, ext=ext,
                    size=info.st_size, mtime=info.st_mtime_ns // 1_000_000, version=str(info.st_mtime_ns),
                    rank=rank, stages=stages)

    def add_file(self, asset, path, info):
        if record := self.file_record(self.paths, asset.folder, path, info):
            asset.files.append(record)

    def collect(self, asset, directory, inventory=None):
        entries = inventory.entries(directory) if inventory is not None else live_entries(directory, self.paths)
        for path, info in entries:
            if stat.S_ISDIR(info.st_mode):
                self.collect(asset, path, inventory)
            elif stat.S_ISREG(info.st_mode):
                self.add_file(asset, path, info)

    def groups(self, root, category, prefix, tree, inventory, loose=False):
        direct = None
        for path, info in inventory.entries(root):
            if stat.S_ISDIR(info.st_mode):
                if loose and path.suffix.casefold() == '.fbm':
                    continue
                asset = self.add(f'{prefix}/{path.name}', path.name, category, path, tree + [path.name])
                self.collect(asset, path, inventory)
            elif stat.S_ISREG(info.st_mode) and (path.suffix.lower() in FILES or is_text(path)):
                if loose:
                    asset_id = f'{prefix}/@{path.stem}'
                    group = self.assets.get(asset_id) or self.add(asset_id, path.stem, category, root, tree, False)
                    self.add_file(group, path, info)
                    if path.suffix.lower() in MODELS:
                        self.collect(group, path.with_suffix('.fbm'), inventory)
                else:
                    direct = direct or self.add(prefix, root.name, category, root, tree, False)
                    self.add_file(direct, path, info)

    def scan_art(self, root, name, prefix, parents, inventory):
        direct = None
        for folder, info in inventory.entries(root):
            if not stat.S_ISDIR(info.st_mode):
                if stat.S_ISREG(info.st_mode) and (folder.suffix.lower() in FILES or is_text(folder)):
                    direct = direct or self.add(f'{prefix}@{name}', root.name or name, 'Other', root, parents or ['Other'], False)
                    self.add_file(direct, folder, info)
                continue
            category = folder.name
            if category in ART_CATEGORIES:
                self.groups(folder, category, prefix + category, [*parents, category], inventory)
            elif category == AI_INBOX_DIR:
                self.groups(folder / 'Inbox', 'Tripo', f'{prefix}{AI_INBOX_DIR}/Inbox', [*parents, 'Tripo'], inventory,
                            loose=True)
            else:
                self.collect(self.add(prefix + category, category, 'Other', folder,
                                      [*parents, 'Other', category]), folder, inventory)

    def scan(self, inventory=None):
        if inventory is None:
            inventory = DiskInventory(self.paths)
        self.signature = inventory.report['signature']
        self.layout = inventory.layout
        if self.paths.generic:
            multiple = len(self.paths.libraries) > 1
            for name, root in self.paths.libraries.values():
                self.scan_art(root, name, f'{name}/' if multiple else '', [name] if multiple else [], inventory)
        else:
            if self.paths.art_root:
                self.scan_art(self.paths.art_root, 'SourceArt', '', [], inventory)
            if self.paths.audio_root:
                self.groups(self.paths.audio_root, 'SourceAudio', 'SourceAudio', ['SourceAudio'], inventory)
            if library := self.paths.libraries.get('art_docs'):
                _, docs = library
                direct = None
                for folder, info in inventory.entries(docs):
                    if stat.S_ISDIR(info.st_mode):
                        self.groups(folder, 'ArtDocs', f'DOCS/art/{folder.name}', ['ArtDocs', folder.name], inventory)
                    elif stat.S_ISREG(info.st_mode) and (folder.suffix.lower() in FILES or is_text(folder)):
                        direct = direct or self.add('@ArtDocs', 'ArtDocs', 'ArtDocs', docs, ['ArtDocs'], False)
                        self.add_file(direct, folder, info)
        self.assets = dict(sorted(((key, asset) for key, asset in self.assets.items() if asset.files),
                                  key=lambda pair: (pair[0].casefold(), pair[0])))
        for asset in self.assets.values():
            self.sort_files(asset)
        self.index_folders()
        if inventory.registry is not None:
            self.sync_unreal_registry(inventory.registry)
        elif root := self.paths.content_root:
            self.link_engine_files(root, inventory)
        for asset in self.assets.values():
            asset.prepare_listing()
        return self

    def layout_rows(self):
        for asset in self.assets.values():
            prefix_length = 0 if asset.folder_ref == '.' else len(asset.folder_ref) + 1
            # File order for display also depends on the live mtime; keep row order stable across saves.
            files = sorted((f['path'][prefix_length:], f['kind'], f['ext'], f['rank'], f['stages']) for f in asset.files)
            yield asset.id, [asset.name, asset.category, asset.folder_ref, asset.tree, asset.writable, files, asset.links]

    def load_layout(self, inventory, payload):
        header, rows = payload
        self.engine_sync, self.warnings, count = header
        if count != len(rows):
            raise ValueError('Incomplete cached asset layout')
        for asset_id, (name, category, parent, tree, writable, files, links) in sorted(
                rows, key=lambda row: (row[0].casefold(), row[0])):
            prefix = '' if parent == '.' else f'{parent}/'
            records = []
            for local_ref, kind, ext, rank, stages in files:
                ref = prefix + local_ref
                info = inventory.file_info(ref)
                records.append(dict(path=ref, name=local_ref.rpartition('/')[2], kind=kind, ext=ext,
                                    size=info.st_size, mtime=info.st_mtime_ns // 1_000_000,
                                    version=str(info.st_mtime_ns), rank=rank, stages=stages))
            asset = Asset(asset_id, name, category, self.paths.repo / parent, parent, tree, writable, records, links)
            self.assets[asset_id] = asset
            self.sort_files(asset)
        self.signature = inventory.report['signature']
        self.layout = inventory.layout
        self.index_folders()
        for asset in self.assets.values():
            asset.prepare_listing()
        return self

    def update_file_versions(self, inventory):
        catalog = Catalog(self.paths)
        catalog.signature = inventory.report['signature']
        catalog.layout = self.layout
        catalog.engine_sync, catalog.warnings, catalog.folder_tree = self.engine_sync, self.warnings, self.folder_tree
        for asset_id, asset in self.assets.items():
            updated = None
            for index, file in enumerate(asset.files):
                info = inventory.file_info(file['path'])
                version = str(info.st_mtime_ns)
                if info.st_size != file['size'] or version != file['version']:
                    if updated is None:
                        updated = asset.files[:index]
                    updated.append(dict(file, size=info.st_size, mtime=info.st_mtime_ns // 1_000_000, version=version))
                elif updated is not None:
                    updated.append(file)
            if updated is not None:
                asset = replace(asset, files=updated)
                self.sort_files(asset)
                asset.prepare_listing()
            catalog.assets[asset_id] = asset
        return catalog

    def index_folders(self):
        # Keep review IDs and asset grouping intact. A component folder points to its owning asset.
        root = {'path': '', 'name': '', 'count': len(self.assets), 'children': []}
        nodes = {'': root}
        group_depth = 2 if self.paths.generic and len(self.paths.libraries) > 1 else 1
        for asset in self.assets.values():
            inbox_group = '/'.join(asset.tree[:group_depth]) if asset.category == 'Tripo' else None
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
                if node := nodes.get(path):
                    node['count'] += 1
                else:
                    name = AI_INBOX_LABEL if path == inbox_group else path.rpartition('/')[2]
                    nodes[path] = {'path': path, 'name': name, 'count': 1, 'children': []}
        for path in sorted(nodes, key=lambda path: (path.casefold(), path)):
            if path:
                nodes[path.rpartition('/')[0]]['children'].append(nodes[path])
        self.folder_tree = root

    def asset(self, asset_id):
        if not isinstance(asset_id, str) or asset_id not in self.assets:
            raise HubError(404, msg('asset_not_found_refresh_the_library'))
        return self.assets[asset_id]

    def counts(self):
        return dict(sorted(Counter(a.category for a in self.assets.values()).items()))

    @staticmethod
    def sort_files(asset):
        asset.files.sort(key=lambda f: (-f['rank'], -f['mtime'], f['path'].casefold(), f['path']))

    def live_asset(self, asset_id):
        original = self.asset(asset_id)
        folder, info = live_directory(self.paths, original.folder_ref)
        if info is None:
            raise HubError(404, msg('asset_not_found_refresh_the_library'))
        scoped = Catalog(self.paths)
        asset = scoped.add(asset_id, original.name, original.category, folder, original.tree, original.writable)
        if asset.writable:
            scoped.collect(asset, folder)
        else:
            loose = asset.category == 'Tripo'
            for path, entry in live_entries(folder, self.paths):
                if not stat.S_ISREG(entry.st_mode) or (loose and path.stem != asset.name):
                    continue
                scoped.add_file(asset, path, entry)
                if loose and path.suffix.lower() in MODELS:
                    companion = path.with_suffix('.fbm')
                    _, directory = live_directory(self.paths, self.paths.rel(companion))
                    if directory is not None:
                        scoped.collect(asset, companion)
        if not asset.files:
            raise HubError(404, msg('asset_not_found_refresh_the_library'))
        asset.links = original.links  # Cross-library matches are rebuilt with the global list.
        scoped.sort_files(asset)
        scoped.index_folders()
        asset.prepare_listing()
        return asset

    def detail(self, asset_id, review, *, local=False):
        asset = self.live_asset(asset_id) if local else self.asset(asset_id)
        files = [dict(f) for f in asset.files]
        models = {f['path']: f for f in files if f['kind'] == 'model'}
        assembled = None
        warnings = []
        for manifest in (f for f in files if f['kind'] == 'manifest'):
            try:
                data = read_json(self.paths.resolve(manifest['path']))
            except (HubError, OSError, ValueError):
                warnings.append(msg('could_not_read', p1=manifest["name"]))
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
                'files': files, 'review': public_review(review), 'links': self.links(asset),
                'assembly': assembled, 'warnings': warnings}

    def links(self, asset):
        if not self.paths.qa_root:
            return asset.links
        # Registry links are derived; their package availability is a disk check, not a cache value.
        return [dict(link, exists=self.paths.unreal_package_exists(link['path'], link['kind'])) for link in asset.links]

    def link_engine_files(self, root, inventory):
        adapter = self.paths.adapter
        self.engine_sync = inventory.engine_state
        if self.engine_sync == 'missing':
            self.warnings.append(msg('engine_content_folder_missing'))
        elif self.engine_sync == 'invalid':
            self.warnings.append(msg('engine_project_root_missing'))
        if not inventory.engine_files:
            return
        by_name, by_stem = defaultdict(list), defaultdict(list)
        for asset in self.assets.values():
            by_name[asset.name.casefold()].append(asset)
            for stem in {Path(file['name']).stem.casefold() for file in asset.files}:
                by_stem[stem].append(asset)
        seen = set()
        for path in sorted(inventory.engine_files):
            file = Path(path)
            relative = file.relative_to(root)
            segments = [part.casefold() for part in (*relative.parts[:-1], file.stem)]
            matches = match_engine_name(by_stem, by_name, segments)
            if not matches:
                continue
            path = adapter.display_path(file.relative_to(inventory.address_root))
            for asset in matches:
                key = (asset.id, path)
                if key not in seen:
                    seen.add(key)
                    asset.links.append(dict(path=path, source='content', kind='package' if adapter.package_paths else 'file',
                                            exists=True))

    def sync_unreal_registry(self, sources):
        state, registry = sources.decode(sources.ref)
        self.engine_sync = 'ready' if isinstance(registry, (dict, list)) else 'missing' if state == 'missing' else 'invalid'
        if self.engine_sync == 'invalid':
            self.warnings.append(msg('could_not_read_the_linked_projects_file'))
        elif self.engine_sync == 'missing':
            self.warnings.append(msg('could_not_find_the_linked_projects_file'))
        self.warnings.extend(sources.warnings)
        by_name = defaultdict(list)
        by_mesh = defaultdict(list)
        by_manifest, by_ref = {}, defaultdict(dict)
        for asset in self.assets.values():
            by_name[asset.name.casefold()].append(asset)
            by_ref[asset.folder_ref][asset.id] = asset
            for file in asset.files:
                by_ref[file['path']][asset.id] = asset
                if file['kind'] in ('manifest', 'text') and file['ext'] == '.json':
                    by_manifest[file['path']] = asset
            for mesh in {Path(f['name']).stem.casefold() for f in asset.files if f['kind'] == 'model'}:
                by_mesh[mesh].append(asset)

        def add(asset, path, source, kind):
            if not isinstance(path, str) or not UNREAL_PACKAGE.fullmatch(path):
                return
            if any(link['path'] == path and link['kind'] == kind for link in asset.links):
                return
            asset.links.append(dict(path=path, source=source, kind=kind))

        for name, row, source, manifests in sources.legacy:
            folder = row['folder']
            candidates = {a.id: a for a in by_name[name.casefold()] if a.category == 'Props'}
            metadata = []
            for ref in manifests:
                if isinstance(ref, str) and sources.files[ref][0] != 'blocked':
                    if asset := by_manifest.get(ref):
                        candidates[asset.id] = asset
                    state, data = sources.decode(ref)
                    if state == 'invalid':
                        self.warnings.append(msg('could_not_read', p1=ref))
                    if data:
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
            if not isinstance(path, str) or not UNREAL_PACKAGE.fullmatch(path):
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
                    candidates = by_ref.get(source_ref, {})
            if not candidates:
                segments = path.split('.', 1)[0].casefold().split('/')[2:]
                for asset in match_engine_name(by_mesh, by_name, segments):
                    candidates[asset.id] = asset
            for asset in candidates.values():
                add(asset, path, 'ContentPaths.json', kind)
        for asset in self.assets.values():
            asset.links.sort(key=lambda x: (x['source'] != 'ContentPaths.json', x['path']))
