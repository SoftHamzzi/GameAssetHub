"""Discover local Tern blocks and deliver only to explicitly eligible destinations.

An omp with the hub's add-on gets the text as a message (`give_to_omp`). Into any other terminal the hub types one short
line that names a file with the text (`type_line`): a long paste can open a question there, which takes the Enter that
should have sent it, and the text stays in the input for the next one to pile on.
"""

from concurrent.futures import Future
from contextlib import contextmanager, nullcontext
import hmac
from http.client import HTTPConnection, HTTPException, HTTPSConnection
import json
import os
from pathlib import Path
import re
from secrets import token_hex
import shutil
import signal
import subprocess
from tempfile import TemporaryFile
from threading import Lock, Thread
import time
from typing import NamedTuple
import unicodedata
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPHandler, HTTPRedirectHandler, HTTPSHandler, Request, build_opener

from hub_i18n import msg
from hub_update import off_screen
from catalog import HubError
from review_rounds import FOLDED, decision, note_label

AI_NAME = re.compile(r'(?<![\w-])(?:omp|claude|codex|gemini|aider|lead[ _-]+agent|agent)(?!\w)', re.I)
BLOCK_ID = re.compile(r'[A-Za-z0-9][A-Za-z0-9_-]{0,127}\Z')
SHELL_PROGRAMS = frozenset('bash cmd dash fish ksh nu powershell pwsh sh zsh'.split())
AI_PROGRAMS = frozenset('omp claude codex gemini aider'.split())
STATUS_LABELS = {'unreviewed': '미검토', 'approved': '승인', 'changes': '수정요청', 'hold': '보류'}
NEXT_STEPS = {'approved': '이대로 진행해 주세요.', 'hold': '나중에 다시 답합니다. 아직 진행하지 마세요.'}
# Seconds one check may take in all, however many questions it asks Tern. The page gives the whole request 10.
CHECK_LIMIT = 7
# A delivery is worth waiting for: this long to confirm its session, then for the paste and for Enter.
SEND_LIMIT = 20
# Where omp's add-on (static/omp/game-asset-hub.js) says how to reach a session: a file named after its Tern block.
OMP_SESSIONS = Path.home() / '.gameassethub' / 'omp'
MAX_NAMED_ANSWERS = 20
# Tern says this whatever its language. Only a socket that is not there, or refuses, means closed: a session daemon that
# is too busy to answer gets the same sentence with another reason.
TERN_CLOSED = re.compile(r'no Tern is running\b.*\(os error (?:2|3|61|111|10061)\)', re.S)
TERN_NO_BLOCK = re.compile(r'\bno block is called\b')
ATTACHMENT_LABELS = {'3d_sketch': '3D 스케치', 'image_markup': '그림 마크업', 'reference': '레퍼런스', 'photo': '사진'}


def text(value):
    return value if isinstance(value, str) else ''


def clean(value):
    # Keep readable lines but never paste terminal controls (including DEL and C1).
    return ''.join(c for c in text(value) if c == '\n' or unicodedata.category(c) != 'Cc')


def label(value):
    return ' '.join(clean(value).split())


def tern_executable():
    executable = None if off_screen() else shutil.which('tern')
    if executable and (os.name != 'nt' or Path(executable).suffix.lower() in ('.exe', '.com')):
        return executable
    return None


def start_windows_tree(command, **streams):
    """Start a command inside a job of its own. Returns it with two functions: end the whole job, and let go of it.

    The job also ends when this hub does, so nothing is pasted that no hub waits for any more.
    """
    import ctypes
    from ctypes import wintypes

    class BasicLimits(ctypes.Structure):
        _fields_ = [('process_time', ctypes.c_int64), ('job_time', ctypes.c_int64), ('flags', wintypes.DWORD),
                    ('least_memory', ctypes.c_size_t), ('most_memory', ctypes.c_size_t), ('processes', wintypes.DWORD),
                    ('affinity', ctypes.c_size_t), ('priority', wintypes.DWORD), ('scheduling', wintypes.DWORD)]

    class Limits(ctypes.Structure):
        _fields_ = [('basic', BasicLimits), ('transfers', ctypes.c_uint64 * 6), ('memory', ctypes.c_size_t * 4)]

    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.CreateJobObjectW.argtypes = ctypes.c_void_p, wintypes.LPCWSTR
    kernel.CreateJobObjectW.restype = wintypes.HANDLE
    kernel.SetInformationJobObject.argtypes = wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD
    kernel.AssignProcessToJobObject.argtypes = wintypes.HANDLE, wintypes.HANDLE
    kernel.TerminateJobObject.argtypes = wintypes.HANDLE, wintypes.UINT
    kernel.CloseHandle.argtypes = wintypes.HANDLE,
    resume = ctypes.WinDLL('ntdll').NtResumeProcess
    resume.argtypes = wintypes.HANDLE,

    def check(result):
        if not result:
            raise ctypes.WinError(ctypes.get_last_error())
        return result

    def limit(flags):
        limits = Limits(BasicLimits(flags=flags))
        return kernel.SetInformationJobObject(job, 9, ctypes.byref(limits), ctypes.sizeof(limits))

    def release():
        limit(0x800)
        kernel.CloseHandle(job)

    job = check(kernel.CreateJobObjectW(None, None))
    try:
        # JOB_OBJECT_LIMIT_BREAKAWAY_OK: what leaves the job on purpose, such as Tern's session daemon, is not ours to end.
        # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE: Windows closes the job when this process is gone.
        check(limit(0x800 | 0x2000))
        # CREATE_SUSPENDED: nothing it starts can be missing from the job.
        process = subprocess.Popen(command, creationflags=subprocess.CREATE_NO_WINDOW | 0x4, **streams)
        handle = int(process._handle)
        try:
            check(kernel.AssignProcessToJobObject(job, handle))
            if resume(handle):
                raise OSError('The command could not be started.')
        except OSError:
            process.kill()
            process.wait()
            raise
    except OSError:
        kernel.CloseHandle(job)
        raise
    return process, lambda: kernel.TerminateJobObject(job, 1), release


# Runs a command and waits for its own input to end, which it does when the hub is gone.
POSIX_TREE = '''exec 3<&0
"$@" </dev/null 3<&- &
child=$!
{ read line; kill -s KILL -- -$$; } <&3 &
watcher=$!
wait $child
code=$?
kill -s KILL $watcher
exit $code'''


def start_posix_tree(command, **streams):
    """`start_windows_tree` with a session of its own in place of the job."""
    alive, hold = os.pipe()
    try:
        process = subprocess.Popen(['/bin/sh', '-c', POSIX_TREE, 'sh', *command], start_new_session=True, **{**streams, 'stdin': alive})
    except OSError:
        os.close(hold)
        raise
    finally:
        os.close(alive)
    return process, lambda: os.killpg(process.pid, signal.SIGKILL), lambda: os.close(hold)


class OutcomeUnknown(Exception):
    """A delivery began, and nothing says whether it arrived."""

    def __init__(self, message):
        super().__init__(str(message))
        self.message = message


class LineLeft(OutcomeUnknown):
    """The line was typed into the terminal, and nothing says that its Enter was pressed."""


def tern_run(executable, *args, timeout, commit=nullcontext):
    """Run a short `tern` command. At its limit it ends together with everything it started. It is started inside `commit`."""
    start = start_windows_tree if os.name == 'nt' else start_posix_tree
    # Not pipes: a program that `tern` starts can hold a pipe open long after `tern` itself is gone.
    with TemporaryFile() as output, TemporaryFile() as errors:
        with commit():
            process, end_tree, release = start([executable, *args], stdin=subprocess.DEVNULL, stdout=output, stderr=errors)
        try:
            process.wait(timeout)
        except BaseException:
            end_tree()
            process.wait()
            raise
        finally:
            release()
        output.seek(0)
        errors.seek(0)
        return subprocess.CompletedProcess(process.args, process.returncode, output.read().decode('utf-8', 'replace'),
                                           errors.read().decode('utf-8', 'replace'))


def ask_tern(executable, *question, deadline):
    """(state, answer): 'answered' with the object Tern gives, or None with 'closed' or 'unanswered' (see Lookup)."""
    left = deadline - time.monotonic()
    if left <= 0:
        return 'unanswered', None
    try:
        result = tern_run(executable, *question, '--json', timeout=left)
        if result.returncode:
            return 'closed' if TERN_CLOSED.search(result.stderr) else 'unanswered', None
        answer = json.loads(result.stdout)
    except (OSError, ValueError, subprocess.SubprocessError):
        return 'unanswered', None
    return ('answered', answer) if isinstance(answer, dict) else ('unanswered', None)


def tern_blocks(document):
    def objects(value):
        return (item for item in value if isinstance(item, dict)) if isinstance(value, list) else ()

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
    """Every process as id -> (parent id, program), or None when Windows does not say."""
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
        return None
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


def shell_ai_programs(executable, shell_ids, deadline):
    """The AI program in each of these shell blocks (None: no AI). A block Tern gave no answer about is left out."""
    processes = windows_processes()
    if processes is None:
        return {}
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
        return dict.fromkeys(shell_ids)
    programs, waiting = {}, iter(shell_ids)

    def resolve():
        for block_id in waiting:
            _, answer = ask_tern(executable, 'process', block_id, deadline=deadline)
            if answer is not None and str(answer.get('pane')) == block_id:
                child = answer.get('child')
                pid = child.get('pid') if isinstance(child, dict) else None
                programs[block_id] = ancestors[pid][1] if type(pid) is int and pid in ancestors else None

    # Daemon threads: a hub that stops does not wait for Tern.
    workers = [Thread(target=resolve, daemon=True) for _ in range(min(4, len(shell_ids)))]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join()
    return programs


class Lookup(NamedTuple):
    """What Tern said: 'answered', 'missing' (not installed), 'closed' (not running) or 'unanswered' (failed, or too slow).

    `blocks` maps the id of each live block to (session, tab, block, program); the program is None when Tern did not
    say what runs in that shell.
    """
    state: str
    blocks: dict = {}


def look_up(limit, only_block=None):
    deadline = time.monotonic() + limit
    executable = tern_executable()
    if not executable:
        return Lookup('missing')
    state, document = ask_tern(executable, 'ls', deadline=deadline)
    if document is None:
        return Lookup(state)
    blocks = {}
    for session, tab, block in tern_blocks(document):
        raw_id = block.get('id')
        if (type(raw_id) not in (int, str) or not BLOCK_ID.fullmatch(block_id := str(raw_id))
                or block.get('live') is not True or only_block is not None and block_id != only_block):
            continue
        blocks[block_id] = (session, tab, block, text(block.get('program')))
    if os.name == 'nt':
        shells = tuple(sorted(block_id for block_id, (_, _, block, program) in blocks.items()
                              if program_name(program) in SHELL_PROGRAMS and block.get('carly') is not True))
        inside = shell_ai_programs(executable, shells, deadline) if shells else {}
        for block_id in shells:
            session, tab, block, program = blocks[block_id]
            blocks[block_id] = session, tab, block, (inside[block_id] or program) if block_id in inside else None
    return Lookup('answered', blocks)


def tern_targets(lookup, project_root=None, requester_id=None):
    targets = {}
    at_root = set()
    for block_id, (session, tab, block, found) in lookup.blocks.items():
        title, cwd = text(block.get('title')), text(block.get('cwd'))
        program = text(block.get('program')) if found is None else found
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
                                 recommended=False, can_send=can_send, unknown=found is None)
    ordered = sorted(targets.values(), key=lambda target: (-target['score'], target['id']))
    # Never automatically route a review outside its project, even when it is the only listed target.
    eligible = [target for target in ordered if target['can_send'] and target['score'] >= 150]
    requester = targets.get(requester_id)
    # Nor to another AI while Tern has not said whether the one that asked is still there.
    if eligible and not (requester and requester['unknown']):
        project = next((target for target in eligible if target['id'] in at_root), eligible[0])
        (requester if requester in eligible else project)['recommended'] = True
    return ordered


def omp_session(block_id):
    """An open connection to the omp in this Tern block and its password, or None without a running one that has the add-on.
    An omp that was killed leaves its file behind, and its port may be another program's by now. So it first has to show that
    it knows the password, and the answer goes over that same connection, never over a new one."""
    connection = None
    try:
        entry = json.loads((OMP_SESSIONS / f'{block_id}.json').read_text(encoding='utf-8'))
        token, challenge = entry['token'], token_hex(16)
        expected = hmac.new(token.encode('ascii'), challenge.encode('ascii'), 'sha256').hexdigest().encode('ascii')
        connection = HTTPConnection('127.0.0.1', entry['port'], timeout=5)
        connection.connect()
        connection.auto_open = 0
        connection.request('GET', f'/?{challenge}')
        if hmac.compare_digest(connection.getresponse().read(1000), expected) and connection.sock:
            connection.sock.settimeout(SEND_LIMIT)
            session, connection = (connection, token), None
            return session
    except (OSError, HTTPException, ValueError, KeyError, TypeError, AttributeError):
        pass
    finally:
        if connection:
            connection.close()
    return None


def give_to_omp(session, prompt, commit):
    (connection, token), started = session, False
    try:
        with commit():
            started = True
            connection.request('POST', '/', json.dumps({'text': prompt}, ensure_ascii=False).encode('utf-8'),
                               {'Content-Type': 'application/json; charset=utf-8', 'Authorization': f'Bearer {token}'})
        status = connection.getresponse().status
    except (OSError, HTTPException) as exc:
        if not started:
            raise HubError(502, msg('omp_did_not_take_the_answer')) from exc
        raise OutcomeUnknown(msg('could_not_confirm_omp_delivery')) from exc
    finally:
        connection.close()
    if 400 <= status < 500:
        raise HubError(502, msg('omp_did_not_take_the_answer'))
    if status != 204:
        raise OutcomeUnknown(msg('could_not_confirm_omp_delivery'))


def on_screen(block_id, names):
    """Whether the terminal shows one of these names, wherever its rows break. True too when Tern does not say."""
    try:
        seen = tern_run(tern_executable(), 'capture', block_id, '--surfaces', timeout=CHECK_LIMIT)
    except (OSError, subprocess.SubprocessError):
        return True
    shown = re.sub(r'[\s\u2500-\u259f|]+', '', seen.stdout)
    return bool(seen.returncode) or any(name in shown for name in names)


def type_line(block_id, line, commit):
    """Type the line and press Enter."""
    executable = tern_executable()
    if not executable:
        raise HubError(409, msg('tern_is_not_installed'))
    started = False

    @contextmanager
    def starting():
        nonlocal started
        with commit():
            yield
            started = True

    try:
        pasted = tern_run(executable, 'send', block_id, 'paste', line, timeout=SEND_LIMIT, commit=starting)
        if pasted.returncode:
            # Only these two say that nothing was typed. Any other failure, such as a session that did not answer in time,
            # can come after the text.
            if TERN_CLOSED.search(pasted.stderr):
                raise HubError(409, msg('tern_is_closed_not_sent'))
            if TERN_NO_BLOCK.search(pasted.stderr):
                raise HubError(502, msg('could_not_paste_the_prompt_into_tern'))
            raise OutcomeUnknown(msg('could_not_confirm_tern_delivery_check_the'))
    except (OSError, subprocess.SubprocessError) as exc:
        if not started:
            raise HubError(502, msg('could_not_paste_the_prompt_into_tern')) from exc
        raise OutcomeUnknown(msg('could_not_confirm_tern_delivery_check_the')) from exc
    time.sleep(.12)
    try:
        entered = tern_run(executable, 'send', block_id, 'keys', 'Enter', timeout=SEND_LIMIT)
    except (OSError, subprocess.SubprocessError) as exc:
        raise LineLeft(msg('could_not_confirm_tern_delivery_check_the')) from exc
    if entered.returncode:
        raise LineLeft(msg('check_the_tern_input_the_text_was'))


def memo(value):
    return clean(value).strip().replace('\n', '\n   ')


def question_lines(question, summary, choice, note, attachments):
    """The answer to a question, what the user said and picked first. It has to be enough for an AI that did not ask it,
    and never asks to be shown again."""
    picked, recommended = choice['picked'], choice['recommended']
    if choice['answer_kind'] != 'chosen':
        how = '추천 그대로, 적은 말 있음' if note else '추천 그대로, 적은 말 없음'
    elif choice.get('other_checked'):
        how = '이 중에 없다고 답함'
    elif not picked:
        how = '보기를 고르지 않고 글로 답함' if note else '보기를 고르지 않고 사진으로 답함'
    else:
        how = '추천과 같은 보기를 직접 고름' if set(picked) == set(recommended) else '추천과 다르게 직접 고름'
    yield f'결정: 정함 ({how}). ' + ('직접 쓴 글을 먼저 읽고 그에 맞춰 진행해 주세요.' if note else
                                '붙인 사진을 먼저 보고 그에 맞춰 진행해 주세요.' if attachments else
                                NEXT_STEPS['approved'] if picked else '이 보기들로는 진행하지 마세요.')
    if note:
        yield f'직접 쓴 글: {memo(note)}'
    chosen, others = [], []
    for option in choice['options']:
        selected = option['key'] in picked
        marks = ['선택' if selected else '미선택']
        if option['key'] in recommended:
            marks.append('추천 그대로' if choice.get('used_precheck') else '추천')
        (chosen if selected else others).append(f'{option["key"]} {memo(option["label"])} ({", ".join(marks)})')
    yield from chosen
    yield f'질문: {memo(choice["question"])}'
    yield f'물은 내용: {memo(summary)}'
    yield from others
    if group := question['group']:
        title = f'「{label(group["title"])}」 ' if group['title'] else ''
        yield f'함께 물은 질문: {title}{group["count"]}개 중 {group["index"]}번째'
    if question['asker']:
        yield f'물은 대화: {label(question["asker"])}'


def choice_lines(choice, status):
    """What was picked and said first."""
    if choice['options']:
        verdict = decision(status, choice)
        step = NEXT_STEPS.get(status) or ('고른 안을 바탕으로 적은 내용만 반영한 뒤 다시 보여 주세요.' if verdict.endswith('고치기')
                                         else '적은 내용을 반영한 뒤 다시 보여 주세요.')
        yield f'결정: {verdict}. {step}'
    notes = choice.get('option_notes', {})
    chosen, others = [], []
    for option in choice['options']:
        key = option['key']
        selected = key in choice['picked']
        verdict = '선택' if selected else '미선택'
        if key in choice['recommended']:
            verdict = '선택 (추천 그대로)' if selected and choice.get('used_precheck') else f'({verdict}, 추천)'
        else:
            verdict = f'({verdict})'
        note = memo(notes.get(key, ''))
        (chosen if selected or note else others).append(f'{key} {memo(option["label"])} {verdict}' + (f': {note}' if note else ''))
    yield from chosen
    if choice.get('other') or choice.get('other_checked'):
        details = memo(choice['other'])
        yield '기타 (선택)' + (f': {details}' if details else '')
    if choice.get('reason'):
        yield f'이유: {memo(choice["reason"])}'
    if choice.get('question'):
        yield f'질문: {memo(choice["question"])}'
    yield from others


def build_line(reviews, copy):
    """The one line typed into a terminal for a delivery. `copy` is the file with the whole text of these answers."""
    names = [label(review['choice']['question'] if review.get('question') else review['path'].rsplit('/', 1)[-1]) for review in reviews]
    shown = ', '.join(f'「{name if len(name) <= 40 else name[:40] + "…"}」' for name in names[:2])
    more = f' 외 {len(names) - 2}건' if len(names) > 2 else ''
    return f'[GameAssetHub] 사용자의 답 {len(names)}건: {shown}{more}. 이 파일을 끝까지 읽고 그에 맞춰 진행해 주세요: `{copy}`'


def build_prompt(reviews, *, remaining_inbox=0, remaining_questions=0, unconfirmed=()):
    if not reviews:
        return ''
    questions = sum(bool(review.get('question')) for review in reviews)
    counts, intro = [], []
    if pictures := len(reviews) - questions:
        counts.append(f'리뷰 {pictures}건')
        intro.append('아래 에셋 리뷰를 확인하고 요청 사항을 검토해 주세요.')
    if questions:
        counts.append(f'질문의 답 {questions}건')
        intro.append('AI가 허브에 올린 질문에 사용자가 답했습니다. 이 대화에서 묻지 않았더라도 아래 글을 읽고 이어서 진행해 주세요.')
    lines = [f'# GameAssetHub {", ".join(counts)}', *intro]
    for index, review in enumerate(reviews, 1):
        question = review.get('question')
        note = memo(review['note'])
        if question:
            lines.extend(('', f'{index}. {label(review["choice"]["question"])} · {label(question["category"])}'))
        else:
            path = clean(review['path']).replace('\n', ' ')
            lines.extend(('', f'{index}. {path} · {STATUS_LABELS[review["status"]]}'))
        if info := review.get('round_state'):
            revision = (' (고친 답변, 같은 판)' if info['state'] == 'corrected' else
                        ' (다시 보낸 답변. 이미 받았으면 확인만 남겨 주세요)' if info['state'] in FOLDED else '')
            lines.append(f'   판 {info["round"]}{revision} · {"질문 이름" if question else "에셋 ID"}: {clean(review["asset_id"])}')
            lines.append(f'   답변 버전: {info["answered_at"] or "(기록 없음)"}'
                         + (f' · 전달 번호: {review["delivery"]}' if 'delivery' in review else ''))
        if question:
            lines.extend(f'   {line}' for line in question_lines(question, review['request_summary'], review['choice'], review['note'],
                                                                 review['attachments']))
        else:
            if note:
                lines.append(f'   {note_label(review["status"])}: {note}')
            if choice := review.get('choice'):
                lines.extend(f'   {line}' for line in choice_lines(choice, review['status']))
        for idx, item in enumerate(review['attachments'], 1):
            attachment_note = label(item.get('note'))
            ref = item.get('ref') or f'#{idx}'
            lines.append(f'   - [{ref}] {ATTACHMENT_LABELS[item["kind"]]}: {clean(item["absolute_path"])}'
                         + (f' ({attachment_note})' if attachment_note else ''))
    if remaining_inbox:
        lines.extend(('', f'※ 검토 대기함에 아직 미확인 에셋 {remaining_inbox}건이 남아 있습니다. 위 검토 완료 항목만 먼저 반영해 주세요.'))
    if remaining_questions:
        lines.extend(('', f'※ 함께 물은 질문 가운데 {remaining_questions}개는 아직 답을 기다립니다. 위의 답만 먼저 반영해 주세요.'))
    if unconfirmed:
        lines.extend(('', f'※ 먼저 보냈지만 받았다는 확인이 없는 답변 {len(unconfirmed)}건이 있습니다. '
                          '이 세션이 맡은 것이면 `get_asset_review`로 읽고 똑같이 확인해 주세요.'))
        for answer in unconfirmed[:MAX_NAMED_ANSWERS]:
            sent_to = label(answer['target'].get('label'))
            lines.append(f'   - 에셋 ID: {label(answer["asset_id"])} · 판 {answer["round"]} · 답변 버전: {answer["answer_version"]}'
                         f' · 전달 번호: {answer["delivery"]}' + (f' · 보낸 곳: {sent_to}' if sent_to else ''))
        if len(unconfirmed) > MAX_NAMED_ANSWERS:
            lines.append('   - 나머지는 `list_pending_reviews`의 `unconfirmed_answers`에 있습니다.')
    name = '에셋 ID(질문이면 질문 이름)' if questions else '에셋 ID'
    lines.extend(('', f'`game-asset-hub` MCP의 `acknowledge_review`로 {name}, 판 번호, 답변 버전을 넘겨 주세요.',
                  '전달 번호는 `delivery`로 함께 넘겨 주세요.' if any('delivery' in review for review in reviews) else
                  '손으로 복사한 글이라 전달 번호는 없어도 됩니다.',
                  '받으면 `received`로 진행 상황을, 마치면 `handled`로 결과를 한국어 한 줄로 남겨 주세요.'))
    return '\n'.join(lines)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def post_to_webhook(url, prompt, commit):
    started = False

    class Post:
        """Everything that can still fail harmlessly comes first: the name, the proxy, the connection and its certificate."""

        def request(self, *args, **kwargs):
            nonlocal started
            self.connect()
            with commit():
                started = True
                super().request(*args, **kwargs)

    plain, secure = (type('Connection', (Post, connection), {}) for connection in (HTTPConnection, HTTPSConnection))

    class Plain(HTTPHandler):
        def http_open(self, req):
            return self.do_open(plain, req)

    class Secure(HTTPSHandler):
        def https_open(self, req):
            return self.do_open(secure, req, context=self._context)

    request = Request(url, json.dumps({'text': prompt}, ensure_ascii=False).encode('utf-8'),
                      {'Content-Type': 'application/json; charset=utf-8'})
    try:
        # Any answer but a success is raised here, a redirect too.
        build_opener(NoRedirect(), Plain(), Secure()).open(request, timeout=3).close()
    except HTTPError as exc:
        exc.close()
        if 400 <= exc.code < 500:
            raise HubError(502, msg('the_ai_webhook_refused', p1=exc.code)) from exc
        raise OutcomeUnknown(msg('could_not_confirm_webhook_delivery')) from exc
    except (OSError, HTTPException) as exc:
        if not started:
            raise HubError(502, msg('could_not_reach_the_ai_webhook')) from exc
        raise OutcomeUnknown(msg('could_not_confirm_webhook_delivery')) from exc


class AIBridge:
    def __init__(self, root, custom=None):
        self.root = root
        self.lock = Lock()
        self.looking = None
        self.turn = Lock()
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

    def ask(self, limit, only_block=None):
        """Ask Tern anew. It gets one lookup at a time, and waiting for the turn is part of the limit."""
        deadline = time.monotonic() + limit
        if not self.turn.acquire(timeout=limit):
            return Lookup('unanswered')
        try:
            return look_up(deadline - time.monotonic(), only_block)
        finally:
            self.turn.release()

    def look(self):
        """Checks that overlap share one lookup, and none waits longer than a check may take."""
        with self.lock:
            shared = self.looking
            if shared is None:
                shared = self.looking = Future()
                Thread(target=self.finish_look, args=(shared,), daemon=True).start()
        try:
            return shared.result(CHECK_LIMIT + 1)
        except TimeoutError:
            return Lookup('unanswered')

    def finish_look(self, shared):
        lookup = Lookup('unanswered')
        try:
            lookup = self.ask(CHECK_LIMIT)
        finally:
            with self.lock:
                self.looking = None
            shared.set_result(lookup)

    def webhook_target(self):
        return dict(id='webhook', provider='webhook', label=self.webhook[1], session='', tab='', program='', cwd='',
                    score=0, recommended=False, can_send=True, unknown=False)

    def targets(self, requester_id=None):
        """How Tern answered (see Lookup), and where a review could go."""
        lookup = self.look()
        targets = tern_targets(lookup, self.root, requester_id)
        if self.webhook:
            targets.append(self.webhook_target())
        return lookup.state, targets

    def confirm(self, target_id=None, requester_id=None, *, gone='the_selected_tern_ai_session_is_disconnected'):
        """The destination, asked for again right before a delivery. Without an id, the recommended one or None.
        `gone` is what the user hears when it is not there any more."""
        if target_id == 'webhook' and self.webhook:
            return self.webhook_target()
        # A check that began before the user pressed Send says nothing about now, so this never joins one.
        lookup = self.ask(SEND_LIMIT, target_id)
        targets = tern_targets(lookup, self.root, requester_id)
        target = next((target for target in targets if target['recommended' if target_id is None else 'can_send']), None)
        if target:
            return target
        if lookup.state == 'closed':
            raise HubError(409, msg('tern_is_closed_not_sent'))
        if lookup.state == 'unanswered' or any(target['unknown'] for target in targets):
            raise HubError(504, msg('tern_did_not_answer_not_sent'))
        if target_id is None:
            return None
        raise HubError(409, msg('tern_is_not_installed' if lookup.state == 'missing' else gone))

    @staticmethod
    def omp_session(target):
        return omp_session(target['id']) if target['provider'] == 'tern' else None

    @staticmethod
    def on_screen(target, names):
        return on_screen(target['id'], names)

    def send(self, target, prompt, commit, *, session=None):
        """Deliver to a destination from `confirm`: to the omp `session` in it, or as the one line `prompt` in a terminal.
        The step that cannot be called back is made inside `commit()`, once everything else is ready. What `commit()`
        raises ends the delivery before that step.

        A HubError means that nothing was delivered, OutcomeUnknown that nobody knows.
        """
        if session:
            give_to_omp(session, prompt, commit)
        elif target['provider'] == 'tern':
            type_line(target['id'], prompt, commit)
        else:
            post_to_webhook(self.webhook[0], prompt, commit)
