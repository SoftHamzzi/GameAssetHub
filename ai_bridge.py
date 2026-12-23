"""Discover local Tern blocks and deliver only to explicitly eligible destinations."""

from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import time
import unicodedata
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from hub_i18n import msg
from catalog import HubError
from review_rounds import decision, note_label

AI_NAME = re.compile(r'(?<![\w-])(?:omp|claude|codex|gemini|aider|lead[ _-]+agent|agent)(?!\w)', re.I)
BLOCK_ID = re.compile(r'[A-Za-z0-9][A-Za-z0-9_-]{0,127}\Z')
SHELL_PROGRAMS = frozenset('bash cmd dash fish ksh nu powershell pwsh sh zsh'.split())
AI_PROGRAMS = frozenset('omp claude codex gemini aider'.split())
STATUS_LABELS = {'unreviewed': '미검토', 'approved': '승인', 'changes': '수정요청', 'hold': '보류'}
NEXT_STEPS = {'approved': '이대로 진행해 주세요.', 'hold': '나중에 다시 답합니다. 아직 진행하지 마세요.'}
ATTACHMENT_LABELS = {'3d_sketch': '3D 스케치', 'image_markup': '그림 마크업', 'reference': '레퍼런스', 'photo': '사진'}


def text(value):
    return value if isinstance(value, str) else ''


def clean(value):
    # Keep readable lines but never paste terminal controls (including DEL and C1).
    return ''.join(c for c in text(value) if c == '\n' or unicodedata.category(c) != 'Cc')


def label(value):
    return ' '.join(clean(value).split())


def tern_executable():
    executable = shutil.which('tern')
    if executable and (os.name != 'nt' or Path(executable).suffix.lower() in ('.exe', '.com')):
        return executable
    return None


def tern_run(executable, *args):
    return subprocess.run([executable, *args], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          stdin=subprocess.DEVNULL, encoding='utf-8', errors='replace', timeout=3,
                          creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))


def tern_blocks(document):
    def objects(value):
        return (item for item in value if isinstance(item, dict)) if isinstance(value, list) else ()

    if not isinstance(document, dict):
        return
    for session in objects(document.get('sessions')):
        for tab in objects(session.get('tabs')):
            for block in objects(tab.get('blocks')):
                yield session, tab, block
    for block in objects(document.get('detached')):
        yield {}, {}, block


def project_directory(cwd, root):
    if cwd and root is not None:
        try:
            path = Path(cwd)
            if path.is_absolute() and (resolved := path.resolve()).is_relative_to(root):
                return resolved
        except (OSError, RuntimeError, ValueError):
            pass
    return None


def program_name(program):
    return program.replace('\\', '/').rsplit('/', 1)[-1].casefold().removesuffix('.exe')


def windows_processes():
    import ctypes
    from ctypes import wintypes

    class ProcessEntry(ctypes.Structure):
        _fields_ = [('size', wintypes.DWORD), ('usage', wintypes.DWORD), ('pid', wintypes.DWORD),
                    ('heap', ctypes.c_size_t), ('module', wintypes.DWORD), ('threads', wintypes.DWORD),
                    ('parent', wintypes.DWORD), ('priority', wintypes.LONG), ('flags', wintypes.DWORD),
                    ('name', wintypes.WCHAR * 260)]

    kernel = ctypes.WinDLL('kernel32')
    snapshot = kernel.CreateToolhelp32Snapshot
    snapshot.argtypes, snapshot.restype = (wintypes.DWORD, wintypes.DWORD), wintypes.HANDLE
    first, next_process = kernel.Process32FirstW, kernel.Process32NextW
    for read in (first, next_process):
        read.argtypes, read.restype = (wintypes.HANDLE, ctypes.POINTER(ProcessEntry)), wintypes.BOOL
    close = kernel.CloseHandle
    close.argtypes, close.restype = (wintypes.HANDLE,), wintypes.BOOL

    handle = snapshot(0x00000002, 0)  # TH32CS_SNAPPROCESS
    if handle == ctypes.c_void_p(-1).value:
        return {}
    try:
        entries = {}
        entry = ProcessEntry(size=ctypes.sizeof(ProcessEntry))
        found = first(handle, ctypes.byref(entry))
        while found:
            entries[entry.pid] = (entry.parent, program_name(entry.name))
            found = next_process(handle, ctypes.byref(entry))
        return entries
    finally:
        close(handle)


def shell_ai_programs(executable, shell_ids):
    processes = windows_processes()
    ancestors = {}
    for pid, (parent, name) in processes.items():
        if name not in AI_PROGRAMS:
            continue
        seen = {pid}
        while parent in processes and parent not in seen:
            seen.add(parent)
            next_parent, parent_name = processes[parent]
            if parent_name in SHELL_PROGRAMS:
                distance = len(seen)
                if parent not in ancestors or (distance, name) < ancestors[parent]:
                    ancestors[parent] = (distance, name)
            parent = next_parent
    if not ancestors:
        return {}

    def resolve(block_id):
        try:
            result = tern_run(executable, 'process', block_id, '--json')
            document = json.loads(result.stdout) if not result.returncode else None
        except (OSError, ValueError, subprocess.SubprocessError):
            return block_id, None
        if not isinstance(document, dict) or str(document.get('pane')) != block_id:
            return block_id, None
        child = document.get('child')
        pid = child.get('pid') if isinstance(child, dict) else None
        return block_id, ancestors[pid][1] if type(pid) is int and pid in ancestors else None

    with ThreadPoolExecutor(max_workers=min(4, len(shell_ids))) as pool:
        return {block_id: name for block_id, name in pool.map(resolve, shell_ids) if name}


@lru_cache(maxsize=4)
def cached_shell_ai_programs(executable, shell_ids, time_bucket):
    return shell_ai_programs(executable, shell_ids)


def discover_tern(project_root=None, *, executable=None, requester_id=None, only_block=None):
    executable = executable or tern_executable()
    if not executable:
        return []
    try:
        result = tern_run(executable, 'ls', '--json')
        if result.returncode:
            return []
        document = json.loads(result.stdout)
    except (OSError, ValueError, subprocess.SubprocessError):
        return []
    blocks = {}
    for session, tab, block in tern_blocks(document):
        raw_id = block.get('id')
        if (type(raw_id) not in (int, str) or not BLOCK_ID.fullmatch(block_id := str(raw_id))
                or block.get('live') is not True or only_block is not None and block_id != only_block):
            continue
        blocks[block_id] = (session, tab, block)
    shell_ai = {}
    if os.name == 'nt':
        shell_ids = tuple(sorted(block_id for block_id, (_, _, block) in blocks.items()
                                 if program_name(text(block.get('program'))) in SHELL_PROGRAMS
                                 and block.get('carly') is not True))
        if shell_ids:
            shell_ai = (shell_ai_programs(executable, shell_ids) if only_block is not None
                        else cached_shell_ai_programs(executable, shell_ids, int(time.monotonic() // 3)))

    targets = {}
    at_root = set()
    for block_id, (session, tab, block) in blocks.items():
        program, title, cwd = (text(block.get(key)) for key in ('program', 'title', 'cwd'))
        program = shell_ai.get(block_id, program)
        tab_name, session_name = label(tab.get('name')), label(session.get('name'))
        ai = any(AI_NAME.search(value) for value in (program, title, tab_name))
        executable_name = program_name(program)
        # A tab can keep its old name after the agent exits to a shell.
        can_send = ai and (executable_name not in SHELL_PROGRAMS or block.get('carly') is True)
        directory = project_directory(cwd, project_root)
        if directory is not None and directory == project_root:
            at_root.add(block_id)
        visible = any(block.get(key) is True for key in ('shown', 'focused')) or tab.get('shown') is True
        targets[block_id] = dict(id=block_id, provider='tern', label=label(title) or label(program) or tab_name or block_id,
                                 session=session_name, tab=tab_name, program=label(program), cwd=clean(cwd),
                                 score=100 * (directory is not None) + 50 * ai + 10 * visible,
                                 recommended=False, can_send=can_send)
    ordered = sorted(targets.values(), key=lambda target: (-target['score'], target['id']))
    # Never automatically route a review outside its project, even when it is the only listed target.
    eligible = [target for target in ordered if target['can_send'] and target['score'] >= 150]
    if eligible:
        requester = next((target for target in eligible if target['id'] == requester_id), None)
        project = next((target for target in eligible if target['id'] in at_root), eligible[0])
        (requester or project)['recommended'] = True
    return ordered


def send_to_tern(block_id, prompt):
    executable = tern_executable()
    targets = discover_tern(executable=executable, only_block=block_id) if executable else ()
    target = next((target for target in targets if target['id'] == block_id), None)
    if target is None or not target['can_send']:
        raise HubError(409, msg('the_selected_tern_ai_session_is_disconnected'))
    if os.name == 'nt' and len(subprocess.list2cmdline([executable, 'send', block_id, 'paste', prompt]).encode('utf-16-le')) // 2 >= 32767:
        raise HubError(413, msg('the_review_is_too_long_for_one'))
    try:
        if tern_run(executable, 'send', block_id, 'paste', prompt).returncode:
            raise HubError(502, msg('could_not_paste_the_prompt_into_tern'))
        time.sleep(.12)
        if tern_run(executable, 'send', block_id, 'keys', 'Enter').returncode:
            raise HubError(502, msg('check_the_tern_input_the_text_was'))
    except (OSError, subprocess.SubprocessError) as exc:
        raise HubError(502, msg('could_not_confirm_tern_delivery_check_the')) from exc
    return target


def choice_lines(choice, status):
    def memo(value):
        return clean(value).strip().replace('\n', '\n   ')

    if choice['options']:
        verdict = decision(status, choice)
        step = NEXT_STEPS.get(status) or ('고른 안을 바탕으로 적은 내용만 반영한 뒤 다시 보여 주세요.' if verdict.endswith('고치기')
                                         else '적은 내용을 반영한 뒤 다시 보여 주세요.')
        yield f'결정: {verdict}. {step}'
    if choice.get('question'):
        yield f'질문: {memo(choice["question"])}'
    notes = choice.get('option_notes', {})
    for option in choice['options']:
        key = option['key']
        selected = key in choice['picked']
        verdict = '선택' if selected else '미선택'
        if key in choice['recommended']:
            verdict = '선택 (추천 그대로)' if selected and choice.get('used_precheck') else f'({verdict}, 추천)'
        else:
            verdict = f'({verdict})'
        note = memo(notes.get(key, ''))
        yield f'{key} {memo(option["label"])} {verdict}' + (f': {note}' if note else '')
    if choice.get('other') or choice.get('other_checked'):
        details = memo(choice['other'])
        yield '기타 (선택)' + (f': {details}' if details else '')
    if choice.get('reason'):
        yield f'이유: {memo(choice["reason"])}'


def build_prompt(reviews, *, remaining_inbox=0):
    if not reviews:
        return ''
    lines = [f'# GameAssetHub 리뷰 {len(reviews)}건', '아래 에셋 리뷰를 확인하고 요청 사항을 검토해 주세요.']
    for index, review in enumerate(reviews, 1):
        path = clean(review['path']).replace('\n', ' ')
        note = clean(review['note']).strip().replace('\n', '\n   ')
        lines.extend(('', f'{index}. {path} · {STATUS_LABELS[review["status"]]}'))
        if info := review.get('round_state'):
            revision = ' (고친 답변, 같은 판)' if info['state'] == 'corrected' else ''
            lines.append(f'   판 {info["round"]}{revision} · 에셋 ID: {clean(review["asset_id"])}')
            lines.append(f'   답변 버전: {info["answered_at"] or "(기록 없음)"}')
        if choice := review.get('choice'):
            lines.extend(f'   {line}' for line in choice_lines(choice, review['status']))
        for idx, item in enumerate(review['attachments'], 1):
            attachment_note = label(item.get('note'))
            ref = item.get('ref') or f'#{idx}'
            lines.append(f'   - [{ref}] {ATTACHMENT_LABELS[item["kind"]]}: {clean(item["absolute_path"])}'
                         + (f' ({attachment_note})' if attachment_note else ''))
        if note:
            lines.append(f'   {note_label(review["status"])}: {note}')
    if remaining_inbox:
        lines.extend(('', f'※ 검토 대기함에 아직 미확인 에셋 {remaining_inbox}건이 남아 있습니다. 위 검토 완료 항목만 먼저 반영해 주세요.'))
    lines.extend(('', '`game-asset-hub` MCP의 `acknowledge_review`로 에셋 ID, 판 번호, 답변 버전을 넘겨 주세요.',
                  '받으면 `received`로 진행 상황을, 마치면 `handled`로 결과를 한국어 한 줄로 남겨 주세요.'))
    return '\n'.join(lines)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class AIBridge:
    def __init__(self, root, custom=None):
        self.root = root
        self.webhook = None
        if custom is None:
            return
        if not isinstance(custom, dict) or custom.keys() - {'webhook_url', 'label'}:
            raise ValueError('ai_dispatch accepts webhook_url and an optional label.')
        url, name = text(custom.get('webhook_url')), label(custom.get('label', 'AI webhook'))
        parts = urlsplit(url)
        if (not url or not name or any(c.isspace() or ord(c) < 32 for c in url) or '\\' in url or
                not parts.hostname or parts.username is not None or parts.query or parts.fragment or
                not (parts.scheme == 'https' or parts.scheme == 'http' and parts.hostname in ('localhost', '127.0.0.1', '::1'))):
            raise ValueError('ai_dispatch.webhook_url must be HTTPS or loopback HTTP without credentials, query, or fragment.')
        _ = parts.port  # Validate the optional port before serving requests.
        self.webhook = (url, name)

    def targets(self, requester_id=None):
        targets = discover_tern(self.root, requester_id=requester_id)
        if self.webhook:
            _, name = self.webhook
            targets.append(dict(id='webhook', provider='webhook', label=name, session='', tab='', program='', cwd='',
                                score=0, recommended=False, can_send=True))
        return targets

    def send(self, target_id, prompt):
        if target_id == 'webhook' and self.webhook:
            url, name = self.webhook
            request = Request(url, json.dumps({'text': prompt}, ensure_ascii=False).encode('utf-8'),
                              {'Content-Type': 'application/json; charset=utf-8'})
            try:
                with build_opener(NoRedirect()).open(request, timeout=3) as response:
                    if not 200 <= response.status < 300:
                        raise HubError(502, msg('the_ai_webhook_did_not_accept_the'))
            except OSError as exc:
                raise HubError(502, msg('the_ai_webhook_did_not_accept_the')) from exc
            return {'label': name, 'provider': 'webhook'}
        return send_to_tern(target_id, prompt)
