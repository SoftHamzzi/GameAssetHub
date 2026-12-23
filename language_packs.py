"""Validated add-ons stored alongside the user's project state: custom UI catalogs and plugins.

Both live in this module because installed hubs refuse an update that adds a Python file.
"""

from base64 import b64encode
from collections import Counter
from functools import cache
from hashlib import sha256
from io import BytesIO
from itertools import islice
import json
import math
import os
from pathlib import Path, PurePosixPath
import re
import stat
from tempfile import mkdtemp
from threading import Lock
import time
from zipfile import BadZipFile, ZipFile
import zlib

from batch_tools import checked_location
from catalog import FILE_KINDS, PHYSICAL_KINDS, HubError
from hub_i18n import LOCALES, msg
from hub_update import read_object, version, version_key, write_object

SOURCE = 'en'
TAG = re.compile(r'[a-z]{2,3}(?:-[a-z]{4})?(?:-(?:[a-z]{2}|[0-9]{3}))?')
RESERVED = frozenset((*LOCALES, 'aux', 'con', 'nul', 'prn'))
PLACEHOLDER = re.compile(r'\{([a-zA-Z0-9_]+)\}')
MAX_BYTES = 2 * 1024**2
MAX_ENTRIES = 4096
MAX_PACKS = 24
MAX_TEXT = 4096

STATIC = Path(__file__).resolve().parent / 'static'
PLUGIN_API = 1
PLUGIN_ID = re.compile(r'[a-z0-9][a-z0-9-]{0,46}[a-z0-9]')
PLUGIN_ITEM = re.compile(r'[a-z][a-z0-9_-]{0,31}')
PLUGIN_CHOICE = re.compile(r'[A-Za-z0-9._-]{1,64}')
PLUGIN_EXTENSION = re.compile(r'\.[a-z0-9]{1,16}')
PLUGIN_PERMISSIONS = frozenset(('files', 'tags', 'clipboard', 'download'))
PLUGIN_TYPES = frozenset(('.js', '.mjs', '.json', '.css', '.html', '.txt', '.md', '.svg', '.png', '.jpg', '.jpeg',
                          '.webp', '.gif', '.woff2'))
PLUGIN_SKIP = frozenset(('node_modules', '__macosx', '__pycache__'))
UNSAFE_NAME = re.compile(r'[<>:"|?*\\\x00-\x1f]|[. ]$|^$|^(?:con|prn|aux|nul|conin\$|conout\$|(?:com|lpt)[0-9¹²³]) *(?:\.|$)',
                         re.IGNORECASE)
MAX_PLUGINS = 64
MAX_PLUGIN_FILES = 200
MAX_PLUGIN_BYTES = 16 * 1024**2
MAX_PLUGIN_ZIP = 8 * 1024**2


@cache
def source_catalog():
    path = Path(__file__).resolve().parent / f'static/locales/{SOURCE}.json'
    return json.loads(path.read_text(encoding='utf-8'))


def source_entry(text):
    return dict(source=text, source_fingerprint=sha256(text.encode('utf-8')).hexdigest(), text='')


def code_tag(value):
    code = value.strip().lower() if isinstance(value, str) else ''
    if TAG.fullmatch(code) and code not in RESERVED:
        return code
    return None


def label(value):
    if isinstance(value, str) and 0 < len(value.strip()) <= 64 and value.isprintable():
        return value.strip()
    return None


def unique_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('Duplicate key')
        result[key] = value
    return result


def issues_for(texts, templates):
    issues = {}
    for key, current in templates.items():
        if key not in texts:
            issue = 'missing'
        else:
            entry = texts[key]
            if (entry['source_fingerprint'] != current['source_fingerprint'] or entry['source'] != current['source']):
                issue = 'stale'
            elif not entry['text'].strip():
                issue = 'untranslated'
            elif Counter(PLACEHOLDER.findall(entry['text'])) != Counter(PLACEHOLDER.findall(current['source'])):
                issue = 'placeholders'
            else:
                continue
        issues[key] = issue
    issues.update((key, 'extra') for key in texts if key not in templates)
    return issues


class LanguagePacks:
    def __init__(self, state):
        self.root = state / 'languages'
        self.state = state
        self.lock = Lock()

    def checked(self, path, *, missing=False):
        try:
            return checked_location(path, self.state, allow_missing=missing)
        except RuntimeError as error:
            raise HubError(403, msg('language_folder_invalid')) from error

    def paths(self):
        _, info = self.checked(self.root, missing=True)
        if info is None:
            return []
        if not stat.S_ISDIR(info.st_mode):
            raise HubError(403, msg('language_folder_invalid'))
        # Bound the number of directory entries inspected even if the folder is
        # accidentally used for unrelated files.
        with os.scandir(self.root) as entries:
            paths = [self.root / entry.name for entry in islice(entries, MAX_ENTRIES)
                     if entry.name.endswith('.json') and code_tag(entry.name[:-5]) == entry.name[:-5]]
        return sorted(paths)[:MAX_PACKS]

    def read(self, path, templates):
        info = dict(code=path.stem, name=path.stem, blocked=True, can_export=False)
        try:
            _, file_stat = self.checked(path)
            if not stat.S_ISREG(file_stat.st_mode):
                raise ValueError('Not a regular file')
            if file_stat.st_size > MAX_BYTES:
                return {**info, 'reasons': [msg('language_file_too_large')]}, None, {}
            with path.open('rb') as file:
                if not os.path.samestat(file_stat, os.fstat(file.fileno())):
                    raise ValueError('File was replaced')
                raw = file.read(MAX_BYTES + 1)
            if len(raw) > MAX_BYTES:
                return {**info, 'reasons': [msg('language_file_too_large')]}, None, {}
            data = json.loads(raw.decode('utf-8-sig'), object_pairs_hook=unique_keys)
            if not isinstance(data, dict) or data.keys() != {'language', 'strings'}:
                raise ValueError('Invalid pack')
            header, texts = data['language'], data['strings']
            if (not isinstance(header, dict) or header.keys() != {'code', 'name', 'source', 'direction'}
                    or header['code'] != path.stem or header['source'] != SOURCE
                    or label(header['name']) is None or header['direction'] not in ('ltr', 'rtl')):
                return {**info, 'reasons': [msg('language_header_invalid')]}, None, {}
            info['name'] = label(header['name'])
            if header['direction'] == 'rtl':
                return {**info, 'reasons': [msg('language_rtl_not_supported')]}, None, {}
            if (not isinstance(texts, dict) or len(texts) > MAX_ENTRIES
                    or any(not isinstance(entry, dict) or entry.keys() != {'source', 'source_fingerprint', 'text'}
                           or any(not isinstance(value, str) or len(value) > MAX_TEXT for value in entry.values())
                           for entry in texts.values())):
                raise ValueError('Invalid entries')
            # Escaped unpaired surrogates are accepted by json.loads, but cannot
            # be sent as UTF-8 or written back to a pack.
            for entry in texts.values():
                for value in entry.values():
                    value.encode('utf-8')
        except (HubError, OSError, ValueError, RecursionError):
            return {**info, 'reasons': [msg('language_file_invalid')]}, None, {}
        issues = issues_for(texts, templates)
        reasons = [msg(key, p1=count) for kind, key in (
            ('missing', 'language_missing_entries'), ('extra', 'language_unknown_entries'),
            ('placeholders', 'language_placeholder_entries'), ('stale', 'language_stale_entries'),
            ('untranslated', 'language_untranslated_entries'),
        ) if (count := sum(1 for issue in issues.values() if issue == kind))]
        return {**info, 'blocked': bool(issues), 'can_export': bool(issues), 'reasons': reasons}, data, issues

    def listing(self, selected=None):
        paths = self.paths()
        templates = {key: source_entry(text) for key, text in source_catalog().items()} if paths else {}
        rows, catalog = [], None
        for path in paths:
            row, data, _ = self.read(path, templates)
            rows.append(row)
            if row['code'] == selected and not row['blocked']:
                catalog = {key: entry['text'] for key, entry in data['strings'].items()}
        return dict(languages=rows, catalog=catalog)

    def create(self, data):
        code, name = code_tag(data.get('code')), label(data.get('name'))
        if not code or not name:
            raise HubError(400, msg('language_enter_code_and_name'))
        with self.lock:
            path = self.root / (code + '.json')
            _, present = self.checked(path, missing=True)
            if present is not None:
                raise HubError(409, msg('language_already_exists'))
            if len(self.paths()) >= MAX_PACKS:
                raise HubError(409, msg('language_file_limit', p1=MAX_PACKS))
            document = dict(language=dict(code=code, name=name, source=SOURCE, direction='ltr'),
                            strings={key: source_entry(text) for key, text in source_catalog().items()})
            write_object(path, document, indent=2)
        return dict(path=str(path), code=code)

    def export(self, data):
        code = code_tag(data.get('code'))
        if not code:
            raise HubError(400, msg('language_enter_code_and_name'))
        path = self.root / (code + '.json')
        with self.lock:
            templates = {key: source_entry(text) for key, text in source_catalog().items()}
            row, document, issues = self.read(path, templates)
            if document is None:
                raise HubError(409, row['reasons'][0])
            if issues:
                old = document['strings']
                document['strings'] = {key: entry if key in issues else old[key]
                                       for key, entry in templates.items()}
                self.checked(path)
                write_object(path, document, indent=2)
        return dict(path=str(path), code=code)


def plugin_folder_kept(name):
    return not name.startswith('.') and name.casefold() not in PLUGIN_SKIP


def plugin_file_kept(parts):
    """Hidden files, tool folders and types the hub never uses are no part of a plugin."""
    return all(map(plugin_folder_kept, parts)) and os.path.splitext(parts[-1])[1].lower() in PLUGIN_TYPES


def plugin_text(value, limit):
    """Manifest text is one string, or an object of language codes that includes English."""
    texts = value if isinstance(value, dict) else {SOURCE: value}
    return (SOURCE in texts and all(TAG.fullmatch(code) for code in texts) and
            all(isinstance(text, str) and text.strip() and len(text) <= limit and text.isprintable()
                for text in texts.values()))


def finite(value):
    # Python reads integers of any size, but the browser and math.isfinite only take a float.
    return type(value) is int and abs(value) < 2**53 or type(value) is float and math.isfinite(value)


def plugin_setting_valid(spec, value):
    if spec['type'] == 'boolean':
        return type(value) is bool
    if spec['type'] == 'number':
        return finite(value) and spec.get('min', value) <= value <= spec.get('max', value)
    if spec['type'] == 'choice':
        return any(option['value'] == value for option in spec['options'])
    return isinstance(value, str) and len(value) <= 200 and value.isprintable()


def plugin_manifest(files):
    """Check plugin.json strictly, so a typing mistake is named instead of ignored."""
    def need(valid, field):
        if not valid:
            # An unknown key is the author's own text: any length, and maybe not encodable.
            field = field[:120].encode('utf-8', 'replace').decode('utf-8')
            raise HubError(400, msg('plugin_manifest_field', p1=field))

    def table(value, field, required, optional=()):
        need(isinstance(value, dict), field)
        prefix = field + '.' if field else ''
        for key in value:
            need(key in required or key in optional, prefix + key)
        for key in required:
            need(key in value, prefix + key)

    def rows(value, field, limit):
        need(isinstance(value, list) and len(value) <= limit, field)
        return ((f'{field}[{index}]', row) for index, row in enumerate(value))

    def unique(value, seen, field, pattern=PLUGIN_ITEM):
        need(isinstance(value, str) and pattern.fullmatch(value) and value not in seen, field)
        seen.add(value)

    def target(value, field):
        for key, allowed in ('kinds', PHYSICAL_KINDS.__contains__), ('extensions', PLUGIN_EXTENSION.fullmatch):
            if key in value:
                need(isinstance(value[key], list) and 0 < len(value[key]) <= 32 and
                     all(isinstance(item, str) and allowed(item) for item in value[key]), f'{field}.{key}')

    if 'plugin.json' not in files:
        raise HubError(400, msg('plugin_manifest_missing'))
    try:
        data = json.loads(files['plugin.json'].decode('utf-8-sig'), object_pairs_hook=unique_keys)
    except (ValueError, RecursionError) as error:
        raise HubError(400, msg('plugin_manifest_invalid')) from error
    if isinstance(data, dict) and type(data.get('api_version')) is int and data['api_version'] != PLUGIN_API:
        # A newer format may have fields this hub cannot name, so say this first.
        raise HubError(400, msg('plugin_api_unsupported', p1=data['api_version'], p2=PLUGIN_API))
    need(isinstance(data, dict), 'plugin.json')
    table(data, '', ('id', 'name', 'version', 'api_version', 'min_hub_version', 'author', 'description', 'entry',
                     'contributes'), ('permissions', 'settings'))
    need(type(data['api_version']) is int, 'api_version')
    need(isinstance(data['id'], str) and PLUGIN_ID.fullmatch(data['id']) and not UNSAFE_NAME.search(data['id']), 'id')
    for key, limit in ('name', 64), ('author', 64), ('description', 300):
        need(plugin_text(data[key], limit), key)
    for key in 'version', 'min_hub_version':
        need(isinstance(data[key], str) and version_key(data[key]), key)
    if version_key(data['min_hub_version']) > version_key(version()):
        raise HubError(400, msg('plugin_hub_too_old', p1=data['min_hub_version']))
    need(plugin_text(data['entry'], 200) and data['entry'].endswith(('.js', '.mjs')), 'entry')
    if data['entry'] not in files:
        raise HubError(400, msg('plugin_entry_missing', p1=data['entry']))

    permissions = data.setdefault('permissions', {})
    table(permissions, 'permissions', (), PLUGIN_PERMISSIONS)
    for key, reason in permissions.items():
        need(plugin_text(reason, 200), f'permissions.{key}')

    contributes = data['contributes']
    table(contributes, 'contributes', (), ('panel', 'viewer', 'actions', 'batch'))
    need(contributes, 'contributes')
    if 'panel' in contributes:
        table(contributes['panel'], 'contributes.panel', ('title',), ('kinds', 'extensions'))
        need(plugin_text(contributes['panel']['title'], 64), 'contributes.panel.title')
        target(contributes['panel'], 'contributes.panel')
    if 'viewer' in contributes:
        table(contributes['viewer'], 'contributes.viewer', ('extensions',))
        target(contributes['viewer'], 'contributes.viewer')
        # The hub's own previews stay its own; a plugin adds what is missing.
        need(all(FILE_KINDS.get(ext, 'archive') == 'archive' for ext in contributes['viewer']['extensions']),
             'contributes.viewer.extensions')
    for key, optional in ('actions', ('dialog', 'kinds', 'extensions')), ('batch', ('dialog',)):
        seen = set()
        for field, item in rows(contributes.setdefault(key, []), f'contributes.{key}', 8):
            table(item, field, ('id', 'label'), optional)
            unique(item['id'], seen, f'{field}.id')
            need(plugin_text(item['label'], 64), f'{field}.label')
            need(type(item.get('dialog', False)) is bool, f'{field}.dialog')
            target(item, field)

    extra = {'boolean': (), 'number': ('min', 'max', 'step'), 'text': (), 'choice': ('options',)}
    seen = set()
    for field, spec in rows(data.setdefault('settings', []), 'settings', 32):
        need(isinstance(spec, dict) and isinstance(spec.get('type'), str) and spec['type'] in extra, f'{field}.type')
        table(spec, field, ('key', 'type', 'label', 'default'), ('help', *extra[spec['type']]))
        unique(spec['key'], seen, f'{field}.key')
        need(plugin_text(spec['label'], 80), f'{field}.label')
        need('help' not in spec or plugin_text(spec['help'], 200), f'{field}.help')
        for key in extra['number']:
            need(key not in spec or finite(spec[key]) and (key != 'step' or spec[key] > 0), f'{field}.{key}')
        if spec['type'] == 'choice':
            values = set()
            need(spec.get('options'), f'{field}.options')
            for place, option in rows(spec['options'], f'{field}.options', 32):
                table(option, place, ('value', 'label'))
                unique(option['value'], values, f'{place}.value', PLUGIN_CHOICE)
                need(plugin_text(option['label'], 80), f'{place}.label')
        need(plugin_setting_valid(spec, spec['default']), f'{field}.default')
    return data


def plugin_fingerprint(files):
    digest = sha256()
    for name in sorted(files):
        digest.update(f'{name}\0{len(files[name])}\0'.encode('utf-8'))
        digest.update(files[name])
    return digest.hexdigest()


def plugin_from_zip(raw):
    """Read a plugin archive in memory. One unsafe name refuses the whole archive."""
    files, folded, remaining = {}, set(), MAX_PLUGIN_BYTES
    try:
        with ZipFile(BytesIO(raw)) as package:
            for entry in package.infolist():
                # ZipInfo.filename is already altered on Windows; judge the name the archive really has.
                name = entry.orig_filename
                parts = name.removesuffix('/').split('/')
                if (any(UNSAFE_NAME.search(part) for part in parts) or entry.flag_bits & 1 or
                        stat.S_IFMT(entry.external_attr >> 16) not in (0, stat.S_IFREG, stat.S_IFDIR)):
                    raise HubError(400, msg('plugin_zip_unsafe', p1=name[:120]))
                if name.endswith('/') or not plugin_file_kept(parts):
                    continue
                if name.casefold() in folded:
                    raise HubError(400, msg('plugin_zip_unsafe', p1=name[:120]))
                folded.add(name.casefold())
                if len(folded) > MAX_PLUGIN_FILES:
                    raise HubError(413, msg('plugin_too_large'))
                with package.open(entry) as stream:
                    # The declared size is only the archive's claim, so bound the bytes really unpacked.
                    data = stream.read(remaining + 1)
                remaining -= len(data)
                if remaining < 0:
                    raise HubError(413, msg('plugin_too_large'))
                files[name] = data
            for name in files:
                # One name cannot be both a file and a folder on disk.
                if any(str(parent).casefold() in folded for parent in PurePosixPath(name).parents):
                    raise HubError(400, msg('plugin_zip_unsafe', p1=name[:120]))
    except (BadZipFile, EOFError, NotImplementedError, RuntimeError, ValueError, zlib.error) as error:
        raise HubError(400, msg('plugin_zip_invalid')) from error
    folders = {name.partition('/')[0] for name in files}
    if 'plugin.json' not in files and len(folders) == 1:
        folder = folders.pop() + '/'
        files = {name.removeprefix(folder): data for name, data in files.items()}
    return files


class PluginStore:
    """Plugin folders and the user's decision on each.

    The server only keeps the files and hands them out. They run in a sandboxed browser frame,
    never in this process.
    """

    def __init__(self, state, *, disabled=False):
        self.state = state
        self.root = state / 'plugins'
        self.bundled = STATIC / 'plugins'
        self.record_path = state / 'plugins.json'
        self.disabled = disabled
        self.lock = Lock()

    def record(self):
        # Anything unreadable counts as never allowed.
        return {key: entry for key, entry in read_object(self.record_path).items() if isinstance(entry, dict)}

    def save(self, key, entry):
        record = self.record()
        record.pop(key, None)
        if entry:
            record[key] = entry
        checked_location(self.record_path, self.state, allow_missing=True)
        write_object(self.record_path, record, indent=2)

    def read_files(self, folder):
        anchor = self.bundled if folder.parent == self.bundled else self.state
        checked_location(folder, anchor)
        files, remaining, visited, pending = {}, MAX_PLUGIN_BYTES, 0, [folder]
        while pending:
            with os.scandir(pending.pop()) as entries:
                for entry in entries:
                    visited += 1
                    if visited > MAX_ENTRIES:
                        raise HubError(413, msg('plugin_too_large'))
                    path = Path(entry.path)
                    parts = path.relative_to(folder).parts
                    is_folder = entry.is_dir()
                    if not (plugin_folder_kept(entry.name) if is_folder else plugin_file_kept(parts)):
                        continue
                    checked_location(path, anchor)
                    if is_folder:
                        pending.append(path)
                        continue
                    if len(files) >= MAX_PLUGIN_FILES:
                        raise HubError(413, msg('plugin_too_large'))
                    with path.open('rb') as stream:
                        data = stream.read(remaining + 1)
                    remaining -= len(data)
                    if remaining < 0:
                        raise HubError(413, msg('plugin_too_large'))
                    files['/'.join(parts)] = data
        return files

    def folders(self):
        found = {}
        for root in self.bundled, self.root:
            try:
                with os.scandir(root) as entries:
                    names = sorted(entry.name for entry in islice(entries, MAX_ENTRIES)
                                   if not entry.name.startswith('.') and entry.name.isprintable() and entry.is_dir())
            except FileNotFoundError:
                continue
            # A person's own copy takes the place of the bundled example with the same id.
            found.update((name, root / name) for name in names[:MAX_PLUGINS])
        return found

    def load(self, folder, record):
        """Return one row for the settings list, and the files unless the plugin is broken."""
        row = dict(id=folder.name, name=folder.name, bundled=folder.parent == self.bundled, state='blocked')
        try:
            files = self.read_files(folder)
            manifest = plugin_manifest(files)
            if manifest['id'] != folder.name:
                raise HubError(400, msg('plugin_folder_name', p1=manifest['id']))
            fingerprint = plugin_fingerprint(files)
        except HubError as error:
            return {**row, 'error': error.message}, None
        except (OSError, UnicodeError):
            return {**row, 'error': msg('plugin_unreadable')}, None
        entry = record.get(folder.name, {})
        saved = entry['settings'] if isinstance(entry.get('settings'), dict) else {}
        values = {}
        for spec in manifest['settings']:
            value = saved.get(spec['key'])
            values[spec['key']] = value if plugin_setting_valid(spec, value) else spec['default']
        state = 'off' if entry.get('enabled') is not True else 'on' if entry.get('fingerprint') == fingerprint else 'changed'
        # What the user allowed stays allowed while it is off, as long as not one byte of it changes.
        return {**row, **manifest, 'fingerprint': fingerprint, 'values': values, 'state': state,
                'allowed': entry.get('fingerprint') == fingerprint}, files

    def listing(self):
        record = self.record()
        rows = [self.load(folder, record)[0] for folder in self.folders().values()]
        return dict(plugins=sorted(rows, key=lambda row: (row['bundled'], row['id'])), disabled=self.disabled)

    def find(self, data):
        folder = self.folders().get(data['id']) if isinstance(data.get('id'), str) else None
        if folder is None:
            raise HubError(404, msg('plugin_not_found'))
        return folder

    def opened(self, data):
        """The plugin on disk, refused unless it is byte for byte what the browser was told about."""
        if self.disabled:
            raise HubError(403, msg('plugins_started_off'))
        row, files = self.load(self.find(data), self.record())
        if files is None:
            raise HubError(409, row['error'])
        if row['fingerprint'] != data.get('fingerprint'):
            raise HubError(409, msg('plugin_changed'))
        return row, files

    def bundle(self, data):
        row, files = self.opened(data)
        if row['state'] != 'on':
            raise HubError(403, msg('plugin_is_off'))
        return {name: b64encode(content).decode('ascii') for name, content in files.items()}

    def allowed(self, data, permission):
        """Check one call from a running plugin against what the user granted to that exact content."""
        entry = self.record().get(data['id'], {}) if isinstance(data.get('id'), str) else {}
        if self.disabled or entry.get('enabled') is not True or entry.get('fingerprint') != data.get('fingerprint'):
            raise HubError(403, msg('plugin_is_off'))
        if permission not in entry.get('permissions', ()):
            raise HubError(403, msg('plugin_not_allowed', p1=permission))
        return entry

    def enable(self, data):
        with self.lock:
            row, _ = self.opened(data)
            self.save(row['id'], dict(enabled=True, fingerprint=row['fingerprint'], permissions=sorted(row['permissions']),
                                      extensions=row['contributes'].get('viewer', {}).get('extensions', []),
                                      settings=row['values']))
        return self.listing()

    def disable(self, data):
        with self.lock:
            key = self.find(data).name
            # The settings and what was allowed stay for the next time. Nothing runs or answers while `enabled` is false.
            self.save(key, {**self.record().get(key, {}), 'enabled': False})
        return self.listing()

    def configure(self, data):
        with self.lock:
            record = self.record()
            row, files = self.load(self.find(data), record)
            values = data.get('values')
            specs = {spec['key']: spec for spec in row.get('settings', ())}
            if files is None or not isinstance(values, dict) or any(
                    key not in specs or not plugin_setting_valid(specs[key], value) for key, value in values.items()):
                raise HubError(400, msg('plugin_setting_invalid'))
            self.save(row['id'], {**record.get(row['id'], {}), 'settings': {**row['values'], **values}})
        return self.listing()

    def retire(self, folder):
        """Move a plugin out of the way in one rename. The old files stay in .removed for the user to clear."""
        checked_location(folder, self.state)
        shelf = self.root / '.removed'
        checked_location(shelf, self.state, allow_missing=True)
        shelf.mkdir(exist_ok=True)
        old = shelf / f'{folder.name}-{time.time_ns()}'
        os.replace(folder, old)
        return old

    def place(self, files, name, *, replace=False):
        checked_location(self.root, self.state, allow_missing=True)
        self.root.mkdir(parents=True, exist_ok=True)
        target = self.root / name
        _, info = checked_location(target, self.state, allow_missing=True)
        if info is not None and not replace:
            raise HubError(409, msg('plugin_already_installed', p1=name))
        if info is None and sum(folder.parent == self.root for folder in self.folders().values()) >= MAX_PLUGINS:
            raise HubError(409, msg('plugin_limit', p1=MAX_PLUGINS))
        # Hidden folders are never listed, so an interrupted copy cannot appear as a plugin.
        fresh = Path(mkdtemp(prefix='.install-', dir=self.root))
        for part, data in files.items():
            path = fresh.joinpath(*part.split('/'))
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        old = self.retire(target) if info is not None else None
        try:
            os.replace(fresh, target)
        except OSError:
            if old:
                os.replace(old, target)
            raise
        return target

    def install(self, raw, *, replace=False):
        files = plugin_from_zip(raw)
        manifest = plugin_manifest(files)
        with self.lock:
            self.place(files, manifest['id'], replace=replace)
        return dict(self.listing(), id=manifest['id'])

    def template(self, data):
        key, name = data.get('id'), label(data.get('name'))
        if not isinstance(key, str) or not PLUGIN_ID.fullmatch(key) or UNSAFE_NAME.search(key) or not name:
            raise HubError(400, msg('plugin_enter_id_and_name'))
        source = STATIC / 'plugin-template'
        document = json.loads((source / 'plugin.json').read_text(encoding='utf-8'))
        document.update(id=key, name=name, min_hub_version=version())
        files = {'plugin.json': (json.dumps(document, ensure_ascii=False, indent=2) + '\n').encode('utf-8'),
                 'main.js': (source / 'main.js').read_bytes()}
        with self.lock:
            if key in self.folders():
                raise HubError(409, msg('plugin_already_installed', p1=key))
            path = self.place(files, key)
        return dict(self.listing(), id=key, path=str(path))

    def remove(self, data):
        with self.lock:
            folder = self.find(data)
            if folder.parent != self.root:
                raise HubError(403, msg('plugin_bundled_stays'))
            self.retire(folder)
            self.save(folder.name, None)
        return self.listing()
