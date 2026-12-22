"""Validated custom UI catalogs stored alongside the user's project state."""

from collections import Counter
from functools import cache
from hashlib import sha256
from itertools import islice
import json
import os
from pathlib import Path
import re
import stat
from threading import Lock

from batch_tools import checked_location
from catalog import HubError
from hub_i18n import LOCALES, msg
from hub_update import write_object

SOURCE = 'en'
TAG = re.compile(r'[a-z]{2,3}(?:-[a-z]{4})?(?:-(?:[a-z]{2}|[0-9]{3}))?')
RESERVED = frozenset((*LOCALES, 'aux', 'con', 'nul', 'prn'))
PLACEHOLDER = re.compile(r'\{([a-zA-Z0-9_]+)\}')
MAX_BYTES = 2 * 1024**2
MAX_ENTRIES = 4096
MAX_PACKS = 24
MAX_TEXT = 4096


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
