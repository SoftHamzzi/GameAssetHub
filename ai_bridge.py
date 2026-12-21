"""Discover local Tern blocks and deliver only to explicitly eligible destinations."""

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

from catalog import HubError

AI_NAME = re.compile(r'(?<![\w-])(?:omp|claude|codex|gemini|aider|lead[ _-]+agent|agent)(?!\w)', re.I)
BLOCK_ID = re.compile(r'[A-Za-z0-9][A-Za-z0-9_-]{0,127}\Z')
SHELL_PROGRAMS = frozenset('bash cmd dash fish ksh nu powershell pwsh sh zsh'.split())
STATUS_LABELS = {'unreviewed': '미검토', 'approved': '승인', 'changes': '수정요청', 'hold': '보류'}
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


def same_project(cwd, root):
    if not cwd:
        return False
    try:
        path = Path(cwd)
        if path.is_absolute():
            path = path.resolve()
            return path.is_relative_to(root) or root.is_relative_to(path)
    except (OSError, RuntimeError, ValueError):
        pass
    return False


def discover_tern(project_root=None, *, executable=None):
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
    targets = {}
    for session, tab, block in tern_blocks(document):
        raw_id = block.get('id')
        if type(raw_id) not in (int, str) or not BLOCK_ID.fullmatch(block_id := str(raw_id)) or block.get('live') is not True:
            continue
        program, title, cwd = (text(block.get(key)) for key in ('program', 'title', 'cwd'))
        tab_name, session_name = label(tab.get('name')), label(session.get('name'))
        ai = any(AI_NAME.search(value) for value in (program, title, tab_name))
        executable_name = program.replace('\\', '/').rsplit('/', 1)[-1].casefold().removesuffix('.exe')
        # A tab can keep its old name after the agent exits to a shell.
        can_send = ai and (executable_name not in SHELL_PROGRAMS or block.get('carly') is True)
        project = project_root is not None and same_project(cwd, project_root)
        visible = any(block.get(key) is True for key in ('shown', 'focused')) or tab.get('shown') is True
        targets[block_id] = dict(id=block_id, provider='tern', label=label(title) or label(program) or tab_name or block_id,
                                 session=session_name, tab=tab_name, program=label(program), cwd=clean(cwd),
                                 score=100 * project + 50 * ai + 10 * visible, recommended=False, can_send=can_send)
    ordered = sorted(targets.values(), key=lambda target: (-target['score'], target['id']))
    # A score for an unrelated or generic terminal is useful to display, not consent to auto-send there.
    if recommended := next((target for target in ordered if target['can_send'] and target['score'] >= 150), None):
        recommended['recommended'] = True
    return ordered


def send_to_tern(block_id, prompt):
    executable = tern_executable()
    targets = discover_tern(executable=executable) if executable else ()
    target = next((target for target in targets if target['id'] == block_id), None)
    if target is None or not target['can_send']:
        raise HubError(409, '선택한 Tern AI 세션이 연결되어 있지 않습니다. 연결을 새로고침하세요.')
    if os.name == 'nt' and len(subprocess.list2cmdline([executable, 'send', block_id, 'paste', prompt]).encode('utf-16-le')) // 2 >= 32767:
        raise HubError(413, 'Tern 한 번에 전달할 수 있는 길이를 넘었습니다. 리뷰를 나누어 보내거나 복사하세요.')
    try:
        if tern_run(executable, 'send', block_id, 'paste', prompt).returncode:
            raise HubError(502, 'Tern에 프롬프트를 붙여넣지 못했습니다.')
        time.sleep(.12)
        if tern_run(executable, 'send', block_id, 'keys', 'Enter').returncode:
            raise HubError(502, 'Tern 입력창을 확인하세요. 붙여넣었지만 Enter를 보내지 못했습니다.')
    except (OSError, subprocess.SubprocessError) as exc:
        raise HubError(502, 'Tern 전달을 확인하지 못했습니다. 다시 보내기 전에 AI 입력창을 확인하세요.') from exc
    return target


def build_prompt(reviews, *, remaining_inbox=0):
    if not reviews:
        return ''
    lines = [f'# GameAssetHub 리뷰 {len(reviews)}건', '아래 애셋 리뷰를 확인하고 요청 사항을 검토해 주세요.']
    for index, review in enumerate(reviews, 1):
        path = clean(review['path']).replace('\n', ' ')
        note = clean(review['note']).strip().replace('\n', '\n   ') or '(없음)'
        lines.extend(('', f'{index}. {path} · {STATUS_LABELS[review["status"]]}', f'   메모: {note}'))
        for idx, item in enumerate(review['attachments'], 1):
            note = label(item.get('note'))
            ref = item.get('ref') or f'#{idx}'
            lines.append(f'   - [{ref}] {ATTACHMENT_LABELS[item["kind"]]}: {clean(item["absolute_path"])}' + (f' ({note})' if note else ''))
    if remaining_inbox:
        lines.extend(('', f'※ 검토 대기함에 아직 미확인 애셋 {remaining_inbox}건이 남아 있습니다. 위 검토 완료 항목만 먼저 반영해 주세요.'))
    lines.extend(('', '`game-asset-hub` MCP 도구로 리뷰를 읽고 상태를 업데이트할 수도 있습니다.'))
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

    def targets(self):
        targets = discover_tern(self.root)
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
                        raise HubError(502, 'AI 웹훅이 전달을 받지 않았습니다.')
            except OSError as exc:
                raise HubError(502, 'AI 웹훅이 전달을 받지 않았습니다.') from exc
            return {'label': name, 'provider': 'webhook'}
        return send_to_tern(target_id, prompt)
