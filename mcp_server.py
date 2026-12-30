"""GameAssetHub's dependency-free MCP server. Stdout is reserved for JSON-RPC."""

import argparse
import json
import os
from pathlib import Path
import re
import sys

from ai_bridge import BLOCK_ID
from catalog import BROWSE_KINDS, IMAGE_SOURCES, LEGACY_LIBRARIES, REVIEW_RANK, HubError, Paths, read_json, relative_parts
from hub_config import CLIENTS, HOME, TOOL_NAME, cli_overrides, mcp_config
from hub_i18n import korean, msg
from hub_update import version
from review_rounds import public_review, unconfirmed_answers
from server import (Hub, MAX_CAPTION, MAX_DESCRIPTION, MAX_QUESTION_CASES, MAX_QUESTION_FILES, MAX_QUESTION_OPTIONS, MAX_QUESTIONS,
                    MAX_REQUEST_FILES, OPTION_KEY, QUESTION_ID, QUESTION_LIMITS, REQUEST_CHOICE_FIELDS, REQUEST_FILE_FIELDS,
                    STATUSES, TASTE_LOG, choice_for, names_question, review_counts, review_fields, taste_folder)

VERSIONS = ('2025-03-26', '2024-11-05')
REVIEW_STATUSES = list(STATUSES)
SCOPES = [*REVIEW_STATUSES, 'pending', 'all', 'inbox', 'inbox_reviewed']
SORTS = ['mtime-desc', 'mtime-asc', 'name-asc', 'name-desc', 'size-desc', 'size-asc', 'status']
MAX_FRAME = 8 * 1024 * 1024


def string(**fields):
    return dict(type='string', **fields)


def boolean(default):
    return dict(type='boolean', default=default)


def tool(name, description, properties=None, required=()):
    schema = dict(type='object', properties=properties or {}, additionalProperties=False)
    if required:
        schema['required'] = list(required)
    return dict(name=name, description=description, inputSchema=schema)


ASSET_REF = string(minLength=1, maxLength=4096, description='Asset ID, project-relative folder/file, or absolute local path.')
REVIEW_REF = string(minLength=1, maxLength=4096, description='Asset ID, project-relative folder/file, absolute local path, or question:ID '
                                                             'for a question asked with ask_questions.')
REQUEST_FIELDS = {
    'summary': string(default='', maxLength=1000, description='Short AI note explaining what to inspect.'),
    'file': {'type': ['string', 'null'], 'maxLength': 4096, 'default': None,
             'description': 'Single-file form of files, with no caption or description. Use only one of file and files.'},
    'files': dict(type='array', maxItems=MAX_REQUEST_FILES,
                  description='Ordered files within this asset (project-relative paths); the first is the preferred preview. '
                              'Each has a short caption for its card and a description for its preview.',
                  items=dict(type='object', required=['path', 'caption'], additionalProperties=False, properties=dict(
                      path=string(minLength=1, maxLength=4096),
                      caption=string(maxLength=MAX_CAPTION, description=f'Summary for the card: one line of up to {MAX_CAPTION} '
                                                                        'characters. Put everything else in description.'),
                      description=string(default='', maxLength=MAX_DESCRIPTION, description=(
                          f'Full explanation, up to {MAX_DESCRIPTION} characters, shown in the preview with the number '
                          'of the file.'))))),
    'question': string(maxLength=2000, description='Optional question for the reviewer. Ask what to choose or what to '
                                                   'change. Ask why only when get_hub_status returns taste_enabled true: '
                                                   'otherwise the form has no place for a reason.'),
    'options': dict(type='array', minItems=2, maxItems=8,
                    description='The status of the answer is the result; changes with a picked option keeps that option as the '
                                'base. The hub always adds "none of these" (key none, means changes) and "other" itself, so '
                                'leave them out.',
                    items=dict(type='object', required=['key', 'label'], additionalProperties=False,
                               properties=dict(key=string(pattern=f'^{OPTION_KEY.pattern}$'),
                                               label=string(minLength=1, maxLength=500),
                                               result=string(enum=['approved', 'changes'], default='approved',
                                                             description='What picking this option means. Use changes for an option '
                                                                         'that rejects them all or asks for rework. The key none means changes by itself.')))),
    'recommended': {'type': ['array', 'string', 'null'], 'maxLength': 16, 'maxItems': 8,
                    'items': string(pattern=f'^{OPTION_KEY.pattern}$'),
                    'description': 'Recommended option keys, preselected and marked in the editor. A single key or null is also accepted.'},
}


def question_line(name, description, *, required=True):
    return string(minLength=int(required), maxLength=QUESTION_LIMITS[name], description=description, **({} if required else {'default': ''}))


QUESTION_ITEM = dict(type='object', additionalProperties=False, required=['id', 'category', 'question', 'summary', 'options', 'recommended'], properties={
    'id': string(pattern=f'^{QUESTION_ID.pattern}$', description='Lasting name of this question. Its answer comes back as question:ID.'),
    'category': question_line('category', 'What part of the project it is about, in a word or two.'),
    'question': question_line('question', 'The title: what to decide, on one line.'),
    'summary': question_line('summary', 'What happens and why it has to be decided now. Line breaks are kept.'),
    'options': dict(type='array', minItems=2, maxItems=MAX_QUESTION_OPTIONS,
                    description='The form always offers "none of these" and a field for words, so leave them out.',
                    items=dict(type='object', required=['key', 'label'], additionalProperties=False, properties=dict(
                        key=string(pattern=f'^{OPTION_KEY.pattern}$'), label=question_line('label', 'What is picked.'),
                        good=question_line('good', 'What speaks for it.', required=False),
                        bad=question_line('bad', 'What speaks against it.', required=False)))),
    'recommended': {'type': ['array', 'string'], 'minItems': 1, 'maxItems': MAX_QUESTION_OPTIONS, 'items': string(pattern=f'^{OPTION_KEY.pattern}$'),
                    'description': 'The option you recommend. It is picked beforehand. More than one only with multiple.'},
    'multiple': dict(boolean(False), description='Whether several options can be picked together.'),
    'cases': dict(type='array', maxItems=MAX_QUESTION_CASES, description='How other games solve it.',
                  items=dict(type='object', required=['game', 'does', 'fails'], additionalProperties=False, properties=dict(
                      game=question_line('game', 'The game.'), does=question_line('does', 'What it does.'),
                      fails=question_line('fails', 'Where that does not work well.'),
                      url=question_line('url', 'Source, an https address.', required=False)))),
    'files': {**REQUEST_FIELDS['files'], 'maxItems': MAX_QUESTION_FILES,
              'description': 'Pictures of this project that show what is asked, as project-relative paths.'},
    'replaces': dict(type='integer', minimum=1, description='Only to ask again under an ID that was used before: the current round of that question.'),
})
UNCONFIRMED = ('unconfirmed_answers in the result lists answers the reviewer already sent whose text may never have reached an AI. '
               'For each one that belongs to your work, read it with get_asset_review, call acknowledge_review with its round, '
               'answer_version and delivery, then act on it.')
TOOLS = [
    tool('list_pending_reviews', 'List saved reviews, structured choices, local attachment paths, and delivery timestamps. '
         + UNCONFIRMED, {
        'status': string(enum=SCOPES, default='changes', description='pending includes changes and hold; inbox/inbox_reviewed inspect AI review requests; all includes every saved status.'),
        'include_attachments': boolean(True), 'unsent_only': boolean(False),
    }),
    tool('get_asset_review', 'Read asset metadata, linked game engine paths, current review round and delivery state, sent copy, history, and local attachments.',
         {'asset_id_or_path': REVIEW_REF}, ('asset_id_or_path',)),
    tool('update_review_status', 'Set a review status and optionally replace or append its note. Only the user answers a question from ask_questions.', {
        'asset_id_or_path': ASSET_REF, 'status': string(enum=REVIEW_STATUSES),
        'note': {'type': ['string', 'null'], 'maxLength': 12000, 'default': None}, 'append_note': boolean(False),
    }, ('asset_id_or_path', 'status')),
    tool('acknowledge_review', 'Confirm the exact delivered answer using the round and answer version in the delivery prompt. Give a one-line Korean progress note when received, or a result when handled.', {
        'asset_id_or_path': REVIEW_REF,
        'round': dict(type='integer', minimum=1, description='판 number in the delivery prompt.'),
        'answer_version': string(minLength=1, maxLength=64, description='Exact 답변 버전 in the prompt or round_state.answered_at.'),
        'state': string(enum=['received', 'handled']),
        'note': string(minLength=1, maxLength=500, description='One line in Korean: what you are doing, or what you did.'),
        'delivery': {'type': ['integer', 'null'], 'minimum': 1, 'default': None,
                     'description': 'The delivery number beside the answer in the prompt. It tells which delivery reached you when an answer '
                                    'was sent more than once. A prompt copied by hand has none.'},
    }, ('asset_id_or_path', 'round', 'answer_version', 'state', 'note')),
    tool('request_asset_review', 'Queue a fresh round in the AI review inbox, closing the previous round for that asset. '
         'In summary, question, and option labels, use [[image:PROJECT/RELATIVE/FILE.png]] to link to a picture '
         'in this asset, another asset, or an earlier round. Use the exact catalog path with forward slashes. '
         'An unambiguous bare filename from files also links to its preview. '
         'Do not ask for a reason, in any of these texts, unless get_hub_status returns taste_enabled true. ' + UNCONFIRMED, {
        'asset_id_or_path': {'type': ['string', 'null'], 'minLength': 1, 'maxLength': 4096, 'default': None,
                             'description': 'Single asset ID or path to queue.'},
        **REQUEST_FIELDS,
        'items': {'type': ['array', 'null'], 'minItems': 1, 'maxItems': 200, 'default': None,
                  'description': 'Batch of asset review requests; each item may set its own question, options and recommendation.',
                  'items': dict(type='object', properties={'asset_id_or_path': ASSET_REF, **REQUEST_FIELDS},
                                required=['asset_id_or_path'], additionalProperties=False)},
    }),
    tool('ask_questions', 'Ask the user to decide something that is not about one asset. All questions of one call are stored together, or none '
         'of them. Each is answered by itself, and its answer comes to the session that asked as soon as the user sends it. A text that is '
         'too long is refused, never cut. ' + UNCONFIRMED, {
        'questions': dict(type='array', minItems=1, maxItems=MAX_QUESTIONS, items=QUESTION_ITEM),
        'group_title': question_line('group_title', 'What the questions of this call have in common.', required=False),
        'asker': question_line('asker', 'Name of this session or its work, so that the user knows who asks.', required=False),
    }, ('questions',)),
    tool('withdraw_question', 'Take back a question that needs no answer any more. One the user has answered cannot be taken back.', {
        'question_id': string(minLength=1, maxLength=64, description='The ID it was asked with.'),
        'reason': question_line('reason', 'One line for the user: why it needs no answer.'),
    }, ('question_id', 'reason')),
    tool('list_assets', 'Search the catalog by folder, file kind, name, path, or review tag.', {
        'folder': string(default='', maxLength=4096), 'kind': string(default='', maxLength=64),
        'query': string(default='', maxLength=512), 'sort': string(enum=SORTS, default='mtime-desc'),
        'limit': dict(type='integer', minimum=1, maximum=500, default=50),
    }),
    tool('get_hub_status', 'Show project/library roots, catalog and queue counts, and effective configuration. '
         'config.taste_enabled false means reviewers are not asked for reasons: do not ask for them. ' + UNCONFIRMED),
]
SCHEMAS = {entry['name']: entry['inputSchema'] for entry in TOOLS}


class RPCError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def tool_arguments(schema, supplied):
    if not isinstance(supplied, dict) or supplied.keys() - schema['properties'].keys():
        raise RPCError(-32602, 'Unexpected tool arguments')
    if set(schema.get('required', ())) - supplied.keys():
        raise RPCError(-32602, 'Missing required tool arguments')
    types = {'string': str, 'boolean': bool, 'integer': int, 'null': type(None), 'array': list}
    for name, value in supplied.items():
        spec = schema['properties'][name]
        allowed = spec['type'] if isinstance(spec['type'], list) else [spec['type']]
        if (type(value) not in [types[kind] for kind in allowed] or 'enum' in spec and value not in spec['enum'] or
                isinstance(value, str) and not spec.get('minLength', 0) <= len(value) <= spec.get('maxLength', MAX_FRAME) or
                isinstance(value, list) and len(value) > spec.get('maxItems', MAX_FRAME) or
                type(value) is int and not spec.get('minimum', value) <= value <= spec.get('maximum', value)):
            raise RPCError(-32602, f'Invalid argument: {name}')
    return supplied


class Tools:
    def __init__(self, hub):
        self.hub = hub

    def catalog(self):
        return self.hub.catalog(fresh=True)

    def relative_ref(self, ref):
        path = Path(ref)
        if path.is_absolute():
            try:
                ref = path.relative_to(self.hub.paths.repo).as_posix()
            except ValueError as exc:
                raise HubError(404, 'The path is outside this GameAssetHub project.') from exc
        elif os.name == 'nt':
            ref = ref.replace('\\', '/')
        if ref != '.':
            relative_parts(ref)
        return os.path.normcase(ref)

    def asset_id(self, catalog, ref):
        if ref in catalog.assets:
            return ref
        path = self.relative_ref(ref)
        matches = [asset.id for asset in catalog.assets.values()
                   if os.path.normcase(asset.folder_ref) == path or
                   any(os.path.normcase(file['path']) == path for file in asset.files)]
        if len(matches) != 1:
            raise HubError(404 if not matches else 409, 'Use an asset ID or a path that identifies exactly one asset.')
        return matches[0]

    def review_id(self, ref):
        return ref if names_question(ref) else self.asset_id(self.catalog(), ref)

    @staticmethod
    def requester():
        # The stdio MCP process inherits the originating Tern pane from its client.
        pane = os.environ.get('TERN_PANE', '')
        return pane if BLOCK_ID.fullmatch(pane) else None

    def list_pending_reviews(self, status='changes', include_attachments=True, unsent_only=False):
        catalog, reviews = self.catalog(), self.hub.reviews()
        return dict(reviews=self.hub.review_rows(status, include_attachments, unsent_only,
                                                 catalog=catalog, reviews=reviews, include_choice=True),
                    unconfirmed_answers=unconfirmed_answers(reviews))

    def get_asset_review(self, asset_id_or_path):
        if names_question(asset_id_or_path):
            record = self.hub.reviews().get(asset_id_or_path)
            if record is None:
                raise HubError(404, msg('question_not_found'))
            return dict(asset=None, review=self.review(record), attachments=self.hub.review_attachments(record))
        catalog = self.catalog()
        asset_id = self.asset_id(catalog, asset_id_or_path)
        record = self.hub.reviews().get(asset_id, {})
        asset = catalog.detail(asset_id, record)
        del asset['review']
        return dict(asset=asset, review=self.review(record), attachments=self.hub.review_attachments(record))

    def update_review_status(self, asset_id_or_path, status, note=None, append_note=False):
        asset_id = self.review_id(asset_id_or_path)
        record, warning = self.hub.update_review_status(asset_id, status, note, append_note)
        result = dict(asset_id=asset_id, review=self.review(record), attachments=self.hub.review_attachments(record))
        if warning:
            result['warning'] = korean(warning)
        return result

    def acknowledge_review(self, asset_id_or_path, round, answer_version, state, note, delivery=None):
        asset_id = self.review_id(asset_id_or_path)
        record = self.hub.acknowledge_review(asset_id, round, answer_version, state, note, delivery)
        return dict(asset_id=asset_id, round_state=record['round_state'])

    def request_asset_review(self, asset_id_or_path=None, summary='', items=None, **fields):
        if items is None and asset_id_or_path is not None:
            items = [dict(asset_id_or_path=asset_id_or_path, summary=summary, **fields)]
        if not isinstance(items, list) or not items:
            raise HubError(400, 'Provide asset_id_or_path or a nonempty list of items.')
        catalog = self.catalog()
        normalized = []
        for entry in items:
            if not isinstance(entry, dict) or not isinstance(entry.get('asset_id_or_path'), str):
                raise HubError(400, 'Each item must be an object with asset_id_or_path.')
            aid = self.asset_id(catalog, entry['asset_id_or_path'])
            normalized.append(dict(asset_id=aid, summary=entry.get('summary', ''),
                                   **{key: entry[key] for key in (*REQUEST_FILE_FIELDS, *REQUEST_CHOICE_FIELDS) if key in entry}))
        result = self.hub.request_reviews(normalized, resolve_ref=self.relative_ref, requester_id=self.requester())
        return {**result, 'unconfirmed_answers': unconfirmed_answers(self.hub.reviews()), 'inbox_hash': '#inbox'}

    def ask_questions(self, questions, group_title='', asker=''):
        result = self.hub.ask_questions(questions, group_title=group_title, asker=asker, resolve_ref=self.relative_ref,
                                        requester_id=self.requester())
        return {**result, 'unconfirmed_answers': unconfirmed_answers(self.hub.reviews()), 'inbox_hash': '#inbox'}

    def withdraw_question(self, question_id, reason):
        return self.hub.withdraw_question(question_id, reason)

    def review(self, record):
        result = {**public_review(record), **review_fields(record), 'note': record.get('notes', ''),
                  'sent_at': record.get('sent_at'), 'updated_at': record.get('updated_at')}
        if (choice := choice_for(record)) is not None:
            result['choice'] = choice
        if history := result.get('history'):
            def past(entry):
                if entry.get('kind') != 'round':
                    return entry
                round_data = {**entry, 'attachments': self.hub.review_attachments(entry)}
                if (old_choice := choice_for(entry)) is not None:
                    round_data['choice'] = old_choice
                return round_data
            result['history'] = [past(entry) for entry in history]
        return result

    def list_assets(self, folder='', kind='', query='', sort='mtime-desc', limit=50):
        folder = self.relative_ref(folder) if folder else ''
        terms = query.casefold().split()
        kind = kind.casefold()
        catalog = self.catalog()
        reviews = self.hub.reviews()

        def within(ref):
            ref = os.path.normcase(ref)
            return ref == folder or ref.startswith(folder + os.sep)

        def matches(asset):
            if folder not in ('', '.') and not (within(asset.folder_ref) or within(asset.id) or
                                                 any(within(ref) for ref in asset.folders)):
                return False
            if kind and not any(kind in (file['kind'], BROWSE_KINDS.get(file['kind']), file['ext'],
                                         'image' if file['ext'] in IMAGE_SOURCES else None) for file in asset.files):
                return False
            if not terms:
                return True
            review = reviews.get(asset.id, {})
            searchable = ' '.join((asset.id, asset.name, asset.folder_ref, *review.get('tags', ()),
                                   *(file['path'] for file in asset.files))).casefold()
            return all(term in searchable for term in terms)

        def key(asset):
            if sort.startswith('name'):
                return asset.name.casefold()
            if sort.startswith('size'):
                return sum(file['size'] for file in asset.files)
            if sort == 'status':
                return -REVIEW_RANK.get(reviews.get(asset.id, {}).get('status', 'unreviewed'), 0)
            return max(file['mtime'] for file in asset.files)

        assets = sorted(filter(matches, catalog.assets.values()), key=key, reverse=sort.endswith('-desc'))
        return dict(assets=[asset.summary(reviews.get(asset.id, {})) for asset in assets[:limit]], total=len(assets))

    def get_hub_status(self):
        hub = self.hub
        paths, catalog, reviews = hub.paths, self.catalog(), hub.reviews()
        taste = hub.taste_settings()
        return dict(root=str(paths.repo), roots={name: str(root) for name, root in paths.libraries.values()},
                    asset_count=len(catalog.assets), counts=catalog.counts(), **review_counts(reviews), unconfirmed_answers=unconfirmed_answers(reviews),
                    config={**hub.config(), 'config_path': str(hub.config_path) if hub.config_path else None,
                            'state_dir': str(paths.state_dir), 'review_store': str(hub.review_path(read=True)),
                            'taste_log': str(taste_folder(taste['folder'], paths.state_dir) / TASTE_LOG),
                            'taste_enabled': taste['enabled'],
                            'custom_dispatch': bool(paths.ai_dispatch)})


def error_response(request_id, code, message):
    return dict(jsonrpc='2.0', id=request_id, error=dict(code=code, message=message))


class MCP:
    def __init__(self, tools):
        self.tools = tools

    def call(self, method, params):
        if method == 'initialize':
            requested = params.get('protocolVersion')
            return dict(protocolVersion=requested if requested in VERSIONS else VERSIONS[0],
                        capabilities={'tools': {}}, serverInfo=dict(name=TOOL_NAME, version=version()))
        if method == 'ping':
            return {}
        if method == 'tools/list':
            return {'tools': TOOLS}
        if method == 'tools/call':
            name = params.get('name')
            if not isinstance(name, str) or name not in SCHEMAS:
                raise RPCError(-32602, 'Unknown tool')
            supplied = tool_arguments(SCHEMAS[name], params.get('arguments', {}))
            try:
                result = getattr(self.tools, name)(**supplied)
            except HubError as exc:
                return dict(content=[dict(type='text', text=str(exc))], isError=True)
            return dict(content=[dict(type='text', text=json.dumps(result, ensure_ascii=False, separators=(',', ':')))])
        raise RPCError(-32601, 'Method not found')

    def dispatch_one(self, request):
        if not isinstance(request, dict) or request.get('jsonrpc') != '2.0' or not isinstance(request.get('method'), str):
            return error_response(None, -32600, 'Invalid request')
        if 'id' not in request:
            # MCP initialized/cancelled notifications and future notifications have no response.
            return None
        request_id = request['id']
        if request_id is not None and type(request_id) not in (int, str):
            return error_response(None, -32600, 'Invalid request ID')
        params = request.get('params', {})
        if not isinstance(params, dict):
            return error_response(request_id, -32602, 'Expected object parameters')
        try:
            return dict(jsonrpc='2.0', id=request_id, result=self.call(request['method'], params))
        except RPCError as exc:
            return error_response(request_id, exc.code, str(exc))
        except (OSError, ValueError, RuntimeError) as exc:
            print(f'{TOOL_NAME}: {exc}', file=sys.stderr)
            return error_response(request_id, -32603, 'GameAssetHub could not read or write project data')

    def dispatch(self, message):
        if isinstance(message, list) and message:
            return [response for request in message if (response := self.dispatch_one(request)) is not None] or None
        return self.dispatch_one(message)


def bad_json_constant(value):
    raise ValueError(f'Invalid JSON constant: {value}')


def read_frames(stream):
    while line := stream.readline(MAX_FRAME + 1):
        if len(line) > MAX_FRAME:
            yield False, None
            return
        if not line.strip():
            continue
        framed = line.lower().startswith((b'content-length:', b'content-type:'))
        if framed:
            length = None
            for _ in range(16):
                if line in (b'\r\n', b'\n'):
                    break
                name, separator, value = line.partition(b':')
                if not separator or len(line) > 8192:
                    yield True, None
                    return
                if name.lower() == b'content-length':
                    if length is not None or not re.fullmatch(rb'[0-9]{1,8}', value.strip()):
                        yield True, None
                        return
                    length = int(value)
                line = stream.readline(8193)
            else:
                yield True, None
                return
            if length is None or length > MAX_FRAME:
                yield True, None
                return
            body = stream.read(length)
            if len(body) != length:
                yield True, None
                return
        else:
            body = line
        yield framed, body


def serve(mcp, source, output):
    for framed, body in read_frames(source):
        if body is None:
            response = error_response(None, -32700, 'Invalid message framing')
        else:
            try:
                message = json.loads(body.decode('utf-8'), parse_constant=bad_json_constant)
            except (ValueError, RecursionError):
                response = error_response(None, -32700, 'Parse error')
            else:
                response = mcp.dispatch(message)
                if response is None:
                    continue
        data = json.dumps(response, ensure_ascii=True, separators=(',', ':')).encode('utf-8')
        output.write(f'Content-Length: {len(data)}\r\n\r\n'.encode('ascii') + data if framed else data + b'\n')
        output.flush()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', type=Path, help='Read this hub_config.json (overrides GAMEASSETHUB_CONFIG)')
    parser.add_argument('--root', type=Path, help='Project root; also look here for hub_config.json')
    parser.add_argument('--no-config', action='store_true', help='Use generic folder mode, without config discovery')
    parser.add_argument('--state-dir', help='Override the state directory, as in server.py')
    parser.add_argument('--title', help='Override the display title, as in server.py')
    parser.add_argument('--print-config', choices=CLIENTS, nargs='?', const='generic', help='Print client config JSON and exit')
    args = parser.parse_args()
    if args.no_config and args.config:
        parser.error('--no-config cannot be combined with --config')
    try:
        config_path = None
        if not args.no_config:
            env_config = os.environ.get('GAMEASSETHUB_CONFIG')
            config_path = args.config or (Path(env_config) if env_config else None)
            if config_path is None:
                default = (args.root or HOME) / 'hub_config.json'
                config_path = default if default.is_file() else None
            if config_path is not None:
                config_path = config_path.resolve()
        config = read_json(config_path) if config_path else {}
        if not isinstance(config, dict):
            raise ValueError('hub_config.json must contain a JSON object.')
        root = (args.root or (config_path.parent if config_path else Path.cwd())).resolve()
        if (args.root is None and config_path is not None
                and LEGACY_LIBRARIES.keys() & config.keys() and not (config_path.parent / '.git').exists()):
            root = next((folder for folder in config_path.parent.parents if (folder / '.git').exists()), root)
        if not root.is_dir():
            raise ValueError('The project root is not a directory.')
        config = cli_overrides(config, args.state_dir, args.title)
        hub = Hub(Paths(root, config), config_path, state_override=args.state_dir, title_override=args.title)
        if args.print_config:
            print(json.dumps(mcp_config(args.print_config, root, config_path, state_dir=args.state_dir, title=args.title), indent=2))
        else:
            serve(MCP(Tools(hub)), sys.stdin.buffer, sys.stdout.buffer)
    except BrokenPipeError:
        return 0
    except (HubError, OSError, ValueError, RuntimeError) as exc:
        parser.exit(1, f'{TOOL_NAME}: {exc}\n')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
