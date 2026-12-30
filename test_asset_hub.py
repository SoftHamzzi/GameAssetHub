"""Focused headless tests. Real-project access is read-only."""

from ast import FunctionDef, literal_eval, parse, walk
from base64 import b64decode, b64encode
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager, nullcontext
from datetime import datetime, timedelta, timezone
import gzip
from hashlib import file_digest, sha256
import hmac
from html.parser import HTMLParser
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
import json
import os
from pathlib import Path, PurePosixPath
from queue import Queue
import re
import shutil
import socket
import sqlite3
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory, gettempdir
from textwrap import dedent
import time
from types import SimpleNamespace
from threading import Barrier, Event, Thread, Timer
import unittest
from unittest.mock import ANY, Mock, patch
from urllib.error import HTTPError
from urllib.parse import quote, urlencode, urlsplit
import warnings
import wave
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo
import zlib

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
# People work on the PC while the tests run. Every hub started from here on opens nothing on its screen and reaches no Tern.
os.environ['ASSETHUB_NO_SCREEN'] = '1'
WINDOWED = {'explorer', 'notepad', 'xdg-open', 'open', 'tern', 'msedge', 'chrome'}


def refuse_windows(event, args):
    """Stops what would still open something on the screen without asking the hub's `show_on_screen`."""
    if event == 'subprocess.Popen':
        command = args[1] if isinstance(args[1], str) else subprocess.list2cmdline(map(os.fsdecode, args[1]))
        program = PurePosixPath(re.match(r'"([^"]*)"|\S*', command)[0].strip('"').replace('\\', '/')).stem.lower()
        if program not in WINDOWED and (program != 'blender' or '--background' in command):
            return
    elif event not in ('webbrowser.open', 'os.startfile', 'os.startfile/2'):
        return
    raise AssertionError(f'A test tried to open something on the screen: {event} {args[:2]}')


sys.addaudithook(refuse_windows)


def headless_edge(case, **options):
    """Edge for a class of page tests. It has no window, also when PWDEBUG asks Playwright for one."""
    from playwright.sync_api import sync_playwright

    playwright = sync_playwright().start()
    case.addClassCleanup(playwright.stop)
    case.browser = playwright.chromium.launch(channel='msedge', headless=True, **options)
    case.addClassCleanup(case.browser.close)
from ai_bridge import AIBridge, Lookup, OutcomeUnknown, build_prompt, look_up, tern_executable, tern_run, tern_targets  # noqa: E402
import ai_bridge  # noqa: E402
from batch_tools import open_record  # noqa: E402
from catalog import FILE_KINDS, IMAGE_SOURCES, Catalog, HubError, Paths, read_json  # noqa: E402
from hub_config import project_identity  # noqa: E402
from hub_i18n import LOCALES, msg  # noqa: E402
from language_packs import MAX_BYTES as MAX_LANGUAGE_BYTES, plugin_manifest, source_catalog  # noqa: E402
import hub_update as update  # noqa: E402
import server as server_module  # noqa: E402
from index_cache import CACHE_FILE, MISS, SCHEMA_VERSION  # noqa: E402
from review_rounds import overdue_answers, review_result, round_state  # noqa: E402
from server import (APP_PATH, AnswersChanged, MAX_IMAGE, MAX_TEXT, REVIEW_FILE, SETTINGS_FILE, TASTE_LOG,  # noqa: E402
                    blender_executable, create_server, valid_png)
from thumbnails import BLEND_THUMB_RENDERER, MAX_THUMB, extract_blend_preview, preview_png, thumb_key  # noqa: E402

# Nor does a test find the omp somebody is working with: the block names here can be real ones.
ai_bridge.OMP_SESSIONS = HERE / 'no-omp-sessions'

ART = 'Project/SourceArt'
AUDIO = 'Project/SourceAudio'
QA = 'Project/Scripts/QA'
CONTENT = 'Project/Content'
STATE = 'Project/Saved/AssetHub'
STORE = f'{STATE}/{REVIEW_FILE}'
LEGACY_STORE = f'{ART}/_AssetHub/reviews.json'
MARKUPS = f'{STATE}/markups'
CACHE_PATH = Path(STATE) / 'thumbs'
# What a choice suggests while no result was pressed, the same for the store and for the form:
# picked, option notes, other checked, the free text, result.
RESULT_OPTIONS = [dict(key='A', label='A'), dict(key='B', label='B'), dict(key='none', label='None'),
                  dict(key='redo', label='Redo', result='changes'), dict(key='R', label='R', result='approved')]
RESULT_CASES = [
    ([], {}, False, '', None), ([], {}, False, 'fix this #1', None),
    (['A'], {}, False, '', 'approved'), (['A', 'B'], {}, False, '', 'approved'),
    (['A'], {}, False, 'fix this #1', 'approved'), (['R'], {}, False, '', 'approved'),
    (['none'], {}, False, '', 'changes'), (['redo'], {}, False, 'why', 'changes'),
    (['A', 'redo'], {}, False, '', 'changes'), ([], {}, True, '', 'changes'), (['A'], {}, True, '', 'changes'),
    (['A'], {'A': 'fix'}, False, '', 'changes'), (['A'], {'A': ' '}, False, '', 'approved'),
    (['A'], {'B': 'remark'}, False, '', 'approved'), ([], {'B': 'remark'}, False, '', None),
]
FIXTURE_CONFIG = dict(source_art=ART, source_audio=AUDIO, art_docs='DOCS/art', qa=QA, content=CONTENT,
                      state_dir=STATE, title='Project Asset Hub')
ALPHA = f'{ART}/Props/Alpha'
BETA = f'{ART}/Props/Beta'


def fixture(root, path, data=b'asset'):
    file = root / path
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_bytes(json.dumps(data, ensure_ascii=False).encode() if isinstance(data, dict) else data)
    return file


def workflow_bash():
    if os.name != 'nt':
        return shutil.which('bash')
    # PATH may find the WSL launcher first; use the shell that ships with Git.
    git = shutil.which('git')
    for folder in Path(git).resolve().parents if git else ():
        if (folder / 'bin/bash.exe').is_file() and (folder / 'cmd/git.exe').is_file():
            return str(folder / 'bin/bash.exe')
    return None


class HubUpdates(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.home = self.root / 'install'
        fixture(self.home, 'VERSION', b'1.2.9\n')
        fixture(self.home, update.RELEASE_MARKER, b'zip\n')
        self.state = self.root / 'state'
        self.offer = {'tag': 'v1.2.10', 'notes': '업데이트 창'}
        self.release = {'tag_name': self.offer['tag'], 'body': self.offer['notes'], 'draft': False,
                        'prerelease': False, 'assets': [
                            {'name': name, 'browser_download_url': update.asset_url(self.offer['tag'], name)}
                            for name in (update.ARCHIVE, update.CHECKSUM)]}

    def test_a_restart_waits_for_its_port_and_a_first_start_does_not(self):
        # BUG: Windows still kept the port for a connection of the old hub, and the new one gave up at once.
        class Started(Exception):
            pass

        def busy(port):
            with socket.socket() as probe:
                update.take_alone(probe)
                try:
                    probe.bind(('127.0.0.1', port))
                except OSError:
                    return True
                return False

        for case, limit, still_busy in (('restart', 60, False), ('restart past the limit', .3, True), ('first start', 60, True)):
            with self.subTest(case), socket.socket() as holder:
                update.take_alone(holder)
                holder.bind(('127.0.0.1', 0))
                holder.listen()
                port, seen = holder.getsockname()[1], []

                def launch(*args, **options):
                    seen.append(busy(port))
                    raise Started

                ending = Timer(1.5, holder.close)
                self.addCleanup(ending.cancel)
                ending.start()
                with patch('hub_update.PORT_LIMIT', limit, create=True), patch('hub_update.subprocess.Popen', side_effect=launch), \
                        self.assertRaises(Started):
                    update.start_worker(self.home, [], self.root, None if case == 'first start' else port, False)
                ending.cancel()
                self.assertEqual(seen, [still_busy])

    def test_import_probe_does_not_inherit_stdin(self):
        with patch.object(update.subprocess, 'run', return_value=SimpleNamespace(returncode=0)) as run:
            update.import_probe(self.home)
        self.assertEqual(run.call_args.kwargs['stdin'], subprocess.DEVNULL)

    def test_stable_release_cache_backoff_and_offline_retry(self):
        calls = []
        responses = iter([
            (json.dumps(self.release).encode(), {'ETag': 'W/"9"'}),
            HTTPError(update.LATEST, 304, '', {}, None),
            HTTPError(update.LATEST, 403, '', {'Retry-After': '1800', 'X-RateLimit-Reset': '100000'}, None),
            OSError('offline'),
            HTTPError(update.LATEST, 404, '', {}, None),
        ])

        def reader(url, limit, *, etag):
            calls.append((url, etag))
            result = next(responses)
            if isinstance(result, Exception):
                raise result
            return result

        now = 100
        state = update.UpdateState(self.state, self.home, reader, lambda: now)
        state.check()
        self.assertEqual(state.offer(), self.offer)
        state = update.UpdateState(self.state, self.home, reader, lambda: now)
        state.check()
        self.assertEqual(calls, [(update.LATEST, None)])
        now = 100 + update.CHECK_INTERVAL
        state.check()
        self.assertEqual(calls[-1], (update.LATEST, 'W/"9"'))
        self.assertEqual(state.offer(), self.offer)
        now += update.CHECK_INTERVAL
        state.check()
        now = 99999
        state.check()
        self.assertEqual(len(calls), 3)
        now = 100000
        state.check()
        self.assertEqual(state.offer(), self.offer)
        now += update.RETRY_INTERVAL
        state.check()
        self.assertIsNone(state.offer())
        for bad in ({'draft': True}, {'prerelease': True}, {'tag_name': 'v1.2.10-beta'}):
            self.assertIsNone(update.parse_release({**self.release, **bad}))
        for unusable in ([], [self.release['assets'][0]], [self.release['assets'][0],
                         {'name': update.CHECKSUM, 'browser_download_url': 'https://other.invalid/asset'}]):
            self.assertTrue(update.parse_release({**self.release, 'assets': unusable})['incomplete'])
        self.assertFalse(update.newer(self.offer, '1.2.11'))

    def test_release_without_download_files_is_explained_until_they_arrive(self):
        documents = iter([{**self.release, 'assets': []}, self.release])
        now = 100
        state = update.UpdateState(self.state, self.home,
                                   lambda *args, **kwargs: (json.dumps(next(documents)).encode(), {}), lambda: now)
        worker = update.UpdateWorker(state, self.fail)
        state.check()
        status = worker.status()
        self.assertIsNone(status['update'])
        self.assertEqual(status['error'], msg('the_newer_release_has_no_download_files', p1='v1.2.10'))
        with self.assertRaises(update.UpdateError):
            worker.request()
        now += update.CHECK_INTERVAL
        state.check()
        status = worker.status()
        self.assertEqual((status['update'], status['error']), (self.offer, ''))

    def test_automatic_update_reports_a_release_it_cannot_verify(self):
        archive = self.root / 'bad.zip'
        digest = self.make_zip(archive, 'unexpected.py')

        def reader(url, limit, *, etag=None, output=None):
            if url == update.LATEST:
                return json.dumps(self.release).encode(), {}
            if output is None:
                return digest, {}
            shutil.copyfile(archive, output)
            return None, {}

        class Stop(Exception):
            pass

        def stop_after_one_check(timeout):
            raise Stop

        worker = update.UpdateWorker(update.UpdateState(self.state, self.home, reader), self.fail)
        worker.recheck = SimpleNamespace(clear=lambda: None, wait=stop_after_one_check)
        worker.installing = True  # Skip the install loop; only the check loop is under test.
        with patch.object(update, 'Thread') as thread:
            worker.run()
        with patch('sys.stderr'), self.assertRaises(Stop):
            thread.call_args.kwargs['target']()
        self.assertEqual(worker.status()['error']['id'], 'could_not_update')

    def test_release_package_is_accepted_by_installed_1_2_hubs(self):
        # Frozen from v1.2.0 hub_update.py. Installed copies keep these rules, so never edit them here.
        required = {
            '.assethub-release', 'VERSION', 'server.py', 'hub_update.py', 'mcp_server.py', 'catalog.py',
            'hub_config.py', 'batch_tools.py', 'ai_bridge.py', 'image_headers.py', 'thumbnails.py',
            'review_rounds.py', 'index_cache.py', 'language_packs.py', 'hub_i18n.py', 'launch_hub.bat',
            'hub_config.example.json', 'README.md', 'README.ko.md', 'LICENSE', 'CHANGELOG.md', 'static/index.html',
            'static/daylight-interior.hdr', 'static/i18n.js', 'static/locales/ko.json', 'static/locales/en.json',
            'static/locales/ja.json', 'static/locales/zh.json'}
        suffixes = {'.js', '.css', '.html', '.md', '.txt', '.json', '.svg', '.woff2'}
        out = self.root / 'dist'
        update.package_release(HERE, 'v' + update.version(HERE), out)
        with ZipFile(out / update.ARCHIVE) as package:
            names = set(package.namelist())
        self.assertEqual(required - names, set())
        self.assertEqual({name for name in names - required
                          if not (name.startswith('static/') and PurePosixPath(name).suffix in suffixes)}, set())

    @unittest.skipUnless(workflow_bash(), 'Running the release workflow step needs bash')
    def test_publish_step_completes_an_existing_release_without_exposing_missing_files(self):
        workflow = (HERE / '.github/workflows/release.yml').read_text(encoding='utf-8')
        step = dedent(workflow.split('        run: |\n')[-1])
        fake = fixture(self.root, 'fake_gh.py', dedent('''
            import json, pathlib, sys
            _, command, tag, *args = sys.argv[1:]
            store = pathlib.Path('release.json')
            release = json.loads(store.read_text()) if store.exists() else None
            if release is None and command != 'create':
                sys.exit('release not found')
            files = [pathlib.Path(arg).name for arg in args if arg.endswith(('.zip', '.sha256'))]
            if command == 'create':
                if release and not release['draft']:
                    sys.exit('a release with the same tag name already exists: ' + tag)
                release = {'draft': False, 'files': files}
            elif command == 'upload':
                release['files'] = sorted({*release['files'], *files})
            elif command == 'edit':
                release['draft'] = True if '--draft' in args else False if '--draft=false' in args else release['draft']
            if command != 'view':
                store.write_text(json.dumps(release))
                with open('history.jsonl', 'a') as history:
                    history.write(json.dumps(release) + '\\n')
        ''').encode())
        env = {**os.environ, 'GITHUB_REF_NAME': 'v1.2.10', 'FAKE_PYTHON': sys.executable, 'FAKE_GH': str(fake)}
        complete = ['GameAssetHub.zip', 'GameAssetHub.zip.sha256']
        for label, existing in (('none', None), ('published without files', {'draft': False, 'files': []}),
                                ('draft', {'draft': True, 'files': []}),
                                ('rerun', {'draft': False, 'files': complete})):
            with self.subTest(release=label):
                work = self.root / label
                work.mkdir()
                if existing:
                    fixture(work, 'release.json', existing)
                result = subprocess.run(
                    [workflow_bash(), '--noprofile', '--norc', '-eo', 'pipefail', '-c',
                     'gh() { "$FAKE_PYTHON" "$FAKE_GH" "$@"; }\n' + step],
                    cwd=work, env=env, capture_output=True, timeout=30)
                self.assertEqual(result.returncode, 0, result.stderr.decode('utf-8', errors='replace'))
                self.assertEqual(json.loads((work / 'release.json').read_text()), {'draft': False, 'files': complete})
                for line in (work / 'history.jsonl').read_text().splitlines():
                    state = json.loads(line)
                    self.assertTrue(state['draft'] or state['files'] == complete, state)

    def make_zip(self, path, extra=None):
        with ZipFile(path, 'w') as archive:
            for file in update.CORE:
                archive.writestr(file, b'1.2.10\n' if file == 'VERSION' else b'program')
            archive.writestr(update.RELEASE_MARKER, 'zip\n')
            if extra is not None:
                archive.writestr(extra, b'invalid')
        with path.open('rb') as handle:
            return file_digest(handle, 'sha256').hexdigest().encode()

    def test_verified_zip_replaces_only_program_files_and_rolls_back_on_failure(self):
        archive = self.root / update.ARCHIVE
        checksum = self.make_zip(archive)
        for index, invalid in enumerate(('../escape.py', 'hub_config.json', 'static/APP.js:stream', 'version',
                                         'static/CON.js')):
            candidate = self.root / f'invalid-{index}.zip'
            with self.assertRaises(update.UpdateError):
                update.verify_archive(candidate, self.make_zip(candidate, invalid), self.offer, self.root / 'unused')
        with self.assertRaisesRegex(update.UpdateError, 'SHA-256'):
            update.verify_archive(archive, b'0' * 64, self.offer, self.root / 'unused')
        staged = self.root / 'stage'
        names = update.verify_archive(archive, checksum, self.offer, staged)
        config = fixture(self.home, 'hub_config.json', b'local setting')
        review = fixture(self.home, '.assethub/reviews.json', b'review')
        program = fixture(self.home, 'server.py', b'prior program')
        with self.assertRaisesRegex(RuntimeError, 'startup failed'):
            with update.zip_install(self.home, staged, names, self.root / 'backup', [config, review.parent]):
                self.assertEqual(program.read_bytes(), b'program')
                raise RuntimeError('startup failed')
        self.assertEqual(program.read_bytes(), b'prior program')
        self.assertEqual(update.version(self.home), '1.2.9')
        self.assertFalse((self.home / 'mcp_server.py').exists())
        with update.zip_install(self.home, staged, names, self.root / 'backup', [config, review.parent]):
            self.assertEqual(update.version(self.home), '1.2.10')
        self.assertEqual((config.read_bytes(), review.read_bytes()), (b'local setting', b'review'))

    def test_restart_waits_for_all_open_editors_and_in_flight_writes(self):
        now = 0
        state = update.UpdateState(self.state, self.home)
        state.save(release=self.offer)
        calls = []
        worker = update.UpdateWorker(state, calls.append, clock=lambda: now)
        self.assertFalse(worker.automatic(False)['auto'])
        self.assertFalse(update.UpdateState(self.state, self.home).data['auto'])
        editor, other = {'tab': 'a' * 36}, {'tab': 'b' * 36}
        worker.heartbeat(dict(**editor, dirty=True))
        worker.heartbeat(dict(**other, dirty=False))
        ack = worker.request()['prepare']
        now = 4
        worker.heartbeat(dict(**other, dirty=False, ack=ack))
        worker.step()
        self.assertFalse(calls)
        worker.heartbeat(dict(**editor, dirty=False, ack=ack))
        with worker.writing():
            worker.step()
            self.assertFalse(calls)
        worker.step()
        self.assertEqual(calls, [self.offer])
        with self.assertRaises(update.UpdateError):
            with worker.writing():
                self.fail('a review write cannot start during replacement')

    def test_open_installations_exclude_replacement_from_another_supervisor(self):
        script = ('import sys; from pathlib import Path; from hub_update import install_lease; '
                  'exec("with install_lease(Path(sys.argv[1])):\\n print(1, flush=True)\\n sys.stdin.read()")')
        proc = subprocess.Popen([sys.executable, '-B', '-c', script, str(self.home)], cwd=HERE,
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        with proc:
            try:
                ready = Queue()
                Thread(target=lambda: ready.put(proc.stdout.readline()), daemon=True).start()
                self.assertEqual(ready.get(timeout=5).strip(), b'1')
                with update.install_lease(self.home) as replacing:
                    with self.assertRaisesRegex(update.UpdateError, '다른 허브'):
                        with replacing():
                            self.fail('another supervisor is using the program files')
                    proc.stdin.close()
                    self.assertEqual(proc.wait(4), 0)
                    with replacing():
                        self.assertTrue((self.home / 'VERSION').is_file())
            finally:
                if proc.poll() is None:
                    proc.terminate()
                    proc.wait(4)

    def test_git_fast_forward_and_refusals_in_temp_repositories(self):
        if shutil.which('git') is None:
            self.skipTest('Git fixture requires git')
        remote = self.root / 'remote'
        remote.mkdir()

        def git(path, *args):
            return update.git(path, *args).stdout.strip()

        def commit(path, number):
            fixture(path, 'VERSION', (number + '\n').encode())
            git(path, 'add', 'VERSION')
            git(path, '-c', 'user.name=Hub test', '-c', 'user.email=hub@example.invalid', 'commit', '-qm', number)
            return git(path, 'rev-parse', 'HEAD')

        git(remote, 'init', '-q', '-b', 'main')
        base = commit(remote, '1.2.9')
        clone, diverged = self.root / 'clone', self.root / 'diverged'
        git(self.root, 'clone', '-q', str(remote), str(clone))
        git(self.root, 'clone', '-q', str(remote), str(diverged))
        diverged_head = commit(diverged, '1.2.8')
        target = commit(remote, '1.2.10')
        git(remote, '-c', 'user.name=Hub test', '-c', 'user.email=hub@example.invalid', 'tag', '-a', 'v1.2.10', '-m', 'release')
        with self.assertRaisesRegex(update.UpdateError, '공식'):
            update.install_source(clone)
        workspace = self.root / 'workspace'
        workspace.mkdir()
        with patch.object(update, 'official_remote', side_effect=lambda url: Path(url).resolve() == remote):
            self.assertEqual(update.install_source(clone), ('git', 'origin'))
            changed = fixture(clone, 'local.md')
            with self.assertRaisesRegex(update.UpdateError, '로컬 변경'):
                update.install_source(clone)
            changed.unlink()
            original = (clone / 'VERSION').read_bytes()
            with self.assertRaisesRegex(update.UpdateError, '로컬 변경'):
                fixture(clone, 'VERSION', b'edited\n')
                update.install_source(clone)
            fixture(clone, 'VERSION', original)
            git(clone, 'update-ref', '--no-deref', 'HEAD', base)
            with self.assertRaisesRegex(update.UpdateError, '브랜치'):
                update.install_source(clone)
            git(clone, 'symbolic-ref', 'HEAD', 'refs/heads/main')
            embedded = clone / 'vendor'
            embedded.mkdir()
            with self.assertRaisesRegex(update.UpdateError, '다른 저장소'):
                update.install_source(embedded)
            with patch.object(update.subprocess, 'run', side_effect=FileNotFoundError):
                with self.assertRaisesRegex(update.UpdateError, 'Git을 설치'):
                    update.install_source(clone)
            validated = []
            def validate(candidate):
                validated.append(update.version(candidate))
            with self.assertRaisesRegex(update.UpdateError, '기록이 다릅니다'):
                update.git_fast_forward(diverged, 'v1.2.10', 'origin', workspace, [], validate)
            self.assertEqual(git(diverged, 'rev-parse', 'HEAD'), diverged_head)
            state = update.UpdateState(workspace / 'state', home=clone)
            release = dict(tag='v1.2.10')
            state.cache_git(release)
            self.assertEqual(state.cached_git(release, 'origin'), target)
            self.assertIsNone(state.cached_git(release, 'other'))
            remote.rename(workspace / 'unavailable')
            prior = update.git_fast_forward(clone, 'v1.2.10', 'origin', workspace, [], validate, state.cached_git(release, 'origin'))
            self.assertEqual(validated, ['1.2.10'])
            self.assertEqual(git(clone, 'rev-parse', 'HEAD'), target)
            self.assertEqual(git(clone, 'rev-list', '--parents', '-n1', 'HEAD'), f'{target} {base}')
            self.assertEqual(update.version(prior), '1.2.9')
            self.assertEqual(update.version(clone), '1.2.10')


class HTTPFixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.root = Path(temp.name).resolve()
        cls.server = create_server(cls.root, 0, FIXTURE_CONFIG)
        cls.addClassCleanup(cls.server.server_close)
        cls.thread = Thread(target=cls.server.serve_forever, kwargs={'poll_interval': .05}, daemon=True)
        cls.thread.start()
        cls.addClassCleanup(cls.thread.join, 1)
        cls.addClassCleanup(cls.server.shutdown)

    def request(self, path, method='GET', body=None, headers=None, expected=200):
        # Only ends a test whose hub hangs. The hub itself gives Blender 30 seconds, and Tailscale 10 for each question.
        connection = HTTPConnection('127.0.0.1', self.server.server_port, timeout=60)
        options = dict(headers or {})
        if method == 'POST' and 'X-Asset-Hub' not in options:
            options['X-Asset-Hub'] = '1'
        if isinstance(body, dict):
            options['Content-Type'] = 'application/json'
            body = json.dumps(body).encode()
        try:
            connection.request(method, path, body=body, headers=options)
            with connection.getresponse() as response:
                data = response.read()
                self.assertEqual(response.status, expected, data)
                if response.getheader('Content-Type', '').startswith('application/json') and data:
                    data = json.loads(data)
                return data, response.headers
        finally:
            connection.close()

    def get(self, endpoint, **query):
        return self.request(endpoint + ('?' + urlencode(query) if query else ''))[0]

    def post_review(self, body, headers=None, expected=200):
        """An answer as a page of this hub's project saves it."""
        return self.request('/api/review', 'POST', {'project': self.server.hub.identity, **body}, headers, expected)

    def clear_reviews(self):
        # The hub can still be reading the store for the page of the test before, and Windows deletes no open file.
        with self.server.hub.review_transaction():
            (self.root / STORE).unlink(missing_ok=True)


class FixtureAPI(HTTPFixture):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        for path, data in (
            (f'{ALPHA}/Concept/Source.png', b'concept'), (f'{ALPHA}/Renders/Final.png', b'render'),
            (f'{ALPHA}/Textures/T_Alpha.png', b'texture'), (f'{ALPHA}/Work/Alpha.blend', b'blend'),
            (f'{ALPHA}/Export/SM_Alpha.fbx', b'0123456789'), (f'{BETA}/Beta.glb', b'glb'),
            (f'{AUDIO}/F59/Metal/Clip.wav', b'RIFF-test'), ('DOCS/art/concept/shop/Draft.webp', b'art'),
            (f'{ART}/_AssetHub/ShouldNotAppear.png', b'write-only'),
            (f'{ART}/_Tripo/Inbox/Socky.fbx', b'model'), (f'{ART}/_Tripo/Inbox/Socky.fbm/Texture.png', b'texture'),
            (f'{ART}/Tools/secret.py', b'source code'), ('Outside.png', b'outside'),
            (f'{CONTENT}/AssetHubFixture/Items/Alpha/SM_Alpha.uasset', b'package'),
            (f'{CONTENT}/AssetHubFixture/Machines/Device/SM_Device.uasset', b'package'),
        ):
            fixture(cls.root, path, data)
        fixture(cls.root, f'{ALPHA}/Export/Alpha.manifest_entry.json', {
            'assembled_bounds_cm': {'size': [30, 45, 60]},
            'fbx': [{'path': f'{ALPHA}/Export/SM_Alpha.fbx', 'mesh': 'SM_Alpha', 'size': [20, 40, 60]}],
        })
        fixture(cls.root, f'{QA}/C3_ItemModels.json', {
            'items': [{'item': 'Alpha', 'folder': '/Game/AssetHubFixture/Items/Alpha'}],
            'manifest_entries': [f'{ALPHA}/Export/Alpha.manifest_entry.json'],
        })
        fixture(cls.root, f'{QA}/C4_DeviceModels.json', {'devices': {'Device': {
            'report': f'{ART}/Props/Device/Export/Device.export_report.json', 'folder': '/Game/AssetHubFixture/Machines/Device'}}})
        fixture(cls.root, f'{ART}/Props/Device/Export/SM_Device.fbx')
        fixture(cls.root, f'{ART}/Props/Device/Export/Device.export_report.json', {
            'parts': [{'fbx': f'{ART}/Props/Device/Export/SM_Device.fbx', 'mesh': 'SM_Device',
                       'bounds_cm': {'min': [-1, -2, -3], 'max': [1, 2, 3]}}],
        })

    def test_catalog_groups_lifecycle_and_dimensions(self):
        data = self.get('/api/assets')
        assets = {a['id']: a for a in data['assets']}
        self.assertEqual(assets['Props/Alpha']['thumbnail'], f'{ALPHA}/Renders/Final.png')
        self.assertEqual(assets['Props/Alpha']['stages'], ['concept', 'blender', 'render', 'engine'])
        self.assertEqual(assets['SourceAudio/F59']['stages'], ['audio'])
        self.assertEqual(assets['DOCS/art/concept/shop']['stages'], ['concept'])
        self.assertEqual(assets['_Tripo/Inbox/@Socky']['stages'], ['tripo'])
        self.assertFalse(any('_AssetHub' in asset for asset in assets))
        self.assertEqual(data['counts']['Props'], 3)
        alpha = self.get('/api/asset', id='Props/Alpha')
        self.assertEqual(alpha['assembly']['cm'], [30, 45, 60])
        self.assertEqual(next(f for f in alpha['files'] if f['kind'] == 'model')['dimensions']['cm'], [20, 40, 60])
        device = self.get('/api/asset', id='Props/Device')
        self.assertEqual(next(f for f in device['files'] if f['kind'] == 'model')['dimensions']['cm'], [2, 4, 6])

    def test_build_probe_uses_process_start_and_detects_changed_files(self):
        from server import STARTED_BUILD

        data, headers = self.request('/api/build')
        self.assertEqual(data, {'started': STARTED_BUILD, 'current': STARTED_BUILD})
        self.assertEqual(headers['X-Asset-Hub-Build'], STARTED_BUILD)
        with TemporaryDirectory() as scratch, patch('server.HOME', Path(scratch)):
            fixture(Path(scratch), 'static/app.js', b'changed since startup')
            changed = self.get('/api/build')
            self.assertEqual(changed['started'], STARTED_BUILD)
            self.assertNotEqual(changed['current'], STARTED_BUILD)

    def test_ai_generated_label_and_meshy_keep_existing_asset_ids(self):
        path = f'{ART}/_Meshy/Downloads/Chair.obj'
        created = fixture(self.root, path, b'v 0 0 0\n')
        self.addCleanup(created.unlink, missing_ok=True)
        listing = {asset['id']: asset for asset in self.get('/api/assets')['assets']}
        self.assertEqual(listing['_Meshy']['stages'], ['tripo'])
        self.assertEqual(listing['_Tripo/Inbox/@Socky']['category'], 'Tripo')
        self.assertEqual(self.get('/api/asset', id='_Meshy')['files'][0]['path'], path)
        source = self.get('/api/tree')[0]
        inbox = next(folder for folder in source['children'] if folder['path'] == f'{ART}/_Tripo')
        self.assertEqual(inbox['name'], msg('ai_generation_inbox'))
        self.assertEqual(inbox['children'][0]['path'], f'{ART}/_Tripo/Inbox')

    def test_media_supports_ranges_and_conditional_fetch(self):
        url = '/api/file/' + ALPHA + '/Export/SM_Alpha.fbx'
        data, headers = self.request(url, headers={'Range': 'bytes=2-4'}, expected=206)
        self.assertEqual((data, headers['Content-Range']), (b'234', 'bytes 2-4/10'))
        self.assertEqual(self.request(url, headers={'Range': 'bytes=-2'}, expected=206)[0], b'89')
        self.request(url, headers={'Range': 'bytes=20-'}, expected=416)
        self.request(url, headers={'If-None-Match': headers['ETag']}, expected=304)
        self.assertEqual(self.request(url, method='HEAD')[1]['Content-Length'], '10')
        self.assertEqual(self.get('/api/file', path=f'{ALPHA}/Concept/Source.png'), b'concept')

    def test_request_boundary_traversal_and_cross_origin(self):
        for path in ('../Outside.png', '/Outside.png', 'C:/Outside.png', f'{ART}/../../Outside.png',
                     f'{ART}\\..\\Outside.png', f'{ART}/Props/Alpha/../Beta/Beta.glb', f'{ART}/_AssetHub/ShouldNotAppear.png',
                     f'{ART}/Tools/secret.py', f'{CONTENT}/AssetHubFixture/Items/Alpha/SM_Alpha.uasset', f'{ALPHA}/Work./Alpha.blend'):
            with self.subTest(path=path):
                self.request('/api/file?' + urlencode({'path': path}), expected=403)
        self.request(f'/api/file/{ART}/%2e%2e/%2e%2e/Outside.png', expected=403)
        self.request('/api/assets', headers={'Host': f'example.test:{self.server.server_port}'}, expected=403)
        self.request('/api/assets', headers={'Origin': 'https://example.test'}, expected=403)
        self.request('/api/assets', headers={'Host': f'localhost:{self.server.server_port + 1}'}, expected=403)
        self.request(APP_PATH, headers={'Sec-Fetch-Site': 'cross-site', 'Sec-Fetch-Mode': 'navigate', 'Sec-Fetch-Dest': 'document'}, expected=200)
        self.request('/api/assets', headers={'Sec-Fetch-Site': 'cross-site', 'Sec-Fetch-Mode': 'cors'}, expected=403)
        self.request('/api/review', 'POST', {}, {'X-Asset-Hub': ''}, expected=403)

    def test_review_persists_sorted_history_and_preserves_failed_replacement(self):
        b = self.post_review({'asset_id': 'Props/Beta', 'status': 'hold', 'notes': '대기'})[0]
        a = self.post_review({'asset_id': 'Props/Alpha', 'status': 'changes',
                              'notes': '재질 수정', 'tags': ['형태', '재질', '형태']})[0]
        store = self.root / STORE
        self.addCleanup(store.unlink, missing_ok=True)
        raw = store.read_text(encoding='utf-8')
        self.assertLess(raw.index('"Props/Alpha"'), raw.index('"Props/Beta"'))
        self.assertIn('\n  "Props/Alpha"', raw)
        self.assertIn('재질 수정', raw)
        self.assertEqual(self.get('/api/review', id='Props/Beta'), b)
        self.assertEqual(self.get('/api/reviews/pending'), {'Props/Alpha': a})
        self.assertEqual(a['tags'], ['재질', '형태'])
        change = {'asset_id': 'Props/Alpha', 'status': 'approved', 'base_updated_at': a['updated_at']}
        with patch('pathlib.Path.replace', side_effect=PermissionError('fixture replacement failure')):
            self.post_review(change, expected=500)
        self.assertEqual(store.read_text(encoding='utf-8'), raw)
        self.assertEqual(list(store.parent.glob('.reviews-*.tmp')), [])
        updated = self.post_review(change)[0]
        self.assertEqual([event['status'] for event in updated['history']], ['changes', 'approved'])
        self.assertEqual(self.get('/api/reviews/pending'), {})
        self.post_review(change, expected=409)
        self.assertEqual(next(a for a in self.get('/api/assets')['assets'] if a['id'] == 'Props/Alpha')['status'], 'approved')

    def test_upload_rejects_traversal_and_never_overwrites_concurrent_files(self):
        headers = {'Content-Type': 'application/octet-stream'}
        query = {'target': 'inbox', 'batch': 'QA 한글', 'filename': 'preview?.glb'}
        dest = '/api/upload?' + urlencode(query)
        with ThreadPoolExecutor(max_workers=2) as pool:
            uploads = list(pool.map(lambda body: self.request(dest, 'POST', body, headers, expected=201)[0], [b'first', b'second']))
        uploaded = [self.root / data['path'] for data in uploads]
        self.assertCountEqual((f.read_bytes() for f in uploaded), [b'first', b'second'])
        self.assertCountEqual((f.name for f in uploaded), ['preview_.glb', 'preview__2.glb'])
        self.assertCountEqual((data['renamed'] for data in uploads), [False, True])
        self.assertRegex(uploaded[0].parent.name, r'^\d{8}_QA 한글$')
        self.assertEqual(list(uploaded[0].parent.glob('.ingest-*')), [])
        asset_id = f'_Tripo/Inbox/{uploaded[0].parent.name}'
        self.assertEqual(self.get('/api/asset', id=asset_id)['file_count'], 2)
        selected = '/api/upload?' + urlencode({'target': 'work', 'asset_id': 'Props/Beta', 'filename': 'Trial.obj'})
        added = self.request(selected, 'POST', b'v 0 0 0', headers, expected=201)[0]
        self.assertEqual(added['path'], f'{BETA}/Work/Trial.obj')
        self.assertIn(added['path'], {f['path'] for f in self.get('/api/asset', id='Props/Beta')['files']})
        for override in ({'filename': '../escape.glb'}, {'filename': r'..\escape.glb'}, {'batch': '../../escape'},
                         {'target': '../../Work', 'asset_id': 'Props/Alpha'}):
            self.request('/api/upload?' + urlencode({**query, **override}), 'POST', b'bad', headers, expected=403)
        self.request('/api/upload?' + urlencode({**query, 'filename': 'script.cmd'}), 'POST', b'bad', headers, expected=415)
        self.assertFalse((self.root / 'escape.glb').exists())

    def test_unreal_registry_legacy_and_future_entries(self):
        missing = self.get('/api/engine-sync')
        self.assertEqual(missing['status'], 'missing')
        self.assertFalse(missing['registry_present'])
        self.assertIn(msg('could_not_find_the_linked_projects_file'), self.get('/api/assets')['warnings'])
        alpha = next(x for x in missing['assets']['Props/Alpha'] if x['kind'] == 'package')
        self.assertEqual((alpha['path'], alpha['exists']), ('/Game/AssetHubFixture/Items/Alpha/SM_Alpha', True))
        self.assertIn('/Game/AssetHubFixture/Machines/Device/SM_Device', {x['path'] for x in missing['assets']['Props/Device'] if x['exists']})
        registry = fixture(self.root, f'{QA}/ContentPaths.json', {'paths': {
            'BetaMesh': {'kind': 'object', 'path': '/Game/Project/Items/Beta/SM_New.SM_New', 'owner': 'test'},
            'DeviceAlias': {'kind': 'class', 'path': '/Game/Project/Machines/BP_Hub.BP_Hub_C', 'asset_id': 'Props/Device'},
            'LocalFile': {'kind': 'project_file', 'path': f'{BETA}/Beta.glb'},
        }})
        self.addCleanup(registry.unlink, missing_ok=True)
        fixture(self.root, f'{CONTENT}/Project/Items/Beta/SM_New.uasset')
        self.assertNotIn(msg('could_not_find_the_linked_projects_file'), self.get('/api/assets')['warnings'])
        result = self.get('/api/engine-sync')
        self.assertTrue(result['registry_present'])
        self.assertEqual(result['status'], 'ready')
        self.assertEqual(result['assets']['Props/Beta'], [{'path': '/Game/Project/Items/Beta/SM_New.SM_New',
            'kind': 'object', 'source': 'ContentPaths.json', 'exists': True}])
        self.assertIn({'path': '/Game/Project/Machines/BP_Hub.BP_Hub_C', 'kind': 'class',
            'source': 'ContentPaths.json', 'exists': False}, result['assets']['Props/Device'])
        registry.write_text('not a JSON document', encoding='utf-8')
        invalid = self.get('/api/assets')
        self.assertEqual(invalid['engine_sync'], 'invalid')
        self.assertIn(msg('could_not_read_the_linked_projects_file'), invalid['warnings'])
        self.assertNotIn('ContentPaths.json', json.dumps(invalid['warnings']))

    def test_local_action_rejects_dangerous_paths_and_types_before_launch(self):
        with patch('server.subprocess.Popen') as launch:
            for action, path in [('blender', f'{BETA}/Beta.glb'), ('blender', '../External.blend'),
                                 ('explorer', f'{ART}/Tools/secret.py'), ('explorer', f'{ART}/_AssetHub'),
                                 ('explorer', f'{CONTENT}/AssetHubFixture/Items/Alpha/SM_Alpha.uasset')]:
                self.request('/api/action', 'POST', {'action': action, 'path': path}, expected=403)
            self.request('/api/action', 'POST', {'action': 'blender', 'path': f'{ALPHA}/Missing.blend'}, expected=404)
            launch.assert_not_called()


class ScreenTests(HTTPFixture):
    """A test run must never open a page, a folder or a program on the PC it runs on."""

    def test_a_started_hub_opens_no_page_even_without_the_option(self):
        # BUG: a test started the program without --no-browser, and each run left a dead hub page in the user's browser.
        seen = self.root / 'opened.txt'
        browser = fixture(self.root, 'browser.py', b'import sys\nfrom pathlib import Path\nPath(sys.argv[1]).write_text(sys.argv[2])\n')
        # Python asks this one first, so a page that does open is recorded and never reaches a real browser.
        command = ' '.join(f'"{Path(part).as_posix()}"' for part in (sys.executable, browser, seen)) + ' %s'
        hub = subprocess.Popen([sys.executable, '-B', str(HERE / 'server.py'), '--port', '0', '--dir', str(self.root),
                                '--state-dir', str(self.root / 'screen-state')], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                               stderr=subprocess.DEVNULL, env={**os.environ, 'BROWSER': command})
        try:
            self.assertIn(b'http://127.0.0.1:', hub.stdout.readline())
            end = time.monotonic() + 3
            while not seen.exists() and time.monotonic() < end:
                time.sleep(.05)
            self.assertFalse(seen.exists(), 'The hub opened a page')
        finally:
            hub.stdin.close()
            hub.terminate()
            hub.wait(10)
            hub.stdout.close()

    def test_no_request_opens_a_folder_or_a_program(self):
        text = f'{ALPHA}/Notes.txt'
        picture = f'{ALPHA}/Screen.png'
        fixture(self.root, text, b'notes')
        fixture(self.root, picture, png((10, 20, 30)))
        fixture(self.root, f'{ALPHA}/Screen.blend', b'BLENDER')
        opened = Mock()
        with patch('server.blender_executable', return_value=Path('blender')), \
                patch('server.os.startfile', opened, create=True), patch('server.subprocess.Popen', opened):
            for action, path in (('folder', picture), ('explorer', picture), ('explorer', ALPHA), ('open', picture), ('open', text),
                                 ('blender', f'{ALPHA}/Screen.blend')):
                with self.subTest(action=action, path=path):
                    self.request('/api/action', 'POST', {'action': action, 'path': path}, expected=500 if os.name == 'nt' else 501)
            self.request('/api/plugins/open', 'POST', {}, expected=400)
        opened.assert_not_called()
        self.assertIsNone(tern_executable())


class BatchAPreviews(HTTPFixture):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.group = f'{ART}/Props/Inspection'
        fixture(cls.root, f'{QA}/ContentPaths.json', {
            'nodes': [{'path': '/Game/AssetHubQA/Fixtures/Inspection', 'source_asset': 'Props/Inspection', 'kind': 'directory'},
                      {'path': '/Game/AssetHubQA/Fixtures/Inspection/SM_Fixture', 'source_asset': 'Props/Inspection'}],
        })
        for ext in ('mp4', 'webm', 'mov', 'flac'):
            fixture(cls.root, f'{cls.group}/record.{ext}', b'0123456789')
        fixture(cls.root, f'{cls.group}/empty.webm', b'')
        cls.wav = f'{cls.group}/sample.wav'
        with wave.open(str(cls.root / cls.wav), 'wb') as handle:
            handle.setparams((2, 3, 48000, 0, 'NONE', 'not compressed'))
            handle.writeframes(bytes(48))
        original = (cls.root / cls.wav).read_bytes()
        fixture(cls.root, f'{cls.group}/float.wav', original[:20] + b'\x03\x00' + original[22:])
        fixture(cls.root, f'{cls.group}/broken.wav', original[:-1])
        cls.json_raw = '  {"한글":9007199254740993,"한글":1}\r\n'
        fixture(cls.root, f'{cls.group}/exact.json', b'\xef\xbb\xbf' + cls.json_raw.encode())
        fixture(cls.root, f'{cls.group}/broken.json', b'{invalid')
        fixture(cls.root, f'{cls.group}/asset_manifest.json', {'size_cm': [1, 2, 3]})
        fixture(cls.root, f'{cls.group}/notes.md', '# 제목\r\n<img src=x onerror=alert(1)>\r\n'.encode('utf-16'))
        fixture(cls.root, f'{cls.group}/big.txt', b'a' * (MAX_TEXT - 1) + '한'.encode() + b'after')
        fixture(cls.root, f'{cls.group}/be.ini', b'\xfe\xff' + '단위=cm\r\n'.encode('utf-16-be'))
        fixture(cls.root, f'{cls.group}/invalid.txt', b'\xff\x00')
        for ext in ('py', 'log', 'csv', 'yaml', 'yml', 'html'):
            fixture(cls.root, f'{cls.group}/plain.{ext}', b'<script>alert(1)</script>')
        fixture(cls.root, f'{ART}/Tools/hidden.py', b'not a document')
        fixture(cls.root, f'{QA}/internal.py', b'not a document')
        fixture(cls.root, f'{ART}/_AssetHub/private.txt', b'not a document')
        fixture(cls.root, 'Elsewhere.mp4', b'outside')
        fixture(cls.root, 'Elsewhere.txt', b'outside')

    def url(self, endpoint, path):
        return endpoint + '?' + urlencode({'path': path})

    def test_video_and_audio_seek_ranges(self):
        for ext, mime in (('mp4', 'video/mp4'), ('webm', 'video/webm'), ('mov', 'video/quicktime'), ('flac', 'audio/flac')):
            with self.subTest(ext=ext):
                url = self.url('/api/file', f'{self.group}/record.{ext}')
                contents, headers = self.request(url, headers={'Range': 'bytes=3-99'}, expected=206)
                self.assertEqual((contents, headers['Content-Range']), (b'3456789', 'bytes 3-9/10'))
                self.assertEqual(headers['Content-Type'], mime)
                self.assertEqual(headers['Accept-Ranges'], 'bytes')
                self.assertNotIn('Content-Disposition', headers)
                self.assertEqual(self.request(url, headers={'Range': 'bytes=-3'}, expected=206)[0], b'789')
                self.assertEqual(self.request(url, headers={'Range': 'bytes=1-', 'If-Range': '"stale"'})[0], b'0123456789')
                for invalid in ('bytes=10-', 'bytes=-0', 'bytes=5-3', 'bytes=0-1,3-4'):
                    data, boundary = self.request(url, headers={'Range': invalid}, expected=416)
                    self.assertEqual((data, boundary['Content-Range']), (b'', 'bytes */10'))
        _, headers = self.request(self.url('/api/file', f'{self.group}/empty.webm'),
                                  headers={'Range': 'bytes=0-'}, expected=416)
        self.assertEqual(headers['Content-Range'], 'bytes */0')

    def test_wave_header_only_reports_verified_pcm(self):
        self.assertEqual(self.get('/api/audio-info', path=self.wav),
                         {'pcm': {'channels': 2, 'sample_rate': 48000, 'bit_depth': 24}})
        for name in ('float.wav', 'broken.wav', 'record.flac'):
            self.assertEqual(self.get('/api/audio-info', path=f'{self.group}/{name}'), {'pcm': None})
        wav, headers = self.request(self.url('/api/file', self.wav), headers={'Range': 'bytes=0-3'}, expected=206)
        self.assertEqual((wav, headers['Content-Type']), (b'RIFF', 'audio/wav'))

    def test_text_preserves_source_and_limits_unicode_safely(self):
        doc = self.get('/api/text', path=f'{self.group}/exact.json')
        self.assertEqual((doc['text'], doc['encoding'], doc['truncated']), (self.json_raw, 'UTF-8 BOM', False))
        self.assertEqual(self.get('/api/text', path=f'{self.group}/broken.json')['text'], '{invalid')
        md = self.get('/api/text', path=f'{self.group}/notes.md')
        self.assertEqual(md['text'], '# 제목\r\n<img src=x onerror=alert(1)>\r\n')
        self.assertIn(md['encoding'], ('UTF-16 LE BOM', 'UTF-16 BE BOM'))
        self.assertEqual(self.get('/api/text', path=f'{self.group}/be.ini')['text'], '단위=cm\r\n')
        big = self.get('/api/text', path=f'{self.group}/big.txt')
        self.assertTrue(big['truncated'])
        self.assertEqual(big['text'], 'a' * (MAX_TEXT - 1))
        self.request(self.url('/api/text', f'{self.group}/invalid.txt'), expected=415)
        contents, headers = self.request(self.url('/api/file', f'{self.group}/exact.json'))
        self.assertEqual(contents, b'\xef\xbb\xbf' + self.json_raw.encode())
        self.assertEqual(headers['Content-Type'], 'text/plain')
        self.assertTrue(headers['Content-Disposition'].startswith('attachment;'))

    def test_registry_and_preview_security(self):
        listing = self.get('/api/assets')
        self.assertTrue(any(a['id'] == 'Props/Inspection' for a in listing['assets']))
        asset = self.get('/api/asset', id='Props/Inspection')
        kinds = {file['name']: file['kind'] for file in asset['files']}
        for name in ('exact.json', 'notes.md', 'big.txt', 'be.ini', *(f'plain.{x}' for x in ('py', 'log', 'csv', 'yaml', 'yml'))):
            self.assertEqual(kinds[name], 'text')
        self.assertEqual(kinds['asset_manifest.json'], 'manifest')
        self.assertEqual(kinds['record.mov'], 'video')
        self.assertNotIn('plain.html', kinds)
        for endpoint, paths in (
            ('/api/file', (f'{self.group}/plain.html', 'Elsewhere.mp4')),
            ('/api/text', (f'{self.group}/plain.html', 'Elsewhere.txt', f'{self.group}/../escape.txt',
                           f'{ART}/Tools/hidden.py', f'{QA}/internal.py', f'{ART}/_AssetHub/private.txt', self.wav)),
            ('/api/audio-info', (f'{self.group}/../sample.wav', f'{self.group}/exact.json')),
        ):
            for path in paths:
                self.request(self.url(endpoint, path), expected=403)
        info = self.get('/api/file-context', id=asset['id'], path=self.wav)
        self.assertEqual(info['absolute'], str(self.root / self.wav))
        self.assertEqual(info['engine_paths'], ['/Game/AssetHubQA/Fixtures/Inspection', '/Game/AssetHubQA/Fixtures/Inspection/SM_Fixture'])
        self.request('/api/file-context?' + urlencode({'id': asset['id'], 'path': f'{QA}/ContentPaths.json'}), expected=403)
        with patch('server.subprocess.Popen') as launch:
            for path in (f'{self.group}/plain.html', f'{ART}/Tools/hidden.py', f'{self.group}/../plain.py'):
                self.request('/api/action', 'POST', {'action': 'open', 'path': path}, expected=403)
            launch.assert_not_called()


def png(rgb, *, compressed=None, dimensions=(1, 1)):
    def chunk(kind, data):
        return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data))
    if compressed is None:
        width, height = dimensions
        compressed = zlib.compress((b'\0' + bytes(rgb) * width) * height)
    return (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', *dimensions, 8, 2, 0, 0, 0)) +
            chunk(b'IDAT', compressed) + chunk(b'IEND', b''))


# A JPEG and a WebP of one pixel each.
JPEG = b64decode('/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAAgGBgcGBQgHBwcJCQgKDBQNDAsLDBkSEw8UHRofHh0a'
                 'HBwgJC4nICIsIxwcKDcpLDAxNDQ0Hyc5PTgyPC4zNDL/2wBDAQkJCQwLDBgNDRgyIRwhMjIyMjIy'
                 'MjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjL/wAARCAABAAEDASIA'
                 'AhEBAxEB/8QAFQABAQAAAAAAAAAAAAAAAAAAAAX/xAAUEAEAAAAAAAAAAAAAAAAAAAAA/8QAFAEB'
                 'AAAAAAAAAAAAAAAAAAAABv/EABQRAQAAAAAAAAAAAAAAAAAAAAD/2gAMAwEAAhEDEQA/AKoAoQP/'
                 '2Q==')
WEBP = b64decode('UklGRjgAAABXRUJQVlA4ICwAAADQAQCdASoBAAEAAUAmJaACdLoB+AADsAD+5+S/+fmXy3750//G7tzLtQAAAA==')


def riff_chunk(kind, payload):
    return kind + struct.pack('<I', len(payload)) + payload + b'\0' * (len(payload) & 1)


def riff_webp(*chunks):
    body = b'WEBP' + b''.join(chunks)
    return b'RIFF' + struct.pack('<I', len(body)) + body


def animated_webp(frame=WEBP[12:]):
    """Two frames of one pixel: VP8X with the animation flag, ANIM, and an ANMF around each picture chunk."""
    moment = riff_chunk(b'ANMF', bytes(16) + frame)
    return riff_webp(riff_chunk(b'VP8X', b'\x02' + bytes(9)), riff_chunk(b'ANIM', bytes(6)), moment, moment)


class ImageSaveAPI(HTTPFixture):
    original = png((10, 20, 30))
    edited = png((255, 71, 87))

    def source(self, suffix=''):
        name = f'{self._testMethodName[5:]}{suffix}'
        path = f'{ART}/Props/{name}/Concept/Source.png'
        fixture(self.root, path, self.original)
        self.get('/api/assets')
        return f'Props/{name}', path

    def send_image(self, endpoint, path, data=None, expected=201, headers=None, **query):
        url = f'/api/{endpoint}?' + urlencode({'path': path, **query})
        return self.request(url, 'POST', self.edited if data is None else data,
                            {'Content-Type': 'image/png', **(headers or {})}, expected)[0]

    def attach(self, asset_id, *, kind='image_markup', content_type='image/png', data=None,
               expected=201, headers=None, **fields):
        url = '/api/save-markup?' + urlencode(dict(asset_id=asset_id, kind=kind, **fields))
        return self.request(url, 'POST', self.edited if data is None else data,
                            {'Content-Type': content_type, **(headers or {})}, expected)[0]

    def update_attachment(self, asset_id, path, expected=200, **fields):
        return self.request('/api/review-attachment', 'POST', dict(asset_id=asset_id, path=path, **fields), expected=expected)[0]

    def delete_attachment(self, asset_id, path, expected=200):
        url = '/api/review-attachment?' + urlencode(dict(asset_id=asset_id, path=path))
        return self.request(url, 'DELETE', headers={'X-Asset-Hub': '1'}, expected=expected)[0]

    # Tier 1: stored attachments preserve image bytes, review ownership, and source files.
    def test_3d_attachment_needs_no_existing_source_image_and_publish_is_atomic(self):
        asset_id = 'Props/Capture'
        source = f'{ART}/{asset_id}/Export/Capture.glb'
        fixture(self.root, source, b'original model')
        self.get('/api/assets')
        review = self.post_review({'asset_id': asset_id, 'status': 'changes', 'notes': '기존 메모'})[0]
        first = self.attach(asset_id, kind='3d_sketch', source=source)['attachment']
        latest = self.attach(asset_id, kind='3d_sketch', data=self.original)
        second = latest['attachment']
        self.assertNotEqual(first['path'], second['path'])
        for item, pixels in ((first, self.edited), (second, self.original)):
            path = item['path']
            self.assertRegex(path, rf'^{MARKUPS}/Props_Capture_\d{{8}}_\d{{6}}(?:_\d+)?\.png$')
            self.assertEqual((self.root / path).read_bytes(), pixels)
            self.assertEqual(self.get('/api/file', path=path), pixels)
            self.assertEqual(item['kind'], '3d_sketch')
            self.assertIsNotNone(datetime.fromisoformat(item['created_at'].replace('Z', '+00:00')).tzinfo)
        self.assertEqual(first['source'], source)
        self.assertNotIn('source', second)
        self.assertEqual((self.root / source).read_bytes(), b'original model')
        record = latest['review']
        self.assertNotEqual(record['updated_at'], review['updated_at'])
        self.assertEqual((record['status'], record['notes'], record['markups']), ('changes', '기존 메모', [first, second]))
        store = self.root / STORE
        self.assertEqual(json.loads(store.read_bytes())[asset_id], {key: value for key, value in record.items() if key != 'round_state'})
        self.assertEqual(self.get('/api/asset', id=asset_id)['review'], record)
        self.assertEqual(self.get('/api/reviews/pending')[asset_id], record)
        before = store.read_bytes()
        with patch('pathlib.Path.replace', side_effect=PermissionError('fixture review replacement failure')):
            self.attach(asset_id, kind='3d_sketch', source=source, expected=500)
        self.assertEqual(store.read_bytes(), before)
        self.assertCountEqual((self.root / MARKUPS).iterdir(), (self.root / item['path'] for item in (first, second)))
        saved = self.post_review({'asset_id': asset_id, 'status': 'changes',
                                  'notes': '수정한 메모', 'base_updated_at': record['updated_at']})[0]
        self.assertEqual(saved['markups'], [first, second])

    def test_reference_photo_preserves_png_jpeg_and_webp(self):
        asset_id, source = self.source()
        for kind, data, mime, ext in (('reference', self.edited, 'image/png', '.png'),
                                       ('photo', JPEG, 'image/jpeg', '.jpg'), ('reference', WEBP, 'image/webp', '.webp')):
            with self.subTest(mime=mime):
                result = self.attach(asset_id, kind=kind, content_type=mime, data=data, note='빛 방향 참고')
                item = result['attachment']
                # A picture is part of the draft; only saving the answer gives it a result.
                self.assertEqual(result['status'], 'unreviewed')
                self.assertEqual((item['kind'], item['note']), (kind, '빛 방향 참고'))
                self.assertTrue(item['path'].endswith(ext))
                self.assertTrue(item['path'].startswith(MARKUPS + '/'))
                retrieved, headers = self.request('/api/file?' + urlencode({'path': item['path']}))
                self.assertEqual((retrieved, headers.get_content_type()), (data, mime))
                self.assertNotIn('source', item)
        self.assertEqual((self.root / source).read_bytes(), self.original)

    def test_attachment_takes_what_a_browser_shows_and_names_it_by_its_bytes(self):
        # BUG: a Samsung photo, which goes on after the JPEG end marker, and a WebP saved as .jpg were refused.
        asset_id, _ = self.source()
        for name, data, sent, ext in (
                ('jpeg with a trailer', JPEG + b'\0\0SEFH\0\0SEFT', 'image/jpeg', '.jpg'),
                ('webp called jpeg', WEBP, 'image/jpeg', '.webp'),
                ('jpeg without a type', JPEG, 'application/octet-stream', '.jpg'),
                ('png with a tail', self.edited + b'tail', 'image/png', '.png'),
                ('webp with a tail', WEBP + b'tail', 'image/webp', '.webp'),
                ('animated webp', animated_webp(), 'image/webp', '.webp')):
            with self.subTest(name):
                path = self.attach(asset_id, data=data, content_type=sent)['attachment']['path']
                self.assertTrue(path.endswith(ext), path)
                self.assertEqual((self.root / path).read_bytes(), data)

    def test_attachment_rejects_invalid_data_and_paths(self):
        asset_id, source = self.source()
        # A phone photo cut off in transfer still holds the end marker of the small picture inside its header.
        cut_photo = JPEG[:2] + b'\xff\xe1\x00\x06\xff\xd9ab' + JPEG[2:-20]
        for name, invalid in (
                ('cut png', self.edited[:-12]), ('wrong png checksum', self.edited[:-1] + b'\x00'),
                ('not deflate', png((), compressed=b'not deflate')),
                ('too few pixels', png((), compressed=zlib.compress(b'\x00\x01'))),
                ('too many pixels', png((), compressed=zlib.compress(b'\0'), dimensions=(20000, 20000))),
                ('cut jpeg', JPEG[:-20]), ('cut phone photo', cut_photo), ('jpeg start only', b'\xff\xd8\xff\xd9'),
                ('cut webp', WEBP[:-4]), ('cut animation', animated_webp()[:-4]),
                ('webp size inside its picture', WEBP[:4] + struct.pack('<I', len(WEBP) - 12) + WEBP[8:]),
                ('webp without a picture', riff_webp(riff_chunk(b'VP8X', bytes(10)))),
                ('animation without a picture', animated_webp(riff_chunk(b'ALPH', bytes(2))))):
            with self.subTest(name):
                self.attach(asset_id, data=invalid, expected=400)
        for other in (b'not an image', b'GIF89a\x01\0\x01\0\0\0\0;', b'\0\0\0\x18ftypheic' + bytes(12)):
            self.attach(asset_id, data=other, expected=415)
        self.attach(asset_id, expected=413, headers={'Content-Length': str(MAX_IMAGE + 1)})
        self.attach(asset_id, expected=403, headers={'X-Asset-Hub': ''})
        self.attach(asset_id, source=source.replace('/Concept/', '/../Concept/'), expected=403)
        self.attach('../escape', expected=404)
        self.attach(asset_id, kind='unreviewed', expected=400)
        self.assertEqual(self.get('/api/review', id=asset_id), {})
        self.request('/api/file?' + urlencode({'path': STORE}), expected=403)

    def test_edits_persist_and_delete_is_scoped_to_owned_regular_files(self):
        asset_id, source = self.source()
        other_id, _ = self.source('_Other')
        item = self.attach(asset_id, source=source)['attachment']
        path = item['path']
        self.assertEqual(self.get('/api/config')['markup_prefix'], f'{MARKUPS}/')
        self.assertTrue(path.startswith(self.get('/api/config')['markup_prefix']))
        self.update_attachment(other_id, path, kind='photo', note='wrong owner', expected=404)
        self.delete_attachment(other_id, path, expected=404)
        self.update_attachment(asset_id, path, kind='reference', note='두 줄\n메모', expected=400)
        self.update_attachment(asset_id, path, kind='unknown', note='메모', expected=400)
        edited = {**item, 'kind': 'reference', 'note': '측면 재질 참고'}
        result = self.update_attachment(asset_id, path, kind='reference', note=' 측면 재질 참고 ')
        self.assertEqual(result['markups'], [edited])
        self.assertEqual(self.get('/api/asset', id=asset_id)['review']['markups'], [edited])

        # An outside record or an image-suffixed directory must never become a delete target.
        directory = f'{MARKUPS}/directory.png'
        (self.root / directory).mkdir()
        outside = fixture(self.root, f'{ART}/Unowned.png', self.original)
        store = self.root / STORE
        record = json.loads(store.read_bytes())
        record[asset_id]['markups'] += [{'path': ref, 'kind': 'image_markup'}
                                        for ref in (directory, f'{ART}/Unowned.png')]
        fixture(self.root, STORE, record)
        before = store.read_bytes()
        self.delete_attachment(asset_id, f'{ART}/Unowned.png', expected=403)
        self.delete_attachment(asset_id, directory, expected=403)
        self.delete_attachment(asset_id, f'{MARKUPS}/../outside.png', expected=403)
        self.assertEqual(store.read_bytes(), before)
        self.assertTrue((self.root / directory).is_dir())
        self.assertEqual(outside.read_bytes(), self.original)

        with patch('pathlib.Path.replace', side_effect=PermissionError('fixture review replacement failure')):
            self.delete_attachment(asset_id, path, expected=500)
        self.assertEqual((self.root / path).read_bytes(), self.edited)
        self.assertEqual(store.read_bytes(), before)
        deleted = self.delete_attachment(asset_id, path)
        self.assertEqual(deleted['markups'], record[asset_id]['markups'][1:])
        self.assertFalse((self.root / path).exists())
        self.request('/api/file?' + urlencode({'path': path}), expected=404)
        self.assertEqual((self.root / source).read_bytes(), self.original)

    def test_legacy_paths_are_normalized_and_handoff_formats_saved_reviews(self):
        asset_id, source = self.source()
        hold_id, _ = self.source('_Hold')
        legacy = f'{ART}/_AssetHub/markups/Legacy.png'
        legacy_file = fixture(self.root, legacy, self.original)
        store = fixture(self.root, STORE, {asset_id: dict(status='changes', notes='모서리 정리\n톤 맞추기', markups=[legacy]),
                                           hold_id: dict(status='hold', notes='나중에 확인')})
        original = store.read_bytes()
        item = self.get('/api/review', id=asset_id)['markups'][0]
        self.assertEqual((item['path'], item['kind']), (legacy, 'image_markup'))
        self.assertIsNotNone(datetime.fromisoformat(item['created_at'].replace('Z', '+00:00')).tzinfo)
        self.assertEqual(self.get('/api/file', path=legacy), self.original)
        self.assertEqual(store.read_bytes(), original)

        reference = self.attach(asset_id, kind='reference', note='측면 참고')['attachment']
        self.assertTrue(reference['path'].startswith(self.get('/api/config')['markup_prefix']))
        self.assertFalse(legacy.startswith(self.get('/api/config')['markup_prefix']))
        self.assertEqual(json.loads(store.read_bytes())[asset_id]['markups'], [item, reference])
        payload = self.get('/api/reviews/handoff')
        row, = payload['reviews']
        self.assertEqual(row['asset_id'], asset_id)
        self.assertEqual(row['notes'], '모서리 정리\n톤 맞추기')
        self.assertEqual(row['sources'], [str(self.root / source)])
        self.assertEqual(row['markups'], [{**entry, 'ref': f'#{idx}', 'absolute_path': str(self.root / entry['path'])}
                                          for idx, entry in enumerate((item, reference), 1)])
        self.assertEqual(payload['markdown'], '\n'.join((
            '# 에셋 매니저 수정 요청', '', f'## {asset_id}', '- 상태: 수정요청',
            '- 판 1', f'- 답변 버전: {row["round_state"]["answered_at"]}', '',
            '### 고칠 점', '모서리 정리\n톤 맞추기', '', '### 주요 원본 파일',
            f'- {self.root / source}', '', '### 리뷰 첨부', f'- [#1 · 그림 마크업] {legacy_file}',
            f'- [#2 · 레퍼런스] {self.root / reference["path"]} — 측면 참고', '')))
        self.assertEqual([row['asset_id'] for row in self.get('/api/reviews/handoff', status='hold')['reviews']], [hold_id])
        self.assertCountEqual([row['asset_id'] for row in self.get('/api/reviews/handoff', status='all')['reviews']], [asset_id, hold_id])
        self.assertEqual(self.get('/api/reviews/handoff', id=hold_id), self.get('/api/reviews/handoff', status='hold'))

        self.delete_attachment(asset_id, legacy, expected=403)
        self.assertEqual(self.update_attachment(asset_id, legacy, detach=True)['markups'], [reference])
        self.assertEqual(legacy_file.read_bytes(), self.original)

    def test_new_version_does_not_collide_and_is_in_catalog(self):
        asset_id, source = self.source()
        with ThreadPoolExecutor(max_workers=2) as pool:
            saved = list(pool.map(lambda data: self.send_image('save-image', source, mode='new_version', data=data),
                                  (self.edited, self.original)))
        folder = source.rsplit('/', 1)[0]
        paths = [result['path'] for result in saved]
        self.assertCountEqual(paths, [f'{folder}/Source_edit_01.png', f'{folder}/Source_edit_02.png'])
        self.assertEqual([(self.root / path).read_bytes() for path in paths], [self.edited, self.original])
        self.assertEqual((self.root / source).read_bytes(), self.original)
        files = {file['path']: file['version'] for file in self.get('/api/asset', id=asset_id)['files']}
        self.assertTrue(all(files[result['path']] == result['version'] for result in saved))

    def test_image_modes_reject_outside_roots_and_traversal(self):
        _, source = self.source()
        outside = fixture(self.root, 'Outside.png', self.original)
        qa = fixture(self.root, f'{QA}/NotEditable.png', self.original)
        for mode in ('new_version', 'overwrite'):
            for invalid in ('Outside.png', f'{QA}/NotEditable.png', f'{ART}/../SourceArt/Bad.png',
                            source.replace('/Concept/', '/Concept/../Concept/')):
                with self.subTest(mode=mode, path=invalid):
                    self.send_image('save-image', invalid, mode=mode, expected=403)
        self.assertEqual(outside.read_bytes(), self.original)
        self.assertEqual(qa.read_bytes(), self.original)

    def test_image_modes_reject_link_escaping_editable_roots(self):
        _, source = self.source()
        outside = fixture(self.root, 'Uneditable/Photo.png', self.original)
        link = (self.root / source).parent / 'Linked'
        if os.name == 'nt':
            # Junctions exercise the path guard without requiring Windows symlink privileges.
            subprocess.run([os.environ['COMSPEC'], '/d', '/c', 'mklink', '/J', str(link), str(outside.parent)],
                           check=True, capture_output=True, timeout=3)
            self.addCleanup(link.rmdir)
        else:
            link.symlink_to(outside.parent, target_is_directory=True)
            self.addCleanup(link.unlink)
        ref = (link / outside.name).relative_to(self.root).as_posix()
        for mode in ('new_version', 'overwrite'):
            self.send_image('save-image', ref, mode=mode, expected=403)
        self.assertEqual(outside.read_bytes(), self.original)

    def test_overwrite_replaces_atomically_and_updates_cache_version(self):
        asset_id, source = self.source()
        path = self.root / source
        os.utime(path, ns=(1_000_000_000, 1_000_000_000))
        previous = str(path.stat().st_mtime_ns)
        url = '/api/file/' + source
        _, old_headers = self.request(url)
        with patch('pathlib.Path.replace', side_effect=PermissionError('fixture overwrite replacement failure')):
            self.send_image('save-image', source, mode='overwrite', version=previous, expected=500)
        self.assertEqual(path.read_bytes(), self.original)
        self.assertEqual(list(path.parent.glob('.image-*.tmp')), [])
        result = self.send_image('save-image', source, mode='overwrite', version=previous, expected=200)
        self.assertEqual(result, {'path': source, 'version': str(path.stat().st_mtime_ns)})
        self.assertNotEqual(result['version'], previous)
        updated, headers = self.request(url, headers={'If-None-Match': old_headers['ETag']})
        self.assertEqual(updated, self.edited)
        self.assertNotEqual(headers['ETag'], old_headers['ETag'])
        detail = self.get('/api/asset', id=asset_id)
        self.assertEqual(detail['thumbnail_version'], result['version'])
        self.send_image('save-image', source, data=self.original, mode='overwrite', version=previous, expected=409)
        self.assertEqual(path.read_bytes(), self.edited)

    def test_overwrite_rejects_missing_or_unsupported_targets_and_mismatched_bytes(self):
        _, source = self.source()
        self.send_image('save-image', source.replace('Source.png', 'Missing.png'), mode='overwrite', expected=404)
        for name in ('Mesh.fbx', 'Animated.gif'):
            path = source.replace('Source.png', name)
            fixture(self.root, path)
            self.send_image('save-image', path, mode='overwrite', expected=400)
            self.assertEqual((self.root / path).read_bytes(), b'asset')
        path = source.replace('Source.png', 'Photo.jpg')
        fixture(self.root, path, b'original jpg')
        version = str((self.root / path).stat().st_mtime_ns)
        self.send_image('save-image', path, mode='overwrite', version=version, expected=400)
        self.send_image('save-image', path, mode='overwrite', version=version,
                        headers={'Content-Type': 'image/jpeg'}, expected=400)
        self.assertEqual((self.root / path).read_bytes(), b'original jpg')

    def test_a_refused_upload_always_hears_why(self):
        # BUG: the hub closed the connection with the rest of the upload unread. Windows then threw its answer away.
        _, source = self.source()
        missing = source.replace('Source.png', 'Missing.png')
        reason = self.send_image('save-image', missing, mode='overwrite', expected=404)
        for size in (300_000, 2_000_000, 20_000_000):
            with self.subTest(size=size):
                data = bytes(size)
                for _ in range(30):
                    self.assertEqual(self.send_image('save-image', missing, data=data, mode='overwrite', expected=404), reason)
        # What the hub never looks at is refused by the same rule.
        with patch('server.Handler.log_message'):
            for _ in range(30):
                self.request('/api/save-image', 'PUT', bytes(300_000), expected=501)
        self.assertFalse((self.root / missing).exists())

    def test_a_refused_sender_that_does_not_finish_is_dropped_at_the_limit(self):
        head = (f'POST /api/nothing HTTP/1.1\r\nHost: 127.0.0.1:{self.server.server_port}\r\nX-Asset-Hub: 1\r\n'
                'Content-Length: 90000000\r\n\r\n').encode()
        for name, piece, pause, seconds, size in (('stops', b'', .1, 1, 2**30), ('drips', b'x', .1, 1, 2**30),
                                                  ('floods', bytes(65536), 0, 30, 2**20)):
            with self.subTest(name), patch('server.DISCARD_SECONDS', seconds), patch('server.DISCARD_BYTES', size), \
                    socket.create_connection(('127.0.0.1', self.server.server_port), timeout=20) as sender:
                sender.sendall(head + b'half of it')
                self.assertTrue(sender.recv(4096).startswith(b'HTTP/1.0 404 '))
                started = time.monotonic()
                if name == 'stops':
                    time.sleep(seconds + .5)
                    piece, pause = b'x', .05
                with self.assertRaises(ConnectionError):
                    while time.monotonic() - started < 10:
                        sender.sendall(piece)
                        time.sleep(pause)


class BatchBBrowsing(HTTPFixture):
    alpha, beta, gamma = 'Props/Alpha', 'Props/Beta', 'Props/Gamma'
    nested = f'{ALPHA}/Work/Textures/Original'

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        for seconds, (path, data) in enumerate((
            (f'{cls.nested}/sample.png', b'1'), (f'{cls.nested}/sample.tiff', b'2'),
            (f'{ALPHA}/Work/Alpha.blend', b'3'), (f'{ART}/Props/Gamma/clip.wav', b'4567'),
            (f'{BETA}/notes.md', b'# Notes'),
        )):
            file = fixture(cls.root, path, data)
            os.utime(file, (1_700_000_000 + seconds,) * 2)

    def setUp(self):
        self.store = self.root / STORE
        self.addCleanup(self.clear_reviews)

    def batch(self, ids, expected=200, **fields):
        body = {'project': self.server.hub.identity, 'asset_ids': ids, **fields}
        return self.request('/api/reviews/batch', 'POST', body, expected=expected)[0]

    def test_a_batch_change_from_another_projects_page_is_refused(self):
        fixture(self.root, STORE, {self.alpha: {'status': 'changes'}})
        raw = self.store.read_bytes()
        for project in ({}, {'project': 'another'}):
            self.request('/api/reviews/batch', 'POST', {'asset_ids': [self.alpha], 'status': 'approved', **project}, expected=409)
        self.assertEqual(self.store.read_bytes(), raw)

    def test_nested_folders_count_unique_assets_without_splitting_reviews(self):
        data = self.get('/api/assets')
        root = data['folder_tree']
        self.assertEqual(root['count'], 3)
        props, = root['children']
        self.assertEqual((props['path'], props['count']), ('Props', 3))
        alpha, beta, gamma = props['children']
        self.assertEqual([(node['name'], node['count']) for node in (alpha, beta, gamma)],
                         [('Alpha', 1), ('Beta', 1), ('Gamma', 1)])
        work, = alpha['children']
        textures, = work['children']
        original, = textures['children']
        self.assertEqual((original['path'], original['count']), ('Props/Alpha/Work/Textures/Original', 1))
        assets = {a['id']: a for a in data['assets']}
        self.assertIn(original['path'], assets[self.alpha]['folders'])
        self.assertNotIn(original['path'], assets[self.beta]['folders'])
        self.assertEqual(self.get('/api/asset', id=self.alpha)['folder'], ALPHA)
        self.assertEqual(self.get('/api/asset', id=self.alpha)['file_count'], 3)

    def test_sort_filter_metadata_and_star_survives_individual_review(self):
        fixture(self.root, STORE, {self.alpha: {'status': 'hold', 'notes': 'legacy', 'tags': ['art']}})
        assets = {a['id']: a for a in self.get('/api/assets')['assets']}
        self.assertFalse(assets[self.alpha]['starred'])
        self.assertEqual(assets[self.alpha]['kinds'], ['image', 'model'])
        self.assertEqual(assets[self.alpha]['types'], ['.blend', '.png', '.tiff'])
        self.assertEqual(assets[self.beta]['kinds'], ['text'])
        self.assertEqual(assets[self.gamma]['kinds'], ['audio'])
        self.assertEqual([assets[key]['total_size'] for key in (self.alpha, self.beta, self.gamma)], [3, 7, 4])
        self.assertEqual([assets[key]['mtime'] for key in (self.alpha, self.beta, self.gamma)],
                         [1_700_000_002_000, 1_700_000_004_000, 1_700_000_003_000])
        starred = self.batch([self.alpha], starred=True)['reviews'][self.alpha]
        saved = self.post_review({
            'asset_id': self.alpha, 'status': 'changes', 'notes': 'new notes', 'tags': ['art'],
            'base_updated_at': starred['updated_at'],
        })[0]
        self.assertTrue(saved['starred'])
        self.assertTrue(json.loads(self.store.read_text(encoding='utf-8'))[self.alpha]['starred'])
        self.assertTrue(self.get('/api/asset', id=self.alpha)['starred'])
        self.assertEqual([a['id'] for a in self.get('/api/assets')['assets'] if a['starred']], [self.alpha])
        self.batch([self.alpha], starred=False)
        self.assertFalse(self.get('/api/review', id=self.alpha)['starred'])

    @unittest.skipUnless(shutil.which('node'), 'Node is optional for testing the browser sort/filter module')
    def test_browsing_orders_and_combines_filters_on_catalog_assets(self):
        self.batch([self.alpha], status='changes', starred=True)
        self.batch([self.gamma], status='approved', starred=True)
        module = (HERE / 'static/catalog-query.js').as_uri()
        script = r"""
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
const {browseAssets} = await import(process.argv[1]);
const assets = JSON.parse(readFileSync(0, 'utf8')).map(a => ({...a, search: a.name.toLowerCase()}));
const base = {folder: '', stages: [], reviews: new Set(), kind: '', starred: false};
const order = (sort, filters = {}, query = '') =>
  browseAssets(assets, {...base, ...filters}, query, sort).map(a => a.name);
for (const [sort, names] of Object.entries({
  'name-asc': ['Alpha', 'Beta', 'Gamma'], 'name-desc': ['Gamma', 'Beta', 'Alpha'],
  'mtime-desc': ['Beta', 'Gamma', 'Alpha'], 'mtime-asc': ['Alpha', 'Gamma', 'Beta'],
  'size-desc': ['Beta', 'Gamma', 'Alpha'], 'size-asc': ['Alpha', 'Gamma', 'Beta'],
  status: ['Alpha', 'Beta', 'Gamma'],
})) assert.deepEqual(order(sort), names);
assert.deepEqual(order('name-asc', {kind: 'model', starred: true, reviews: new Set(['changes']),
  folder: 'Props/Alpha/Work/Textures', stages: ['blender']}, 'AL pha'), ['Alpha']);
assert.deepEqual(order('name-asc', {kind: 'text', starred: true}), []);
assert.deepEqual(order('name-asc', {starred: true}), ['Alpha', 'Gamma']);
"""
        result = subprocess.run(['node', '--input-type=module', '-e', script, module],
                                input=json.dumps(self.get('/api/assets')['assets']), text=True,
                                capture_output=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_batch_updates_once_and_exports_selected_reviews(self):
        markup = f'{ART}/_AssetHub/markups/example.png'
        fixture(self.root, STORE, {self.alpha: {'status': 'changes', 'notes': 'keep', 'tags': ['old'],
                                               'markups': [markup], 'history': [{'notes': 'old'}]}})
        ids = [self.alpha, self.beta, self.alpha]
        replace = Path.replace
        with patch.object(Path, 'replace', autospec=True, side_effect=replace) as commit:
            result = self.batch(ids, status='approved', add_tag='new', remove_tag='old', starred=True)
            self.assertEqual(commit.call_count, 1)
        self.assertEqual(result['updated'], 2)
        for key in (self.alpha, self.beta):
            record = result['reviews'][key]
            self.assertEqual((record['status'], record['tags'], record['starred']), ('approved', ['new'], True))
            self.assertEqual(record['history'][-1]['status'], 'approved')
            self.assertTrue(record['history'][-1]['starred'])
        self.assertEqual(result['reviews'][self.alpha]['notes'], 'keep')
        self.assertEqual(result['reviews'][self.alpha]['markups'],
                         [{'path': markup, 'kind': 'image_markup', 'created_at': None}])
        self.assertEqual(len(result['reviews'][self.alpha]['history']), 2)
        self.assertEqual(len(result['reviews'][self.beta]['history']), 1)
        self.assertEqual(json.loads(self.store.read_bytes()), {
            asset: {key: value for key, value in review.items() if key != 'round_state'}
            for asset, review in result['reviews'].items()})
        selected = self.request('/api/reviews/export', 'POST', {'asset_ids': [self.alpha, self.gamma]})[0]
        self.assertEqual(selected[self.alpha], result['reviews'][self.alpha])
        self.assertEqual(selected[self.gamma], dict(status='unreviewed', notes='', tags=[], starred=False))
        self.assertEqual(set(selected), {self.alpha, self.gamma})
        with patch.object(Path, 'replace', side_effect=AssertionError('no-op cannot replace the store')):
            self.assertEqual(self.batch(ids, starred=True)['updated'], 0)
        self.assertEqual(self.batch(ids, status='unreviewed', remove_tag='new', starred=False)['updated'], 2)
        self.assertEqual(self.get('/api/review', id=self.beta)['tags'], [])

    def test_bad_asset_tag_overflow_and_failed_replace_roll_back_entire_batch(self):
        fixture(self.root, STORE, {self.alpha: {'status': 'changes', 'tags': ['old']},
                                   self.beta: {'status': 'hold', 'tags': [str(i) for i in range(16)]}})
        raw = self.store.read_bytes()
        ids = [self.alpha, self.beta]
        data = {'asset_ids': ids, 'status': 'approved'}
        self.request('/api/reviews/batch', 'POST', data, {'X-Asset-Hub': ''}, expected=403)
        self.batch([self.alpha, 'Props/Missing'], status='approved', expected=404)
        self.batch(ids, status='approved', add_tag='overflow', expected=400)
        self.batch(ids, starred=1, expected=400)
        with patch('pathlib.Path.replace', side_effect=PermissionError('fixture batch replacement failure')):
            self.batch(ids, status='approved', expected=500)
        self.assertEqual(self.store.read_bytes(), raw)
        self.assertEqual(list(self.store.parent.glob('.reviews-*.tmp')), [])
        first = self.get('/api/asset', id=self.alpha)
        self.assertEqual((first['status'], first['tags']), ('changes', ['old']))

    def test_disk_signature_tracks_file_changes_without_rescanning_or_mixing_review_state(self):
        endpoint = '/api/catalog/signature'
        before = self.get('/api/assets')['signature']
        with patch.object(Catalog, 'scan', side_effect=AssertionError('poll must not load the catalog')):
            unchanged = self.get(endpoint)
            self.assertEqual(unchanged['signature'], before)
            fixture(self.root, STORE, {self.alpha: {'starred': True, 'status': 'changes'}})
            polled = self.get(endpoint)
            self.assertEqual(polled['signature'], unchanged['signature'])
            self.assertEqual(polled['unsent_count'], 1)
            path = fixture(self.root, f'{self.nested}/change.txt', b'first')
            self.addCleanup(path.unlink, missing_ok=True)
            added = self.get(endpoint)
            self.assertEqual(added['files'], unchanged['files'] + 1)
            self.assertNotEqual(added['signature'], unchanged['signature'])
            parent_time = path.parent.stat().st_mtime_ns
            path.write_bytes(b'again')
            os.utime(path, ns=(0, path.stat().st_mtime_ns + 2_000_000_000))
            self.assertEqual(path.parent.stat().st_mtime_ns, parent_time)
            edited = self.get(endpoint)
            self.assertNotEqual(edited['signature'], added['signature'])
            self.assertEqual(edited['files'], added['files'])
            renamed = path.with_name('renamed.txt')
            path.rename(renamed)
            self.addCleanup(renamed.unlink, missing_ok=True)
            os.utime(renamed.parent, ns=(parent_time, parent_time))
            self.assertNotEqual(self.get(endpoint)['signature'], edited['signature'])
            renamed.unlink()
            self.assertEqual(self.get(endpoint)['files'], unchanged['files'])

    def test_change_signals_stay_put_for_activity_the_page_does_not_show(self):
        endpoint = '/api/catalog/signature'
        path = fixture(self.root, f'{self.nested}/touched.txt', b'same')
        self.addCleanup(path.unlink, missing_ok=True)
        answers = {self.alpha: {'starred': True}}
        store = fixture(self.root, STORE, answers)
        before = self.get(endpoint)
        stamp = path.stat().st_mtime_ns
        # Attributes and a replaced-but-identical file are activity, not a change on screen.
        self.addCleanup(os.chmod, path, 0o666)
        os.chmod(path, 0o444)
        self.assertEqual(self.get(endpoint)['signature'], before['signature'])
        os.chmod(path, 0o666)
        os.utime(path, ns=(stamp + 5_000_000_000, stamp))
        self.assertEqual(self.get(endpoint)['signature'], before['signature'])
        fixture(self.root, STORE, answers)
        os.utime(store, ns=(0, store.stat().st_mtime_ns + 5_000_000_000))
        self.assertEqual(self.get(endpoint)['review_revision'], before['review_revision'])
        fixture(self.root, STORE, {self.alpha: {'starred': False, 'status': 'changes'}})
        self.assertNotEqual(self.get(endpoint)['review_revision'], before['review_revision'])


class OpenRecordValidation(unittest.TestCase):
    ref = f'{ALPHA}/Work/file.obj'

    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.paths = Paths(self.root, FIXTURE_CONFIG)
        self.roots = self.paths.edit_roots
        self.source = fixture(self.root, self.ref, b'original')
        self.expected = self.source.lstat()

    def test_descriptor_change_time_is_compared_only_to_descriptor_change_time(self):
        fstat = os.fstat
        ctime = self.expected.st_ctime_ns + 1

        def descriptor_stat(fd):
            info = fstat(fd)
            return SimpleNamespace(st_mode=info.st_mode, st_dev=info.st_dev, st_ino=info.st_ino,
                                   st_size=info.st_size, st_mtime_ns=info.st_mtime_ns, st_ctime_ns=ctime)

        with patch('batch_tools.os.fstat', side_effect=descriptor_stat):
            with open_record(self.paths, self.ref, self.expected, self.roots) as source:
                self.assertEqual(source.read(), b'original')
            with self.assertRaises(HubError) as raised:
                with open_record(self.paths, self.ref, self.expected, self.roots) as source:
                    self.assertEqual(source.read(), b'original')
                    ctime += 1
        self.assertEqual(raised.exception.status, 409)

    def test_open_rejects_a_substituted_file_with_the_same_size_and_mtime(self):
        other = fixture(self.root, f'{BETA}/replacement.obj', b'replaced')
        os.utime(other, ns=(self.expected.st_atime_ns, self.expected.st_mtime_ns))
        open_fd = os.open
        # Substitute the file at open; the checked path still passes both pathname snapshots.
        with patch('batch_tools.os.open', side_effect=lambda path, flags: open_fd(other, flags)):
            with self.assertRaises(HubError) as raised:
                with open_record(self.paths, self.ref, self.expected, self.roots):
                    self.fail('The substituted file was made available to read.')
        self.assertEqual(raised.exception.status, 409)

    def test_open_rejects_a_file_modified_during_read(self):
        with self.assertRaises(HubError) as raised:
            with open_record(self.paths, self.ref, self.expected, self.roots) as source:
                self.assertEqual(source.read(1), b'o')
                with self.source.open('ab') as writer:
                    writer.write(b' appended during read')
        self.assertEqual(raised.exception.status, 409)

    def test_open_rejects_a_directory_and_a_path_outside_allowed_roots(self):
        outside = fixture(self.root, 'outside/file.obj')
        for path, status in ((self.source.parent, 409), (outside, 403)):
            with self.subTest(path=path.name):
                with self.assertRaises(HubError) as raised:
                    with open_record(self.paths, self.paths.rel(path), path.lstat(), self.roots):
                        self.fail(f'Unexpectedly opened {path}.')
                self.assertEqual(raised.exception.status, status)

    def test_open_rejects_a_junction_to_a_file_inside_allowed_roots(self):
        link = self.root / BETA / 'LinkedWork'
        link.parent.mkdir(parents=True)
        target = self.source.parent
        if os.name == 'nt':
            subprocess.run([os.environ['COMSPEC'], '/d', '/c', 'mklink', '/J', str(link), str(target)],
                           check=True, capture_output=True)
            self.addCleanup(link.rmdir)
        else:
            link.symlink_to(target, target_is_directory=True)
            self.addCleanup(link.unlink)
        ref = self.paths.rel(link / self.source.name)
        with self.assertRaises(HubError) as raised:
            with open_record(self.paths, ref, self.expected, self.roots):
                self.fail('The file reached through a junction was made available to read.')
        self.assertEqual(raised.exception.status, 403)


class BatchCTools(HTTPFixture):
    alpha, beta = 'Props/Alpha', 'Props/Beta'
    legacy_ref = f'{STATE}/organization.json'
    collection_ref = f'{STATE}/collections.json'
    filter_ref = f'{STATE}/saved_filters.json'
    preview = '/api/export-zip/preview'
    export = '/api/export-zip'
    org = '/api/organization'

    def setUp(self):
        for ref in (self.legacy_ref, self.collection_ref, self.filter_ref):
            (self.root / ref).unlink(missing_ok=True)
        self.source = fixture(self.root, f'{ALPHA}/Work/sample.obj', b'123456789')
        self.twin = fixture(self.root, f'{BETA}/Work/copy.obj', b'123456789')
        self.decoy = fixture(self.root, f'{ALPHA}/Renders/different.obj', b'987654321')
        self.unique = fixture(self.root, f'{BETA}/Renders/unique.obj', b'different size')
        self.get('/api/assets')

    def post(self, path, body, expected=200):
        return self.request(path, 'POST', body, expected=expected)[0]

    def collection(self, **data):
        return self.post('/api/collections', data)

    def test_collection_crud_membership_and_store_read_by_fresh_hub(self):
        self.assertEqual(self.get(self.org), {'collections': [], 'filters': []})
        store = self.root / self.collection_ref
        self.assertFalse(store.exists())
        reviews_file = fixture(self.root, STORE, {self.alpha: {'status': 'hold'}})
        self.addCleanup(reviews_file.unlink)
        reviews_before = reviews_file.read_bytes()
        state = self.collection(op='create', name='  전달 모음 ')
        collection = state['collections'][0]
        id = collection['id']
        self.assertEqual(collection['name'], '전달 모음')
        self.collection(op='add', id=id, asset_ids=[self.alpha])
        state = self.collection(op='add', id=id, asset_ids=[self.alpha, self.beta, self.beta])
        self.assertEqual(state['collections'][0]['asset_ids'], [self.alpha, self.beta])
        self.post('/api/collections', dict(op='add', id=id, asset_ids=[self.alpha, 'Props/Gone']), 404)
        self.post('/api/collections', dict(op='create', name='전달 모음'), 409)
        with create_server(self.root, 0, FIXTURE_CONFIG) as restarted:
            self.assertEqual(restarted.hub.organization.read(), state)
        self.assertEqual(read_json(store), state['collections'])
        state = self.collection(op='rename', id=id, name='다시 전달')
        self.assertEqual(state['collections'][0], {'id': id, 'name': '다시 전달', 'asset_ids': [self.alpha, self.beta]})
        state = self.collection(op='remove', id=id, asset_ids=[self.alpha])
        self.assertEqual(state['collections'][0]['asset_ids'], [self.beta])
        self.assertEqual(self.collection(op='delete', id=id)['collections'], [])
        self.assertEqual((self.root / STORE).read_bytes(), reviews_before)
        self.assertEqual(self.source.read_bytes(), self.twin.read_bytes())

    def test_saved_filter_crud_and_failed_atomic_write_preserve_existing_state(self):
        preset = dict(query='Alpha .obj', category='Props', status='hold', type='model', sort='mtime-desc',
                      starred=True, folder='Props/Alpha/Work', stages=['render', 'blender'])
        endpoint = '/api/saved-filters'
        state = self.post(endpoint, dict(op='create', name='검토 대상', filter=preset))
        id = state['filters'][0]['id']
        self.assertEqual(state['filters'][0]['filter'], {**preset, 'stages': ['blender', 'render']})
        self.assertEqual(self.get(self.org), state)
        store = self.root / self.filter_ref
        old = store.read_bytes()
        self.post(endpoint, dict(op='create', name='잘못된 필터', filter={**preset, 'folder': '../outside'}), 403)
        self.post(endpoint, dict(op='create', name='잘못된 필터', filter={**preset, 'sort': 'unknown'}), 400)
        with patch.object(Path, 'replace', side_effect=PermissionError('fixture replacement denied')):
            self.post(endpoint, dict(op='rename', id=id, name='저장 실패'), 500)
        self.assertEqual(store.read_bytes(), old)
        self.assertEqual(list(store.parent.glob('.organization-*.tmp')), [])
        self.assertEqual(self.post(endpoint, dict(op='rename', id=id, name='재검토'))['filters'][0]['name'], '재검토')
        self.assertEqual(self.post(endpoint, dict(op='delete', id=id))['filters'], [])

    def test_legacy_organization_remains_readable_until_each_kind_is_saved(self):
        old = dict(collections=[dict(id='release', name='Release', asset_ids=[self.alpha])],
                   filters=[dict(id='wip', name='WIP', filter={'query': 'work'})])
        store = fixture(self.root, self.legacy_ref, old)
        before = self.get(self.org)
        self.assertEqual(before['collections'], old['collections'])
        self.assertEqual(before['filters'][0]['filter']['query'], 'work')
        changed = self.collection(op='delete', id='release')
        self.assertEqual(changed, {'collections': [], 'filters': before['filters']})
        self.assertEqual(self.get(self.org), changed)
        self.assertEqual(read_json(store), old)

    def test_old_engine_stage_is_migrated_on_load(self):
        row = {'id': 'engine-linked', 'name': 'Linked', 'filter': {'stages': ['blender', 'ue']}}
        encoded = json.dumps([row]).encode()
        for state_ref in (self.filter_ref, self.legacy_ref):
            with self.subTest(state=state_ref):
                legacy = state_ref == self.legacy_ref
                source = fixture(self.root, state_ref, dict(collections=[], filters=[row]) if legacy else encoded)
                before = source.read_bytes()
                store = self.root / self.filter_ref
                filters = self.get(self.org)['filters']
                self.assertEqual(filters[0]['filter']['stages'], ['blender', 'engine'])
                self.assertEqual(read_json(store), filters)
                if legacy:
                    self.assertEqual(source.read_bytes(), before)
                modified = store.stat().st_mtime_ns
                self.assertEqual(self.get(self.org)['filters'], filters)
                self.assertEqual(store.stat().st_mtime_ns, modified)
                store.unlink()
        self.post('/api/saved-filters', dict(op='create', name='Old key', filter={'stages': ['ue']}), 400)

    def test_invalid_store_is_reported_without_overwriting(self):
        for corrupt in (b'{', b'\xff\xfe', b'[null]'):
            with self.subTest(corrupt=corrupt):
                store = fixture(self.root, self.collection_ref, corrupt)
                result = self.get(self.org)
                self.assertEqual((result['collections'], result['filters']), ([], []))
                self.assertEqual(result['warning'], msg('could_not_read_collections_json_saved_filters'))
                self.post('/api/collections', {'op': 'create', 'name': 'do not overwrite'}, 409)
                self.assertEqual(store.read_bytes(), corrupt)

    def test_zip_preview_and_collection_download_preserve_relative_files_and_sources(self):
        id = self.collection(op='create', name='전달')['collections'][0]['id']
        self.collection(op='add', id=id, asset_ids=[self.alpha, self.beta])
        # A catalogued asset file removed after browsing is named in the preview, not opened.
        self.decoy.unlink()
        data = {'collection_id': id}
        plan = self.post(self.preview, data)
        expected = {self.source, self.twin, self.unique}
        names = {path.relative_to(self.root).as_posix(): path.read_bytes() for path in expected}
        self.assertEqual({x['path'] for x in plan['files']}, set(names))
        self.assertEqual(plan['total_bytes'], sum(map(len, names.values())))
        self.assertEqual([item['path'] for item in plan['missing']], [f'{ALPHA}/Renders/different.obj'])
        self.assertEqual(plan['skipped'], [])
        archive, headers = self.request(self.export, 'POST', {**data, 'preview': plan['preview']})
        self.assertEqual(headers.get_content_type(), 'application/zip')
        self.assertIn('attachment', headers['Content-Disposition'])
        with ZipFile(BytesIO(archive)) as handle:
            self.assertEqual({name: handle.read(name) for name in handle.namelist()}, names)
        self.assertEqual({path.relative_to(self.root).as_posix(): path.read_bytes() for path in expected}, names)
        self.unique.write_bytes(b'changed after preview')
        self.post(self.export, {**data, 'preview': plan['preview']}, 409)

    def test_zip_paths_cap_and_post_boundary(self):
        for endpoint in (self.preview, self.export, '/api/duplicates'):
            for bad in ('../outside', r'..\outside', '/etc/passwd', 'C:/outside'):
                with self.subTest(endpoint=endpoint, bad=bad):
                    self.post(endpoint, {'asset_ids': [bad]}, 403)
            self.post(endpoint, {'asset_ids': [self.alpha], 'path': f'{BETA}/Work/copy.obj'}, 400)
            self.request(endpoint, 'POST', {'asset_ids': [self.alpha]}, {'X-Asset-Hub': ''}, expected=403)
        data = {'asset_ids': [self.alpha]}
        with patch('batch_tools.ZIP_LIMIT', 8):
            self.assertTrue(self.post(self.preview, data)['over_limit'])
            self.post(self.export, data, 413)
        self.assertEqual(self.source.read_bytes(), b'123456789')

    def test_links_swapped_into_the_catalog_are_not_exported_or_hashed(self):
        outside = fixture(self.root, 'outside/Work/sample.obj', self.source.read_bytes())
        link = self.source.parent
        link.rename(link.with_name('RenamedWork'))
        self.addCleanup(link.with_name('RenamedWork').rename, link)
        if os.name == 'nt':
            subprocess.run([os.environ['COMSPEC'], '/d', '/c', 'mklink', '/J', str(link), str(outside.parent)],
                           check=True, capture_output=True)
            self.addCleanup(link.rmdir)
        else:
            link.symlink_to(outside.parent, target_is_directory=True)
            self.addCleanup(link.unlink)
        data = {'asset_ids': [self.alpha, self.beta]}
        for report in (self.post(self.preview, data), self.post('/api/duplicates', data)):
            self.assertEqual([item['path'] for item in report['skipped']], [f'{ALPHA}/Work/sample.obj'])
        self.assertEqual(self.post('/api/duplicates', data)['groups'], [])
        archive, _ = self.request(self.export, 'POST', data)
        with ZipFile(BytesIO(archive)) as handle:
            self.assertNotIn(f'{ALPHA}/Work/sample.obj', handle.namelist())
        self.assertEqual(outside.read_bytes(), b'123456789')

    def test_exact_duplicates_hash_only_repeated_sizes_and_respect_folder_scope(self):
        data = {'asset_ids': [self.alpha, self.alpha, self.beta]}
        with patch('batch_tools.hashlib.file_digest', wraps=file_digest) as hashed:
            report = self.post('/api/duplicates', data)
        self.assertEqual(hashed.call_count, 3)  # The unique-size file is not read by the hasher.
        self.assertEqual(report['skipped'], [])
        self.assertEqual(report['groups'], [dict(size=9, sha256=sha256(b'123456789').hexdigest(),
            files=[dict(path=f'{ALPHA}/Work/sample.obj', asset_ids=[self.alpha], size=9),
                   dict(path=f'{BETA}/Work/copy.obj', asset_ids=[self.beta], size=9)])])
        self.assertEqual(self.post('/api/duplicates', {**data, 'folder': 'Props/Alpha/Work'})['groups'], [])
        self.assertEqual(self.post('/api/duplicates', {'asset_ids': [self.beta]})['groups'], [])
        self.assertEqual(self.decoy.read_bytes(), b'987654321')

    def test_png_metadata_and_jpeg_endianness_without_decoding_pixels(self):
        png_ref = f'{ALPHA}/pixel.png'
        pixel = fixture(self.root, png_ref, png((10, 20, 30)))
        self.addCleanup(pixel.unlink)
        version = str(pixel.stat().st_mtime_ns)
        self.assertEqual(self.get('/api/image-info', path=png_ref, version=version)['header'],
                         dict(format='PNG', width=1, height=1, bit_depth=8, color_type=2))
        bad = bytearray(pixel.read_bytes()); bad[29] ^= 1
        pixel.write_bytes(bad)
        self.assertIsNone(self.get('/api/image-info', path=png_ref)['header'])
        self.request('/api/image-info?' + urlencode({'path': png_ref, 'version': '-1'}), expected=409)
        self.request('/api/image-info?' + urlencode({'path': '../outside.png'}), expected=403)

        def segment(marker, payload):
            return bytes([0xff, marker]) + struct.pack('>H', len(payload) + 2) + payload

        ref = f'{ALPHA}/photo.jpg'
        self.addCleanup((self.root / ref).unlink, missing_ok=True)
        frame = segment(0xc2, struct.pack('>BHHB', 8, 321, 654, 1) + b'\x01\x11\x00')
        for endian, marker in (('<', b'II'), ('>', b'MM')):
            tiff = marker + struct.pack(endian + 'HIHHHIH', 42, 8, 1, 0x0112, 3, 1, 6) + b'\0' * 6
            exif = segment(0xe1, b'Exif\0\0' + tiff)
            with self.subTest(endian=endian):
                fixture(self.root, ref, b'\xff\xd8' + exif + frame + b'\xff\xda')
                expected = dict(format='JPEG', width=654, height=321, bit_depth=8, components=1)
                self.assertEqual(self.get('/api/image-info', path=ref)['header'], {**expected, 'orientation': 6})
                malformed = segment(0xe1, b'Exif\0\0' + marker + struct.pack(endian + 'HI', 42, 0xffffffff))
                fixture(self.root, ref, b'\xff\xd8' + frame + malformed + b'\xff\xda')
                self.assertEqual(self.get('/api/image-info', path=ref)['header'], expected)
        fixture(self.root, ref, b'\xff\xd8\xff\xc0\x00\x10\x08')
        self.assertIsNone(self.get('/api/image-info', path=ref)['header'])


# Tier 1: binary format correctness, path boundaries, exact export and isolated cache writes.
def preview_blend(payload, header=b'BLENDER-v405', block=struct.Struct('<4sI16x')):
    return (header + block.pack(b'REND', 4) + b'\0' * 4 +
            (block.pack(b'TEST', len(payload)) + payload if payload is not None else b'') + block.pack(b'ENDB', 0))


BOTTOM = b'\xff\x00\x00\xff'
TOP = b'\x00\x00\xff\x80'
PREVIEW = struct.pack('<II', 1, 2) + BOTTOM + TOP


class SQLiteIndex(unittest.TestCase):
    # Tier 1: rebuilding the derived index must not affect what the APIs return.
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name).resolve()
        self.db = self.root / STATE / CACHE_FILE
        self.model = f'{ALPHA}/Work/Part.obj'
        self.manifest = f'{ALPHA}/Work/manifest.json'
        self.package = f'{CONTENT}/Alpha/SM_Part.uasset'
        self.blend = f'{BETA}/preview.blend'
        fixture(self.root, self.model, b'o Part\nv 0 0 0\n')
        fixture(self.root, self.manifest, {'bounds_cm': [1, 2, 3], 'parts': [{'file': 'Part.obj', 'size_cm': [4, 5, 6]}]})
        fixture(self.root, self.package)
        fixture(self.root, f'{QA}/ContentPaths.json', {'path': '/Game/Alpha/SM_Part', 'source': self.model})
        fixture(self.root, f'{ALPHA}/Renders/preview.png', preview_png(1, 1, BOTTOM))
        fixture(self.root, self.blend, preview_blend(None))
        fixture(self.root, f'{BETA}/readme.md', b'# Beta')
        self.authored = {
            STORE: {'Props/Alpha': {'status': 'hold', 'tags': ['reference'], 'starred': True}},
            f'{STATE}/{SETTINGS_FILE}': {}, f'{STATE}/collections.json': b'[]', f'{STATE}/saved_filters.json': b'[]',
            f'{STATE}/{TASTE_LOG}': b'{"question":"keep"}\n', f'{MARKUPS}/keep.png': TOP,
        }
        self.authored = {ref: fixture(self.root, ref, data).read_bytes() for ref, data in self.authored.items()}

    @contextmanager
    def hub(self, config=FIXTURE_CONFIG, *, sqlite=True):
        with create_server(self.root, 0, config) as http:
            serve = Thread(target=http.serve_forever, kwargs={'poll_interval': .02}, daemon=True)
            serve.start()
            try:
                if sqlite:
                    yield http
                else:
                    with (patch.object(http.hub.cache, 'load_catalog', return_value=MISS),
                          patch.object(http.hub.cache, 'store_catalog')):
                        yield http
            finally:
                http.shutdown()
                serve.join()

    def fetch(self, http, endpoint, **options):
        # Reuse the existing HTTP client, without sharing an instance between test servers.
        client = HTTPFixture()
        client.server = SimpleNamespace(server_port=http if isinstance(http, int) else http.server_port)
        return client.request(endpoint, **options)[0]

    def api_snapshot(self, http, asset='Props/Alpha', folder=ALPHA):
        return [self.fetch(http, url) for url in (
            '/api/assets', '/api/tree', '/api/recent', '/api/folder-filter-index', '/api/engine-sync',
            '/api/folder?' + urlencode({'path': folder, 'recursive': 1}),
            '/api/asset?' + urlencode({'id': asset}))]

    def test_catalog_matches_fresh_scan_across_filesystem_changes(self):
        def check(http, asset='Props/Alpha', folder=ALPHA):
            actual = self.api_snapshot(http, asset, folder)
            with self.hub(sqlite=False) as fresh:
                self.assertEqual(actual, self.api_snapshot(fresh, asset, folder))
            return actual

        with self.hub() as http:
            original = check(http)
            manifest = self.root / self.manifest
            manifest.write_bytes(manifest.read_bytes().replace(b'[1, 2, 3]', b'[7, 2, 3]'))
            now = manifest.stat().st_mtime_ns + 2_000_000_000
            os.utime(manifest, ns=(now, now))
            changed = check(http)
            self.assertNotEqual(changed[0]['signature'], original[0]['signature'])
            self.assertEqual(changed[-1]['assembly']['cm'], [7, 2, 3])

            original_model = self.root / self.model
            original_model.write_bytes(b'o Part\nv 0 0 0\nf 1 1 1\n')
            resized = check(http)
            self.assertGreater(resized[0]['assets'][0]['total_size'], changed[0]['assets'][0]['total_size'])

            renamed = original_model.rename(original_model.with_name('Renamed.obj'))
            self.assertIn('Renamed.obj', {f['name'] for f in check(http)[-1]['files']})
            moved = renamed.rename(self.root / BETA / renamed.name)
            self.assertNotIn('Renamed.obj', {f['name'] for f in check(http)[-1]['files']})
            moved.unlink()
            without_model = check(http)
            self.assertNotIn(f'{BETA}/{moved.name}', {f['path'] for f in without_model[3]})
            added = f'{ALPHA}/Work/Added.obj'
            fixture(self.root, added)
            self.assertIn(added, {f['path'] for f in check(http)[3]})
            folder = f'{ART}/Props/Renamed'
            (self.root / ALPHA).rename(self.root / folder)
            self.assertEqual(check(http, 'Props/Renamed', folder)[-1]['id'], 'Props/Renamed')

        self.assertEqual({ref: (self.root / ref).read_bytes() for ref in self.authored}, self.authored)

    def test_scoped_browse_and_detail_see_changes_without_a_full_walk(self):
        folder = f'{ALPHA}/Work'
        url = '/api/folder?' + urlencode({'path': folder})
        with self.hub() as http:
            self.fetch(http, '/api/assets')
            self.fetch(http, url)
            (self.root / self.model).unlink()
            new_ref = f'{folder}/new.obj'
            fixture(self.root, new_ref)
            child = f'{folder}/New'
            fixture(self.root, f'{child}/sound.wav')
            with patch('server.DiskInventory', side_effect=AssertionError('browse walked unrelated directories')):
                direct = self.fetch(http, url)
                detail = self.fetch(http, '/api/asset?id=Props%2FAlpha')
                recursive = self.fetch(http, url + '&recursive=1')
            self.assertIn(new_ref, {f['path'] for f in direct['files']})
            self.assertNotIn(self.model, {f['path'] for f in detail['files']})
            self.assertIn(child, {row['path'] for row in direct['folders']})
            self.assertIn(f'{child}/sound.wav', {f['path'] for f in recursive['files']})
            self.assertEqual(next(f['stages'] for f in recursive['files'] if f['path'].endswith('sound.wav')), ['audio'])

    def test_saving_changes_live_versions_but_does_not_rewrite_the_index(self):
        with self.hub() as http:
            original = self.fetch(http, '/api/assets')
            with closing(sqlite3.connect(self.db)) as db, db:
                db.execute('CREATE TABLE written_assets (name BLOB)')
                db.execute("CREATE TRIGGER audit_assets AFTER INSERT ON derived WHEN NEW.kind='asset-layout' "
                           "BEGIN INSERT INTO written_assets VALUES (NEW.name); END")
            old_database = self.db.read_bytes()
            model = self.root / self.model
            model.write_bytes(model.read_bytes() + b'f 1 1 1\n')
            saved = self.fetch(http, '/api/assets')
            self.assertNotEqual(saved['signature'], original['signature'])
            self.assertGreater(saved['assets'][0]['total_size'], original['assets'][0]['total_size'])
            self.assertEqual(self.db.read_bytes(), old_database)
        with self.hub() as http:
            with patch.object(Catalog, 'scan', side_effect=AssertionError('metadata-only save discarded persisted layout')):
                self.assertEqual(self.fetch(http, '/api/assets'), saved)
            added = f'{ALPHA}/Work/Added.obj'
            fixture(self.root, added)
            self.assertIn(added, {f['path'] for f in self.fetch(http, '/api/folder-filter-index')})
            with closing(sqlite3.connect(self.db)) as db:
                self.assertEqual(db.execute('SELECT name FROM written_assets').fetchall(), [(b'Props/Alpha',)])

    def test_restart_hits_sqlite_and_engine_inputs_do_not_reuse_old_links(self):
        with self.hub() as http:
            cached = self.api_snapshot(http)
            self.assertTrue(cached[-1]['links'][0]['exists'])
        with self.hub() as http, patch.object(Catalog, 'scan', side_effect=AssertionError('persistent index did not load')):
            self.assertEqual(self.api_snapshot(http), cached)
            (self.root / self.package).unlink()
            self.assertFalse(self.fetch(http, '/api/asset?id=Props%2FAlpha')['links'][0]['exists'])
        registry = self.root / QA / 'ContentPaths.json'
        original = registry.stat()
        registry.write_bytes(registry.read_bytes().replace(b'SM_Part', b'SM_Next'))
        os.utime(registry, ns=(original.st_atime_ns, original.st_mtime_ns))
        with self.hub() as http:
            self.assertEqual(self.fetch(http, '/api/asset?id=Props%2FAlpha')['links'][0]['path'], '/Game/Alpha/SM_Next')
        fixture(self.root, f'{CONTENT}/Part.prefab')
        config = dict(FIXTURE_CONFIG, engine='custom', engine_extensions=['.prefab'], engine_prefix='one')
        for prefix in ('one', 'two'):
            with self.hub({**config, 'engine_prefix': prefix}) as http:
                listing = self.fetch(http, '/api/engine-sync')
                self.assertEqual(listing['assets']['Props/Alpha'][0]['path'], f'{prefix}/Part.prefab')
        with self.hub(dict(FIXTURE_CONFIG, engine=None)) as http:
            self.assertIsNone(self.fetch(http, '/api/assets')['engine'])
            self.assertEqual(self.fetch(http, '/api/asset?id=Props%2FAlpha')['links'], [])

    def test_recovers_from_schema_change_deletion_and_corruption_while_running(self):
        with self.hub() as http:
            baseline = self.fetch(http, '/api/assets')
            def change_version():
                before = self.db.stat()
                with closing(sqlite3.connect(self.db)) as db, db:
                    db.execute(f'PRAGMA user_version={SCHEMA_VERSION + 1}')
                # An in-place SQLite header write can share the preceding write's Linux timestamp.
                os.utime(self.db, ns=(before.st_atime_ns, before.st_mtime_ns + 2_000_000_000))
            for damage in (change_version, self.db.unlink, lambda: self.db.write_bytes(b'not SQLite')):
                with self.subTest(damage=damage):
                    damage()
                    self.assertEqual(self.fetch(http, '/api/assets'), baseline)
                    with closing(sqlite3.connect(self.db)) as db:
                        self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0], SCHEMA_VERSION)
                        self.assertEqual(db.execute('PRAGMA integrity_check').fetchone()[0], 'ok')

    def test_unavailable_cache_warns_once_and_listing_still_tracks_disk(self):
        self.db.mkdir()
        with self.hub() as http:
            for ref in (self.model, f'{BETA}/Added.obj'):
                fixture(self.root, ref)
                listing = self.fetch(http, '/api/assets')
                self.assertEqual(listing['warnings'].count(msg('catalog_cache_unavailable')), 1)
                self.assertIn(ref, {f['path'] for f in self.fetch(http, '/api/folder-filter-index')})
        self.assertTrue(self.db.is_dir())

    def test_cache_clear_forgets_catalog_and_blender_failures_but_not_user_files(self):
        url = '/api/thumb?' + urlencode({'path': self.blend})
        with self.hub() as http:
            self.fetch(http, '/api/assets')
            self.fetch(http, url, expected=204)
        with self.hub() as http, patch('server.extract_blend_preview', wraps=extract_blend_preview) as render:
            self.fetch(http, url, expected=204)
            render.assert_not_called()
            with patch('server.BLEND_THUMB_RENDERER', BLEND_THUMB_RENDERER + 1):
                self.fetch(http, url, expected=204)
            self.assertEqual(render.call_count, 1)
            self.fetch(http, url, expected=204)
            self.assertEqual(render.call_count, 2)
            self.fetch(http, '/api/thumb-cache', method='DELETE', headers={'X-Asset-Hub': '1'})
            with closing(sqlite3.connect(self.db)) as db:
                self.assertEqual(db.execute('SELECT count(*) FROM derived').fetchone()[0], 0)
            self.fetch(http, url, expected=204)
            self.assertEqual(render.call_count, 3)
            fixture(self.root, self.blend, preview_blend(PREVIEW))
            self.assertTrue(valid_png(self.fetch(http, url)))
        self.assertEqual({ref: (self.root / ref).read_bytes() for ref in self.authored}, self.authored)

    def test_persisted_index_still_rejects_hidden_and_redirected_sources(self):
        target = fixture(self.root, 'Outside/Private.obj')
        link = self.root / ALPHA / 'Work'
        ref = self.model
        with self.hub() as http:
            self.assertIn(ref, {f['path'] for f in self.fetch(http, '/api/folder-filter-index')})
        (self.root / ref).unlink()
        (self.root / self.manifest).unlink()
        link.rmdir()
        # Replace a previously allowed path after the index has been persisted.
        target.rename(target.with_name('Part.obj'))
        if os.name == 'nt':
            subprocess.run([os.environ['COMSPEC'], '/d', '/c', 'mklink', '/J', str(link), str(target.parent)],
                           check=True, capture_output=True)
            self.addCleanup(link.rmdir)
        else:
            link.symlink_to(target.parent, target_is_directory=True)
            self.addCleanup(link.unlink)
        fixture(self.root, f'{ALPHA}/.hidden/Hidden.obj')
        with self.hub() as http:
            files = self.fetch(http, '/api/folder-filter-index')
            self.assertNotIn(ref, {f['path'] for f in files})
            self.assertNotIn(f'{ALPHA}/.hidden/Hidden.obj', {f['path'] for f in files})
            self.fetch(http, '/api/file?' + urlencode({'path': ref}), expected=403)
            self.fetch(http, '/api/thumb?' + urlencode({'path': ref}), expected=403)
            self.fetch(http, '/api/file?path=Outside%2FPart.obj', expected=403)

    def test_concurrent_requests_share_one_walk_then_see_new_changes(self):
        from concurrent.futures import Future
        from catalog import DiskInventory

        joined = Event()
        class ObservedFuture(Future):
            def result(self, *args, **kwargs):
                if not self.done():
                    joined.set()
                return super().result(*args, **kwargs)

        entered = Event()
        def walk(paths):
            entered.set()
            if not joined.wait(3):
                self.fail('Concurrent request did not join the in-flight scan')
            return DiskInventory(paths)

        with self.hub() as http, ThreadPoolExecutor(2) as workers, patch('server.Future', ObservedFuture):
            with patch('server.DiskInventory', side_effect=walk) as scan:
                listing = workers.submit(self.fetch, http, '/api/assets')
                self.assertTrue(entered.wait(3))
                polling = workers.submit(self.fetch, http, '/api/catalog/signature')
                self.assertEqual(listing.result(4)['signature'], polling.result(4)['signature'])
                scan.assert_called_once()
            fixture(self.root, f'{BETA}/after.obj')
            self.assertNotEqual(self.fetch(http, '/api/assets')['signature'], listing.result()['signature'])

    def test_two_hub_processes_can_rebuild_and_share_one_database(self):
        script = '''
import json, sys, threading
from pathlib import Path
from server import create_server
with create_server(Path(sys.argv[1]), 0, json.loads(sys.argv[2])) as server:
    worker = threading.Thread(target=server.serve_forever, kwargs={'poll_interval': .02})
    worker.start()
    print(server.server_port, flush=True)
    sys.stdin.read()
    server.shutdown()
    worker.join()
'''
        processes, ports = [], []
        try:
            for _ in range(2):
                proc = subprocess.Popen([sys.executable, '-B', '-c', script, str(self.root), json.dumps(FIXTURE_CONFIG)],
                                        cwd=HERE, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                processes.append(proc)
                ready = Queue()
                Thread(target=lambda stream=proc.stdout, result=ready: result.put(stream.readline()), daemon=True).start()
                ports.append(int(ready.get(timeout=5)))
            self.db.write_bytes(b'concurrent corrupt cache')
            with ThreadPoolExecutor(2) as workers:
                listings = list(workers.map(lambda port: self.fetch(port, '/api/assets'), ports))
            self.assertEqual(listings[0], listings[1])
            self.assertNotIn(msg('catalog_cache_unavailable'), listings[0]['warnings'])
            fixture(self.root, f'{BETA}/new.txt')
            with ThreadPoolExecutor(2) as workers:
                after = list(workers.map(lambda port: self.fetch(port, '/api/assets'), ports))
            self.assertEqual(after[0], after[1])
            self.assertNotEqual(after[0]['signature'], listings[0]['signature'])
        finally:
            for proc in processes:
                proc.stdin.close()
                try:
                    proc.wait(5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
                proc.stdout.close()
                stderr = proc.stderr.read()
                proc.stderr.close()
                self.assertEqual(proc.returncode, 0, stderr)


class BlendPreview(unittest.TestCase):
    def test_decodes_test_block_and_flips_rows(self):
        for header, block in ((b'BLENDER-v405', '<4sI16x'), (b'BLENDER_V405', '>4sI12x'),
                              (b'BLENDER17-01v0503', '<4s12xQ8x')):
            with self.subTest(header=header):
                png = extract_blend_preview(BytesIO(preview_blend(PREVIEW, header, struct.Struct(block))))
                self.assertTrue(valid_png(png))
                self.assertEqual(struct.unpack_from('>II', png, 16), (1, 2))
                self.assertEqual(zlib.decompress(png[41:41 + struct.unpack_from('>I', png, 33)[0]]), b'\0' + TOP + b'\0' + BOTTOM)

    def test_decodes_gzip_and_rejects_no_preview_zstd_or_invalid_data(self):
        raw = preview_blend(PREVIEW)
        self.assertEqual(extract_blend_preview(BytesIO(gzip.compress(raw))), extract_blend_preview(BytesIO(raw)))
        for invalid in (preview_blend(None), b'\x28\xb5\x2f\xfd' + raw, b'\x1f\x8b',
                        preview_blend(struct.pack('<II', 1025, 2) + BOTTOM + TOP), preview_blend(PREVIEW[:-1]),
                        raw[:-27]):
            with self.subTest(invalid=invalid[:17]):
                self.assertIsNone(extract_blend_preview(BytesIO(invalid)))


class BlendPreviewAPI(HTTPFixture):
    def test_hanging_preview_is_reaped_without_delaying_another_file(self):
        slow = fixture(self.root, f'{ALPHA}/Blend/Slow.blend')
        fast = fixture(self.root, f'{ALPHA}/Blend/Fast.blend')
        slow_url, fast_url = (
            '/api/blend-preview?' + urlencode({'path': path.relative_to(self.root).as_posix()})
            for path in (slow, fast))
        glb = struct.pack('<4sIII4s', b'glTF', 2, 24, 4, b'JSON') + b'{}  '
        started = Queue()
        launch_options = []
        popen = subprocess.Popen

        def launch(args, **options):
            launch_options.append(options)
            if Path(args[3]) == slow and len(launch_options) == 1:
                child = popen([sys.executable, '-B', '-c', 'import time; time.sleep(10)'], **options)
                started.put(child)
                return child
            expr = args[-1].split('filepath=', 1)[1].rsplit(', export_format=', 1)[0]
            script = f'from pathlib import Path; Path({literal_eval(expr)!r}).write_bytes({glb!r})'
            return popen([sys.executable, '-B', '-c', script], **options)

        with (patch('server.blender_executable', return_value=Path('blender')),
              patch('server.BLEND_PREVIEW_TIMEOUT', 2),
              patch('server.subprocess.Popen', side_effect=launch),
              ThreadPoolExecutor(max_workers=1) as pool):
            waiting = pool.submit(self.request, slow_url, expected=504)
            child = started.get(timeout=3)
            self.assertEqual(self.request(fast_url)[0], glb)
            self.assertIsNone(child.poll(), 'Unrelated preview waited for the stuck Blender child')
            self.assertEqual(waiting.result(timeout=3)[0],
                             {'error': msg('blender_3d_preview_conversion_timed_out')})
            self.assertIsNotNone(child.poll(), 'Timed-out child was left running')
            self.assertEqual(list((self.root / CACHE_PATH).glob('.blend-*.glb')), [])
            self.assertEqual(self.request(slow_url)[0], glb)
        self.assertEqual(len(launch_options), 3)
        for options in launch_options:
            for stream in ('stdin', 'stdout', 'stderr'):
                self.assertEqual(options[stream], subprocess.DEVNULL)

    def test_converts_tiny_blend_when_blender_is_installed(self):
        try:
            exe = blender_executable()
        except HubError as exc:
            self.skipTest(str(exc))
        ref = f'{BETA}/Blend/Cube.blend'
        source = self.root / ref
        source.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run([str(exe), '--background', '--factory-startup', '--python-expr',
                        f'import bpy; bpy.ops.wm.save_as_mainfile(filepath={str(source)!r})'],
                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0), timeout=10, check=True)
        data = self.get('/api/blend-preview', path=ref)
        self.assertEqual(struct.unpack_from('<4sII', data), (b'glTF', 2, len(data)))
        size, kind = struct.unpack_from('<I4s', data, 12)
        self.assertEqual(kind, b'JSON')
        self.assertTrue(json.loads(data[20:20 + size])['meshes'])


class StudioNewestAPI(HTTPFixture):
    props = f'{ART}/Props'
    bench = f'{props}/StreetBench'
    model = f'{bench}/Export/Bench.obj'
    render = f'{bench}/Renders/Bench.png'
    notes = f'{bench}/Notes/README.md'
    empty = f'{bench}/Empty'
    stamp = 1_800_000_000

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        for path, seconds in (
            (f'{cls.bench}/Larger.fbx', 0), (cls.render, 10), (cls.model, 20), (cls.notes, 30),
            (f'{cls.props}/Lamp/Lamp.png', 11), (f'{ART}/Monsters/Hound/Hound.png', 5),
            (f'{ART}/Character/Hero/Hero.png', 6), (f'{ART}/Environment/Woods/Woods.png', 7),
            (f'{AUDIO}/Steps/Step.wav', 25), ('DOCS/art/Guide/README.md', 15),
        ):
            file = fixture(cls.root, path, b'x' * (100 if path.endswith('.fbx') else 1))
            os.utime(file, (cls.stamp + seconds,) * 2)
        empty = cls.root / cls.empty
        empty.mkdir()
        os.utime(empty, (cls.stamp + 500,) * 2)
        fixture(cls.root, STORE, {
            'Props/StreetBench': {'status': 'hold'}, 'Props/Lamp': {'status': 'changes'},
            'Monsters/Hound': {'status': 'approved'}, 'Character/Hero': {'status': 'hold'},
        })

    def test_folder_mtime_counts_descendants_but_hero_prefers_newest_visual(self):
        bench = next(row for row in self.get('/api/folder', path=self.props)['folders'] if row['path'] == self.bench)
        self.assertEqual((bench['mtime'], bench['size'], bench['file_count']), (self.stamp + 30, 103, 4))
        self.assertEqual(bench['hero']['path'], self.model)
        self.assertEqual(bench['hero']['mtime'], self.stamp + 20)
        self.assertEqual(bench['hero']['asset_folder'], self.bench)
        self.assertEqual(bench['hero']['asset_name'], 'StreetBench')
        self.assertIn(self.render, bench['preview_url'])
        folder = self.get('/api/folder', path=self.bench)
        self.assertEqual(folder['hero']['path'], self.model)
        empty = next(row for row in folder['folders'] if row['path'] == self.empty)
        self.assertEqual(empty['mtime'], self.stamp + 500)
        self.assertIsNone(empty['hero'])

    def test_folder_status_prefers_linked_review_and_rolls_up_unowned_categories(self):
        statuses = {row['name']: row['review_status'] for row in self.get('/api/folder', path=ART)['folders']}
        self.assertEqual(statuses, {'Props': 'changes', 'Monsters': 'approved', 'Character': 'hold',
                                    'Environment': 'unreviewed'})
        assets = {row['name']: row['review_status'] for row in self.get('/api/folder', path=self.props)['folders']}
        self.assertEqual(assets, {'StreetBench': 'hold', 'Lamp': 'changes'})

    def test_recent_orders_across_roots_and_exposes_ownership_and_preview(self):
        rows = self.get('/api/recent', limit=5)['files']
        self.assertEqual([row['path'] for row in rows],
                         [self.notes, f'{AUDIO}/Steps/Step.wav', self.model, 'DOCS/art/Guide/README.md',
                          f'{self.props}/Lamp/Lamp.png'])
        model = rows[2]
        self.assertEqual(model['parent_label'], 'Props / StreetBench')
        self.assertEqual(model['folder'], f'{self.bench}/Export')
        self.assertEqual(model['asset_folder'], self.bench)
        self.assertEqual(model['asset_id'], 'Props/StreetBench')
        self.assertEqual(model['review_status'], 'hold')
        self.assertEqual(rows[1]['review_status'], 'unreviewed')
        self.assertEqual(model['mtime'], self.stamp + 20)
        self.assertEqual((model['name'], model['kind'], model['ext'], model['size']), ('Bench.obj', 'model', '.obj', 1))
        self.assertTrue(model['previewable'])
        self.assertIn('Bench.obj', model['thumb_url'])
        self.assertEqual([row['path'] for row in self.get('/api/recent', root='source_art', kind='image', limit=2)['files']],
                         [f'{self.props}/Lamp/Lamp.png', self.render])
        for query in ('limit=0', 'limit=foo', 'kind=folder', 'root=unknown'):
            with self.subTest(query=query):
                self.request('/api/recent?' + query, expected=400)


class StudioBrowseAPI(HTTPFixture):
    studio = f'{ART}/Props/Studio'
    nested = f'{studio}/Export'
    model = f'{nested}/Model.obj'
    blend = f'{studio}/Preview.blend'
    no_preview = f'{studio}/Empty.blend'
    docs = f'{studio}/LICENSE'

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        fixture(cls.root, cls.model, b'v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n')
        fixture(cls.root, cls.blend, gzip.compress(preview_blend(PREVIEW)))
        fixture(cls.root, cls.no_preview, preview_blend(None))
        fixture(cls.root, cls.docs, b'Attribution required')
        fixture(cls.root, f'{cls.studio}/raw.data', b'opaque')
        fixture(cls.root, f'{cls.studio}/.hidden/file.obj')
        fixture(cls.root, f'{cls.studio}/__pycache__/ignored.png')
        fixture(cls.root, STORE, {'Props/Studio': {'status': 'hold', 'notes': 'Keep this file'}})
        fixture(cls.root, f'{AUDIO}/Footsteps/Shoe.wav')
        fixture(cls.root, 'DOCS/art/Guide/README.md', b'# Guide')
        fixture(cls.root, f'{QA}/unlisted.fbx')
        (cls.root / cls.studio / 'EmptyFolder').mkdir()

    def test_real_tree_direct_and_recursive_counts(self):
        roots = self.get('/api/tree')
        self.assertEqual([root['library'] for root in roots], ['source_art', 'source_audio', 'art_docs'])
        self.assertEqual([root['name'] for root in roots], ['SourceArt', 'SourceAudio', 'ArtDocs'])
        studio = roots[0]['children'][0]['children'][0]
        self.assertEqual(studio['path'], self.studio)
        self.assertEqual((studio['file_count'], studio['direct_files']), (5, 4))
        self.assertEqual([(node['name'], node['file_count']) for node in studio['children']], [('EmptyFolder', 0), ('Export', 1)])

    def test_folder_resolves_breadcrumbs_types_and_review_ownership(self):
        root = self.get('/api/folder', path='all')
        self.assertEqual([item['name'] for item in root['folders']], ['SourceArt', 'SourceAudio', 'ArtDocs'])
        self.assertEqual(root['files'], [])
        direct = self.get('/api/folder', path=self.studio)
        rows = {item['name']: item for item in direct['files']}
        self.assertEqual(list(rows), ['Empty.blend', 'LICENSE', 'Preview.blend', 'raw.data'])
        self.assertEqual((rows['LICENSE']['kind'], rows['raw.data']['kind']), ('text', 'other'))
        self.assertEqual(self.get('/api/text', path=self.docs)['text'], 'Attribution required')
        self.assertEqual(direct['sidecar'], self.docs)
        self.assertEqual(self.get('/api/folder', path=f'{ART}/Props')['folders'][0]['sidecar'], self.docs)
        self.assertEqual(direct['folders'][1]['review_status'], 'hold')
        nested = self.get('/api/folder', path=self.nested)
        self.assertEqual([crumb['name'] for crumb in nested['breadcrumbs']], ['SourceArt', 'Props', 'Studio', 'Export'])
        self.assertEqual(nested['parent'], self.studio)
        self.assertEqual(nested['asset_id'], 'Props/Studio')
        model = nested['files'][0]
        self.assertEqual((model['path'], model['kind'], model['previewable']), (self.model, 'model', True))
        self.assertIn('v=' + model['version'], model['thumb_url'])
        self.assertEqual({row['path'] for row in self.get('/api/folder', path=self.studio, recursive=1)['files']},
                         {self.model, self.blend, self.no_preview, self.docs, f'{self.studio}/raw.data'})

    def test_folder_and_thumbnail_refuse_paths_outside_editable_tree(self):
        for path in ('../elsewhere', f'{ART}/../Content', QA, f'{ART}/_AssetHub', f'{self.studio}/.hidden'):
            with self.subTest(path=path):
                self.request('/api/folder?' + urlencode({'path': path}), expected=403)
        for path in ('../model.fbx', f'{QA}/unlisted.fbx', f'{self.studio}/.hidden/file.obj'):
            with self.subTest(path=path):
                self.request('/api/thumb?' + urlencode({'path': path, 'v': '0'}), method='POST',
                             body=b'not-PNG', headers={'Content-Type': 'image/png'}, expected=403)

    def test_thumbnail_upload_version_validation_and_isolated_clear(self):
        original = (self.root / self.model).read_bytes()
        reviews = (self.root / STORE).read_bytes()
        png = extract_blend_preview(BytesIO(preview_blend(PREVIEW)))
        version = str((self.root / self.model).stat().st_mtime_ns)
        url = '/api/thumb?' + urlencode({'path': self.model, 'v': version})
        headers = {'Content-Type': 'image/png'}
        self.request(url, expected=204)
        self.request(url, method='POST', body=b'not-PNG', headers=headers, expected=400)
        # The server rejects this length before reading the body. Sending the rejected
        # bytes anyway can reset the connection before the client reads the 413 on Windows.
        self.request(url, method='POST', headers={**headers, 'Content-Length': str(MAX_THUMB + 1)}, expected=413)
        self.request(url.replace(version, '0'), method='POST', body=png, headers=headers, expected=409)
        self.request('/api/thumb?' + urlencode({'path': self.blend, 'v': version}), method='POST', body=png,
                     headers=headers, expected=403)
        self.request(url, method='POST', body=png, headers=headers, expected=201)
        cached, response = self.request(url)
        self.assertEqual(cached, png)
        self.assertEqual(response.get('Cache-Control'), 'public, max-age=3600')
        self.assertTrue(self.get('/api/folder', path=self.nested)['files'][0]['has_thumb'])
        sound = f'{AUDIO}/Footsteps/Shoe.wav'
        sound_url = '/api/thumb?' + urlencode({'path': sound, 'v': str((self.root / sound).stat().st_mtime_ns)})
        self.request(sound_url, method='POST', body=png, headers=headers, expected=201)
        self.assertEqual(self.request(sound_url)[0], png)
        self.assertTrue(self.get('/api/folder', path=f'{AUDIO}/Footsteps')['files'][0]['has_thumb'])
        blend_url = '/api/thumb?' + urlencode({'path': self.blend})
        self.assertEqual(self.request(blend_url)[0], png)
        self.request('/api/thumb?' + urlencode({'path': self.no_preview}), expected=204)
        unrelated = fixture(self.root, CACHE_PATH / 'keep.txt')
        self.request('/api/thumb-cache', method='DELETE', expected=403)
        report, _ = self.request('/api/thumb-cache', method='DELETE', headers={'X-Asset-Hub': '1'})
        self.assertEqual(report['removed'], 3)
        self.request(url, expected=204)
        self.assertFalse(self.get('/api/folder', path=self.nested)['files'][0]['has_thumb'])
        self.assertTrue(unrelated.is_file())
        self.assertEqual((self.root / self.model).read_bytes(), original)
        self.assertEqual((self.root / STORE).read_bytes(), reviews)

    def test_thumb_cache_rejects_redirected_directory(self):
        # Isolate the cache link from the shared browse fixture and from real project data.
        with TemporaryDirectory() as scratch, create_server(Path(scratch).resolve(), 0, FIXTURE_CONFIG) as isolated:
            root = Path(scratch).resolve()
            original = fixture(root, 'outside/' + thumb_key('outside', 1, 2), b'must not change')
            source = fixture(root, self.model, b'v 0 0 0')
            cache = root / CACHE_PATH
            cache.parent.mkdir(parents=True)
            if os.name == 'nt':
                subprocess.run([os.environ['COMSPEC'], '/d', '/c', 'mklink', '/J', str(cache), str(original.parent)],
                               check=True, capture_output=True, timeout=3)
                remove_link = cache.rmdir
            else:
                cache.symlink_to(original.parent, target_is_directory=True)
                remove_link = cache.unlink
            thread = Thread(target=isolated.serve_forever, kwargs={'poll_interval': .05}, daemon=True)
            thread.start()
            png = extract_blend_preview(BytesIO(preview_blend(PREVIEW)))
            url = '/api/thumb?' + urlencode({'path': self.model, 'v': source.stat().st_mtime_ns})
            headers = {'X-Asset-Hub': '1', 'Content-Type': 'image/png'}
            try:
                for method, endpoint, body in (('DELETE', '/api/thumb-cache', None), ('GET', url, None), ('POST', url, png)):
                    with self.subTest(method=method):
                        with closing(HTTPConnection('127.0.0.1', isolated.server_port, timeout=4)) as connection:
                            connection.request(method, endpoint, body=body, headers=headers)
                            with connection.getresponse() as response:
                                self.assertEqual(response.status, 403, response.read())
                self.assertEqual(list(original.parent.iterdir()), [original])
                self.assertEqual(original.read_bytes(), b'must not change')
            finally:
                isolated.shutdown()
                thread.join(1)
                remove_link()

    def test_zip_uses_exact_browser_file_selection(self):
        request = {'file_paths': [self.docs, self.model]}
        manifest, _ = self.request('/api/export-zip/preview', 'POST', request)
        archive, _ = self.request('/api/export-zip', 'POST', {**request, 'preview': manifest['preview']})
        with ZipFile(BytesIO(archive)) as result:
            self.assertEqual(set(result.namelist()), {self.docs, self.model})
            self.assertEqual(result.read(self.docs), b'Attribution required')
        self.request('/api/export-zip/preview', 'POST', {'file_paths': [f'{QA}/unlisted.fbx']}, expected=403)


class Localization(unittest.TestCase):
    def test_all_messages_have_translations_with_matching_placeholders(self):
        def unique_keys(pairs):
            result = {}
            for key, value in pairs:
                self.assertNotIn(key, result)
                result[key] = value
            return result

        def placeholders(text):
            return set(re.findall(r'\{(\w+)\}', text))

        tables = {lang: json.loads((HERE / 'static/locales' / f'{lang}.json').read_text(encoding='utf-8'),
                                  object_pairs_hook=unique_keys) for lang in LOCALES}
        reference = tables['ko']
        for lang, table in tables.items():
            with self.subTest(locale=lang):
                self.assertEqual(table.keys(), reference.keys())
                for key, value in table.items():
                    self.assertTrue(value.strip(), key)
                    self.assertEqual(placeholders(value), placeholders(reference[key]), key)

        static = HERE / 'static'
        keys = set()
        for path in [*static.glob('*.js'), *static.glob('*.html'), *HERE.glob('*.py')]:
            if path.name.startswith('test_'):
                continue
            source = path.read_text(encoding='utf-8')
            keys.update(re.findall(r"""\b(?:t|msg)\(['"]([a-z0-9_]+)['"]""", source))
            keys.update(re.findall(r'\bdata-msg(?:-[a-z-]+)?="([a-z0-9_]+)"', source))
        self.assertEqual(keys - reference.keys(), set())

    def test_no_hangul_in_ui_sources(self):
        # Existing AI payload text, human-readable log output, and one tokenizer
        # example are not interface strings. Scope each exception to its owner.
        allowed = {
            'ai_bridge.py': (r'^(?:(?:STATUS|ATTACHMENT)_LABELS|NEXT_STEPS)\s*=', {'choice_lines', 'question_lines', 'build_line', 'build_prompt'}),
            'mcp_server.py': (r"""\s*'(?:round|answer_version)':\s.*description=""", set()),
            'review_rounds.py': (r"""\s*'(?:waiting|unsent|sending|unknown|sent|acknowledged|handled|closed|open|corrected|withdrawn)':""", {'answer_options', 'decision', 'note_label'}),
            'server.py': (r'\s*raise OSError\(', {'taste_markdown', 'review_handoff'}),
            'review-round.js': (r'\s*// Korean particles may follow', set()),
        }
        failures = []
        for path in [*(HERE / 'static').glob('*.js'), *(HERE / 'static').glob('*.html'), *HERE.glob('*.py')]:
            if path.name.startswith('test_'):
                continue
            prefix, functions = allowed.get(path.name, (r'(?!)', set()))
            source = path.read_text(encoding='utf-8')
            blocks = [range(node.lineno, node.end_lineno + 1) for node in walk(parse(source))
                      if isinstance(node, FunctionDef) and node.name in functions] if functions else []
            for line, text in enumerate(source.splitlines(), 1):
                if not re.search(r'[가-힣ㄱ-ㅎㅏ-ㅣ]', text) or re.match(prefix, text):
                    continue
                if any(line in block for block in blocks) and 'raise ' not in text:
                    continue
                failures.append(f'{path.name}:{line}: {text.strip()}')
        self.assertFalse(failures, '\n'.join(failures))

    @unittest.skipUnless(shutil.which('node'), 'Node is optional for browser-language detection checks')
    def test_uses_first_supported_browser_language_and_english_fallback(self):
        module = (HERE / 'static/i18n.js').as_uri()
        script = r"""
import assert from 'node:assert/strict';
const {detectLanguage} = await import(process.argv[1]);
assert.equal(detectLanguage(['fr-FR', 'ja-JP', 'ko']), 'ja');
assert.equal(detectLanguage(['ZH-Hant-TW', 'en-GB']), 'zh');
assert.equal(detectLanguage(['de', 'en-GB', 'ja']), 'en');
assert.equal(detectLanguage(['ko-KR', 'ja']), 'ko');
assert.equal(detectLanguage(['fr', 'zhx', 'ru']), 'en');
assert.equal(detectLanguage([]), 'en');
"""
        subprocess.run(['node', '--input-type=module', '-e', script, module],
                       check=True, capture_output=True, timeout=60)


def translated_language(path):
    document = read_json(path)
    for entry in document['strings'].values():
        entry['text'] = entry['source']
    return document


class UserLanguages(HTTPFixture):
    endpoint = '/api/settings/languages'

    def setUp(self):
        result, _ = self.request(self.endpoint, 'POST', {'code': 'fr-CA', 'name': 'Français (Canada)'}, expected=201)
        self.path = Path(result['path'])
        self.assertEqual(self.path, self.root / STATE / 'languages/fr-ca.json')
        self.addCleanup(self.path.unlink, missing_ok=True)

    def listing(self):
        return self.get(self.endpoint, selected='fr-ca')

    def save(self, document):
        self.path.write_text(json.dumps(document, ensure_ascii=False), encoding='utf-8')

    def assert_blocked(self, *reasons):
        listing = self.listing()
        item, = listing['languages']
        self.assertTrue(item['blocked'])
        self.assertEqual(item['reasons'], list(reasons))
        self.assertIsNone(listing['catalog'])
        return item

    def test_custom_pack_is_selectable_only_when_complete_and_current(self):
        self.assert_blocked(msg('language_untranslated_entries', p1=len(source_catalog())))
        good = translated_language(self.path)
        good['strings']['display']['text'] = '<strong>Affichage</strong>'
        self.save(good)
        listing = self.listing()
        self.assertEqual(listing['languages'], [dict(code='fr-ca', name='Français (Canada)', blocked=False,
                                                   can_export=False, reasons=[])])
        self.assertEqual(listing['catalog']['display'], '<strong>Affichage</strong>')

        for key, change, reason in [
            ('display', lambda table: table.pop('display'), 'language_missing_entries'),
            ('extra', lambda table: table.update(extra=table['display']), 'language_unknown_entries'),
            ('loading_title', lambda table: table['request_failed'].update(text='Échec'), 'language_placeholder_entries'),
        ]:
            with self.subTest(key=key):
                self.save(good)
                changed = read_json(self.path)
                change(changed['strings'])
                self.save(changed)
                self.assertTrue(self.assert_blocked(msg(reason, p1=1))['can_export'])

    def test_export_after_update_refreshes_only_unfinished_entries(self):
        good = translated_language(self.path)
        good['strings']['display']['text'] = 'Affichage'
        self.save(good)
        obsolete = read_json(self.path)
        del obsolete['strings']['folder']
        obsolete['strings']['removed_key'] = obsolete['strings']['display']
        self.save(obsolete)
        current = {**source_catalog(), 'refresh': 'Refresh the library'}
        with patch('language_packs.source_catalog', return_value=current):
            self.assert_blocked(msg('language_missing_entries', p1=1), msg('language_unknown_entries', p1=1),
                                msg('language_stale_entries', p1=1))
            result, _ = self.request(self.endpoint + '/export', 'POST', {'code': 'fr-ca'})
            self.assertEqual(Path(result['path']), self.path)
            updated = read_json(self.path)['strings']
            self.assertEqual(updated.keys(), current.keys())
            self.assertEqual(updated['display'], good['strings']['display'])
            self.assertEqual((updated['folder']['source'], updated['folder']['text']), (current['folder'], ''))
            self.assertEqual((updated['refresh']['source'], updated['refresh']['text']), (current['refresh'], ''))
            updated['folder']['text'] = 'Dossier'
            updated['refresh']['text'] = 'Actualiser la bibliothèque'
            self.save({**good, 'strings': updated})
            self.assertEqual(self.listing()['catalog']['refresh'], 'Actualiser la bibliothèque')

    def test_malformed_oversized_and_rtl_files_cannot_be_activated(self):
        good = translated_language(self.path)
        cases = (
            (b'{not JSON', 'language_file_invalid'),
            (b'x' * (MAX_LANGUAGE_BYTES + 1), 'language_file_too_large'),
            ({**good, 'strings': []}, 'language_file_invalid'),
            ({**good, 'language': {**good['language'], 'code': 'de'}}, 'language_header_invalid'),
            ({**good, 'language': {**good['language'], 'direction': 'rtl'}}, 'language_rtl_not_supported'),
        )
        for payload, reason in cases:
            with self.subTest(reason=reason):
                if isinstance(payload, bytes):
                    self.path.write_bytes(payload)
                else:
                    self.save(payload)
                self.assertFalse(self.assert_blocked(msg(reason))['can_export'])
                before = self.path.read_bytes()
                self.request(self.endpoint + '/export', 'POST', {'code': 'fr-ca'}, expected=409)
                self.assertEqual(self.path.read_bytes(), before)

    def test_paths_remain_under_state_and_existing_language_is_not_replaced(self):
        before = self.path.read_bytes()
        for code in ('../en', 'ko', 'CON', 'fr-ca'):
            with self.subTest(code=code):
                self.request(self.endpoint, 'POST', {'code': code, 'name': 'Language'},
                             expected=409 if code == 'fr-ca' else 400)
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(self.path.parent.resolve(), (self.root / STATE / 'languages').resolve())


def plugin(code=b'export default {panel() {}};', **changes):
    """The files of a small plugin; keyword arguments replace fields of its manifest."""
    manifest = dict(id='sample', name='Sample', version='1.0.0', api_version=1, min_hub_version='1.2.2', author='Tester',
                    description='A test plugin.', entry='main.js', contributes={'panel': {'title': 'Sample panel'}})
    manifest.update(changes)
    return {'plugin.json': json.dumps(manifest).encode(), 'main.js': code}


def zipped(files):
    out = BytesIO()
    with ZipFile(out, 'w') as package:
        for name, data in files.items() if isinstance(files, dict) else files:
            package.writestr(name, data)
    return out.getvalue()


def aseprite(frames, size=4, extra=b''):
    """A sprite whose frames are filled with one RGBA color each, 100 ms apart."""
    def chunk(kind, data):
        return struct.pack('<IH', len(data) + 6, kind) + data

    body = b''
    for index, color in enumerate(frames):
        chunks = [chunk(0x2004, struct.pack('<6HB3xH', 1, 0, 0, 0, 0, 0, 255, 1) + b'L')] if index == 0 else []
        chunks.append(chunk(0x2005, struct.pack('<HhhBHh5xHH', 0, 0, 0, 255, 2, 0, size, size) +
                            zlib.compress(bytes(color) * size * size + extra)))
        data = b''.join(chunks)
        body += struct.pack('<IHHH2xI', len(data) + 16, 0xF1FA, len(chunks), 100, len(chunks)) + data
    return struct.pack('<IHHHHHI', 128 + len(body), 0xA5E0, len(frames), size, size, 32, 1).ljust(128, b'\0') + body


class Plugins(HTTPFixture):
    texture = f'{ALPHA}/Textures/T_Alpha.png'

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        fixture(cls.root, cls.texture, png((1, 2, 3), dimensions=(8, 6)))
        fixture(cls.root, f'{ALPHA}/Export/Alpha.ase', aseprite([(255, 0, 0, 255)]))
        fixture(cls.root, 'Outside.png', b'outside')
        cls.folder = cls.root / STATE / 'plugins'

    def setUp(self):
        (self.root / STATE / 'plugins.json').unlink(missing_ok=True)
        for row in self.get('/api/plugins')['plugins']:
            if not row['bundled']:
                self.post('remove', id=row['id'])

    def post(self, action, expected=200, **data):
        return self.request('/api/plugins/' + action, 'POST', data, expected=expected)[0]

    def row(self, key='sample'):
        return next((row for row in self.get('/api/plugins')['plugins'] if row['id'] == key), None)

    def install(self, files, expected=201, query=''):
        raw = files if isinstance(files, bytes) else zipped(files)
        return self.request('/api/plugins/install' + query, 'POST', raw, {'Content-Type': 'application/zip'}, expected)[0]

    def turn_on(self, key='sample'):
        row = self.row(key)
        self.post('enable', id=key, fingerprint=row['fingerprint'])
        return dict(id=key, fingerprint=row['fingerprint'])

    def test_bundled_examples_and_template_are_valid_and_start_off(self):
        rows = self.get('/api/plugins')['plugins']
        self.assertEqual([(row['id'], row['state'], row['bundled']) for row in rows],
                         [('aseprite-preview', 'off', True), ('texture-check', 'off', True)])
        # Each extension point is used by an example, so none is only a promise.
        self.assertEqual({point for row in rows for point, value in row['contributes'].items() if value},
                         {'panel', 'viewer', 'actions', 'batch'})
        self.post('remove', 403, id='texture-check')
        created = self.request('/api/plugins/template', 'POST', {'id': 'my-tool', 'name': '내 도구'}, expected=201)[0]
        self.assertEqual(Path(created['path']), self.folder / 'my-tool')
        row = self.row('my-tool')
        self.assertEqual((row['state'], row['name']), ('off', '내 도구'))
        self.post('template', 409, id='my-tool', name='Again')
        for key in ('../up', 'CON', 'con', 'A', 'x' * 60, ''):
            with self.subTest(key=key):
                self.post('template', 400, id=key, name='Name')

    def test_manifest_mistakes_are_named(self):
        setting = dict(key='size', type='number', label='Size', default=2, min=1, max=4)
        for field, changes in (
            ('id', dict(id='Bad Id')), ('id', dict(id='con')), ('name', dict(name='')), ('name', dict(name={'ko': '이름'})),
            ('version', dict(version='one')), ('entry', dict(entry='main.css')), ('contributes', dict(contributes={})),
            ('extra', dict(extra=1)), ('permissions.network', dict(permissions={'network': 'Send'})),
            ('permissions.files', dict(permissions={'files': ''})),
            ('contributes.menu', dict(contributes={'menu': {}})),
            ('contributes.panel.kinds', dict(contributes={'panel': {'title': 'T', 'kinds': ['movie']}})),
            ('contributes.viewer.extensions', dict(contributes={'viewer': {'extensions': ['.png']}})),
            ('contributes.actions[1].id', dict(contributes={'actions': [{'id': 'a', 'label': 'A'}, {'id': 'a', 'label': 'B'}]})),
            ('settings[0].default', dict(settings=[{**setting, 'default': 9}])),
            ('settings[0].type', dict(settings=[{**setting, 'type': 'color'}])),
            ('settings[0].options', dict(settings=[{**setting, 'options': []}])),
        ):
            with self.subTest(field=field, changes=changes), self.assertRaises(HubError) as raised:
                plugin_manifest(plugin(**changes))
            self.assertEqual(raised.exception.message, msg('plugin_manifest_field', p1=field))
        for files, message in (
            ({}, msg('plugin_manifest_missing')),
            ({'plugin.json': b'{'}, msg('plugin_manifest_invalid')),
            ({'plugin.json': b'{"id": "a", "id": "b"}'}, msg('plugin_manifest_invalid')),
            (plugin(api_version=2, future=True), msg('plugin_api_unsupported', p1=2, p2=1)),
            (plugin(min_hub_version='99.0.0'), msg('plugin_hub_too_old', p1='99.0.0')),
            (plugin(entry='src/app.js'), msg('plugin_entry_missing', p1='src/app.js')),
        ):
            with self.subTest(message=message), self.assertRaises(HubError) as raised:
                plugin_manifest(files)
            self.assertEqual(raised.exception.message, message)

    def test_unsafe_archives_write_nothing(self):
        good = plugin()
        link = ZipInfo('link.js')
        link.external_attr = 0o120777 << 16
        cases = [({**good, name: b'x'}, 400) for name in (
            '../escape.js', 'a/../../escape.js', '/root.js', 'C:/drive.js', 'a\\..\\b.js', 'stream.js:hidden', 'con.js',
            'sub/aux.txt', 'dot./a.js', 'MAIN.JS', 'main.js/inner.js')]
        cases += [([*good.items(), (link, b'main.js')], 400), (b'not a zip', 400), ({'other.txt': b'x'}, 400),
                  ({**good, **{f'f{index}.txt': b'' for index in range(200)}}, 413)]
        for files, status in cases:
            with self.subTest(names=list(files)[-1] if isinstance(files, dict) else files):
                self.install(files, status)
                self.assertIsNone(self.row())
        # The unpacked size counts, whatever the archive says about itself.
        with patch('language_packs.MAX_PLUGIN_BYTES', 1000):
            self.install({**good, 'big.txt': b'0' * 5000}, 413)
        self.request('/api/plugins/install', 'POST', zipped(good), {'Content-Type': 'text/plain'}, 415)
        self.assertEqual(list(self.root.rglob('*escape.js')), [])
        self.assertEqual([path.name for path in self.folder.glob('[!.]*')] if self.folder.exists() else [], [])

    def test_install_keeps_only_plugin_files_and_replaces_after_a_question(self):
        wrapped = {f'sample-main/{name}': data for name, data in {
            **plugin(), 'lib/util.js': b'1', 'run.exe': b'MZ', '.git/config.txt': b'x', 'node_modules/a.js': b'x'}.items()}
        self.assertEqual(self.install(wrapped)['id'], 'sample')
        names = {path.relative_to(self.folder / 'sample').as_posix() for path in (self.folder / 'sample').rglob('*') if path.is_file()}
        self.assertEqual(names, {'plugin.json', 'main.js', 'lib/util.js'})
        self.assertEqual(self.row()['state'], 'off')
        granted = self.turn_on()
        error = self.install(plugin(b'export default {};'), 409)['error']
        self.assertEqual(error, msg('plugin_already_installed', p1='sample'))
        self.assertEqual(self.get('/api/plugins/bundle', **granted)['main.js'], b64encode(plugin()['main.js']).decode())
        self.install(plugin(b'export default {};'), query='?replace=1')
        self.assertEqual(self.row()['state'], 'changed')
        self.request('/api/plugins/bundle?' + urlencode(granted), expected=409)

    def test_enable_is_tied_to_the_exact_content_the_user_saw(self):
        self.install(plugin())
        row = self.row()
        self.request('/api/plugins/bundle?' + urlencode(dict(id='sample', fingerprint=row['fingerprint'])), expected=403)
        self.post('enable', 409, id='sample', fingerprint='0' * 64)
        self.assertEqual(self.row()['state'], 'off')
        granted = self.turn_on()
        self.assertEqual(self.row()['state'], 'on')
        script = self.folder / 'sample/main.js'
        script.write_bytes(b'export default {panel() { /* changed */ }};')
        self.assertEqual(self.row()['state'], 'changed')
        self.request('/api/plugins/bundle?' + urlencode(granted), expected=409)
        script.write_bytes(plugin()['main.js'])
        self.assertEqual(self.row()['state'], 'on')
        self.post('disable', id='sample')
        # Off, but this exact content needs no second question; anything changed does.
        self.assertEqual((self.row()['state'], self.row()['allowed']), ('off', True))
        script.write_bytes(b'export default {panel() { /* changed */ }};')
        self.assertEqual((self.row()['state'], self.row()['allowed']), ('off', False))
        # A hand-made or damaged record never counts as a yes.
        (self.root / STATE / 'plugins.json').write_text('{"sample": {"enabled": true}}', encoding='utf-8')
        self.assertEqual(self.row()['state'], 'changed')
        (self.root / STATE / 'plugins.json').write_text('[]', encoding='utf-8')
        self.assertEqual(self.row()['state'], 'off')

    def test_settings_are_checked_and_survive_turning_off(self):
        self.install(plugin(settings=[dict(key='size', type='number', label='Size', default=2, min=1, max=4),
                                      dict(key='on', type='boolean', label='On', default=False)]))
        self.assertEqual(self.row()['values'], {'size': 2, 'on': False})
        self.turn_on()
        self.post('settings', id='sample', values={'size': 3})
        for values in ({'size': 9}, {'size': '3'}, {'size': True}, {'on': 1}, {'other': 1}, []):
            with self.subTest(values=values):
                self.post('settings', 400, id='sample', values=values)
        self.assertEqual((self.row()['values'], self.row()['state']), ({'size': 3, 'on': False}, 'on'))
        self.post('disable', id='sample')
        self.assertEqual(self.row()['values'], {'size': 3, 'on': False})
        self.post('remove', id='sample')
        self.install(plugin(settings=[dict(key='size', type='number', label='Size', default=2)]))
        self.assertEqual(self.row()['values'], {'size': 2})

    def test_file_reads_need_the_permission_and_stay_in_the_library(self):
        self.install(plugin())
        granted = self.turn_on()
        read = '/api/plugins/file?'
        self.request(read + urlencode({**granted, 'path': self.texture}), expected=403)
        self.install(plugin(permissions={'files': 'Reads'}, contributes={'viewer': {'extensions': ['.ase']}}), query='?replace=1')
        self.request(read + urlencode({**granted, 'path': self.texture}), expected=403)
        granted = self.turn_on()
        data, headers = self.request(read + urlencode({**granted, 'path': self.texture}), headers={'Range': 'bytes=0-7'}, expected=206)
        self.assertEqual(data, b'\x89PNG\r\n\x1a\n')
        self.assertIn('attachment', headers['Content-Disposition'])
        self.request(read + urlencode({**granted, 'path': f'{ALPHA}/Export/Alpha.ase'}))
        for path in ('Outside.png', '../Outside.png', f'{STATE}/plugins.json', str(self.root / 'Outside.png')):
            with self.subTest(path=path):
                connection = HTTPConnection('127.0.0.1', self.server.server_port, timeout=4)
                with closing(connection):
                    connection.request('GET', read + urlencode({**granted, 'path': path}))
                    self.assertIn(connection.getresponse().status, (400, 403, 404))
        self.post('disable', id='sample')
        self.request(read + urlencode({**granted, 'path': self.texture}), expected=403)

    def test_tag_writes_need_the_permission_and_change_nothing_else(self):
        self.install(plugin())
        granted = self.turn_on()
        body = dict(project=self.server.hub.identity, asset_ids=['Props/Alpha'], add_tag='checked')
        self.post('tags', 403, **granted, **body)
        self.install(plugin(permissions={'tags': 'Marks'}), query='?replace=1')
        granted = self.turn_on()
        result = self.post('tags', **granted, **body, status='approved', starred=True)
        review = result['reviews']['Props/Alpha']
        self.assertEqual(review['tags'], ['checked'])
        self.assertNotEqual(review.get('status'), 'approved')
        self.assertFalse(review.get('starred'))
        self.request('/api/plugins/tags', 'POST', {**granted, **body}, {'X-Asset-Hub': '0'}, 403)
        check = '/api/plugins/allowed?'
        self.assertEqual(self.get(check + urlencode({**granted, 'permission': 'tags'})), {})
        for query in ({**granted, 'permission': 'clipboard'}, granted, {'permission': 'tags'}):
            self.request(check + urlencode(query), expected=403)
        self.post('tags', **granted, project=body['project'], asset_ids=['Props/Alpha'], remove_tag='checked')

    def test_a_broken_plugin_is_listed_with_its_error(self):
        fixture(self.folder, 'broken/plugin.json', b'{"id": ')
        for name, data in plugin().items():
            fixture(self.folder, 'renamed/' + name, data)
        number = dict(key='size', type='number', label='Size', default=10**400)
        fixture(self.folder, 'huge/plugin.json', plugin(id='huge', settings=[number])['plugin.json'])
        fixture(self.folder, 'huge/main.js', b'')
        fixture(self.folder, 'odd-key/plugin.json', plugin(id='odd-key', **{'\ud800': 1})['plugin.json'])
        rows = {row['id']: row for row in self.get('/api/plugins')['plugins']}
        self.assertEqual((rows['broken']['state'], rows['broken']['error']), ('blocked', msg('plugin_manifest_invalid')))
        self.assertEqual(rows['renamed']['error'], msg('plugin_folder_name', p1='sample'))
        self.assertEqual(rows['texture-check']['state'], 'off')
        self.post('enable', 409, id='broken', fingerprint=None)
        self.assertEqual(rows['huge']['error'], msg('plugin_manifest_field', p1='settings[0].default'))
        self.assertEqual(rows['odd-key']['error'], msg('plugin_manifest_field', p1='?'))
        # A start without plugins can still list and remove them.
        server = create_server(self.root, 0, FIXTURE_CONFIG, plugins=False)
        self.addCleanup(server.server_close)
        left = server.hub.plugins.remove({'id': 'huge'})['plugins']
        self.assertNotIn('huge', [row['id'] for row in left])

    def test_frame_page_has_its_own_closed_policy(self):
        page, headers = self.request('/plugin-frame')
        policy = headers['Content-Security-Policy']
        script = re.search(b'<script>(.*)</script>', page, re.DOTALL)[1]
        self.assertIn(f"script-src 'sha256-{b64encode(sha256(script).digest()).decode()}' blob:;", policy)
        self.assertTrue(policy.startswith("sandbox allow-scripts; default-src 'none'; "))
        self.assertTrue(policy.endswith("frame-ancestors 'self'"))
        self.assertNotIn('connect-src', policy)

    def test_no_plugins_start_gives_nothing_out(self):
        self.install(plugin(permissions={'files': 'Reads'}))
        granted = self.turn_on()
        server = create_server(self.root, 0, FIXTURE_CONFIG, plugins=False)
        self.addCleanup(server.server_close)
        store = server.hub.plugins
        self.assertTrue(store.listing()['disabled'])
        for work in (lambda: store.bundle(granted), lambda: store.allowed(granted, 'files'), lambda: store.enable(granted)):
            with self.assertRaises(HubError) as raised:
                work()
            self.assertEqual(raised.exception.status, 403)

    @unittest.skipUnless(shutil.which('node'), 'Node is optional for the plugin bridge')
    def test_bridge_refuses_what_was_not_granted(self):
        script = r"""
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
const {makeBridge} = await import(process.argv[1]);
const {initLanguage} = await import(new URL('./i18n.js', process.argv[1]));
globalThis.document = {documentElement: {}, getElementById: () => ({replaceChildren() {}}), querySelectorAll: () => []};
globalThis.window = new EventTarget();
globalThis.Option = class {};
globalThis.fetch = () => new Response(readFileSync(new URL('./locales/ko.json', process.argv[1])));
await initLanguage(() => 'ko');
const calls = [];
const host = Object.fromEntries(['read', 'tag', 'copy', 'download', 'notify', 'open'].map(name =>
  [name, async (...args) => { calls.push([name, ...args]); return name; }]));
const context = {file: 'A/a.png', files: [{path: 'A/a.png'}], assets: [{id: 'A'}]};
const bridge = (...permissions) => makeBridge({permissions, context, host});
const all = bridge('files', 'tags', 'clipboard', 'download'), none = bridge();
const png = new Blob(['x']);
const granted = [['readFile', 'A/a.png', undefined], ['readFile', 'A/a.png', {start: 0, end: 4}], ['addTag', ['A'], 'x'],
  ['removeTag', ['A'], 'x'], ['copy', 'text'], ['download', 'a.png', png]];
for (const [op, ...args] of granted) {
  assert.ok('value' in await all({id: 1, op, args}), op);
  const before = calls.length;
  assert.ok('error' in await none({id: 1, op, args}), op);
  assert.equal(calls.length, before, op);
}
for (const [op, ...args] of [['notify', 'hi'], ['open', 'A/a.png']]) assert.ok('value' in await none({id: 2, op, args}), op);
const before = calls.length;
for (const [op, ...args] of [
  ['readFile', 'B/b.png'], ['readFile', '../a.png'], ['readFile', 'A/a.png', {start: 4, end: 4}],
  ['readFile', 'A/a.png', {start: -1, end: 4}], ['readFile', 'A/a.png', {start: '0', end: 4}], ['readFile', 'A/a.png', null],
  ['addTag', ['B'], 'x'], ['addTag', ['A', 'B'], 'x'], ['addTag', [], 'x'], ['addTag', 'A', 'x'], ['addTag', ['A'], ''],
  ['copy', ''], ['copy', {}], ['download', '../a.png', png], ['download', 'a.png', 'text'], ['download', '.hidden', png],
  ['open', 'B/b.png'], ['notify', 5], ['constructor'], ['toString'], ['save', 1], [undefined],
]) {
  const answer = await all({id: 7, op, args});
  assert.equal(answer.id, 7); assert.equal(typeof answer.error, 'string', String(op)); assert.ok(!('value' in answer));
}
assert.ok('error' in await all({id: 8, op: 'copy', args: 'text'}));
assert.equal(calls.length, before);
"""
        result = subprocess.run(['node', '--input-type=module', '-e', script, (HERE / 'static/plugin-bridge.js').as_uri()],
                                capture_output=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr.decode('utf-8', errors='replace'))


def tiny_glb(**changes):
    """One triangle."""
    body = struct.pack('<9f', 0, 0, 0, 1, 0, 0, 0, 1, 0)
    head = json.dumps({'asset': {'version': '2.0'}, 'scene': 0, 'scenes': [{'nodes': [0]}], 'nodes': [{'mesh': 0}],
                       'meshes': [{'primitives': [{'attributes': {'POSITION': 0}}]}], 'buffers': [{'byteLength': len(body)}],
                       'bufferViews': [{'buffer': 0, 'byteLength': len(body)}],
                       'accessors': [{'bufferView': 0, 'componentType': 5126, 'count': 3, 'type': 'VEC3', 'min': [0, 0, 0], 'max': [1, 1, 0]}],
                       **changes}).encode()
    head += b' ' * (-len(head) % 4)
    return (struct.pack('<4sII', b'glTF', 2, 28 + len(head) + len(body)) + struct.pack('<I4s', len(head), b'JSON') + head +
            struct.pack('<I4s', len(body), b'BIN\0') + body)


def effect_recording(entries=(), **changes):
    """Two frames: one sprite, then two, beside a ribbon of two points."""
    position = struct.pack('<9f', 0, 0, 0, 0, 1, 0, 1, 1, 0)
    color = struct.pack('<12e', 1, .5, 0, 1, 1, .5, 0, .5, 1, .5, 0, .25)
    line = struct.pack('<12f', 0, 0, 0, 1, 0, 0, 0, 0, 0, 1, 1, 0)
    manifest = {
        'format': 'fxrec', 'version': 1, 'name': 'Spark', 'fps': 10, 'frames': 2, 'loop': False, 'poster_frame': 1,
        'bounds': [[-1, -1, -1], [2, 2, 1]], 'data': 'particles.bin', 'materials': [
            {'name': 'Glow', 'blend': 'additive', 'shading': 'unlit', 'texture': 'material_0.png', 'intensity': 2, 'notes': ['time']}],
        'emitters': [
            {'name': 'Dots', 'renderers': [{'type': 'sprite', 'material': 0, 'facing': 'camera', 'counts': [1, 2],
             'constants': {'size': [.5, .5]}, 'tracks': {'position': {'type': 'f32', 'size': 3, 'offset': 0},
                                                         'color': {'type': 'f16', 'size': 4, 'offset': len(position)}}}]},
            {'name': 'Line', 'renderers': [{'type': 'ribbon', 'material': 0, 'facing': 'camera', 'counts': [2, 2],
             'constants': {'size': [.1]}, 'tracks': {'position': {'type': 'f32', 'size': 3, 'offset': len(position + color)}}}]}],
        **changes}
    output = BytesIO()
    with ZipFile(output, 'w') as package:
        package.writestr('effect.json', json.dumps(manifest), ZIP_DEFLATED)
        package.writestr('particles.bin', position + color + line, ZIP_DEFLATED)
        package.writestr('material_0.png', png((255, 255, 255), dimensions=(4, 4)))
        for name, data in dict(entries).items():
            package.writestr(name, data)
    return output.getvalue()


class EffectRecordings(HTTPFixture):
    def test_recording_is_an_effect_with_a_stored_thumbnail(self):
        folder = f'{ALPHA}/Fx'
        path = fixture(self.root, f'{folder}/NS_Spark.fxrec', effect_recording())
        self.addCleanup(path.unlink)
        file, = self.get('/api/folder', path=folder)['files']
        self.assertEqual((file['kind'], file['previewable'], file['has_thumb']), ('effect', True, False))
        self.assertEqual(self.request(file['media_url'])[0], path.read_bytes())
        self.request(file['thumb_url'], method='POST', body=png((1, 2, 3)), headers={'Content-Type': 'image/png'}, expected=201)
        self.assertEqual(self.request(file['thumb_url'])[0], png((1, 2, 3)))

    @unittest.skipUnless(shutil.which('node'), 'Node is optional for the effect reader')
    def test_reader_and_flipbook_guess(self):
        script = r"""
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
const at = name => new URL(name, process.argv[1]);
const files = JSON.parse(readFileSync(0, 'utf8'));
const buffer = name => { const b = Buffer.from(files[name], 'base64'); return b.buffer.slice(b.byteOffset, b.byteOffset + b.length); };
globalThis.document = {documentElement: {}, getElementById: () => ({replaceChildren() {}}), querySelectorAll: () => []};
globalThis.window = new EventTarget();
globalThis.Option = class {};
globalThis.fetch = () => new Response(readFileSync(at('./locales/ko.json')));
const {initLanguage} = await import(at('./i18n.js'));
await initLanguage(() => 'ko');
const {download, readRecording} = await import(at('./fxrec.js'));
let sent = 0;
const endless = headers => new Response(new ReadableStream({pull(out) { sent++; out.enqueue(new Uint8Array(1000)); }}), {headers});
await assert.rejects(download(endless(), 5000), /0\.00/); assert(sent < 12);
sent = 0;
await assert.rejects(download(endless({'Content-Length': '5001'}), 5000)); assert(sent < 3);
assert.equal((await download(new Response(new Uint8Array(5000)), 5000)).byteLength, 5000);
// A file that packs well is measured by what it takes unpacked, before anything of it is unpacked.
const unpackers = globalThis.DecompressionStream; let unpacked = 0;
globalThis.DecompressionStream = class extends unpackers { constructor(kind) { super(kind); unpacked++; } };
assert(buffer('swelling').byteLength < 100_000);
await assert.rejects(readRecording(buffer('swelling'), 5_000_000), /4\.76/); assert.equal(unpacked, 0);
await readRecording(buffer('swelling')); assert(unpacked > 0);
const {guessFlipbook, isAnimated} = await import(at('./flipbook.js'));
const good = await readRecording(buffer('good'));
const [dots, line] = good.emitters.map(emitter => emitter.renderers[0]);
assert.deepEqual([dots.starts, dots.total, dots.most], [[0, 1], 3, 2]);
assert.deepEqual([...dots.values.position.array], [0, 0, 0, 0, 1, 0, 1, 1, 0]);
assert.equal(dots.values.color.half, true); assert.equal(dots.values.color.array[0], 0x3c00);
assert.equal(line.values.position.array.length, 12);
assert.equal((await good.picture('material_0.png'))[1], 0x50);
const {good: _, picture, mesh, swelling, ...bad} = files;
for (const name of Object.keys(bad)) await assert.rejects(readRecording(buffer(name)), /./, name);
await assert.rejects((await readRecording(buffer('picture'))).picture('material_0.png'));
const meshes = await readRecording(buffer('mesh'));
assert.equal((await meshes.mesh('good.glb'))[0], 0x67);
for (const name of ['link.glb', 'image.glb', 'long.glb', 'many.glb', 'extended.glb']) await assert.rejects(meshes.mesh(name), /./, name);
await assert.rejects(meshes.picture('wide.png'));
const chunk = (kind, size = 0) => [0, 0, 0, size, ...Buffer.from(kind), ...Array(size + 4).fill(0)];
const pngOf = (...chunks) => Uint8Array.from([0x89, 0x50, 0x4e, 0x47, 13, 10, 26, 10, ...chunk('IHDR', 13), ...chunks.flat()]);
const webp = flags => Uint8Array.from([...Buffer.from('RIFF\0\0\0\0WEBPVP8X'), 10, 0, 0, 0, flags, 0, 0, 0]);
assert.deepEqual([webp(2), webp(16), pngOf(chunk('acTL', 8), chunk('IDAT')), pngOf(chunk('IDAT'), chunk('acTL', 8)), Uint8Array.from(Buffer.from('GIF89a'))]
  .map(isAnimated), [true, false, true, false, true]);
const guess = (name, w, h) => { const {columns, rows, count, fps, sure} = guessFlipbook(name, w, h); return [columns, rows, count, fps, sure]; };
assert.deepEqual(guess('T_Blast_8x4.png', 1024, 512), [8, 4, 32, 30, true]);
assert.deepEqual(guess('Smoke_6x6_30f_24fps.png', 1536, 1536), [6, 6, 30, 24, true]);
assert.deepEqual(guess('Screenshot_1920x1080.png', 1920, 1080).at(-1), false);
assert.deepEqual(guess('Icon_64x64.png', 64, 64).at(-1), false);
assert.deepEqual(guess('Slash.png', 1024, 128), [8, 1, 8, 30, false]);
"""
        good = effect_recording()

        def broken(offset=0, **changes):
            return effect_recording(emitters=[{'name': 'A', 'renderers': [
                {'type': 'sprite', 'material': 0, 'counts': [1, 2], 'tracks': {'position': {'type': 'f32', 'size': 3, 'offset': offset}}, **changes}]}])
        clip = {'image': 'material_0.png', 'tile': 2, 'columns': 1, 'count': 2, 'every': 1, 'camera': {'position': [1, 1, 1], 'target': [0, 0, 0], 'fov': 40}}
        locked, edited, apart = bytearray(good), bytearray(good), bytearray(good)
        locked[good.index(b'PK\1\2') + 8] |= 1
        apart[good.index(b'PK\3\4') + 22] ^= 1
        edited[good.index(b'IDAT') + 6] ^= 255
        with warnings.catch_warnings():
            warnings.simplefilter('ignore')  # zipfile warns about the second effect.json it is asked for
            twice = effect_recording({'effect.json': b'{}'})
        swelling = BytesIO(good)
        with ZipFile(swelling, 'a') as package:
            package.writestr('spare.bin', bytes(8_000_000), ZIP_DEFLATED)
        files = dict(good=good, swelling=swelling.getvalue(), picture=bytes(edited), cut=good[:-60], newer=effect_recording(version=2), other=effect_recording(format='x'),
                     counts=effect_recording(frames=3), text=b'not a zip', locked=bytes(locked), apart=bytes(apart), twice=twice, crooked=broken(2),
                     range=broken(9999), look=broken(material=5), constant=broken(constants={'size': [1]}), infinite=broken(constants={'rotation': [1e999]}),
                     still=broken(tracks={}, constants={'position': [0, 0, 0]}), crowd=broken(counts=[1, 2_000_000]),
                     bounds=effect_recording(bounds=[[1, 1, 1], [0, 0, 0]]), lost=effect_recording(materials=[{'texture': 'gone.png'}]),
                     clip=effect_recording(reference={**clip, 'columns': 0}), view=effect_recording(reference={**clip, 'camera': None}),
                     mesh=effect_recording({'good.glb': tiny_glb(), 'link.glb': tiny_glb(buffers=[{'byteLength': 36, 'uri': 'https://example.com/a.bin'}]),
                                            'image.glb': tiny_glb(images=[{'uri': 'https://example.com/a.png'}]),
                                            'long.glb': tiny_glb(accessors=[{'bufferView': 0, 'componentType': 5126, 'count': 4, 'type': 'VEC3'}]),
                                            'many.glb': tiny_glb(nodes=[{'mesh': 0}] * 1000, meshes=[{'primitives': [{'attributes': {'POSITION': 0}}] * 700}]),
                                            'extended.glb': tiny_glb(extensionsUsed=['KHR_draco_mesh_compression']),
                                            'wide.png': png((0, 0, 0), dimensions=(9000, 1))}))
        result = subprocess.run(['node', '--input-type=module', '-e', script, (HERE / 'static/fxrec.js').as_uri()], timeout=60,
                                input=json.dumps({name: b64encode(data).decode() for name, data in files.items()}).encode(), capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr.decode('utf-8', errors='replace'))


@contextmanager
def outside_page(body):
    """A page on another local port. Yields its origin and the list of every other address asked of it."""
    asked = []

    class Page(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path != '/':
                asked.append(self.path)
            data = body.encode()
            self.send_response(200)
            self.send_header('Content-Type', 'text/html; charset=utf-8')
            self.send_header('Content-Length', str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        do_POST = do_GET

        def log_message(self, *_):
            pass

    with ThreadingHTTPServer(('127.0.0.1', 0), Page) as server:
        thread = Thread(target=server.serve_forever, kwargs={'poll_interval': .05}, daemon=True)
        thread.start()
        try:
            yield f'http://127.0.0.1:{server.server_port}', asked
        finally:
            server.shutdown()
            thread.join(1)


class EmbeddedHub(HTTPFixture):
    dashboard = 'http://127.0.0.1:4174'
    frame = {'Sec-Fetch-Mode': 'navigate', 'Sec-Fetch-Dest': 'iframe', 'Sec-Fetch-Site': 'same-site'}

    def test_embedding_is_off_until_a_local_origin_is_named(self):
        _, headers = self.request(APP_PATH)
        self.assertTrue(headers['Content-Security-Policy'].endswith("frame-ancestors 'none'"))
        self.request(APP_PATH, headers=self.frame, expected=403)

    def test_only_loopback_origins_with_a_port_are_accepted(self):
        for origins in ([self.dashboard], ['http://localhost:4174', self.dashboard], []):
            self.assertEqual(Paths(self.root, {**FIXTURE_CONFIG, 'embed_origins': origins}).embed_origins, origins)
        for origin in ('*', 'http://127.0.0.1', 'https://127.0.0.1:4174', 'http://example.com:4174', 'http://127.0.0.1:4174/',
                       'http://127.0.0.1:70000', "http://127.0.0.1:4174 'self'", 'http://127.0.0.1:4174\n', 'http://0.0.0.0:4174', 4174):
            with self.subTest(origin=origin), self.assertRaisesRegex(ValueError, 'embed_origins'):
                Paths(self.root, {**FIXTURE_CONFIG, 'embed_origins': [origin]})
        with self.assertRaisesRegex(ValueError, 'embed_origins'):
            Paths(self.root, {**FIXTURE_CONFIG, 'embed_origins': self.dashboard})

    def test_named_origin_may_frame_the_page_and_still_may_not_call_it(self):
        with patch.object(self.server.hub.paths, 'embed_origins', [self.dashboard]):
            _, headers = self.request(APP_PATH, headers=self.frame)
            self.assertTrue(headers['Content-Security-Policy'].endswith(f'frame-ancestors {self.dashboard}'))
            _, headers = self.request('/plugin-frame')
            self.assertTrue(headers['Content-Security-Policy'].endswith(f"frame-ancestors 'self' {self.dashboard}"))
            self.request('/api/assets', headers=self.frame, expected=403)
            for headers in ({'Origin': self.dashboard}, {'Sec-Fetch-Site': 'same-site'}):
                self.request('/api/reviews/batch', 'POST', {'asset_ids': [], 'add_tag': 'x'}, headers, 403)


class StaticIntegrity(HTTPFixture):
    def test_resources_and_html_references_are_served(self):
        class References(HTMLParser):
            ids, targets, resources = [], [], []

            def handle_starttag(self, tag, attributes):
                attrs = dict(attributes)
                if 'id' in attrs:
                    self.ids.append(attrs['id'])
                for key in ('aria-labelledby', 'aria-describedby', 'for'):
                    if key in attrs:
                        self.targets.extend(attrs[key].split())
                link = attrs.get('src', attrs.get('href', ''))
                if tag in ('script', 'link') and link.startswith('/'):
                    self.resources.append(link)

        home, _ = self.request(APP_PATH)
        parser = References(); parser.feed(home.decode('utf-8')); parser.close()
        self.assertEqual(len(parser.ids), len(set(parser.ids)))
        self.assertEqual(set(parser.targets) - set(parser.ids), set())
        for url in parser.resources:
            self.request(url)
        hdr = HERE / 'static/daylight-interior.hdr'
        body, _ = self.request('/' + hdr.name)
        self.assertEqual(body, hdr.read_bytes())
        self.assertIn(b'-Y 128 +X 256\n', body[:128])
        self.assertIn('static/daylight-interior.hdr', update.CORE)
        self.assertTrue(update.program_file('static/daylight-interior.hdr'))
        for path in (HERE / 'static').glob('*.js'):
            with self.subTest(script=path.name):
                script, headers = self.request('/' + path.name)
                self.assertEqual(headers.get_content_type(), 'text/javascript')
                if path.name != 'sw.js':  # The server writes the offline words into this one.
                    self.assertEqual(script, path.read_bytes())
                for ref in re.findall(r"""['"]\./([\w-]+\.js)['"]""", script.decode('utf-8')):
                    self.request('/' + ref)

    @unittest.skipUnless(shutil.which('node'), 'Node is optional for testing picture references')
    def test_picture_reference_tokens_leave_untrusted_and_ambiguous_text_literal(self):
        module = (HERE / 'static/review-round.js').as_uri()
        script = r"""
import assert from 'node:assert/strict';
const {pictureReferences} = await import(process.argv[1]);
const refs = pictureReferences(['Work/Shot (2).png', 'Work/Duplicate.png', 'Review/Duplicate.png'].map(path => ({path})));
const text = v => ({text: v}), link = (name, path) => ({text: name, path});
assert.deepEqual([...refs('<b>Shot (2).png</b> · [[image:Old/앞쪽.png]]')],
  [text('<b>'), link('Shot (2).png', 'Work/Shot (2).png'), text('</b> · '), link('앞쪽.png', 'Old/앞쪽.png')]);
assert.deepEqual([...refs('Shot (2).png를 확인')], [link('Shot (2).png', 'Work/Shot (2).png'), text('를 확인')]);
for (const literal of ['Duplicate.png', 'NotShot (2).png', 'Shot (2).png.bak', 'Work/Shot (2).png',
  '[[image:../Shot (2).png]]', '[[image:https://example.com/Shot (2).png]]', '[[image:/Shot (2).png]]']) {
  assert.deepEqual([...refs(literal)], [text(literal)]);
}
"""
        result = subprocess.run(['node', '--input-type=module', '-e', script, module],
                                capture_output=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr.decode('utf-8', errors='replace'))

    @unittest.skipUnless(shutil.which('node'), 'Node is optional for the request file labels')
    def test_request_file_labels_follow_the_kinds_of_the_catalog(self):
        names = {**{f'x{ext}': 'image' for ext in IMAGE_SOURCES}, 'NoExtension': 'other', 'Dir.v2/README': 'other'}
        names |= {f'Take.1{ext.upper()}': kind for ext, kind in FILE_KINDS.items()}
        script = r"""
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
const {requestFileLabel} = await import(process.argv[1]);
const {initLanguage} = await import(new URL('./i18n.js', process.argv[1]));
globalThis.document = {documentElement: {}, getElementById: () => ({replaceChildren() {}}), querySelectorAll: () => []};
globalThis.window = new EventTarget();
globalThis.Option = class {};
globalThis.fetch = () => new Response(readFileSync(new URL('./locales/ko.json', process.argv[1])));
await initLanguage(() => 'ko');
const label = path => String(requestFileLabel(path, 7));
const expected = {image: '그림 7', audio: '소리 7', video: '영상 7', model: '3D 모델 7', blend: '3D 모델 7', effect: '이펙트 7'};
for (const [name, kind] of Object.entries(JSON.parse(process.argv[2]))) assert.equal(label(name), expected[kind] ?? '파일 7', name);
"""
        result = subprocess.run(['node', '--input-type=module', '-e', script, (HERE / 'static/review-round.js').as_uri(), json.dumps(names)],
                                capture_output=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr.decode('utf-8', errors='replace'))

    @unittest.skipUnless(shutil.which('node'), 'Node is optional for the unsaved answer comparison')
    def test_answer_is_unsaved_only_while_it_differs_from_the_stored_review(self):
        module = (HERE / 'static/review-round.js').as_uri()
        script = r"""
import assert from 'node:assert/strict';
const {unsavedAnswer} = await import(process.argv[1]);
const shot = {path: 'Review/a.png', kind: 'photo'};
const stored = {updated_at: 'now', status: 'changes', tags: ['b', 'a'], round_state: {state: 'unsent'},
  choice: {picked: ['B', 'A'], other: 'low', reason: 'why', option_notes: {A: 'note'}, used_precheck: true}};
const form = {status: 'changes', tags: ['a', 'b'], picked: ['A', 'B'], other: 'low', otherChecked: true,
  reason: 'why', notes: '', optionNotes: {A: 'note', B: ''}, attachments: [shot]};
assert.equal(unsavedAnswer(stored, form, [shot]), false);
for (const edit of [{status: 'hold'}, {tags: ['a']}, {picked: ['A']}, {otherChecked: false}, {other: 'high'},
  {reason: 'why not'}, {notes: 'smaller'}, {optionNotes: {}}, {attachments: []}, {attachments: [{...shot, note: 'side'}]}]) {
  assert.equal(unsavedAnswer(stored, {...form, ...edit}, [shot]), true, JSON.stringify(edit));
}
assert.equal(unsavedAnswer({...stored, updated_at: undefined}, form, [shot]), true);
const waiting = {...stored, round_state: {state: 'waiting'}};
assert.equal(unsavedAnswer(waiting, form, [shot]), true);
assert.equal(unsavedAnswer({...waiting, status: 'unreviewed'}, {...form, status: 'unreviewed'}, [shot]), false);
"""
        result = subprocess.run(['node', '--input-type=module', '-e', script, module],
                                capture_output=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr.decode('utf-8', errors='replace'))

    @unittest.skipUnless(shutil.which('node'), 'Node is optional for the result rule')
    def test_form_and_store_suggest_the_same_result_for_a_choice(self):
        script = r"""
import assert from 'node:assert/strict';
const {reviewResult} = await import(process.argv[1]);
const [options, cases] = JSON.parse(process.argv[2]);
for (const [picked, optionNotes, otherChecked, text, expected] of cases) {
  assert.equal(reviewResult(options, {picked, optionNotes, otherChecked, reason: text, notes: text}), expected,
    JSON.stringify({picked, optionNotes, otherChecked, text}));
}
"""
        for picked, option_notes, other, text, expected in RESULT_CASES:
            choice = dict(picked=picked, option_notes=option_notes, other='', other_checked=other, reason=text, notes=text)
            self.assertEqual(review_result(RESULT_OPTIONS, choice), expected, choice)
        result = subprocess.run(['node', '--input-type=module', '-e', script, (HERE / 'static/review-result.js').as_uri(),
                                 json.dumps([RESULT_OPTIONS, RESULT_CASES])], capture_output=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr.decode('utf-8', errors='replace'))

    @unittest.skipUnless(shutil.which('node'), 'Node is optional for the sound measurements')
    def test_sound_loudness_and_original_format_come_from_the_file(self):
        script = r"""
import assert from 'node:assert/strict';
const {measureSound, soundFormat} = await import(process.argv[1]);
const buffer = (channels, length, sample) => {
  const data = Array.from({length: channels}, () => Float32Array.from({length}, (_, i) => sample(i)));
  return {numberOfChannels: channels, length, getChannelData: i => data[i]};
};
// EBU Tech 3341 case 1: a 1 kHz stereo tone at -23 dBFS reads -23 LUFS.
const level = 10 ** (-23 / 20), tone = i => level * Math.sin(2 * Math.PI * 1000 * i / 48000);
const stereo = await measureSound(buffer(2, 48000 * 3 + 777, tone));
assert.ok(Math.abs(stereo.loudness + 23) < .1, String(stereo.loudness));
assert.ok(Math.abs(stereo.peak - level) < 1e-4);
// A mono file plays on both speakers, so matching treats it like the stereo one.
const mono = await measureSound(buffer(1, 48000 * 3, tone));
assert.ok(Math.abs(mono.heard - stereo.heard) < .1);
assert.ok(Number.isFinite((await measureSound(buffer(1, 4800, tone))).loudness), 'shorter than one gating block');
const silent = await measureSound(buffer(2, 48000, () => 0));
assert.deepEqual([silent.peak, silent.loudness], [0, -Infinity]);
const wav = new Uint8Array(44), view = new DataView(wav.buffer);
const text = (at, value) => [...value].forEach((c, i) => { wav[at + i] = c.charCodeAt(0); });
text(0, 'RIFF'); text(8, 'WAVEfmt '); view.setUint32(16, 16, true); view.setUint16(20, 1, true); view.setUint16(22, 2, true);
view.setUint32(24, 44100, true); view.setUint32(28, 264600, true); view.setUint16(32, 6, true); view.setUint16(34, 24, true); text(36, 'data');
const format = soundFormat(wav.buffer);
assert.deepEqual([format.rate, format.bits, format.channels], [44100, 24, 2]);
assert.ok(!soundFormat(new ArrayBuffer(5))?.rate);
"""
        result = subprocess.run(['node', '--input-type=module', '-e', script,
                                 (HERE / 'static/audio-player.js').as_uri()], capture_output=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr.decode('utf-8', errors='replace'))

    @unittest.skipUnless(shutil.which('node'), 'Node is optional for texture reference checks')
    def test_fbx_basename_fallback_requires_a_unique_match_and_explains_unsaved_images(self):
        script = r"""
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
const {referencedTexture} = await import(process.argv[1]);
const {initLanguage} = await import(new URL('./i18n.js', process.argv[1]));
globalThis.document = {documentElement: {}, getElementById: () => ({replaceChildren() {}}), querySelectorAll: () => []};
globalThis.window = new EventTarget();
globalThis.Option = class {};
globalThis.fetch = () => new Response(readFileSync(new URL('./locales/ko.json', process.argv[1])));
await initLanguage(() => 'ko');
const texture = {path: 'Props/Carpet/Textures/Carpet.PNG'};
const duplicate = {path: 'Props/Carpet/References/carpet.png'};
assert.equal(referencedTexture([texture], 'carpet.png').match, texture);
const ambiguous = referencedTexture([texture, duplicate], 'carpet.png');
assert.equal(ambiguous.match, undefined);
assert.match(String(ambiguous.notice), /carpet\.png.*여러 개/);
const unsaved = referencedTexture([texture], 'Unbound_inner_pile_001');
assert.equal(unsaved.match, undefined);
assert.match(String(unsaved.notice), /모델이 .*Unbound_inner_pile_001.*해당 파일이 없어요.*이미지가 파일로 저장되지/);
assert.doesNotMatch(String(referencedTexture([texture], 'Carpet2.png').notice), /파일로 저장되지/);
"""
        result = subprocess.run(['node', '--input-type=module', '-e', script,
                                 (HERE / 'static/model-assets.js').as_uri()], capture_output=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr.decode('utf-8', errors='replace'))

    @unittest.skipUnless(shutil.which('node'), 'Node is optional for UV layout checks')
    def test_uv_layout_extracts_edges_counts_outside_triangles_and_groups_material_slots(self):
        script = r"""
import assert from 'node:assert/strict';
const {uvLayout, uvChannels} = await import(process.argv[1]);
const attribute = values => ({count: values.length / 2, getX: i => values[2 * i], getY: i => values[2 * i + 1]});
const mesh = (uvs, {index, groups = [], vertices = uvs.length / 2, set = 'uv'} = {}) => ({geometry: {
  attributes: {position: {count: vertices}, ...uvs && {[set]: attribute(uvs)}},
  index: index ? {count: index.length, getX: i => index[i]} : null,
  groups, drawRange: {start: 0, count: Infinity},
}});
const red = {visible: true}, blue = {visible: true};
const quad = [0, 0, 1, 0, 1, 1, 0, 1], corners = [0, 1, 2, 0, 2, 3];

const indexed = uvLayout([[mesh(quad, {index: corners}), red]], 0).slots[0];
assert.equal(indexed.points.length, 8);
assert.deepEqual([...indexed.faces], corners);
assert.equal(indexed.edges.length / 2, 5); // the shared diagonal is drawn once
assert.deepEqual([indexed.triangles, indexed.outside], [2, 0]);

const soup = corners.flatMap(i => quad.slice(2 * i, 2 * i + 2));
const loose = uvLayout([[mesh(soup), red]], 0).slots[0];
assert.deepEqual([loose.points.length / 2, loose.edges.length / 2, loose.triangles], [6, 6, 2]);

const bare = uvLayout([[mesh(null, {vertices: 6}), red]], 0);
assert.deepEqual([bare.missing, bare.slots.length, bare.slots[0].triangles], [1, 1, 0]);
assert.deepEqual(uvChannels([[mesh(null, {vertices: 3}), red]]), []);
assert.deepEqual(uvChannels([[mesh(quad), red], [mesh(quad, {set: 'uv1'}), red]]), [0, 1]);

const spill = uvLayout([[mesh([0, 0, 1, 0, 1, 1, -0.5, 1.5], {index: corners}), red]], 0);
assert.equal(spill.slots[0].outside, 1); // only the triangle that reaches past 0..1
assert.deepEqual(spill.bounds, [-0.5, 0, 1, 1.5]);

const two = mesh(quad, {index: corners, groups: [
  {start: 0, count: 3, materialIndex: 1}, {start: 3, count: 3, materialIndex: 0}]});
const slots = uvLayout([[two, [red, blue]], [two, [red, blue]]], 0).slots;
assert.deepEqual(slots.map(slot => slot.material === red ? 'red' : 'blue'), ['blue', 'red']);
assert.deepEqual(slots.map(slot => slot.triangles), [1, 1]); // a shared geometry is not an overlap
const named = () => ({name: 'Paint', visible: true});
const cloned = uvLayout([[mesh(quad, {index: corners}), named()], [mesh(soup), named()]], 0).slots;
assert.deepEqual(cloned.map(slot => slot.triangles), [4]); // loader clones of one material are one slot
"""
        result = subprocess.run(['node', '--input-type=module', '-e', script,
                                 (HERE / 'static/uv-layout.js').as_uri()], capture_output=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr.decode('utf-8', errors='replace'))

    @unittest.skipUnless(shutil.which('node'), 'Node is optional for ES module syntax checks')
    def test_all_static_js_syntax(self):
        for path in (HERE / 'static').rglob('*.js'):
            with self.subTest(script=path.name):
                result = subprocess.run(['node', '--input-type=module', '--check'], input=path.read_bytes(),
                                        capture_output=True, timeout=60)
                self.assertEqual(result.returncode, 0, result.stderr.decode('utf-8', errors='replace'))

    def test_python_modules_compile(self):
        with TemporaryDirectory() as cache:
            result = subprocess.run([sys.executable, '-X', f'pycache_prefix={cache}', '-m', 'py_compile',
                                     *map(str, HERE.glob('*.py'))], capture_output=True, timeout=5)
            self.assertEqual(result.returncode, 0, result.stderr.decode('utf-8', errors='replace'))


@unittest.skipUnless(os.environ.get('ASSETHUB_BROWSER_TESTS') == '1',
                     'Set ASSETHUB_BROWSER_TESTS=1 with Playwright, Edge, and internet access')
class PreviewBrowser(HTTPFixture):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        headless_edge(cls, ignore_default_args=['--hide-scrollbars'],
                      args=['--enable-unsafe-swiftshader', '--disable-features=OverlayScrollbar,FluentOverlayScrollbar'])

    def setUp(self):
        self.clear_reviews()
        self.page = self.browser.new_page(viewport={'width': 1440, 'height': 900}, ignore_https_errors=True, locale='ko-KR')
        self.addCleanup(self.page.close)
        self.errors = []
        self.page.on('pageerror', lambda error: self.errors.append(error.stack))
        self.page.on('console', lambda message: self.errors.append(message.text) if message.type == 'error' else None)

    def keep_reasons(self, on=True):
        """The preference log, which is what puts the reason box in the answer form."""
        self.server.hub.save_taste_settings({'enabled': on})
        self.addCleanup(self.server.hub.save_taste_settings, {'enabled': False})

    def open_preview(self, path):
        query = urlencode({'folder': path.rsplit('/', 1)[0], 'file': path})
        self.page.goto(f'http://127.0.0.1:{self.server.server_port}/?{query}')
        # The page is loaded before its scripts have started; this button works once the library has opened.
        self.page.wait_for_selector('#pending:enabled')

    def test_effect_plays_steps_and_hides_emitters(self):
        from playwright.sync_api import expect

        self.get('/api/assets')
        path = f'{ALPHA}/Fx/NS_Spark.fxrec'
        self.addCleanup(fixture(self.root, path, effect_recording()).unlink)
        self.open_preview(path)
        page = self.page
        hud = page.locator('.effect-hud')
        expect(hud).to_contain_text('/ 2', timeout=30_000)
        page.locator('.clip-group button').click()
        scrub = page.locator('.clip-group input[type=range]')
        for value, shown in (('0', '프레임 1 / 2 · 파티클 3개'), ('0.15', '프레임 2 / 2 · 파티클 4개')):
            scrub.evaluate('(input, value) => { input.value = value; input.dispatchEvent(new Event("input", {bubbles: true})); }', value)
            expect(hud).to_have_text(shown)
        page.locator('.emitter-detail summary').click()
        page.locator('.emitter-detail input').nth(1).click()
        expect(hud).to_have_text('프레임 2 / 2 · 파티클 2개')
        expect(page.locator('.tile-media img')).to_be_visible(timeout=30_000)
        # The shown frame goes into the review as words and as a picture to draw on.
        page.get_by_role('button', name='이 프레임을 리뷰 메모에 넣기', exact=True).click()
        expect(page.locator('#review-panel .review-text textarea')).to_have_value(re.compile(re.escape('[0.15s · 2f]')))
        page.get_by_role('button', name='이 각도 스케치', exact=True).click()
        expect(page.locator('#studio-resolution')).to_contain_text('px')
        page.locator('#studio-viewport').click()
        with page.expect_response(lambda response: '/api/save-markup?' in response.url) as saved:
            page.locator('#studio-markup').click()
        self.assertEqual((saved.value.status, saved.value.json()['attachment']['kind']), (201, '3d_sketch'))
        self.assertEqual(self.errors, [])

    def test_effect_blends_wraps_and_shows_the_engine_picture(self):
        path = f'{ALPHA}/Renders/Front.png'
        fixture(self.root, path, png((54, 76, 108), dimensions=(420, 260)))
        self.open_preview(path)
        dot = {'type': 'sprite', 'facing': 'camera', 'counts': [1, 1], 'constants': {'size': [2, 2]},
               'tracks': {'position': {'type': 'f32', 'size': 3, 'offset': 0}}}
        half = png(None, compressed=zlib.compress((b'\0' + b'\xff' * 6 + b'\0' * 6) * 4), dimensions=(4, 4))
        recording = effect_recording(
            {'clip.png': png((10, 200, 30), dimensions=(4, 4)), 'half.png': half}, tone='none', bounds=[[-1, -1, -1], [1, 1, 1]],
            materials=[{'blend': 'opaque', 'color': [.5, .5, .5, 1]}, {'blend': 'modulate', 'color': [.5, .5, .5, 1]}, {'blend': 'opaque', 'texture': 'half.png'},
                       {'blend': 'modulate', 'color': [.25, .25, .25, .5]}],
            emitters=[{'name': name, 'renderers': [{**dot, **changes}]} for name, changes in (
                ('Wall', {'material': 0}), ('Shade', {'material': 1}), ('Tiled', {'material': 2, 'constants': {'size': [2, 2], 'uv_scale': [2, 1]}}),
                ('Sheet', {'material': 2, 'grid': [2, 1]}), ('Haze', {'material': 3}))],
            reference={'image': 'clip.png', 'tile': 4, 'columns': 1, 'count': 1, 'every': 1, 'camera': {'position': [0, 0, 4], 'target': [0, 0, 0], 'fov': 40}})
        pixels = self.page.evaluate("""async source => {
          const T = await (await import('/model-assets.js')).three(), {readRecording} = await import('/fxrec.js'), {createEffect} = await import('/effect-player.js');
          const recording = await readRecording(Uint8Array.from(atob(source), c => c.charCodeAt(0)).buffer);
          const effect = await createEffect(T, recording), canvas = Object.assign(document.createElement('canvas'), {width: 64, height: 64});
          const renderer = new T.WebGLRenderer({canvas, alpha: false, preserveDrawingBuffer: true});
          const camera = new T.PerspectiveCamera(20, 1, .1, 100); camera.position.z = 4;
          const shown = (only, x = 32, background = 0xffffff) => {
            effect.emitters.forEach((emitter, index) => effect.setEmitter(index, only.includes(emitter.name)));
            renderer.setClearColor(background, 1); renderer.clear();
            effect.prepare(0, camera); effect.render(renderer, camera);
            const gl = renderer.getContext(), rgba = new Uint8Array(4);
            gl.readPixels(x, 32, 1, 1, gl.RGBA, gl.UNSIGNED_BYTE, rgba); return rgba[1];
          };
          const result = {wall: shown(['Wall']), shaded: shown(['Wall', 'Shade']), hazy: shown(['Wall', 'Haze']), stage: shown(['Shade']), sheet: shown(['Sheet']),
            tiled: [2, 20, 44, 62].map(x => shown(['Tiled'], x) > 128)};
          await effect.loadReference(); effect.showReference = true; result.engine = shown([]);
          effect.dispose(); renderer.dispose();
          return result;
        }""", b64encode(recording).decode())
        self.assertEqual(self.errors, [])
        self.assertAlmostEqual(pixels['wall'], 188, delta=2)
        # Half the light once more, over another particle and over the stage.
        self.assertAlmostEqual(pixels['shaded'], 137, delta=2)
        self.assertAlmostEqual(pixels['stage'], 186, delta=3)
        self.assertAlmostEqual(pixels['hazy'], 165, delta=2)
        # One picture as a sheet and repeated in the same effect.
        self.assertGreater(pixels['sheet'], 250)
        self.assertEqual(pixels['tiled'], [True, False, True, False])
        self.assertEqual(pixels['engine'], 200)

    def test_sprite_sheet_plays_and_remembers_its_grid(self):
        from playwright.sync_api import expect

        path = f'{ALPHA}/Renders/Blast_4x2.png'
        cells = [bytes((20 + 25 * i, 90, 200 - 25 * i, 255)) * 64 for i in range(8)]
        self.addCleanup(fixture(self.root, path, preview_png(256, 128, b''.join(b''.join(cells[row:row + 4]) * 64 for row in (4, 0)))).unlink)  # preview_png takes the bottom row first
        self.open_preview(path)
        page = self.page
        bar = page.locator('.flipbook-bar')
        expect(bar.locator('output')).to_contain_text('/ 8')
        bar.locator('input[type=range]').evaluate('input => { input.value = 5; input.dispatchEvent(new Event("input")); }')
        expect(bar.locator('output')).to_have_text('6 / 8')
        self.assertEqual(page.locator('.flipbook-frame').evaluate('canvas => [...canvas.getContext("2d").getImageData(32, 32, 1, 1).data]'), [145, 90, 75, 255])
        # The sketch holds the shown frame, not the sheet.
        page.locator('#stage-tools').get_by_role('button', name='스케치', exact=True).click()
        expect(page.locator('#studio-resolution')).to_have_text('64 × 64 px')
        page.locator('#image-studio').press('Escape')
        bar.locator('summary').click()
        rows = bar.locator('input[type=number]').nth(1)
        rows.fill('1'); rows.press('Tab')
        expect(bar.locator('output')).to_have_text('4 / 4')
        page.reload()
        expect(bar.locator('output')).to_contain_text('/ 4')
        # A picture that moves by itself keeps doing so, whatever its name says.
        moving = f'{ALPHA}/Renders/Loop_2x2.webp'
        self.addCleanup(fixture(self.root, moving, b64decode(
            'UklGRogAAABXRUJQVlA4WAoAAAACAAAAPwAAPwAAQU5JTQYAAAAAAAAAAABBTk1GKgAAAAAAAAAAAD8AAD8AAGQAAAJWUDhMEQAAAC8/wA8AB1CPItej/4GI6H8AAEFO'
            'TUYqAAAAAAAAAAAAPwAAPwAAZAAAAFZQOEwRAAAALz/ADwAHUI96FLn/gYjofwAA')).unlink)
        with page.expect_response(lambda response: 'Loop_2x2' in response.url and response.status == 206):
            self.open_preview(moving)
        page.wait_for_function('() => document.querySelector("#stage-surface img")?.naturalWidth === 64')
        page.wait_for_timeout(300)
        expect(bar).to_have_count(0)
        expect(page.get_by_role('button', name='플립북으로 재생', exact=True)).to_have_count(0)
        self.assertEqual(self.errors, [])

    def test_language_setting_switches_live_and_persists(self):
        from playwright.sync_api import expect

        self.page.add_init_script("Object.defineProperty(navigator, 'languages', {value: ['fr-FR', 'en-GB', 'ko-KR']})")
        path = f'{ALPHA}/Renders/Front.png'
        fixture(self.root, path, png((54, 76, 108), dimensions=(420, 260)))
        registry = fixture(self.root, f'{QA}/ContentPaths.json', {'paths': {}})
        self.addCleanup(registry.unlink, missing_ok=True)
        self.open_preview(path)
        page = self.page
        preview = page.locator('#stage-surface img')
        expect(preview).to_be_visible()
        source = preview.get_attribute('src')
        html, settings = page.locator('html'), page.locator('#hub-settings')
        select = page.locator('#language-select')
        expect(html).to_have_attribute('lang', 'en')
        settings.click()
        expect(select).to_have_value('')
        expect(select.locator('option')).to_have_text(['Follow system settings', '한국어', 'English', '日本語', '简体中文'])
        expect(page.locator('#taste-feedback')).to_be_hidden()
        expect(page.locator('#theme-select option:checked')).to_have_text('Dark')
        page.locator('#taste-folder').fill('not-an-absolute-path')
        with page.expect_response(lambda response: response.url.endswith('/api/settings/taste') and response.status == 400):
            page.locator('#taste-folder-save').click()

        labels = {
            'en': ('en', 'Display', 'Refresh', 'Enter the full path to the preference log folder.'),
            'ja': ('ja', '表示', '更新', '好みの記録の保存先はフルパスで入力してください。'),
            'zh': ('zh-Hans', '显示', '刷新', '请输入偏好记录文件夹的完整路径。'),
            'ko': ('ko', '화면', '새로고침', '취향 기록 저장 폴더는 전체 경로로 입력하세요.'),
        }
        feedback = page.locator('#taste-feedback')
        captures = os.environ.get('ASSETHUB_LOCALE_CAPTURES')
        for lang, (html_lang, heading, refresh, error) in labels.items():
            with self.subTest(language=lang):
                select.select_option(lang)
                expect(html).to_have_attribute('lang', html_lang)
                expect(page.locator('#settings-menu')).to_be_visible()
                expect(page.locator('#settings-display')).to_have_text(heading)
                expect(page.locator('#refresh')).to_have_accessible_name(refresh)
                expect(feedback).to_have_text(error)
                expect(preview).to_have_attribute('src', source)
        # Main screen captures also exercise the persisted choice after a reload.
        for lang, (html_lang, _, refresh, _) in labels.items():
            select.select_option(lang)
            expect(html).to_have_attribute('lang', html_lang)
            page.reload()
            expect(preview).to_have_attribute('src', source)
            expect(html).to_have_attribute('lang', html_lang)
            expect(page.locator('#refresh')).to_have_accessible_name(refresh)
            if captures:
                page.screenshot(path=Path(captures) / f'22_lang_{lang}.png')
                if lang in ('en', 'ko'):
                    page.locator('#workspace').screenshot(path=Path(captures) / f'22_side_tabs_{lang}.png')
            settings.click()
            expect(select).to_have_value(lang)
            expect(feedback).to_be_hidden()
            if lang == 'ko':
                expect(page.locator('#theme-select option:checked')).to_have_text('다크')
                if captures:
                    page.screenshot(path=Path(captures) / '22_lang_settings.png')
        select.select_option('')
        expect(html).to_have_attribute('lang', 'en')
        expected_network_log = 'Failed to load resource: the server responded with a status of 400 (Bad Request)'
        if expected_network_log in self.errors:
            self.errors.remove(expected_network_log)
        self.assertEqual(self.errors, [])

    def test_custom_language_add_block_and_automatic_return(self):
        from playwright.sync_api import expect

        page = self.page
        page.context.grant_permissions(['clipboard-read', 'clipboard-write'])
        page.add_init_script("Object.defineProperty(navigator, 'languages', {value: ['en-US']})")
        path = f'{ALPHA}/Renders/Front.png'
        fixture(self.root, path, png((54, 76, 108), dimensions=(420, 260)))
        registry = fixture(self.root, f'{QA}/ContentPaths.json', {'paths': {}})
        self.addCleanup(registry.unlink, missing_ok=True)
        self.open_preview(path)
        settings, select = page.locator('#hub-settings'), page.locator('#language-select')
        option = select.locator('option[value="fr-ca"]')
        html = page.locator('html')
        captures = os.environ.get('ASSETHUB_LOCALE_CAPTURES')
        settings.click()
        page.locator('#language-add summary').click()
        page.locator('#language-code').fill('fr-CA')
        page.locator('#language-name').fill('Français (Canada)')
        if captures:
            page.screenshot(path=Path(captures) / '28_lang_add.png')
        pack = self.root / STATE / 'languages/fr-ca.json'
        self.addCleanup(pack.unlink, missing_ok=True)
        page.locator('#language-create button').click()
        expect(option).to_have_attribute('disabled', '')
        expect(option).to_have_text('⊘ Français (Canada)')
        expect(page.locator('#language-path')).to_have_text(str(pack))
        page.locator('#language-copy').click()
        prompt = page.evaluate('navigator.clipboard.readText()')
        self.assertIn(str(pack), prompt)
        self.assertIn('placeholders', prompt)

        french = translated_language(pack)
        french['strings']['display']['text'] = '<strong>Affichage</strong>'
        french['strings']['refresh']['text'] = 'Actualiser'
        pack.write_text(json.dumps(french), encoding='utf-8')
        settings.click()
        settings.click()
        expect(option).not_to_have_attribute('disabled', '')
        select.select_option('fr-ca')
        expect(html).to_have_attribute('lang', 'fr-ca')
        display = page.locator('#settings-display')
        expect(display).to_have_text('<strong>Affichage</strong>')
        expect(display.locator('strong')).to_have_count(0)
        expect(page.locator('#refresh')).to_have_accessible_name('Actualiser')

        with patch('language_packs.source_catalog', return_value={**source_catalog(), 'refresh': 'Refresh the library'}):
            page.reload()
            expect(html).to_have_attribute('lang', 'en')
            expect(page.locator('#announcement')).to_contain_text('The Français (Canada) translation is unavailable.')
            expect(page.locator('#refresh')).to_have_accessible_name('Refresh')
            settings.click()
            expect(option).to_have_attribute('disabled', '')
            expect(page.locator('#language-issues')).to_contain_text('Entries whose source changed: 1.')
            if captures:
                page.screenshot(path=Path(captures) / '28_lang_blocked.png')
            page.reload()
            expect(page.locator('#refresh')).to_have_accessible_name('Refresh')
            expect(page.locator('#announcement')).not_to_contain_text('translation is unavailable')

            settings.click()
            page.locator('#language-issues button').click()
            expect(page.locator('#language-issues')).to_contain_text('Entries still to translate: 1.')
            fixed = read_json(pack)
            fixed['strings']['refresh']['text'] = 'Actualiser la bibliothèque'
            pack.write_text(json.dumps(fixed), encoding='utf-8')
            settings.click()
            settings.click()
            expect(html).to_have_attribute('lang', 'fr-ca')
            expect(select).to_have_value('fr-ca')
            expect(page.locator('#refresh')).to_have_accessible_name('Actualiser la bibliothèque')
        self.assertEqual(self.errors, [])

    def open_file_group_fixture(self, name):
        folder = f'{ART}/Props/{name}'
        for file, data in (
                ('Archive/Nested.txt', b'nested notes'),
                ('Bench.obj', b'v 0 0 0\n'),
                ('Bench.blend', preview_blend(PREVIEW)),
                ('Front.png', png((70, 120, 200))),
                ('BuildNotes.txt', b'build notes'),
                ('Click.wav', b'audio'),
                ('Source.zip', b'archive')):
            fixture(self.root, f'{folder}/{file}', data)
        self.open_preview(f'{folder}/Front.png')
        return self.page.locator('#grid')

    def test_file_groups_match_in_grid_and_list_and_remember_collapsed_categories(self):
        from playwright.sync_api import expect

        grid = self.open_file_group_fixture('Browser Groups')
        headings = grid.get_by_role('heading')
        groups = ['폴더1개', '3D2개', '렌더 · 이미지1개', '문서1개', '오디오1개', '기타1개']
        view = lambda name: self.page.locator('#view-modes').get_by_role('button', name=name)
        model = grid.get_by_role('button', name='3D 2개', exact=True)
        docs = grid.get_by_role('button', name='문서 1개', exact=True)
        blend = grid.locator('[data-entry$="/Bench.blend"]')
        document = grid.locator('[data-entry$="/BuildNotes.txt"]')
        expect(headings).to_have_text(groups)
        for control in headings.get_by_role('button').all():
            expect(control).to_have_attribute('aria-expanded', 'true')
        sort = self.page.locator('#catalog-sort')
        sort.select_option('name-asc')
        models = grid.locator('[data-group="model"] .tile-lines > strong')
        expect(models).to_have_text(['Bench.blend', 'Bench.obj'])
        view('목록').click()
        expect(headings).to_have_text(groups)
        expect(models).to_have_text(['Bench.blend', 'Bench.obj'])
        sort.select_option('name-desc')
        expect(models).to_have_text(['Bench.obj', 'Bench.blend'])
        view('그리드').click()
        expect(models).to_have_text(['Bench.obj', 'Bench.blend'])
        view('목록').click()
        expect(document).to_be_visible()
        capture = os.environ.get('ASSETHUB_GROUP_CAPTURES')
        if capture:
            from PIL import Image

            self.page.get_by_role('button', name='↑ 파일 목록만').click()
            catalog = self.page.get_by_role('main')
            out = Path(capture)
            out.mkdir(parents=True, exist_ok=True)
            catalog.screenshot(path=out / '27_list_groups.png', animations='disabled')
        model.press('Space')
        docs.click()
        expect(model).to_have_attribute('aria-expanded', 'false')
        expect(docs).to_have_attribute('aria-expanded', 'false')
        expect(blend).to_be_hidden()
        expect(document).to_be_hidden()
        expect(headings).to_have_text(groups)
        if capture:
            collapsed_list = catalog.screenshot(animations='disabled')
        view('그리드').click()
        expect(model).to_have_attribute('aria-expanded', 'false')
        expect(docs).to_have_attribute('aria-expanded', 'false')
        expect(blend).to_be_hidden()
        expect(document).to_be_hidden()
        if capture:
            collapsed_grid = catalog.screenshot(animations='disabled')
            with Image.open(BytesIO(collapsed_grid)) as left, Image.open(BytesIO(collapsed_list)) as right:
                with Image.new('RGB', (left.width + right.width, max(left.height, right.height))) as both:
                    both.paste(left, (0, 0))
                    both.paste(right, (left.width, 0))
                    both.save(out / '27_groups_collapsed.png')
        view('목록').click()
        grid.get_by_role('button', name='Archive 폴더 들어가기').click()
        expect(headings).to_have_text(['문서1개'])
        expect(docs).to_have_attribute('aria-expanded', 'false')
        self.page.reload()
        expect(grid).to_have_attribute('data-view', 'list')
        expect(docs).to_have_attribute('aria-expanded', 'false')
        nested = grid.locator('[data-entry$="/Nested.txt"]')
        expect(nested).to_be_hidden()
        docs.press('Enter')
        expect(docs).to_have_attribute('aria-expanded', 'true')
        expect(nested).to_be_visible()

    def test_collapsed_files_stay_out_of_selection_but_keep_search_and_filter_headings(self):
        from playwright.sync_api import expect

        grid = self.open_file_group_fixture('Browser Group Selection')
        self.page.locator('#view-modes').get_by_role('button', name='목록').click()
        item = lambda name: grid.locator(f'[data-entry$="/{name}"]')
        docs = grid.get_by_role('button', name='문서 1개', exact=True)
        audio = grid.get_by_role('button', name='오디오 1개', exact=True)
        document = item('BuildNotes.txt')
        document.locator('.tile-open').click()
        document.get_by_role('checkbox').check()
        expect(self.page.locator('#batch-bar')).to_be_visible()
        docs.press('Enter')
        expect(self.page.locator('#batch-bar')).to_be_hidden()
        expect(self.page.locator('#file-count')).to_contain_text('0 선택')
        docs.press('Tab')
        expect(audio).to_be_focused()
        item('Front.png').get_by_role('checkbox').focus()
        item('Front.png').get_by_role('checkbox').press('Space')
        item('Click.wav').get_by_role('checkbox').focus()
        item('Click.wav').get_by_role('checkbox').press('Shift+Space')
        expect(self.page.locator('#batch-count')).to_contain_text('2 파일')
        docs.press('Enter')
        expect(document.get_by_role('checkbox')).not_to_be_checked()
        docs.press('Enter')
        search = self.page.locator('#search')
        search.fill('BuildNotes')
        expect(grid.get_by_role('heading')).to_have_text(['문서1개'])
        expect(docs).to_have_attribute('aria-expanded', 'false')
        expect(document).to_be_hidden()
        expect(grid.locator('.empty')).to_have_count(0)
        expect(self.page.locator('#batch-bar')).to_be_hidden()
        search.clear()
        self.page.locator('#filter-button').click()
        self.page.locator('#kind-filters [data-value="text"]').click()
        self.page.locator('#filter-button').click()
        expect(docs).to_have_attribute('aria-expanded', 'false')
        expect(document).to_be_hidden()
        expect(grid.locator('.empty')).to_have_count(0)

    def test_sounds_compare_like_images_and_keep_playing_when_stepping(self):
        from playwright.sync_api import expect

        folder = f'{AUDIO}/Takes'
        for index, (name, channels) in enumerate((('One.wav', 1), ('Two.wav', 2), ('Three.wav', 1))):
            path = fixture(self.root, f'{folder}/{name}')
            with wave.open(str(path), 'wb') as sound:
                sound.setnchannels(channels); sound.setsampwidth(2); sound.setframerate(48000)
                sound.writeframes(struct.pack('<h', 4000 * (index + 1)) * 48000 * channels)
            os.utime(path, (1_700_000_000 - index, 1_700_000_000 - index))
        page = self.page
        self.open_preview(f'{folder}/One.wav')
        tools, dialog = page.locator('#stage-tools'), page.locator('#sound-compare')
        name = page.locator('.sound-facts strong')
        compare = tools.locator('.image-compare-control > button').first
        tile = lambda file: page.locator(f'.file-tile[data-entry$="/{file}"]')
        expect(page.locator('.sound-facts')).to_contain_text('LUFS')
        expect(tile('One.wav').locator('.tile-media img')).to_be_visible()

        compare.click()
        expect(tools.locator('.image-compare-name')).to_have_text('A · One.wav')
        tile('Two.wav').locator('.tile-open').click()
        expect(name).to_have_text('Two.wav')
        compare.click()
        expect(dialog).to_be_visible()
        expect(dialog.locator('.sound-head strong')).to_have_text(['One.wav', 'Two.wav'])
        page.keyboard.press('b')
        expect(dialog.locator('.sound-head').nth(1)).to_have_attribute('aria-pressed', 'true')
        page.keyboard.press('Escape')
        expect(dialog).to_be_hidden()
        expect(tools.locator('.image-compare-name')).to_be_hidden()

        for file in ('Two.wav', 'Three.wav'):
            tile(file).get_by_role('checkbox').check()
        page.locator('#batch-compare').click()
        expect(dialog.locator('.sound-head strong')).to_have_text(['Two.wav', 'Three.wav'])
        page.keyboard.press('Escape')

        play = tools.locator('[data-action="play"]')
        page.locator('#stage-surface .wave-scroll').focus()
        page.keyboard.press('Space')
        expect(play).to_have_accessible_name('일시 정지')
        page.keyboard.press('ArrowDown')
        expect(name).to_have_text('Three.wav')
        expect(play).to_have_accessible_name('일시 정지')
        page.keyboard.press('Space')
        page.keyboard.press('ArrowUp')
        expect(name).to_have_text('Two.wav')
        expect(play).to_have_accessible_name('재생')
        self.assertEqual(self.errors, [])

    def test_blend_timeout_shows_hub_error_and_embedded_preview(self):
        from playwright.sync_api import expect

        path = f'{ALPHA}/Blend/Timeout.blend'
        fixture(self.root, path, preview_blend(PREVIEW))
        message = 'Blender 3D 미리보기 변환 시간이 초과되었습니다.'
        self.page.route('**/api/blend-preview?*', lambda route: route.fulfill(
            status=504, json={'error': msg('blender_3d_preview_conversion_timed_out')}))
        self.open_preview(path)
        expect(self.page.locator('#stage-warning')).to_have_text(message)
        expect(self.page.locator('#stage-surface .blend-preview')).to_have_js_property('naturalHeight', 2)

    def test_side_tabs_remain_reachable_at_panel_edges_and_remember_folds(self):
        from playwright.sync_api import expect

        path = f'{ALPHA}/Renders/Front.png'
        fixture(self.root, path, png((70, 120, 200)))
        self.open_preview(path)
        catalog = self.page.get_by_role('main')
        expand = catalog.get_by_role('button', name='크게 보기', exact=True)
        expect(expand).to_be_visible()
        for width in (1440, 600):
            self.page.set_viewport_size({'width': width, 'height': 900})
            for label, region, left, close_arrow, open_arrow in (
                    ('폴더', '폴더와 모음', True, '←', '→'), ('상세', '에셋 상세', False, '→', '←')):
                with self.subTest(width=width, panel=label):
                    panel = self.page.get_by_role('complementary', name=region)
                    close = self.page.get_by_role('button', name=f'{label} 패널 접기')
                    opened, handle, center = panel.bounding_box(), close.bounding_box(), catalog.bounding_box()
                    self.assertGreater(handle['height'], handle['width'])
                    self.assertGreaterEqual(handle['y'], opened['y'])
                    self.assertLess(handle['y'], opened['y'] + opened['height'] / 4)
                    edge = opened['x'] + opened['width'] if left else opened['x']
                    inner_edge = handle['x'] if left else handle['x'] + handle['width']
                    self.assertAlmostEqual(inner_edge, edge + (1 if left else -1), delta=1)
                    self.assertGreaterEqual(handle['y'], expand.bounding_box()['y'] + expand.bounding_box()['height'])
                    expect(close).to_have_attribute('aria-expanded', 'true')
                    expect(close).to_contain_text(close_arrow)
                    close.press('Enter')
                    show = self.page.get_by_role('button', name=f'{label} 패널 펼치기')
                    expect(show).to_be_focused()
                    expect(panel).to_be_hidden()
                    expect(show).to_have_attribute('aria-expanded', 'false')
                    expect(show).to_contain_text(open_arrow)
                    closed = show.bounding_box()
                    self.assertAlmostEqual(closed['x'] if left else closed['x'] + closed['width'], 1 if left else width - 1, delta=1)
                    self.assertEqual(closed['y'], handle['y'])
                    self.assertLess(closed['y'], center['y'] + center['height'] / 4)
                    self.page.reload()
                    expect(panel).to_be_hidden()
                    show.click()
                    expect(panel).to_be_visible()
            expand.click(trial=True)
            left_panel = self.page.get_by_role('complementary', name='폴더와 모음')
            for name in ('전체', '최근 수정'):
                left_panel.get_by_role('button', name=name, exact=True).click(trial=True)
            catalog.get_by_role('button', name='↑ 파일 목록만').click()
            catalog.get_by_role('button', name='목록', exact=True).click(trial=True)
            catalog.get_by_role('button', name='↓ 둘 다 보기').click()
        self.assertEqual(self.errors, [])

    def test_review_pane_fits_after_dragging_wide_and_reopening_narrow(self):
        from playwright.sync_api import expect

        stem = 'HallwayCornerAndCeilingJointComparison'
        picture = f'{ALPHA}/Renders/{stem * 3}.png'
        fixture(self.root, picture, png((70, 120, 200)))
        self.get('/api/assets')
        self.request('/api/review-inbox', 'POST', dict(items=[dict(
            asset_id='Props/Alpha', file=picture, summary=f'먼저 {stem * 5}을 확인해 주세요.',
            question=f'{stem * 5}에서 어느 쪽이 좋나요?',
            options=[dict(key='A', label=f'{stem * 5} 그대로'), dict(key='B', label='수정')])]))
        self.open_preview(picture)
        left = self.page.get_by_role('complementary', name='폴더와 모음')
        right = self.page.get_by_role('complementary', name='에셋 상세')
        pane = self.page.locator('#inspector-review')

        def check_review_fits():
            expect(left).to_be_visible()
            expect(right).to_be_visible()
            expect(pane.get_by_role('button', name='리뷰 저장', exact=True)).to_be_visible()
            expect(pane.get_by_role('button', name='리뷰 저장', exact=True)).to_be_in_viewport()
            self.assertTrue(right.evaluate('(panel) => panel.getBoundingClientRect().right <= innerWidth'))
            self.assertTrue(self.page.evaluate('document.documentElement.scrollWidth <= innerWidth'))
            self.assertTrue(pane.evaluate('(panel) => panel.scrollWidth <= panel.clientWidth'))
            return right.bounding_box()['width']

        self.page.get_by_role('button', name='리뷰', exact=False).and_(self.page.locator('#review-tab')).click()
        initial_width = check_review_fits()
        handle = self.page.get_by_role('separator', name='상세 패널 너비')
        box = handle.bounding_box()
        x, y = box['x'] + box['width'] / 2, box['y'] + 120
        self.page.mouse.move(x, y)
        self.page.mouse.down()
        self.page.mouse.move(40, y, steps=4)
        self.page.mouse.up()
        wide_width = check_review_fits()
        self.assertGreater(wide_width, initial_width)
        self.page.set_viewport_size({'width': 600, 'height': 900})
        narrow_width = check_review_fits()
        self.assertLess(narrow_width, wide_width)
        self.page.reload()
        self.page.locator('#review-tab').click()
        self.assertEqual(check_review_fits(), narrow_width)
        self.page.set_viewport_size({'width': 1440, 'height': 900})
        self.assertEqual(check_review_fits(), wide_width)
        self.assertEqual(self.errors, [])

    def test_pressing_a_request_file_opens_plays_switches_and_stops_it(self):
        from playwright.sync_api import expect

        names = ('One.wav', 'Two.wav', 'Move.glb', 'Still.png', 'Spark.fxrec')
        one, two, move, still, spark = paths = [f'{ALPHA}/Play/{name}' for name in names]
        for path, seconds in ((one, 20), (two, 20)):
            with wave.open(str(fixture(self.root, path)), 'wb') as sound:
                sound.setnchannels(1); sound.setsampwidth(2); sound.setframerate(8000)
                sound.writeframes(struct.pack('<h', 3000) * 8000 * seconds)
        keys = struct.pack('<8f', 0, 5, 0, 0, 0, 0, 1, 0)
        clip = {'samplers': [{'input': 1, 'output': 2}], 'channels': [{'sampler': 0, 'target': {'node': 0, 'path': 'translation'}}]}
        fixture(self.root, move, tiny_glb(
            buffers=[{'byteLength': 36}, {'byteLength': 32, 'uri': 'data:application/octet-stream;base64,' + b64encode(keys).decode()}],
            bufferViews=[{'buffer': 0, 'byteLength': 36}, {'buffer': 1, 'byteLength': 8}, {'buffer': 1, 'byteOffset': 8, 'byteLength': 24}],
            accessors=[{'bufferView': 0, 'componentType': 5126, 'count': 3, 'type': 'VEC3', 'min': [0, 0, 0], 'max': [1, 1, 0]},
                       {'bufferView': 1, 'componentType': 5126, 'count': 2, 'type': 'SCALAR', 'min': [0], 'max': [5]},
                       {'bufferView': 2, 'componentType': 5126, 'count': 2, 'type': 'VEC3'}],
            animations=[{'name': 'Rig|Idle', **clip}, {'name': 'Rig|Walk', **clip}]))
        fixture(self.root, still, png((80, 128, 240)))
        fixture(self.root, spark, effect_recording(loop=True))
        self.get('/api/assets')
        captions = ('낮은 소리', '높은 소리', '움직임', '', '')
        descriptions = ('', '', '걷는 Walk 동작이에요.', '', '')
        self.request('/api/review-inbox', 'POST', dict(items=[dict(
            asset_id='Props/Alpha', summary='One.wav 와 비교', question='어느 쪽?',
            files=[dict(path=path, caption=caption, description=text) for path, caption, text in zip(paths, captions, descriptions)],
            options=[dict(key='A', label='Two.wav'), dict(key='B', label='다시')])]))
        page = self.page
        self.open_preview(still)
        page.locator('#review-tab').click()
        form = page.locator('#review-panel')
        row = lambda path, where=form: where.locator(f'.request-picture[data-review-picture="{path}"]')
        stops = page.locator('.request-pictures [data-playing]')
        playing = lambda path, where=form: expect(row(path, where).locator('[data-playing]')).to_have_count(1)
        seconds = lambda: float(page.locator('#stage-tools .sound-transport .time').inner_text().split(' ')[0].split(':')[1])
        expect(form.locator('.request-picture b')).to_have_text(['소리 1', '소리 2', '3D 모델 3', '그림 4', '이펙트 5'])
        expect(form.locator('.review-prose .picture-chip')).to_have_text('소리 1')
        expect(stops).to_have_count(0)

        # A row opens and plays, another takes over in the same place, and the one that plays stops.
        row(one).click()
        playing(one)
        expect(page.locator('.sound-facts strong')).to_have_text('One.wav')
        page.wait_for_timeout(1500)
        row(two).click()
        playing(two)
        expect(stops).to_have_count(1)
        expect(page.locator('.sound-facts strong')).to_have_text('Two.wav')
        self.assertLess(seconds(), 1.2, 'another sound starts from its beginning')
        page.wait_for_timeout(1500)
        row(two).click()
        expect(stops).to_have_count(0)
        self.assertGreater(seconds(), 1.2)
        row(two).click()
        playing(two)
        self.assertLess(seconds(), 1.2)

        # A model plays the clip its caption or description names, an effect its recording, and a picture silences both.
        row(move).click()
        playing(move)
        expect(stops).to_have_count(1)
        expect(page.locator('[aria-label="애니메이션 클립"] option:checked')).to_contain_text('Walk')
        row(move).click()
        expect(stops).to_have_count(0)
        page.keyboard.press('5')
        playing(spark)
        page.keyboard.press('4')
        expect(page.locator('#stage-surface img')).to_have_attribute('alt', 'Still.png')
        expect(stops).to_have_count(0)
        # The same model opened twice draws its axes again.
        for _ in range(2):
            page.keyboard.press('3')
            playing(move)
            tips = page.locator('.axis-tip').evaluate_all('tips => tips.map(tip => `${tip.style.left} ${tip.style.top}`)')
            self.assertEqual(len(set(tips)), 6)
            page.keyboard.press('4')
            expect(page.locator('#stage-surface img')).to_have_attribute('alt', 'Still.png')
        page.keyboard.press('1')
        playing(one)
        page.keyboard.press('1')
        expect(stops).to_have_count(0)

        # A card of the request does the same; opening the request itself stays silent.
        page.locator(f'.file-tile[data-entry="{two}"] .tile-open').click()
        playing(two)
        expect(page.locator(f'.file-tile[data-entry="{two}"]')).to_have_attribute('data-sounding', '')
        page.locator('#pending').click()
        strip = page.locator('#review-strip')
        expect(page.locator('.sound-facts strong')).to_have_text('One.wav')
        page.wait_for_timeout(300)
        expect(strip.locator('[data-playing]')).to_have_count(0)
        row(one, strip).click()
        playing(one, strip)
        number = page.locator('#stage-picture-note b')
        expect(number).to_have_text('소리 1 / 5')
        page.keyboard.press('2')
        playing(two, strip)
        expect(number).to_have_text('소리 2 / 5')
        # The arrow keys on the sound step through the request, not through the folder behind it.
        page.locator('#stage-surface .wave-scroll').focus()
        page.keyboard.press('ArrowUp')
        playing(one, strip)
        row(one, strip).click()
        expect(strip.locator('[data-playing]')).to_have_count(0)
        self.assertEqual(self.errors, [])

    def test_previews_say_which_picture_they_show_and_cards_keep_their_words(self):
        from playwright.sync_api import expect

        paths = [f'{ALPHA}/Renders/{name}.png' for name in ('Front', 'Side', 'Back')]
        outside = f'{BETA}/Renders/Other.png'
        for index, path in enumerate([*paths, outside]):
            picture = fixture(self.root, path, png((80 * index, 128, 240), dimensions=(32, 32)))
            # Written at the same instant they would be listed by name, and Side would be the last one.
            os.utime(picture, (1_700_000_000 + index,) * 2)
        self.get('/api/assets')
        captions = ('가나다라마바사아자차카타파하거너더러머버서어저', '옆면', '뒷면')
        descriptions = ('정면이에요.', '아주 긴 설명이에요. ' * 40, '')
        self.request('/api/review-inbox', 'POST', dict(items=[dict(
            asset_id='Props/Alpha', summary=f'[[image:{paths[2]}]] 와 [[image:{outside}]]', question='어느 쪽?',
            files=[dict(path=path, caption=caption, description=text)
                   for path, caption, text in zip(paths, captions, descriptions)])]))
        page = self.page
        note, studio = page.locator('#stage-picture-note'), page.locator('#studio-picture-note')
        says = lambda where, number, text: (expect(where.locator('b')).to_have_text(f'그림 {number} / 3'),
                                            expect(where.locator('p')).to_have_text(text.strip()))
        clipped = '''nodes => nodes.filter(node => node.scrollHeight > node.clientHeight || node.scrollWidth > node.clientWidth
          || getComputedStyle(node).textOverflow === 'ellipsis').map(node => node.textContent)'''

        # The request in the answer form of the library.
        self.open_preview(paths[0])
        page.locator('#review-tab').click()
        form = page.locator('#review-panel')
        says(note, 1, descriptions[0])
        form.locator('.request-picture').nth(1).click()
        says(note, 2, descriptions[1])
        form.locator('.review-prose').get_by_role('link', name='그림 3').click()
        says(note, 3, descriptions[2])
        form.locator('.review-prose').get_by_role('link', name='Other.png').click()
        expect(page.locator('#stage-surface img')).to_have_attribute('alt', 'Other.png')
        expect(note).to_be_hidden()

        # The strip of the review mode, where a long explanation scrolls in its own place.
        page.locator('#pending').click()
        strip = page.locator('#review-strip')
        says(note, 1, descriptions[0])
        answer = page.locator('#inspector').bounding_box()
        strip.locator('.request-picture').nth(1).click()
        says(note, 2, descriptions[1])
        for width in (1600, 1280):
            page.set_viewport_size({'width': width, 'height': 900})
            self.assertEqual(strip.locator('.request-picture>span:last-child').evaluate_all(clipped), [])
        page.set_viewport_size({'width': 1440, 'height': 900})
        picture, words = page.locator('#stage-viewport').bounding_box(), note.bounding_box()
        self.assertLessEqual(picture['y'] + picture['height'], words['y'] + 1)
        self.assertGreater(note.evaluate('node => node.scrollHeight'), note.evaluate('node => node.clientHeight'))
        self.assertEqual(page.locator('#inspector').bounding_box(), answer)

        # The image studio steps through the pictures with its own arrows.
        page.locator('#stage-overlay [data-action=large]').click()
        says(studio, 2, descriptions[1])
        page.keyboard.press('ArrowRight')
        expect(studio.locator('b')).not_to_have_text('그림 2 / 3')
        page.keyboard.press('ArrowLeft')
        says(studio, 2, descriptions[1])
        page.locator('#studio-close').click()

        # A comparison says it for both of its pictures.
        compare = page.locator('#stage-tools .image-compare-control>button').first
        compare.click()
        strip.locator('.request-picture').nth(2).click()
        compare.click()
        first, second = page.locator('#compare-note-0'), page.locator('#compare-note-1')
        says(first, 2, descriptions[1])
        says(second, 3, descriptions[2])
        page.locator('#compare-swap').click()
        says(first, 3, descriptions[2])
        page.locator('#image-a').select_option(paths[0])
        says(first, 1, descriptions[0])
        self.assertEqual(self.errors, [])

    def test_picture_links_and_inbox_keep_unsaved_form_text(self):
        from playwright.sync_api import expect

        paths = [f'{ALPHA}/Renders/{name}.png' for name in ('Front', 'Side', 'Back')]
        outside = f'{BETA}/Renders/Archive_20261223__Past.png'
        for index, path in enumerate([*paths, outside]):
            fixture(self.root, path, png((80 * index, 128, 240)))
        self.get('/api/assets')
        request = dict(asset_id='Props/Alpha', summary=f'<b>Side.png</b>\n\n「그대로」 [[image:{outside}]]',
                       files=[dict(path=path, caption=f'각도 {index}') for index, path in enumerate(paths, 1)],
                       question='Front.png 확인?', options=[dict(key='A', label='Back.png 유지'),
                                                           dict(key='B', label='수정')])
        self.request('/api/review-inbox', 'POST', dict(items=[request]))
        self.open_preview(paths[0])
        self.page.locator('#review-tab').click()
        form = self.page.locator('#review-panel')
        reason = form.locator('.review-text textarea')
        form.get_by_role('button', name='+ 메모', exact=True).click()
        reason.fill('아직 안 보낸 답')
        summary = form.locator('.review-prose')
        expect(summary.locator('p')).to_have_count(2)
        expect(summary.get_by_role('link', name='그림 2')).to_have_attribute('title', paths[1])
        expect(summary.locator('.review-quote')).to_have_text('「그대로」')
        expect(summary.locator('b')).to_have_count(0)
        form.locator('.round-question').get_by_role('link', name='그림 1').click()
        form.get_by_role('link', name='그림 3').click()
        expect(self.page.locator('#stage-surface img')).to_have_attribute('alt', 'Back.png')
        expect(form.get_by_role('button', name='그림 3 각도 3')).to_have_attribute('aria-pressed', 'true')
        expect(form.get_by_role('checkbox', name='그림 3 유지')).not_to_be_checked()
        external = summary.get_by_role('link', name='Past.png')
        expect(external).to_have_attribute('title', outside)
        external.click()
        preview = self.page.locator('#stage-surface img')
        expect(preview).to_have_attribute('alt', 'Archive_20261223__Past.png')
        self.page.locator('#review-return').click()
        expect(preview).to_have_attribute('alt', 'Back.png')
        expect(reason).to_have_value('아직 안 보낸 답')

        self.page.locator('#pending').click()
        strip = self.page.locator('#review-strip')
        expect(preview).to_have_attribute('alt', 'Front.png')
        expect(self.page.locator('.queue-row[data-asset="Props/Alpha"] .queue-draft')).to_be_visible()
        expect(reason).to_have_value('아직 안 보낸 답')
        summary.get_by_role('link', name='그림 2').click()
        expect(preview).to_have_attribute('alt', 'Side.png')
        expect(strip.get_by_role('button', name='그림 2 각도 2')).to_have_attribute('aria-pressed', 'true')
        # A linked picture of another asset shows here too: the request stays on screen.
        external.click()
        expect(preview).to_have_attribute('alt', 'Archive_20261223__Past.png')
        expect(self.page.locator('#review-return')).to_be_hidden()
        expect(reason).to_have_value('아직 안 보낸 답')
        self.assertEqual(self.errors, [])

    def test_a_finished_review_offers_a_new_one_which_shows_at_once_as_not_sent(self):
        from playwright.sync_api import expect

        image = png((60, 90, 120))
        panel, shots = self.page.locator('#review-panel'), Path(gettempdir())

        def answered(name):
            path = f'{ART}/Props/{name}/Review.png'
            fixture(self.root, path, image)
            asset_id = f'Props/{name}'
            self.get('/api/assets')
            self.request('/api/review-inbox', 'POST', dict(items=[dict(asset_id=asset_id, file=path, summary='확인')]))
            self.post_review(dict(asset_id=asset_id, status='approved', notes='first answer'))
            delivery, _ = self.request('/api/ai/send', 'POST', dict(status='inbox_reviewed', dry_run=True))
            self.request('/api/ai/send', 'POST', dict(mark_sent=True, review_versions=delivery['review_versions']))
            return asset_id, path

        def show(path):
            self.page.goto('about:blank')
            self.open_preview(path)
            self.page.locator('#review-tab').click()

        def finish(asset_id):
            info = self.get('/api/review', id=asset_id)['round_state']
            self.server.hub.acknowledge_review(asset_id, 1, info['answered_at'], 'handled', '반영했어요')

        asset_id, path = answered('NewRound')
        show(path)
        expect(panel.locator('.round-badge[data-round-state="sent"]')).to_be_visible()
        expect(panel.get_by_role('button', name='답변 고치기')).to_be_visible()
        expect(panel.get_by_role('button', name='새 의견 남기기')).to_be_visible()
        panel.screenshot(path=shots / 'assethub-round-sent.png')

        finish(asset_id)
        show(path)
        expect(panel.locator('.round-badge[data-round-state="handled"]')).to_be_visible()
        expect(panel.get_by_role('button', name='답변 고치기')).to_have_count(0)
        new = panel.get_by_role('button', name='새 의견 남기기')
        expect(new).to_have_class(re.compile(r'\bprimary\b'))
        panel.screenshot(path=shots / 'assethub-round-handled.png')
        new.focus()
        self.page.keyboard.press('Enter')
        opened = panel.locator('.round-badge[data-round-state="open"]')
        expect(opened).to_contain_text('판 2 · 새 의견, 아직 안 보냄')
        notes = panel.locator('textarea[data-choice-field=""]')
        expect(panel.locator('.review-buttons button').first).to_be_focused()
        expect(notes).to_have_value('')
        expect(panel.get_by_role('button', name='리뷰 저장', exact=True)).to_be_visible()

        cancel = panel.get_by_role('button', name='새 의견 취소')
        panel.locator('.review-note-add').click()
        notes.fill('아직')
        expect(cancel).to_be_disabled()
        notes.fill('')
        cancel.click()
        expect(panel.locator('.round-badge[data-round-state="handled"]')).to_contain_text('판 1')
        expect(new).to_be_focused()
        expect(cancel).to_have_count(0)

        # A picture first: it lands in a new round, which the page shows as open and not sent.
        asset_id, path = answered('NewPicture')
        finish(asset_id)
        show(path)
        expect(new).to_be_visible()
        self.page.evaluate("""bytes => {
            const data = new DataTransfer();
            data.items.add(new File([new Uint8Array(bytes)], 'a.png', {type: 'image/png'}));
            document.body.dispatchEvent(new ClipboardEvent('paste', {clipboardData: data, bubbles: true}));
        }""", list(image))
        self.page.locator('#reference-attach').click()
        expect(opened).to_contain_text('새 의견, 아직 안 보냄')
        expect(panel.locator('#review-attachment-strip img')).to_have_count(1)
        expect(notes).to_have_value('#1 ')
        expect(panel.locator('#review-save-status')).not_to_contain_text('저장함')
        panel.screenshot(path=shots / 'assethub-round-new.png')
        history = self.get('/api/review', id=asset_id)['history']
        self.assertEqual([entry['notes'] for entry in history if entry.get('kind') == 'round'], ['first answer'])
        self.assertEqual(self.errors, [])

    def test_delivered_round_keeps_answer_form_visible_but_inert(self):
        from playwright.sync_api import expect

        path = f'{ART}/Props/LockedRound/Review.png'
        image = png((80, 90, 100))
        fixture(self.root, path, image)
        asset_id = 'Props/LockedRound'
        self.get('/api/assets')
        self.request('/api/review-inbox', 'POST', dict(items=[dict(
            asset_id=asset_id, file=path, summary='모서리 확인', question='어느 쪽이 좋나요?',
            options=[dict(key='A', label='둥근 모서리'), dict(key='B', label='각진 모서리')], recommended=['A'])]))
        upload = '/api/save-markup?' + urlencode(dict(asset_id=asset_id, kind='image_markup'))
        attachment, _ = self.request(upload, 'POST', image, {'Content-Type': 'image/png'}, expected=201)
        self.post_review(dict(asset_id=asset_id, status='approved', picked=['A'],
                     reason='사진 #1을 참고하세요.', option_notes={'A': '입구 오른쪽'}, notes='예전 메모',
                     base_updated_at=attachment['review']['updated_at']))
        delivery, _ = self.request('/api/ai/send', 'POST', dict(status='inbox_reviewed', dry_run=True))
        self.request('/api/ai/send', 'POST', dict(mark_sent=True, review_versions=delivery['review_versions']))
        self.open_preview(path)
        self.page.locator('#review-tab').click()
        inspector = self.page.locator('#review-panel')
        self.page.locator('#pending').click()
        expect(self.page.locator('#review-empty')).to_have_text('검토하거나 전달할 항목이 없어요.')
        expect(self.page.locator('#inbox-cards .queue-row')).to_have_count(0)
        self.page.get_by_role('tab', name='전달함').click()
        expect(self.page.locator('#pending-cards .queue-row')).to_contain_text('‘둥근 모서리’로 정함')
        delivered = self.page.locator('#review-sent')
        expect(delivered.get_by_text('둥근 모서리 (선택)', exact=False)).to_contain_text('입구 오른쪽')
        expect(delivered.get_by_role('img', name='AI 추천')).to_be_visible()
        expect(delivered.get_by_role('textbox')).to_have_count(0)

        def verify_locked(host, state):
            expect(host.locator(f'.round-badge[data-round-state="{state}"]')).to_have_css('filter', 'none')
            form = host.locator('.round-locked[inert]')
            expect(form).to_have_css('filter', 'grayscale(1)')
            expect(form.get_by_text('입구 오른쪽', exact=True)).to_be_visible()
            expect(form.locator('textarea[data-choice-field=""]')).to_have_value('예전 메모')
            expect(form.locator('input[type=checkbox]').first).to_be_checked()
            reason = form.locator('textarea[data-choice-field=":reason"]')
            expect(reason).to_have_value('사진 #1을 참고하세요.')
            self.assertFalse(reason.evaluate('(input) => { input.focus(); return input === document.activeElement; }'))
            expect(form.locator(f'img[src*="{Path(attachment["attachment"]["path"]).name}"]').first).to_be_visible()
            expect(host.get_by_role('button', name='리뷰 저장', exact=True)).to_have_count(0)

        self.page.locator('#pending-close').click()
        verify_locked(inspector, 'sent')
        expect(self.page.locator('.file-tile .round-badge.round-locked').first).to_be_visible()
        inspector.get_by_role('button', name='답변 고치기').click()
        expect(inspector.locator('.round-badge[data-round-state=corrected]')).to_be_visible()
        expect(inspector.locator('.round-locked[inert]')).to_have_count(0)
        expect(inspector.locator('textarea[data-choice-field=""]')).to_be_focused()
        self.assertEqual(self.get('/api/review', id=asset_id)['round_state']['state'], 'sent')

    def test_review_choices_and_recommendations_save_as_shown(self):
        from playwright.sync_api import expect

        self.keep_reasons()
        path = f'{ART}/Props/Recommendation/Review.png'
        fixture(self.root, path, png((80, 90, 100)))
        asset_id = 'Props/Recommendation'
        self.get('/api/assets')
        self.request('/api/review-inbox', 'POST', dict(items=[dict(
            asset_id=asset_id, summary='두 실루엣을 비교해 주세요.', file=path, question='어느 쪽이 좋은가요?',
            options=[dict(key='A', label='둥근 모서리'), dict(key='B', label='넓은 바닥')], recommended=['A', 'B'])]))
        self.open_preview(path)
        self.page.locator('#review-tab').click()
        inspector = self.page.locator('#review-panel')
        expect(inspector.get_by_role('heading', name='AI 요청')).to_be_visible()
        expect(inspector.get_by_text('두 실루엣을 비교해 주세요.')).to_be_visible()
        expect(inspector.get_by_role('checkbox', name='둥근 모서리')).to_be_checked()
        expect(inspector.get_by_role('checkbox', name='넓은 바닥')).to_be_checked()
        expect(inspector.get_by_role('img', name='AI 추천')).to_have_count(2)
        expect(inspector.locator('textarea:visible:enabled')).to_have_count(1)
        expect(inspector.get_by_role('textbox', name='기타 내용')).to_be_disabled()
        expect(inspector.locator('.review-note-preview')).to_have_text(['+ 메모 수정'] * 2)
        expect(inspector.get_by_role('button', name='기타 메모 수정')).to_have_count(0)
        inspector.get_by_role('checkbox', name='기타', exact=True).check()
        expect(inspector.get_by_role('textbox', name='기타 내용')).to_be_focused()
        inspector.get_by_role('checkbox', name='기타', exact=True).uncheck()

        inspector.get_by_role('checkbox', name='넓은 바닥').uncheck()
        toggle = inspector.get_by_role('button', name='넓은 바닥 메모 수정')
        memo = inspector.get_by_role('textbox', name='넓은 바닥 메모', include_hidden=True)
        expect(memo).to_be_hidden()
        toggle.click()
        expect(memo).to_be_focused()
        long_line = '바닥이 너무 넓어 보여서 다른 실루엣을 골랐어요. 아래 모서리를 조금 줄이면 더 좋아요.'
        memo.fill(long_line)
        memo.press('End')
        memo.press('Shift+Enter')
        memo.press_sequentially('둘째 줄')
        expect(memo).to_have_value(long_line + '\n둘째 줄')
        memo.press('Enter')
        expect(memo).to_be_hidden()
        expect(toggle.locator('.review-note-preview')).to_have_text('+ ' + long_line[:38].rstrip() + '...')
        expect(self.page.locator('#review-save-status')).to_have_text('저장 안 됨')
        self.assertNotIn('choice', self.get('/api/review', id=asset_id))
        toggle.click()
        expect(memo).to_have_value(long_line + '\n둘째 줄')
        memo.press('Escape')
        expect(memo).to_be_hidden()
        toggle.click()
        inspector.get_by_role('textbox', name='이유', exact=True).click()
        expect(memo).to_be_hidden()

        inspector.get_by_role('button', name='리뷰 저장', exact=True).click()
        expect(self.page.locator('#review-save-status')).to_contain_text('저장됨')
        saved = self.get('/api/review', id=asset_id)
        answer = saved['choice']
        # A remark on the option he did not choose asks for nothing.
        self.assertEqual((saved['status'], answer['picked']), ('approved', ['A']))
        self.assertEqual(answer['option_notes'], {'B': long_line + '\n둘째 줄'})

        self.page.reload()
        self.page.locator('#pending').click()
        expect(inspector.get_by_role('checkbox', name='둥근 모서리')).to_be_checked()
        expect(inspector.get_by_role('checkbox', name='넓은 바닥')).not_to_be_checked()
        expect(memo).to_be_hidden()
        expect(toggle.locator('.review-note-preview')).to_have_text('+ ' + long_line[:38].rstrip() + '...')
        toggle.click()
        expect(memo).to_have_value(long_line + '\n둘째 줄')
        memo.press('Escape')
        expect(memo).to_be_hidden()
        expect(self.page.locator('#review-list')).to_be_visible()

        inspector.get_by_role('checkbox', name='기타', exact=True).check()
        inspector.get_by_role('textbox', name='기타 내용').fill('중간 높이')
        inspector.get_by_role('button', name='리뷰 저장', exact=True).click()
        expect(self.page.locator('#pending-feedback')).to_have_text('리뷰를 저장했습니다. 기다리던 요청에 모두 답했어요.')
        answer['other'] = '중간 높이'
        saved = self.get('/api/review', id=asset_id)
        self.assertEqual((saved['status'], saved['choice']), ('changes', answer))

    def until_held(self, held):
        """Wait for a request that a route keeps back."""
        end = time.monotonic() + 20
        while not held:
            self.assertLess(time.monotonic(), end, 'The page never asked')
            self.page.wait_for_timeout(50)

    def queue_pictures(self, *names, **request):
        """One asset with one picture and a waiting request for each name."""
        paths = [f'{ART}/Props/{name}/Review.png' for name in names]
        for index, path in enumerate(paths):
            fixture(self.root, path, png((80, 40 * index, 100), dimensions=(400, 300)))
        self.get('/api/assets', refresh=1)
        self.request('/api/review-inbox', 'POST', dict(items=[
            dict(asset_id=f'Props/{name}', file=path, **request) for name, path in zip(names, paths)]))
        return paths

    def test_a_slow_tern_keeps_the_ai_list_and_comes_back_by_itself(self):
        # BUG: a check past its limit emptied the list and said "Could not check the AI connection" until a manual refresh.
        from playwright.sync_api import expect

        self.queue_pictures('SlowTern')
        tern = FakeTern(tern_fixture(self.root))
        with patch('ai_bridge.tern_executable', return_value='tern'), patch('ai_bridge.tern_run', tern.run), \
                patch('ai_bridge.windows_processes', return_value={}), patch('ai_bridge.CHECK_LIMIT', .5):
            page = self.page
            page.goto(f'http://127.0.0.1:{self.server.server_port}/#inbox')
            target, message = page.locator('#ai-target'), page.locator('#ai-connection-message')
            expect(target).to_have_value('26')
            target.select_option('21')
            tern.delays['ls'] = 60
            page.locator('#ai-refresh').click()
            expect(message).to_contain_text('Tern이 바빠서 아직 답하지 않았어요')
            expect(target).to_have_value('21')
            expect(target).to_be_enabled()
            expect(target.locator('option')).to_have_count(5)
            page.route('**/api/ai/status', lambda route: route.abort())
            expect(message).to_contain_text('허브가 답하지 않았어요', timeout=20_000)
            expect(target).to_have_value('21')
            page.unroute('**/api/ai/status')
            tern.delays.clear()
            expect(message).to_be_hidden(timeout=30_000)
            expect(target).to_have_value('21')
        self.assertTrue(all('ERR_FAILED' in error for error in self.errors), self.errors)

    @unittest.skipUnless(os.name == 'nt', 'Windows process discovery')
    def test_a_session_tern_says_nothing_about_is_listed_and_can_be_chosen(self):
        # BUG: a page that was just opened left out the one session Tern was too slow to tell about, and said nothing.
        from playwright.sync_api import expect

        self.queue_pictures('Silent')
        tern = FakeTern(tern_fixture(self.root), shell20=120, shell22=220)
        tern.delays['process', '20'] = tern.delays['process', '22'] = 60
        processes = {120: (1, 'pwsh'), 121: (120, 'omp'), 220: (1, 'pwsh')}
        with patch('ai_bridge.tern_executable', return_value='tern'), patch('ai_bridge.tern_run', tern.run), \
                patch('ai_bridge.windows_processes', return_value=processes), patch('ai_bridge.CHECK_LIMIT', .5):
            page = self.page
            page.goto(f'http://127.0.0.1:{self.server.server_port}/#inbox')
            target, message = page.locator('#ai-target'), page.locator('#ai-connection-message')
            dot = page.locator('#ai-connection-dot')
            silent, shell = (target.locator(f'option[value="{block_id}"]') for block_id in ('20', '22'))
            expect(target).to_have_value('26')
            expect(silent).to_have_text('pwsh.exe · Work / Lead Agent (확인 중)')
            expect(shell).to_have_text('Shell · Work / Review (확인 중)')
            expect(target.locator('option[value="21"]')).to_have_text('Asset AI · Work / Review')
            expect(message).to_contain_text('Tern이 바빠서 아직 답하지 않았어요')
            target.select_option('20')
            expect(dot).to_have_attribute('data-status', 'unreviewed')
            # Once Tern tells that a block is a plain shell, it is no choice any more. The other one stays chosen.
            tern.delays['process', '22'] = 0
            expect(shell).to_have_count(0, timeout=20_000)
            expect(target).to_have_value('20')
            # A new page cannot know that the same AI still runs in there. It asks instead of taking another one.
            page.reload()
            expect(silent).to_contain_text('(확인 중)')
            expect(target).to_have_value('')
            target.select_option('20')
            # A delivery waits longer than a check does.
            tern.delays['process', '20'] = 1
            page.locator('.review-buttons').get_by_role('button', name='승인', exact=True).click()
            page.get_by_role('button', name='저장하고 바로 전달').click()
            expect(page.locator('#pending-feedback')).to_contain_text('전달했어요')
            self.assertEqual([call[1] for call in tern.calls if call[0] == 'send'], ['20', '20'])
            tern.delays.clear()
            page.locator('#ai-refresh').click()
            expect(silent).to_have_text('omp · Work / Lead Agent (추천)')
            expect(message).to_be_hidden()
            expect(target).to_have_value('20')
            expect(dot).to_have_attribute('data-status', 'approved')
            # A session that was seen before keeps its name and the choice while Tern is silent about it.
            tern.delays['process', '20'] = 60
            page.locator('#ai-refresh').click()
            expect(silent).to_have_text('omp · Work / Lead Agent (확인 중)')
            expect(dot).to_have_attribute('data-status', 'unreviewed')
            expect(target).to_have_value('20')
            tern.delays.clear()
            page.locator('#ai-refresh').click()
            expect(dot).to_have_attribute('data-status', 'approved')
            # From here on the choice is known by what it is, so it is found again after Tern gave it another id.
            tern.document['detached'][0]['shown'] = True
            tern.document['sessions'][0]['tabs'][1]['blocks'][1]['id'] = 30
            tern.shells['shell30'] = 120
            page.reload()
            expect(target.locator('option[value="26"]')).to_contain_text('(추천)')
            expect(target).to_have_value('30')
        self.assertEqual(self.errors, [])

    def test_a_remembered_ai_comes_back_only_when_its_terminal_proves_to_run_it(self):
        # BUG: the terminal had another AI by now, Tern was slow to say so, and the page chose it by its number.
        from playwright.sync_api import expect

        self.queue_pictures('Remembered')
        mine = dict(LOCAL_AI, id='22', label='My AI', tab='Mine', program='omp', recommended=False)
        silent, other = dict(mine, program='pwsh', can_send=False, unknown=True), dict(mine, label='Other AI', program='claude')
        page, target = self.page, self.page.locator('#ai-target')
        send = page.get_by_role('button', name='저장하고 바로 전달')
        with patch.object(AIBridge, 'targets', return_value=('answered', [LOCAL_AI, mine])) as targets:
            page.goto(f'http://127.0.0.1:{self.server.server_port}/#inbox')
            expect(target).to_have_value('21')
            target.select_option('22')
            page.locator('.review-buttons').get_by_role('button', name='승인', exact=True).click()
            for now in (mine, other):
                targets.return_value = 'answered', [LOCAL_AI, silent]
                page.reload()
                expect(target.locator('option[value="22"]')).to_contain_text('(확인 중)')
                expect(target).to_have_value('')
                expect(send).to_be_disabled()
                targets.return_value = 'answered', [LOCAL_AI, now]
                page.locator('#ai-refresh').click()
                if now is mine:
                    expect(target).to_have_value('22')
                    continue
                # Another AI runs there now: neither that one nor the recommended one is taken, also at the next check.
                for _ in range(2):
                    expect(page.locator('#ai-connection-message')).to_contain_text('고른 AI가 더는 없어요')
                    expect(target).to_have_value('')
                    expect(send).to_be_disabled()
                    page.locator('#ai-refresh').click()
                target.select_option('21')
                expect(send).to_be_enabled()
        self.assertEqual(self.errors, [])

    def test_a_chosen_ai_that_moved_is_followed_and_its_old_terminal_is_not(self):
        # BUG: the chosen AI had moved to another terminal, and the page kept the old one while Tern was still checking it.
        from playwright.sync_api import expect

        self.queue_pictures('Moved')
        mine = dict(LOCAL_AI, id='22', label='My AI', tab='Mine', program='omp', recommended=False)
        silent, other = dict(mine, program='pwsh', can_send=False, unknown=True), dict(mine, label='Other AI', program='claude')
        moved, page, target = dict(mine, id='30'), self.page, self.page.locator('#ai-target')
        with patch.object(AIBridge, 'targets', return_value=('answered', [LOCAL_AI, mine])) as targets:
            page.goto(f'http://127.0.0.1:{self.server.server_port}/#inbox')
            expect(target).to_have_value('21')
            target.select_option('22')
            for old in (silent, other):
                targets.return_value = 'answered', [LOCAL_AI, old, moved]
                page.locator('#ai-refresh').click()
                expect(target.locator('option[value="22"]')).to_contain_text('(확인 중)' if old is silent else 'Other AI')
                expect(target).to_have_value('30')
            # The new place is what the page remembers, so it holds while Tern is silent about it.
            targets.return_value = 'answered', [LOCAL_AI, other, dict(silent, id='30')]
            page.locator('#ai-refresh').click()
            expect(target.locator('option[value="30"]')).to_contain_text('(확인 중)')
            expect(target).to_have_value('30')
        self.assertEqual(self.errors, [])

    def test_a_chosen_ai_that_is_ruled_out_is_not_replaced_by_the_recommended_one(self):
        # BUG: the chosen terminal turned out to be a plain shell, and the next press sent the answer to another AI.
        from playwright.sync_api import expect

        self.queue_pictures('Ruled')
        mine = dict(LOCAL_AI, id='22', label='My AI', tab='Mine', program='omp', recommended=False)
        silent, other = dict(mine, program='pwsh', can_send=False, unknown=True), dict(mine, label='Other AI', program='claude')
        page, target, message = self.page, self.page.locator('#ai-target'), self.page.locator('#ai-connection-message')
        send, words = page.get_by_role('button', name='저장하고 바로 전달'), '고른 AI가 더는 없어요'
        with patch.object(AIBridge, 'targets') as targets, sending() as sent:
            # Never identified and then a shell, known and then gone, known and then another AI.
            for chosen, later in ((silent, []), (mine, []), (mine, [other])):
                with self.subTest(chosen=chosen['program'], later=len(later)):
                    targets.return_value = 'answered', [LOCAL_AI, chosen]
                    page.goto('about:blank')
                    page.goto(f'http://127.0.0.1:{self.server.server_port}/#inbox')
                    expect(target.locator('option[value="22"]')).to_have_count(1)
                    target.select_option('22')
                    page.locator('.review-buttons').get_by_role('button', name='승인', exact=True).click()
                    expect(send).to_be_enabled()
                    targets.return_value = 'answered', [LOCAL_AI, *later]
                    for _ in range(2):  # The next check does not fill it in either.
                        page.locator('#ai-refresh').click()
                        expect(message).to_contain_text(words)
                        expect(target).to_have_value('')
                        expect(send).to_be_disabled()
                    target.select_option('21')
                    expect(message).to_be_hidden()
                    expect(send).to_be_enabled()
            sent.assert_not_called()
        self.assertEqual(self.errors, [])

    def test_what_is_wrong_with_the_connection_is_said_also_on_a_short_screen(self):
        from playwright.sync_api import expect

        self.queue_pictures('ShortScreen')
        tern = FakeTern(tern_fixture(self.root))
        with patch('ai_bridge.tern_executable', return_value='tern') as installed, patch('ai_bridge.tern_run', tern.run), \
                patch('ai_bridge.windows_processes', return_value={}), patch('ai_bridge.CHECK_LIMIT', .5):
            context = self.browser.new_context(viewport=dict(width=780, height=360), has_touch=True, is_mobile=True, locale='ko-KR')
            self.addCleanup(context.close)
            page = context.new_page()
            page.goto(f'http://127.0.0.1:{self.server.server_port}/#inbox')
            target, message = page.locator('#ai-target'), page.locator('#ai-connection-message')
            expect(target).to_have_value('26')
            # Tern restarts: the choice stays and is there again by itself.
            tern.failing.add('ls')
            tern.complaint = 'tern ls: no Tern is running (no session daemon on tern.sock: No such file (os error 2)); start Tern'
            page.locator('#ai-refresh').click()
            expect(message).to_contain_text('Tern이 꺼져 있어요')
            expect(message).to_be_visible()
            expect(target).to_have_value('26')
            tern.failing.clear()
            expect(message).to_be_hidden(timeout=20_000)
            tern.document = dict(sessions=[], detached=[])
            page.locator('#ai-refresh').click()
            expect(message).to_contain_text('연결된 AI가 없어요')
            expect(message).to_be_visible()
            installed.return_value = None
            page.locator('#ai-refresh').click()
            expect(message).to_contain_text('Tern이 설치되어 있지')
            expect(message).to_be_visible()

    def test_an_answer_goes_to_the_session_that_was_chosen_at_the_click(self):
        # BUG: a check that came in while the answer was being saved could swap the session it then went to.
        from playwright.sync_api import expect

        self.queue_pictures('Chosen')
        other = dict(LOCAL_AI, id='22', label='Other AI', tab='Other', recommended=False)
        page = self.page
        with patch.object(AIBridge, 'targets', return_value=('answered', [LOCAL_AI, other])) as targets, \
                patch.object(AIBridge, 'confirm', side_effect=HubError(409, msg('the_selected_tern_ai_session_is_disconnected'))) as confirm:
            page.goto(f'http://127.0.0.1:{self.server.server_port}/#inbox')
            target = page.locator('#ai-target')
            expect(target).to_have_value('21')
            target.select_option('22')
            page.locator('.review-buttons').get_by_role('button', name='승인', exact=True).click()
            held = []
            page.route('**/api/review', lambda route: held.append(route))
            with page.expect_request('**/api/review'):
                page.get_by_role('button', name='저장하고 바로 전달').click()
            self.until_held(held)
            targets.return_value = 'answered', [LOCAL_AI]
            page.locator('#ai-refresh').click()
            expect(target).to_have_value('')
            held[0].continue_()
            expect(page.locator('#pending-feedback')).to_contain_text('연결되어 있지 않습니다')
            self.assertEqual(confirm.call_args.args[0], '22')
        self.assertEqual(self.get('/api/review', id='Props/Chosen')['round_state']['state'], 'unsent')

    def test_an_unconfirmed_answer_shows_on_the_button_and_in_the_inbox_and_is_sent_again(self):
        from playwright.sync_api import expect

        self.queue_pictures('Lost', 'Later')
        self.post_review(dict(asset_id='Props/Lost', status='approved'))
        page = self.page
        with ai_sessions(LOCAL_AI), sending() as send:
            self.request('/api/ai/send', 'POST', dict(target_id='21', status='actionable'))
            page.goto(f'http://127.0.0.1:{self.server.server_port}/#delivered')
            row = page.locator('#pending-cards .queue-row')
            expect(row.locator('.queue-receipt')).to_have_text('AI가 아직 확인 안 함')
            expect(page.locator('#review-sent .delivery-receipt')).to_contain_text('전달 대상: Local AI · Work')
            expect(page.locator('#overdue')).to_be_hidden()
            with patch('review_rounds.RECEIPT_LIMIT', timedelta(0)):
                # Time alone makes it late: the open list and the notice follow without a reload.
                expect(row).to_have_attribute('data-overdue', '', timeout=20_000)
                page.get_by_role('tab', name='검토 대기').click()
                expect(page.locator('#overdue')).to_contain_text('확인하지 않은 답변이 1건')
                page.locator('#pending').click()
                expect(page.locator('#pending-badge')).to_have_text('2')
                expect(page.locator('#pending')).to_have_attribute('aria-label', re.compile('AI가 확인하지 않은 답변 1건'))
                page.locator('#pending').click()
                page.get_by_role('button', name='모두 다시 전달').click()
                expect(page.locator('#pending-feedback')).to_have_text('"Local AI"로 답변 1건을 다시 전달했어요!')
                self.assertEqual(send.call_count, 2)
                info = self.get('/api/review', id='Props/Lost')['round_state']
                self.server.hub.acknowledge_review('Props/Lost', info['round'], info['answered_at'], 'handled', '반영했어요')
                expect(page.locator('#overdue')).to_be_hidden(timeout=20_000)
            page.get_by_role('tab', name='전달함').click()
            receipt = page.locator('#review-sent .delivery-receipt:not([data-other])')
            expect(row.locator('.queue-receipt')).to_have_text('처리 끝')
            expect(receipt).to_contain_text('반영했어요')
            # The answer went out twice, and the other time is listed as well.
            expect(page.locator('#review-sent .delivery-receipt[data-other]')).to_contain_text('AI가 아직 확인 안 함')
            # BUG: the open card kept its first word from the AI while its row in the list already had the next one.
            info = self.post_review(dict(asset_id='Props/Later', status='approved'))[0]['round_state']
            self.request('/api/ai/send', 'POST', dict(target_id='21', status='actionable'))
            row = page.locator('#pending-cards .queue-row[data-asset="Props/Later"]')
            row.locator('.queue-open').click(timeout=20_000)
            for state, note, words in (('received', '읽고 있어요', 'AI가 받음'), ('handled', '다 고쳤어요', '처리 끝')):
                expect(receipt).not_to_contain_text(note)
                self.server.hub.acknowledge_review('Props/Later', info['round'], info['answered_at'], state, note)
                expect(row.locator('.queue-receipt')).to_have_text(words, timeout=20_000)
                expect(receipt).to_contain_text(note)
                expect(receipt).to_contain_text(words)
        self.assertEqual(self.errors, [])

    def test_save_and_deliver_sends_only_the_answer_that_was_saved_with_it(self):
        # BUG: the page named only the asset, so an answer another window saved in between went out in its place.
        from playwright.sync_api import expect

        self.queue_pictures('Named')
        page = self.page
        with ai_sessions(LOCAL_AI), sending() as send:
            page.goto(f'http://127.0.0.1:{self.server.server_port}/#inbox')
            page.locator('.review-buttons').get_by_role('button', name='승인', exact=True).click()
            held = []
            page.route('**/api/ai/send', lambda route: held.append(route))
            with page.expect_request('**/api/ai/send'):
                page.get_by_role('button', name='저장하고 바로 전달').click()
            self.until_held(held)
            self.post_review(dict(asset_id='Props/Named', status='changes', notes='Written elsewhere',
                                  base_updated_at=self.get('/api/review', id='Props/Named')['updated_at']))
            held[0].continue_()
            expect(page.locator('#pending-feedback')).to_contain_text('이번에는 보내지 않았어요')
            send.assert_not_called()
        stored = self.get('/api/review', id='Props/Named')
        self.assertEqual((stored['notes'], stored['round_state']['state']), ('Written elsewhere', 'unsent'))
        self.assertEqual(self.errors, [])

    def test_a_lost_answer_or_a_failed_refresh_is_not_called_a_failed_delivery(self):
        # BUG: the refresh after a delivery failed, or its answer got lost, and the page said that it had not been sent.
        from playwright.sync_api import expect

        self.queue_pictures('Said', 'Mute')
        page, feedback = self.page, self.page.locator('#pending-feedback')

        def answer(name):
            page.goto('about:blank')
            page.goto(f'http://127.0.0.1:{self.server.server_port}/#inbox={quote(f"Props/{name}", safe="")}')
            page.locator('.review-buttons').get_by_role('button', name='승인', exact=True).click()

        with ai_sessions(LOCAL_AI), sending() as send:
            answer('Said')
            page.route('**/api/folder?*', lambda route: route.abort())
            page.get_by_role('button', name='저장하고 바로 전달').click()
            expect(feedback).to_contain_text('바로 전달했어요')
            expect(feedback).to_have_attribute('data-error', 'false')
            page.unroute('**/api/folder?*')
            answer('Mute')
            # The hub sends it, and the page never hears of that.
            page.route('**/api/ai/send', lambda route: (route.fetch(), route.abort()), times=1)
            held, history = [], page.get_by_role('tab', name='전달함')
            page.route('**/api/review-queue', lambda route: held.append(route))
            page.get_by_role('button', name='저장하고 바로 전달').click()
            expect(feedback).to_contain_text('전달함을 확인해 주세요')
            self.assertEqual(send.call_count, 2)
            # BUG: a press on the tab while the lists were still read anew did nothing and said nothing.
            self.until_held(held)
            expect(history).to_be_disabled()
            for route in held:
                route.continue_()
            page.unroute('**/api/review-queue')
            # The history has it, so nothing invites to a second delivery.
            history.click()
            row = page.locator('#pending-cards .queue-row[data-asset="Props/Mute"]')
            expect(row.locator('.queue-receipt')).to_have_text('AI가 아직 확인 안 함')
        self.assertEqual(self.get('/api/ai/status')['unsent_count'], 0)

    def test_send_all_again_sends_what_the_badge_counted_and_nothing_else(self):
        # BUG: the press sent whatever was late by then, also an answer that had been confirmed or sent again meanwhile.
        from playwright.sync_api import expect

        self.queue_pictures('Seen', 'Gone')
        for name in ('Seen', 'Gone'):
            self.post_review(dict(asset_id=f'Props/{name}', status='approved'))
        page = self.page
        with ai_sessions(LOCAL_AI), sending() as send, patch('review_rounds.RECEIPT_LIMIT', timedelta(0)):
            self.request('/api/ai/send', 'POST', dict(target_id='21', status='actionable'))
            page.goto(f'http://127.0.0.1:{self.server.server_port}/#inbox')
            expect(page.locator('#overdue')).to_contain_text('2건')
            info = self.get('/api/review', id='Props/Gone')['round_state']
            pressed = []

            def confirm_then_send(route):
                # The confirmation comes when the press is on its way, so no read of the page can hear of it before.
                pressed.append(set(route.request.post_data_json['review_versions']))
                if len(pressed) == 1:
                    self.server.hub.acknowledge_review('Props/Gone', info['round'], info['answered_at'], 'handled', '반영했어요')
                route.continue_()

            page.route('**/api/ai/send', confirm_then_send)
            page.get_by_role('button', name='모두 다시 전달').click()
            expect(page.locator('#pending-feedback')).to_contain_text('이번에는 보내지 않았어요')
            self.assertEqual(send.call_count, 1)
            expect(page.locator('#overdue')).to_contain_text('1건', timeout=20_000)
            page.get_by_role('button', name='모두 다시 전달').click()
            expect(page.locator('#pending-feedback')).to_contain_text('1건을 다시 전달했어요')
            # Each press named what the notice counted, and nothing else.
            self.assertEqual(pressed, [{'Props/Seen', 'Props/Gone'}, {'Props/Seen'}])
            self.assertEqual(send.call_count, 2)
            self.assertIn('Props/Seen', send.call_args.args[1])
            self.assertNotIn('Props/Gone', send.call_args.args[1])

    def test_a_delivery_nobody_knows_about_is_shown_as_such_and_waits_for_the_user(self):
        # BUG: it went back to the queue as not sent, and the next delivery could paste it a second time.
        from playwright.sync_api import expect

        self.queue_pictures('Doubt', 'Open')
        page = self.page
        with ai_sessions(LOCAL_AI), sending(OutcomeUnknown(msg('could_not_confirm_tern_delivery_check_the'))) as send:
            page.goto(f'http://127.0.0.1:{self.server.server_port}/#inbox={quote("Props/Doubt", safe="")}')
            page.locator('.review-buttons').get_by_role('button', name='승인', exact=True).click()
            page.get_by_role('button', name='저장하고 바로 전달').click()
            expect(page.locator('#pending-feedback')).to_contain_text('전달함에서 다시 전달을 눌러 주세요')
            expect(page.locator('#overdue')).to_contain_text('1건')
            # It is no longer among those a batch takes along.
            expect(self.queue_row('Doubt')).to_have_count(0)
            page.get_by_role('tab', name='전달함').click()
            row = page.locator('#pending-cards .queue-row')
            receipt = page.locator('#review-sent .delivery-receipt:not([data-other])')
            expect(row.locator('.queue-receipt')).to_have_text('전해졌는지 알 수 없음')
            expect(receipt).to_contain_text('AI 쪽을 먼저 확인해 주세요')
            page.wait_for_timeout(300)
            self.assertEqual(send.call_count, 1)
            # BUG: a press on the mark while the lists were still read anew did nothing and said nothing.
            page.route('**/api/folder?*', lambda route: (time.sleep(1), route.continue_()))
            row.get_by_role('button', name='다시 전달').click()
            expect(page.locator('#pending-feedback')).to_contain_text('전달을 확인하지 못했습니다')
            self.assertEqual(send.call_count, 2)
            row.get_by_role('button', name='전달 완료로 표시').click()
            expect(row.locator('.queue-receipt')).to_have_text('전달 완료로 직접 표시함')
            expect(receipt).to_contain_text('전달 대상: Local AI · Work')
            expect(page.locator('#overdue')).to_be_hidden()
            self.assertEqual(send.call_count, 2)
        self.assertEqual(self.errors, [])

    def queue_row(self, name):
        return self.page.locator(f'#inbox-cards .queue-row[data-asset="Props/{name}"]')

    def test_a_result_is_only_what_was_pressed_when_there_are_no_options(self):
        from playwright.sync_api import expect

        self.keep_reasons()
        path, = self.queue_pictures('Plain')
        self.open_preview(path)
        self.page.locator('#review-tab').click()
        form = self.page.locator('#review-panel')
        buttons, pressed = form.locator('.review-buttons button'), form.locator('.review-buttons [aria-pressed="true"]')
        expect(buttons).to_have_text(['승인', '수정요청', '보류'])
        expect(form.locator('textarea')).to_have_count(1)
        reason = form.get_by_role('textbox', name='이유', exact=True)
        reason.fill('손잡이를 줄여 주세요')
        expect(pressed).to_have_count(0)
        form.locator('#save-review').click()
        expect(form.locator('#review-result')).to_have_text('승인, 수정요청, 보류 중 하나를 골라 주세요.')
        expect(form.locator('[data-missing]')).to_have_count(1)
        expect(buttons.first).to_be_focused()
        self.assertIsNone(self.get('/api/review', id='Props/Plain').get('updated_at'))
        for name in ('승인', '보류', '수정요청', '수정요청'):
            form.locator('.review-buttons').get_by_role('button', name=name).click()
            expect(pressed).to_have_text(name)
            expect(form.locator('[data-missing]')).to_have_count(0)
            reason.fill('')
            reason.fill('손잡이를 줄여 주세요')
            expect(pressed).to_have_text(name)
        form.locator('#save-review').click()
        expect(form.locator('#review-save-status')).to_contain_text('저장됨')
        saved = self.get('/api/review', id='Props/Plain')
        self.assertEqual((saved['status'], saved['choice']['reason']), ('changes', '손잡이를 줄여 주세요'))
        self.assertEqual(self.errors, [])

    def test_an_option_suggests_a_result_until_one_is_pressed(self):
        from playwright.sync_api import expect

        self.keep_reasons()
        path, _ = self.queue_pictures('Choice', 'Own', question='어느 쪽?', options=[
            dict(key='A', label='둥근 쪽'), dict(key='B', label='넓은 쪽')])
        self.request('/api/review-inbox', 'POST', dict(items=[dict(asset_id='Props/Own', options=[
            dict(key='A', label='둥근 쪽'), dict(key='none', label='둘 다 아니다')])]))
        self.open_preview(path)
        self.page.locator('#review-tab').click()
        form = self.page.locator('#review-panel')
        pressed, option = form.locator('.review-buttons [aria-pressed="true"]'), lambda name: form.get_by_role('checkbox', name=name, exact=True)
        reason, press = form.get_by_role('textbox', name='이유', exact=True), form.locator('.review-buttons button')
        labels = form.locator('.review-option > label')
        expect(press).to_have_text(['승인', '수정요청', '보류'])
        expect(labels).to_have_text(['둥근 쪽', '넓은 쪽', '다 별로예요', '기타'])
        expect(pressed).to_have_count(0)
        option('둥근 쪽').check()
        expect(pressed).to_have_text('승인')
        reason.fill('모서리만 조금 더 고쳐 주세요')
        expect(pressed).to_have_text('승인')
        option('다 별로예요').check()
        expect(option('둥근 쪽')).not_to_be_checked()
        expect(pressed).to_have_text('수정요청')
        option('넓은 쪽').check()
        expect(option('다 별로예요')).not_to_be_checked()
        expect(pressed).to_have_text('승인')
        option('기타').check()
        expect(pressed).to_have_text('수정요청')
        option('기타').uncheck()
        option('넓은 쪽').uncheck()
        expect(pressed).to_have_count(0)
        # A pressed result stays whatever is picked or written, and pressing it again changes nothing.
        for _ in range(2):
            press.filter(has_text='보류').click()
            expect(pressed).to_have_text('보류')
        option('둥근 쪽').check()
        option('다 별로예요').check()
        reason.fill('느낌이 달라요')
        expect(pressed).to_have_text('보류')
        press.filter(has_text='수정요청').click()
        form.locator('#save-review').click()
        expect(form.locator('#review-save-status')).to_contain_text('저장됨')
        saved = self.get('/api/review', id='Props/Choice')
        self.assertEqual((saved['status'], saved['choice']['picked'], saved['choice']['reason']),
                         ('changes', ['none'], '느낌이 달라요'))
        self.page.reload()
        self.page.locator('#pending').click()
        self.queue_row('Choice').locator('.queue-open').click()
        expect(option('다 별로예요')).to_be_checked()
        # A request that brings its own "none of these" does not get a second one.
        self.queue_row('Own').locator('.queue-open').click()
        expect(labels).to_have_text(['둥근 쪽', '둘 다 아니다', '기타'])
        option('둘 다 아니다').check()
        expect(pressed).to_have_text('수정요청')
        self.assertEqual(self.errors, [])

    def test_older_what_to_fix_text_stays_in_the_form_and_is_delivered(self):
        from playwright.sync_api import expect

        self.keep_reasons()
        self.queue_pictures('Older', question='어느 쪽?', options=[dict(key='A', label='둥근 쪽'), dict(key='B', label='넓은 쪽')])
        self.post_review(dict(asset_id='Props/Older', status='changes', picked=['A'], notes='예전에 적은 고칠 점',
                     reason='예전 까닭', base_updated_at=self.get('/api/review', id='Props/Older').get('updated_at')))
        self.page.goto(f'http://127.0.0.1:{self.server.server_port}/#inbox=Props%2FOlder')
        form = self.page.locator('#review-panel')
        fix, reason = (form.get_by_role('textbox', name=name, exact=True) for name in ('고칠 점', '이유'))
        expect(fix).to_have_value('예전에 적은 고칠 점')
        reason.fill('새 까닭')
        form.locator('#save-review').click()
        expect(form.locator('#review-save-status')).to_contain_text('저장됨')
        saved = self.get('/api/review', id='Props/Older')
        self.assertEqual((saved['status'], saved['notes'], saved['choice']['reason']), ('changes', '예전에 적은 고칠 점', '새 까닭'))
        prompt = self.request('/api/ai/send', 'POST', dict(status='inbox_reviewed', dry_run=True))[0]['prompt']
        self.assertIn('고칠 점: 예전에 적은 고칠 점', prompt)
        self.assertIn('이유: 새 까닭', prompt)
        self.assertEqual(self.errors, [])

    def test_the_review_button_says_where_it_goes_and_keeps_its_place(self):
        from playwright.sync_api import expect

        self.queue_pictures('Button')
        page = self.page
        for lang, asks, back, open_text, back_text in (
                ('ko', '리뷰', '에셋', '리뷰 요청 보기', '에셋으로 돌아가기'),
                ('en', 'Reviews', 'Assets', 'Open review requests', 'Back to assets')):
            page.goto(f'http://127.0.0.1:{self.server.server_port}/')
            page.locator('#hub-settings').click()
            page.locator('#language-select').select_option(lang)
            page.keyboard.press('Escape')
            button, badge = page.locator('#pending:enabled'), page.locator('#pending-badge')
            expect(button).to_have_accessible_name(re.compile(f'^{open_text} \\('))
            expect(button).to_have_attribute('title', open_text)
            self.assertEqual(button.inner_text().strip(), asks)
            expect(badge).to_have_text('1')
            box = button.bounding_box()
            # As wide as the longer of the two short words and no more.
            face = max(node.bounding_box()['width'] for node in button.locator('>span').all())
            self.assertLessEqual(box['width'] - face, 21)
            button.click()
            expect(button).to_have_accessible_name(back_text)
            self.assertEqual(button.inner_text().strip(), back)
            expect(button).to_have_attribute('title', f'{back_text} (Esc)')
            expect(badge).to_be_hidden()
            self.assertEqual(button.bounding_box(), box)
            button.click()
            expect(page.locator('#review-list')).to_be_hidden()
            expect(badge).to_be_visible()
        self.assertEqual(self.errors, [])

    def test_the_form_asks_for_a_reason_only_while_the_preference_log_is_on(self):
        from playwright.sync_api import expect

        self.assertFalse(self.get('/api/settings/taste')['enabled'])  # What a new install starts with.
        self.queue_pictures('Fold', question='어느 쪽?', options=[dict(key='A', label='둥근 쪽'), dict(key='B', label='넓은 쪽')])
        page = self.page
        page.goto(f'http://127.0.0.1:{self.server.server_port}/#inbox=Props%2FFold')
        form = page.locator('#review-panel')
        press = lambda name: form.locator('.review-buttons').get_by_role('button', name=name, exact=True).click()
        reason, fix, memo = (form.get_by_role('textbox', name=name, exact=True) for name in ('이유', '고칠 점', '메모'))
        add = form.get_by_role('button', name='+ 메모', exact=True)
        for label in ('다 별로예요', '기타'):
            expect(add).to_be_visible()
            expect(fix).to_be_hidden()
            form.get_by_label(label, exact=True).check()
            expect(fix).to_be_visible()
            expect(add).to_be_hidden()
            form.get_by_label(label, exact=True).uncheck()
        for name in ('수정요청', '보류'):
            press(name)
            expect(fix).to_have_attribute('placeholder', '무엇을 바꾸면 되는지 적어 주세요')
            press('승인')
            expect(add).to_be_visible()
        expect(form).not_to_contain_text('이유')
        expect(reason).to_have_count(0)
        add.click()
        expect(memo).to_be_focused()
        memo.fill('손잡이를 굵게')
        press('수정요청')
        expect(fix).to_have_value('손잡이를 굵게')
        press('승인')
        expect(memo).to_have_value('손잡이를 굵게')
        # Switched on somewhere else, then off again in this window: the open form follows and loses no word.
        self.keep_reasons()
        expect(reason).to_be_visible(timeout=12_000)
        expect(memo).to_have_value('손잡이를 굵게')
        expect(add).to_have_count(0)
        reason.fill('잡기 편해요')
        page.locator('#hub-settings').click()
        expect(page.locator('#taste-enabled')).to_be_checked()
        page.locator('#taste-enabled').uncheck()
        expect(form.get_by_role('button', name='메모 사진 첨부')).to_have_count(1)
        expect(memo).to_have_value('손잡이를 굵게')
        expect(reason).to_have_value('잡기 편해요')
        page.keyboard.press('Escape')
        reason.fill('')
        form.locator('#save-review').click()
        expect(form.locator('#review-save-status')).to_contain_text('저장됨')
        expect(reason).to_have_count(0)
        prompt = lambda: self.request('/api/ai/send', 'POST', dict(status='inbox_reviewed', dry_run=True))[0]['prompt']
        self.assertIn('   메모: 손잡이를 굵게', prompt())
        press('수정요청')
        form.locator('#save-review').click()
        expect(form.locator('#review-save-status')).to_contain_text('저장됨')
        self.assertIn('   고칠 점: 손잡이를 굵게', prompt())
        self.assertNotIn('이유:', prompt())
        self.assertEqual(self.errors, [])

    def test_a_press_in_the_answer_form_moves_nothing_around_it(self):
        from playwright.sync_api import expect

        request = dict(question='어느 쪽?', options=[dict(key='A', label='둥근 쪽'), dict(key='B', label='넓은 쪽')])
        page, form = self.page, self.page.locator('#review-panel')
        for reasons in (False, True):
            self.keep_reasons(reasons)
            for width in (1280, 480):
                for lang in ('ko', 'en'):
                    with self.subTest(reasons=reasons, width=width, lang=lang):
                        page.set_viewport_size(dict(width=width, height=900))
                        page.goto('about:blank')
                        self.queue_pictures('Still', **request)  # A new request: the last pass left an unsaved answer.
                        page.goto(f'http://127.0.0.1:{self.server.server_port}/?lang={lang}#inbox=Props%2FStill')
                        expect(form.locator('.review-buttons')).to_be_visible()
                        where = lambda: self.tops('.round-form', '.review-buttons, .review-option, .review-option *, .review-choice>*, '
                                                  '.review-text textarea, .review-extra')
                        before = where()
                        form.locator('#save-review').click()
                        expect(form.locator('#review-result')).not_to_be_empty()
                        self.assertEqual(where(), before, 'no result yet')
                        for index in range(form.locator('.review-choice input[type=checkbox]').count()):
                            for _ in range(2):
                                form.locator('.review-choice input[type=checkbox]').nth(index).click()
                                self.assertEqual(where(), before, f'checkbox {index}')
                        for status in ('approved', 'changes', 'hold', 'approved'):
                            form.locator(f'button[data-status={status}]').click()
                            self.assertEqual(where(), before, status)
                        # An open note on an option stays open while something else is pressed.
                        form.locator('.review-note-link').first.click()
                        opened = where()
                        form.locator('.review-choice input[type=checkbox]').nth(1).click()
                        form.locator('button[data-status=changes]').click()
                        self.assertEqual(where(), opened, 'open note')
        self.assertEqual(self.errors, [])

    def test_choice_and_reason_are_delivered_and_leave_the_list_in_every_window(self):
        # BUG: an answer saved while no result was pressed was stored unreviewed: "Save and deliver" sent nothing.
        from playwright.sync_api import expect

        self.keep_reasons()
        self.queue_pictures('Answered', 'Later', question='어느 쪽?', options=[
            dict(key='A', label='둥근 쪽'), dict(key='B', label='넓은 쪽')])
        with ai_sessions(LOCAL_AI), sending() as send:
            url = f'http://127.0.0.1:{self.server.server_port}/#inbox=Props%2FAnswered'
            other = self.browser.new_page(viewport={'width': 1440, 'height': 900}, locale='ko-KR')
            self.addCleanup(other.close)
            for page in (self.page, other):
                page.goto(url)
                expect(page.locator('#inbox-cards .queue-row')).to_have_count(2)
            form = self.page.locator('#review-panel')
            expect(self.page.locator('#ai-target')).to_have_value('21')
            form.get_by_role('checkbox', name='둥근 쪽').check()
            form.get_by_role('textbox', name='이유').fill('손에 잘 잡혀요')
            form.get_by_role('button', name='저장하고 바로 전달').click()
            expect(self.page.locator('#pending-badge')).to_have_text('1')
            for page in (self.page, other):
                page.evaluate("dispatchEvent(new Event('focus'))")
                expect(page.locator('#inbox-cards .queue-row')).to_have_count(1, timeout=20_000)
                expect(page.locator('#inbox-cards .queue-row')).to_have_attribute('data-asset', 'Props/Later')
                expect(page.locator('#review-strip strong')).to_have_text('Later')
            send.assert_called_once()
            self.assertIn('손에 잘 잡혀요', send.call_args.args[1])
        saved = self.get('/api/review', id='Props/Answered')
        self.assertEqual((saved['status'], saved['round_state']['state']), ('approved', 'sent'))
        self.assertEqual(self.errors, [])

    def test_saving_goes_on_to_the_next_request_and_says_when_none_is_left(self):
        from playwright.sync_api import expect

        self.queue_pictures('First', 'Second', 'Third')
        page = self.page
        page.goto(f'http://127.0.0.1:{self.server.server_port}/#inbox=Props%2FSecond')
        # BUG: while the next file was read, a press still went to the answer of the request before.
        page.evaluate("""() => {
            const read = window.fetch;
            window.fetch = async (url, options) => {
                if (String(url).includes('/api/review-picture')) await new Promise(done => setTimeout(done, 400));
                return read(url, options);
            };
        }""")
        form, title = page.locator('#review-panel'), page.locator('#review-strip strong')
        onward = page.locator('#review-next')
        for name, after in (('Second', 'Third'), ('Third', 'First'), ('First', None)):
            expect(title).to_have_text(name)
            expect(self.queue_row(name).locator('.queue-open')).to_have_attribute('aria-pressed', 'true')
            expect(onward).to_be_hidden()
            form.locator('.review-buttons').get_by_role('button', name='승인').click()
            form.locator('#save-review').click()
            # The saved request stays on show, so its saved state is seen; Enter goes on.
            expect(self.queue_row(name)).to_have_attribute('data-state', 'saved')
            expect(title).to_have_text(name)
            if after:
                expect(onward).to_have_text(f'다음 요청: {after}')
                expect(onward).to_be_focused()
                page.keyboard.press('Enter')
        expect(onward).to_be_hidden()
        expect(page.locator('#pending-feedback')).to_have_text('리뷰를 저장했습니다. 기다리던 요청에 모두 답했어요.')
        expect(page.locator('#inbox-count')).to_have_text('남은 0건 · 저장됨 3건')
        self.assertEqual(self.errors, [])

    def test_saved_and_not_saved_look_different_in_the_list_and_in_the_answer(self):
        from playwright.sync_api import expect

        self.keep_reasons()
        self.queue_pictures('Marked', 'Other', question='어느 쪽?', options=[
            dict(key='A', label='둥근 쪽'), dict(key='B', label='넓은 쪽')])
        page = self.page
        page.goto(f'http://127.0.0.1:{self.server.server_port}/#inbox=Props%2FMarked')
        row, form, pane = self.queue_row('Marked'), page.locator('#review-panel'), page.locator('#inspector-review')
        status, note = form.locator('#review-save-status'), form.get_by_role('textbox', name='이유', exact=True)
        color = lambda node: node.evaluate('node => getComputedStyle(node).backgroundColor')
        plain = color(pane)

        def looks(kind, words):
            expect(row.locator('.queue-draft')).to_be_visible(visible=kind == 'edited')
            expect(row.locator('.queue-state')).to_contain_text(words)
            expect(status).to_contain_text('아직 저장하지 않음' if kind == 'waiting' else words.split(' · ')[0])
            self.assertEqual(color(pane) != plain, kind == 'saved')
            expect(row).to_have_css('background-color', color(pane))
            self.assertEqual(color(self.queue_row('Other')), plain)

        looks('waiting', '새 요청, 답 기다림')
        form.get_by_role('checkbox', name='둥근 쪽').check()
        looks('edited', '저장 안 됨')
        form.get_by_role('checkbox', name='둥근 쪽').uncheck()
        looks('waiting', '새 요청, 답 기다림')
        form.get_by_role('checkbox', name='둥근 쪽').check()
        form.locator('#save-review').click()
        looks('saved', '저장됨 · ‘둥근 쪽’으로 정함')
        note.fill('조금 더 작게')
        looks('edited', '저장 안 됨')
        note.fill('')
        looks('saved', '저장됨 · ‘둥근 쪽’으로 정함')
        note.fill('조금 더 작게')
        form.locator('.review-buttons').get_by_role('button', name='수정요청').click()
        note.press('Control+Enter')
        looks('saved', '저장됨 · ‘둥근 쪽’으로 정하고 고치기')
        page.reload()
        looks('saved', '저장됨 · ‘둥근 쪽’으로 정하고 고치기')

        # BUG: older hubs could store a choice without a result. It reads as not saved, and one save repairs it.
        store = self.root / STORE
        reviews = json.loads(store.read_text(encoding='utf-8'))
        stored = reviews['Props/Marked']
        stored['status'] = 'unreviewed'
        stored.pop('answered_at', None)
        stored['review_request'].pop('reviewed_at', None)
        store.write_text(json.dumps(reviews, ensure_ascii=False), encoding='utf-8')
        page.reload()
        looks('edited', '저장 안 됨')
        expect(form.locator('.review-buttons [aria-pressed="true"]')).to_have_text('승인')
        form.locator('#save-review').click()
        looks('saved', '저장됨 · ‘둥근 쪽’으로 정함')
        self.assertEqual(self.errors, [])

    def test_leaving_the_review_returns_to_the_same_place(self):
        from playwright.sync_api import expect

        self.queue_pictures('Queued')
        folder = f'{ALPHA}/Many'
        for index in range(60):
            fixture(self.root, f'{folder}/Shot_{index:02}.png', png((index * 4, 90, 100), dimensions=(400, 300)))
        page, workspace, grid = self.page, self.page.locator('#workspace'), self.page.locator('#grid')
        self.open_preview(f'{folder}/Shot_50.png')
        preview = page.locator('#stage-surface img')
        expect(preview).to_have_attribute('alt', 'Shot_50.png')
        left = page.get_by_role('separator', name='폴더 패널 너비')
        width = lambda: page.locator('#inspector').bounding_box()['width']
        left.press('ArrowRight')
        library, inspector = page.locator('#library-panel').bounding_box()['width'], width()
        zoom = page.locator('#stage-surface').bounding_box()
        page.mouse.move(zoom['x'] + 60, zoom['y'] + 60)
        page.mouse.wheel(0, -300)
        grid.evaluate('node => { node.scrollTop = 300; }')
        looked = preview.evaluate('node => node.getAttribute("style")')
        address = page.url

        for leave in (lambda: page.keyboard.press('Escape'), page.locator('#pending').click, page.locator('#pending-close').click):
            page.locator('#pending').click()
            expect(preview).to_have_attribute('alt', 'Review.png')
            expect(page).to_have_url(re.compile(r'#inbox=Props%2FQueued$'))
            expect(page.locator('#library-panel')).to_be_hidden()
            left.press('ArrowRight')
            page.locator('.review-note-add').click()
            page.keyboard.press('Escape')
            expect(workspace).to_have_attribute('data-mode', 'review')
            leave()
            expect(preview).to_have_attribute('alt', 'Shot_50.png')
            expect(page).to_have_url(address)
            expect(page.locator('#info-tab')).to_have_attribute('aria-pressed', 'true')
            self.assertEqual((page.locator('#library-panel').bounding_box()['width'], width()), (library, inspector))
            self.assertEqual(grid.evaluate('node => node.scrollTop'), 300)
            page.wait_for_function('style => document.querySelector("#stage-surface img").getAttribute("style") === style', arg=looked)

        # Each mode keeps its own widths, and a file picked behind the review ends it.
        page.locator('#pending').click()
        expect(preview).to_have_attribute('alt', 'Review.png')
        self.assertNotEqual(page.locator('#review-list').bounding_box()['width'], library)
        page.get_by_role('button', name='Queued', exact=True).click()
        expect(page.locator('#library-panel')).to_be_visible()
        expect(page.locator('#breadcrumb')).to_contain_text('Queued')
        self.assertEqual(self.errors, [])

    def test_unsaved_answers_survive_switching_leaving_and_a_reload(self):
        from playwright.sync_api import expect

        self.keep_reasons()
        self.queue_pictures('One', 'Two', question='어느 쪽?', options=[
            dict(key='A', label='둥근 쪽'), dict(key='B', label='넓은 쪽')])
        page = self.page
        page.goto(f'http://127.0.0.1:{self.server.server_port}/#inbox=Props%2FOne')
        form = page.locator('#review-panel')
        fix = form.get_by_role('textbox', name='이유', exact=True)
        form.get_by_role('checkbox', name='넓은 쪽').check()
        fix.fill('색을 맞춰 주세요')
        form.locator('.review-buttons').get_by_role('button', name='수정요청').click()

        def kept(name):
            expect(page.locator('#review-strip strong')).to_have_text(name)
            expect(form.get_by_role('checkbox', name='넓은 쪽')).to_be_checked(checked=name == 'One')
            expect(fix).to_have_value('색을 맞춰 주세요' if name == 'One' else '')
            expect(self.queue_row('One').locator('.queue-draft')).to_be_visible()
            expect(self.queue_row('Two').locator('.queue-draft')).to_be_hidden()

        kept('One')
        for name in ('Two', 'One'):
            self.queue_row(name).locator('.queue-open').click()
            kept(name)
        page.locator('#pending-close').click()
        expect(page.locator('#review-list')).to_be_hidden()
        page.locator('#pending').click()
        self.queue_row('One').locator('.queue-open').click()
        kept('One')
        page.reload()
        kept('One')
        expect(form.locator('.review-buttons [aria-pressed="true"]')).to_have_text('수정요청')
        form.locator('#save-review').click()
        expect(self.queue_row('One').locator('.queue-draft')).to_be_hidden()
        page.reload()
        expect(self.queue_row('One')).to_have_attribute('data-state', 'saved')
        saved = self.get('/api/review', id='Props/One')
        self.assertEqual((saved['status'], saved['choice']['reason'], saved['choice']['picked']), ('changes', '색을 맞춰 주세요', ['B']))
        self.assertEqual(self.errors, [])

    def ask(self, *questions, pane='21', **fields):
        """Questions of an AI in a Tern pane that is still open, and the page that shows the first one."""
        self.tern, self.given = omp_sessions(self)
        # Asked in one call they are a group, so without a group title each one is asked by itself.
        for asked in [questions] if fields else [[one] for one in questions]:
            self.server.hub.ask_questions(list(asked), requester_id=pane, **fields)
        return self.open_question(questions[0]['id'])

    def open_question(self, name, page=None):
        page = page or self.page
        page.goto(f'http://127.0.0.1:{self.server.server_port}/?of=questions#inbox=question%3A{name}')
        return page.locator('#question-panel')

    def record(self, name):
        return self.get('/api/review', id=f'question:{name}')

    def drafts(self, name):
        return [draft['answer']['notes'] for draft in self.record(name).get('drafts', [])]

    def answers(self):
        """Every delivery with its block and the questions it answers."""
        return [(pane, re.findall(r'질문 이름: question:(\S+)', text)) for pane, text in self.given]

    def delivered(self, name):
        self.until(lambda: self.record(name)['round_state']['state'] == 'sent')

    def until(self, condition):
        end = time.monotonic() + 15
        while not condition():
            self.assertLess(time.monotonic(), end)
            self.page.wait_for_timeout(50)

    def test_tags_in_a_question_are_shown_as_they_were_written(self):
        from playwright.sync_api import expect

        tag = '<img src=x onerror=alert(1)>'
        picture = f'{ART}/Props/Asked/Look.png'
        fixture(self.root, picture, png((10, 20, 30)))
        self.get('/api/assets', refresh=1)
        form = self.ask(question('tags', category='<b>차고</b>', question=f'<b>몇 단계?</b> {tag[:20]}', summary=f'첫 줄 {tag}\n<i>둘째 줄</i>', options=[
            dict(key='A', label=f'<u>하나</u> {tag}', good=f'좋음 {tag}', bad='<s>나쁨</s>'), dict(key='B', label='<b>둘</b>')],
            files=[dict(path=picture, caption='<b>그림</b>', description=f'설명 {tag}')],
            cases=[dict(game='<b>어느 게임</b>', does=f'함 {tag}', fails='<i>안 됨</i>', url='https://example.com/a?b=<c>'),
                   dict(game='다른 게임', does='함', fails='안 됨', url='https://example.org/')]))
        expect(form.locator('.question-title')).to_have_text(f'<b>몇 단계?</b> {tag[:20]}')
        for text in ('<b>차고</b>', f'첫 줄 {tag}', '<i>둘째 줄</i>', f'<u>하나</u> {tag}', f'좋음 {tag}', '<s>나쁨</s>', '<b>둘</b>', '<b>그림</b>',
                     f'설명 {tag}', '<b>어느 게임</b>', f'함 {tag}', '<i>안 됨</i>'):
            expect(form).to_contain_text(text)
        self.assertEqual(form.locator('i,u,s,img[src="x"]').count(), 0)
        # Nothing but the question, its options and the box is open.
        expect(form.locator('details[open]')).to_have_count(0)
        form.get_by_text('다른 게임은 어떻게 했나').click()
        links = form.locator('.question-source')
        expect(links).to_have_text(['출처 보기example.com', '출처 보기example.org'])
        self.assertEqual(links.first.locator('a').evaluate('node => [node.protocol, node.target, node.relList.contains("noopener")]'),
                         ['https:', '_blank', True])
        form.locator('.question-picture').click()
        expect(self.page.locator('#image-studio')).to_be_visible()
        expect(self.page.locator('#image-studio #markup')).to_be_hidden()
        self.assertEqual(self.errors, [])

    def test_a_question_is_answered_with_its_recommendation_or_none_of_the_options(self):
        from playwright.sync_api import expect

        form = self.ask(question('kept'), question('none'), question('several', multiple=True, recommended=['A']))
        first, second = form.get_by_role('radio', name='한 단계'), form.get_by_role('radio', name='세 단계')
        none, words = form.get_by_role('radio', name='이 중에 없어요'), form.get_by_role('textbox')
        expect(first).to_be_checked()
        expect(form.get_by_role('img', name='AI 추천')).to_have_count(1)
        expect(form).not_to_contain_text('추천')
        expect(self.page.locator('#stage-surface')).to_be_hidden()
        form.get_by_role('button', name='저장하고 바로 전달').click()
        self.delivered('kept')
        self.assertEqual([pane for pane, _ in self.given], ['21'])
        self.assertIn('추천 그대로', self.given[0][1])

        form = self.open_question('none')
        none.check()
        expect(first).not_to_be_checked()
        second.check()
        expect(none).not_to_be_checked()
        none.check()
        words.fill('고치지 않는 쪽이 좋아요')
        form.get_by_role('button', name='답 저장').click()
        self.until(lambda: self.record('none')['round_state']['deliverable'])
        choice = self.record('none')['choice']
        self.assertEqual((choice['picked'], choice['other_checked'], self.record('none')['notes']), ([], True, '고치지 않는 쪽이 좋아요'))
        self.assertEqual(len(self.given), 1)
        # The saved answer stays on show and can still be sent.
        expect(self.page.locator('#inbox-cards [data-asset="question:none"]')).to_have_attribute('data-state', 'saved')
        form.get_by_role('button', name='저장하고 바로 전달').click()
        self.delivered('none')

        form = self.open_question('several')
        form.get_by_role('checkbox', name='세 단계').check()
        expect(form.get_by_role('checkbox', name='한 단계')).to_be_checked()
        form.get_by_role('checkbox', name='이 중에 없어요').check()
        expect(form.get_by_role('checkbox', checked=True)).to_have_count(1)
        for name in ('한 단계', '세 단계'):
            form.get_by_role('checkbox', name=name).check()
        form.get_by_role('button', name='저장하고 바로 전달').click()
        self.delivered('several')
        self.assertEqual(self.record('several')['choice']['picked'], ['A', 'B'])
        self.assertEqual(self.errors, [])

    def test_pictures_join_an_answer_in_words_by_picker_drop_paste_and_sketch(self):
        from playwright.sync_api import expect

        picture = dict(name='a.png', mimeType='image/png', buffer=png((10, 20, 30)))
        form = self.ask(question('first'), question('second'), question('third', multiple=True, recommended=['A']), group_title='묶음')
        page = self.page
        first, second, third = (form.locator('.question-row').nth(index) for index in range(3))
        fields = {row: row.locator('.question-words textarea') for row in (first, second, third)}
        chips = {row: row.locator('.question-attachments>.attachment-chips img') for row in (first, second, third)}

        def bring(target, kind):
            target.evaluate("""(node, [bytes, kind]) => {
                const data = new DataTransfer();
                data.items.add(new File([new Uint8Array(bytes)], 'b.png', {type: 'image/png'}));
                node.dispatchEvent(kind === 'drop' ? new DragEvent('drop', {dataTransfer: data, bubbles: true, cancelable: true}) :
                    new ClipboardEvent('paste', {clipboardData: data, bubbles: true, cancelable: true}));
            }""", [list(png((40, 50, 60))), kind])

        def choose(row, button):
            row.locator('.attachment-drop>summary').click()
            with page.expect_file_chooser() as chooser:
                row.locator('.attachment-drop button').nth(button).click()
            chooser.value.set_files(picture)

        def settle():
            # A change of pictures has the form read again; what is typed next belongs in the new one.
            page.wait_for_timeout(700)

        # Words and picks of this and of another question are there before and after.
        second.locator('summary').first.click()
        fields[second].fill('두 번째는 이렇게')
        first.locator('summary').first.click()
        fields[first].fill('손잡이는 ')
        first.get_by_role('radio', name='세 단계').check()
        choose(first, 1)
        page.locator('#reference-attach').click()
        expect(chips[first]).to_have_count(1)
        expect(fields[first]).to_have_value('손잡이는 #1 ')
        bring(fields[first], 'drop')
        expect(chips[first]).to_have_count(2)
        bring(fields[first], 'paste')
        expect(chips[first]).to_have_count(3)
        # Pasted or dropped anywhere else, it asks what it is and goes to the question that is open.
        bring(page.locator('body'), 'paste')
        page.locator('#reference-attach').click()
        expect(chips[first]).to_have_count(4)
        bring(first.locator('.attachment-drop'), 'drop')
        page.locator('#reference-attach').click()
        expect(chips[first]).to_have_count(5)
        expect(fields[first]).to_have_value('손잡이는 #1 #2 #3 #4 #5 ')
        expect(first.get_by_role('radio', name='세 단계')).to_be_checked()
        # Removing one takes its number out of the words and moves the later ones down.
        first.locator('.attachment-remove').nth(1).click()
        expect(chips[first]).to_have_count(4)
        expect(fields[first]).to_have_value('손잡이는 #1 #2 #3 #4 ')
        settle()
        fields[first].fill('손잡이는 ')
        first.locator('.question-attachments>.attachment-chips .attachment-ref').nth(2).click()
        expect(fields[first]).to_have_value('손잡이는 #3 ')
        # Kind and memo, and the large view.
        manage = first.locator('.attachment-manage')
        manage.locator(':scope>summary').click()
        manage.locator('.attachment-edit input').first.fill('이 모양')
        manage.locator('.attachment-edit button').first.click()
        self.until(lambda: self.record('first')['markups'][0]['note'] == '이 모양')
        expect(manage).to_have_attribute('open', '')
        first.locator('.question-attachments>.attachment-chips .attachment-thumb').first.click()
        expect(page.locator('#image-studio')).to_be_visible()
        page.locator('#studio-close').click()
        # A sketch over a picked file.
        choose(first, 0)
        page.locator('#reference-sketch').click()
        expect(page.locator('#studio-resolution')).to_contain_text('px')
        page.locator('#studio-markup').click()
        expect(chips[first]).to_have_count(5)
        page.locator('#studio-close').click()
        expect(fields[first]).to_have_value('손잡이는 #3 #5 ')
        expect(first.get_by_role('radio', name='세 단계')).to_be_checked()
        first.get_by_role('button', name='답 저장').click()
        self.until(lambda: self.record('first')['round_state']['deliverable'])
        self.assertEqual((self.record('first')['notes'], self.record('first')['choice']['picked']), ('손잡이는 #3 #5', ['B']))

        # Saving opened the next one, which still says what was typed.
        expect(fields[second]).to_be_visible()
        expect(fields[second]).to_have_value('두 번째는 이렇게')

        # A picture alone is an answer, and without it the form is empty again.
        third.locator('summary').first.click()
        third.get_by_role('checkbox', name='한 단계').uncheck()
        save = third.get_by_role('button', name='저장하고 바로 전달')

        bring(third.locator('.attachment-drop'), 'drop')
        page.locator('#reference-attach').click()
        expect(chips[third]).to_have_count(1)
        settle()
        fields[third].fill('')
        third.locator('.attachment-remove').click()
        expect(chips[third]).to_have_count(0)
        settle()
        save.click()
        expect(form).to_contain_text('보기를 고르거나, 글로 답하거나, 사진을 붙이세요.')
        self.assertEqual(self.record('third')['round_state']['state'], 'waiting')
        bring(fields[third], 'paste')
        expect(chips[third]).to_have_count(1)
        settle()
        fields[third].fill('')
        save.click()
        self.delivered('third')
        self.assertIn('[#1] 사진:', self.given[-1][1])
        self.assertIn('사진으로 답함', self.given[-1][1])
        # What went out is shown with its picture.
        page.get_by_text('전달함', exact=True).click()
        expect(page.locator('.sent-answer .handoff-thumbs img')).to_have_count(1)
        expect(page.locator('.sent-answer')).to_contain_text('사진 1장')
        self.assertEqual(self.errors, [])

    def test_a_draft_survives_a_reload_a_closed_tab_and_a_new_round(self):
        from playwright.sync_api import expect

        context = self.browser.new_context(locale='ko-KR')
        self.addCleanup(context.close)
        self.page.close()
        self.page = context.new_page()
        form = self.ask(question('kept-text'))
        words = form.get_by_role('textbox')
        words.fill('둘이 붙으면')
        form.get_by_role('radio', name='세 단계').check()
        self.page.reload()
        expect(words).to_have_value('둘이 붙으면')
        expect(form.get_by_role('radio', name='세 단계')).to_be_checked()
        words.fill('둘이 붙으면 더 빨리')
        again = context.new_page()
        self.page.close()
        self.page = again
        form = self.open_question('kept-text')
        words = form.get_by_role('textbox')
        expect(words).to_have_value('둘이 붙으면 더 빨리')
        expect(form.get_by_role('status')).to_have_text('쓰던 글 저장됨')
        expect(self.page.locator('#inbox-cards .queue-draft')).to_be_visible()

        self.server.hub.ask_questions([question('kept-text', question='이제 몇 단계로 할까요?', replaces=1)], requester_id='21')
        self.page.reload()
        expect(form.locator('.question-title')).to_have_text('이제 몇 단계로 할까요?')
        expect(words).to_have_value('')
        expect(form.get_by_role('radio', name='한 단계')).to_be_checked()
        last = form.get_by_role('region', name='지난번에 쓰던 글')
        expect(last).to_contain_text('둘이 붙으면 더 빨리')
        last.get_by_role('button', name='여기에 넣기').click()
        expect(words).to_have_value('둘이 붙으면 더 빨리')
        expect(last).to_have_count(0)

    def test_words_written_while_the_hub_is_away_are_stored_when_it_is_back(self):
        from playwright.sync_api import expect

        form = self.ask(question('away'))
        expect(form).to_be_visible()
        self.page.context.route('**/api/**', lambda route: route.abort())
        form.get_by_role('textbox').fill('끊긴 동안 쓴 글')
        expect(form.get_by_role('status')).to_have_text('이 기기에만 저장됨')
        self.assertEqual(self.drafts('away'), [])
        self.page.context.unroute('**/api/**')
        self.until(lambda: self.drafts('away') == ['끊긴 동안 쓴 글'])
        expect(form.get_by_role('status')).to_have_text('쓰던 글 저장됨')

    def test_two_devices_choose_between_their_drafts(self):
        from playwright.sync_api import expect

        form = self.ask(question('two'))
        expect(form).to_be_visible()
        context = self.browser.new_context(locale='ko-KR')
        self.addCleanup(context.close)
        other = self.open_question('two', context.new_page())
        other.get_by_role('textbox').fill('폰에서 쓴 글')
        self.until(lambda: self.drafts('two'))
        form.get_by_role('textbox').fill('PC에서 쓴 글')
        asked = form.get_by_role('region', name='다른 곳에서 쓰던 글이 있습니다')
        expect(asked).to_contain_text('폰에서 쓴 글')
        self.assertIn('폰에서 쓴 글', self.drafts('two'))
        asked.get_by_role('button', name='지금 이 글 두기').click()
        self.until(lambda: self.drafts('two') == ['PC에서 쓴 글'])
        other.get_by_role('textbox').fill('폰에서 더 쓴 글')
        asked = other.get_by_role('region', name='다른 곳에서 쓰던 글이 있습니다')
        asked.get_by_role('button', name='다른 글로 바꾸기').click()
        expect(other.get_by_role('textbox')).to_have_value('PC에서 쓴 글')
        expect(asked).to_have_count(0)
        self.assertEqual(self.errors, [])

    def test_questions_asked_together_open_one_after_the_other_and_go_out_at_once_when_the_user_says(self):
        from playwright.sync_api import expect

        names = ('clock', 'sign', 'chair')
        form = self.ask(*[question(name, question=f'{name}?') for name in names], group_title='로비의 작은 것 셋')
        expect(self.page.locator('#inbox-cards .queue-row')).to_have_count(1)
        progress, now = form.locator('.question-progress'), form.locator('.question-row[open]')
        for index, name in enumerate(names[:2]):
            expect(progress).to_have_text(f'3개 중 {index}개 답함')
            expect(now.locator('summary>strong')).to_have_text(f'{name}?')
            if name == 'sign':
                now.get_by_role('radio', name='세 단계').check()
            now.get_by_role('button', name='답 저장').click()
        expect(now.locator('summary>strong')).to_have_text('chair?')
        expect(form.locator('.question-row').nth(1).locator('>summary')).to_contain_text('답함: 세 단계')
        self.assertEqual(self.given, [])
        self.page.reload()
        expect(now.locator('summary>strong')).to_have_text('chair?')
        now.get_by_role('button', name='답 저장').click()
        expect(progress).to_have_text('3개 중 3개 답함')
        self.assertEqual(self.given, [])
        form.get_by_role('button', name='저장한 답 3개 전달').click()
        self.delivered('chair')
        (pane, prompt), = self.given
        self.assertEqual((pane, [f'question:{name}' in prompt for name in names]), ('21', [True] * 3))
        expect(self.page.locator('#review-empty')).to_be_visible()

        form = self.ask(*[question(f'{name}-2', question=f'{name}?') for name in names], group_title='로비의 작은 것 셋')
        now = form.locator('.question-row[open]')
        now.get_by_role('button', name='답 저장').click()
        form.get_by_role('button', name='저장한 답 1개 전달').click()
        self.delivered('clock-2')
        self.assertIn('question:clock-2', self.given[0][1])
        expect(form.locator('.question-progress')).to_have_text('3개 중 1개 답함')
        expect(now.locator('summary>strong')).to_have_text('sign?')
        self.assertEqual([self.record(f'{name}-2')['round_state']['state'] for name in names], ['sent', 'waiting', 'waiting'])
        self.assertEqual(self.errors, [])

    def test_several_saved_answers_go_out_with_one_press_and_the_buttons_are_icons_with_names(self):
        from playwright.sync_api import expect

        self.queue_pictures('Pictured')
        form = self.ask(question('door', question='문은요?'), question('wall', question='벽은요?'))
        rows, send_all = self.page.locator('#inbox-cards .queue-row'), self.page.locator('#inbox-send')
        expect(rows).to_have_count(2)
        expect(self.page.locator('#inbox-cards')).not_to_contain_text('Pictured')
        save, send = form.locator('.actions button:visible').nth(0), form.locator('.actions button:visible').nth(1)
        for node, name in ((save, '답 저장'), (send, '저장하고 바로 전달')):
            expect(node).to_have_accessible_name(name)
            expect(node.locator('svg')).to_have_count(1)
            self.assertIn(name, node.get_attribute('title'))
        save.click()
        # A saved answer can still be changed.
        expect(save).to_have_accessible_name('저장됨')
        form.get_by_role('radio', name='세 단계').check()
        expect(save).to_have_accessible_name('답 저장')
        save.click()
        self.until(lambda: self.record('door')['choice'].get('picked') == ['B'])
        self.open_question('wall').get_by_role('button', name='답 저장').click()
        self.until(lambda: self.record('wall')['round_state']['deliverable'])
        self.assertEqual(self.given, [])
        send_all.click()
        self.delivered('wall')
        self.assertEqual([(pane, sorted(names)) for pane, names in self.answers()], [('21', ['door', 'wall'])])
        self.page.locator('#ai-tab-delivery').click()
        expect(self.page.locator('#pending-cards .queue-row')).to_have_count(2)
        # The other page has the picture and nothing else. An address of a question leads from there to its own page.
        self.server.hub.ask_questions([question('lamp')], requester_id='21')
        self.page.goto(f'http://127.0.0.1:{self.server.server_port}/#inbox')
        expect(rows).to_have_count(1)
        expect(rows).to_contain_text('Pictured')
        self.page.goto('about:blank')
        self.page.goto(f'http://127.0.0.1:{self.server.server_port}/?theme=light#inbox=question%3Alamp')
        expect(form.locator('.question-title')).to_have_text('수리는 몇 단계로 할까요?')
        self.assertIn('?theme=light&of=questions#', self.page.url)
        self.assertEqual(self.errors, [])

    def test_an_answer_goes_to_another_session_only_when_the_user_picks_it(self):
        from playwright.sync_api import expect

        form = self.ask(question('gone'), pane='99')
        target = form.get_by_role('combobox', name='답을 보낼 AI 대화')
        expect(form).to_contain_text('물어본 대화가 닫혔어요')
        send = form.get_by_role('button', name='저장하고 바로 전달')
        send.click()
        expect(form.get_by_role('status')).to_contain_text('질문한 AI 대화가 닫혀 있습니다')
        self.assertEqual((self.given, self.record('gone')['round_state']['state']), ([], 'unsent'))
        target.select_option('26')
        send.click()
        self.delivered('gone')
        self.assertEqual([pane for pane, _ in self.given], ['26'])

    def test_a_chosen_session_is_only_for_the_round_it_was_chosen_for(self):
        from playwright.sync_api import expect

        form = self.ask(question('again'), pane='99')
        form.get_by_role('combobox', name='답을 보낼 AI 대화').select_option('26')
        form.get_by_role('button', name='저장하고 바로 전달').click()
        self.delivered('again')
        self.server.hub.ask_questions([question('again', question='한 번 더 물어요', replaces=1)], requester_id='21')
        self.page.locator('#inbox-cards .queue-open').click(timeout=15000)
        expect(form.locator('.question-title')).to_have_text('한 번 더 물어요')
        form.get_by_role('button', name='저장하고 바로 전달').click()
        self.delivered('again')
        self.assertEqual([pane for pane, _ in self.given], ['26', '21'])

    def test_another_page_sends_an_answer_again_to_the_one_that_got_it(self):
        # BUG: a page that did not know of the user's choice in another one sent the answer to the session that asked.
        from playwright.sync_api import expect

        form = self.ask(question('lost'))
        labels = {target['id']: target['label'] for target in self.get('/api/ai/status')['targets']}
        form.locator('.question-target-line').click()
        form.get_by_role('combobox', name='답을 보낼 AI 대화').select_option('26')
        form.get_by_role('button', name='저장하고 바로 전달').click()
        self.delivered('lost')
        self.queue_pictures('Lost')
        self.post_review(dict(asset_id='Props/Lost', status='approved'))
        self.request('/api/ai/send', 'POST', dict(target_id='21', status='actionable'))
        panes = lambda: [pane for pane, _ in self.given]
        self.assertEqual(panes(), ['26', '21'])
        context = self.browser.new_context(locale='ko-KR')
        self.addCleanup(context.close)
        other, address = context.new_page(), f'http://127.0.0.1:{self.server.server_port}/'
        with patch('review_rounds.RECEIPT_LIMIT', timedelta(0)):
            def again(page, count):
                page.get_by_role('button', name='모두 다시 전달').click()
                self.until(lambda: len(panes()) == count)
                expect(page.locator('#pending-feedback')).to_contain_text('다시 전달했어요')

            other.goto(address + '?of=questions#delivered')
            line, target = other.locator('.sent-answer .question-target-line'), other.locator('.sent-answer').get_by_role('combobox', name='답을 보낼 AI 대화')
            expect(line).to_contain_text(labels['26'])
            again(other, 3)
            # The user picks the one that asked. A confirmation leaves the choice alone, and the first page follows it too.
            line.click()
            target.select_option('21')
            info = self.record('lost')['round_state']
            self.server.hub.acknowledge_review('question:lost', info['round'], info['answered_at'], 'received', '읽었어요', 2)
            expect(other.locator('.sent-answer .delivery-receipt:not([data-other])')).to_contain_text('읽었어요', timeout=20_000)
            expect(line).to_contain_text(labels['21'])
            other.locator('#pending-cards').get_by_role('button', name='다시 전달').click()
            self.until(lambda: len(panes()) == 4)
            self.page.goto(address + '?of=questions#delivered')
            again(self.page, 5)
            self.assertEqual(panes()[2:], ['26', '21', '21'])
            # The session chosen for new reviews says nothing about one that was sent before.
            other.goto('about:blank')
            other.goto(address + '#delivered')
            other.locator('#ai-target').select_option('26')
            expect(line).to_contain_text(labels['21'])
            again(other, 6)
            self.assertEqual(panes()[5:], ['21'])
        self.assertEqual(self.errors, [])

    def test_a_group_that_goes_to_two_sessions_names_both(self):
        from playwright.sync_api import expect

        form = self.ask(question('first'), question('second'), pane='99', group_title='둘')
        labels = {target['id']: target['label'] for target in self.get('/api/ai/status')['targets']}
        form.get_by_role('combobox', name='답을 보낼 AI 대화').select_option('26')
        form.locator('.question-row[open]').get_by_role('button', name='답 저장').click()
        form.get_by_role('button', name='저장한 답 1개 전달').click()
        self.delivered('first')
        self.server.hub.ask_questions([question('first', question='다시 물어요', replaces=1)], requester_id='21')
        line = form.locator('.question-target-line')
        expect(line).to_contain_text(labels['21'], timeout=15000)
        expect(line).to_contain_text(labels['26'])
        again, second = form.locator('.question-row').nth(0), form.locator('.question-row').nth(1)
        again.locator('>summary').click()
        again.get_by_role('button', name='답 저장').click()
        # The answer opens the other one.
        second.get_by_role('button', name='답 저장').click()
        form.get_by_role('button', name='저장한 답 2개 전달').click()
        # One delivery for each session, one after the other.
        for name in ('first', 'second'):
            self.delivered(name)
        self.assertEqual(self.answers(), [('26', ['first']), ('21', ['first']), ('26', ['second'])])
        self.assertEqual(self.errors, [])

    def test_choosing_for_a_question_without_a_session_leaves_the_others_on_their_way(self):
        from playwright.sync_api import expect

        form = self.ask(question('gone-one'), question('here'), group_title='둘')
        labels = {target['id']: target['label'] for target in self.get('/api/ai/status')['targets']}
        form.locator('.question-row[open]').get_by_role('button', name='답 저장').click()
        form.get_by_role('button', name='저장한 답 1개 전달').click()
        self.delivered('gone-one')
        self.server.hub.ask_questions([question('gone-one', question='다시 물어요', replaces=1)], requester_id='99')
        line = form.locator('.question-target-line')
        expect(line).to_contain_text('물어본 대화가 닫혔어요', timeout=15000)
        expect(line).to_contain_text(labels['21'])
        form.get_by_role('combobox', name='답을 보낼 AI 대화').select_option('26')
        for label in (labels['21'], labels['26']):
            expect(line).to_contain_text(label)
        now = form.locator('.question-row[open]')
        for _ in range(2):
            now.get_by_role('button', name='답 저장').click()
        form.get_by_role('button', name='저장한 답 2개 전달').click()
        for name in ('here', 'gone-one'):
            self.delivered(name)
        self.assertEqual(self.answers()[1:], [('26', ['gone-one']), ('21', ['here'])])

    def test_a_draft_of_another_device_stays_readable_after_the_answer_was_sent(self):
        from playwright.sync_api import expect

        form = self.ask(question('both'))
        expect(form).to_be_visible()
        context = self.browser.new_context(locale='ko-KR')
        self.addCleanup(context.close)
        phone = context.new_page()
        self.open_question('both', phone).get_by_role('textbox').fill('폰에서 쓰다 만 글')
        self.until(lambda: self.drafts('both'))
        form.get_by_role('button', name='저장하고 바로 전달').click()
        self.delivered('both')
        for page in (self.page, phone):
            page.goto('about:blank')
            page.goto(f'http://127.0.0.1:{self.server.server_port}/?of=questions#delivered')
            expect(page.locator('.sent-answer-head strong')).to_have_text('수리는 몇 단계로 할까요?')
            expect(page.locator('.sent-answer')).to_contain_text('폰에서 쓰다 만 글')
            expect(page.locator('#pending-cards .queue-row')).to_contain_text('수리는 몇 단계로 할까요?')
            expect(page.locator('#pending-cards .queue-draft')).to_be_visible()
        # Also after the next round was answered and sent.
        self.server.hub.ask_questions([question('both', question='한 번 더 물어요', replaces=1)], requester_id='21')
        self.page.goto('about:blank')
        form = self.open_question('both')
        expect(form.get_by_role('region', name='지난번에 쓰던 글')).to_contain_text('폰에서 쓰다 만 글')
        form.get_by_role('button', name='저장하고 바로 전달').click()
        self.until(lambda: self.record('both')['round_state']['round'] == 2)
        self.delivered('both')
        self.page.goto('about:blank')
        self.page.goto(f'http://127.0.0.1:{self.server.server_port}/?of=questions#delivered')
        expect(self.page.locator('.sent-answer-head strong')).to_have_text('한 번 더 물어요')
        self.page.locator('.sent-answer summary', has_text='지난번에 쓰던 글').click()
        expect(self.page.locator('.sent-answer').get_by_text('폰에서 쓰다 만 글')).to_be_visible()
        for _, prompt in self.given:
            self.assertNotIn('폰에서 쓰다 만 글', prompt)
        # Only the user takes it out.
        self.page.locator('.sent-answer').get_by_role('button', name='지우기').click()
        expect(self.page.locator('.sent-answer')).not_to_contain_text('폰에서 쓰다 만 글')
        expect(self.page.locator('#pending-cards .queue-draft')).to_be_hidden()
        self.until(lambda: self.drafts('both') == [])
        # Another device hands one in while the answer is on show.
        self.request('/api/review/draft', 'POST', dict(asset_id='question:both', key='phone', seq=1, at=1, answered_at=None, label='', used={},
                                                       project=self.server.hub.identity, requested_at=self.record('both')['review_request']['requested_at'], answer=dict(notes='늦게 온 글')))
        expect(self.page.locator('.sent-answer').get_by_role('region', name='쓰던 답')).to_contain_text('늦게 온 글', timeout=15000)
        self.assertEqual(self.errors, [])

    def test_two_tabs_that_wrote_while_the_hub_was_away_both_keep_their_text(self):
        from playwright.sync_api import expect

        self.ask(question('tabs'))
        context = self.browser.new_context(locale='ko-KR')
        self.addCleanup(context.close)
        tabs = [context.new_page(), context.new_page()]
        forms = [self.open_question('tabs', tab) for tab in tabs]
        for form in forms:
            expect(form).to_be_visible()
        context.route('**/api/**', lambda route: route.abort())
        for form, text in zip(forms, ('첫 탭의 글', '둘째 탭의 글')):
            form.get_by_role('textbox').fill(text)
            expect(form.get_by_role('status')).to_have_text('이 기기에만 저장됨')
        for tab in tabs:
            tab.close()
        context.unroute('**/api/**')
        form = self.open_question('tabs', context.new_page())
        words, other = form.get_by_role('textbox'), form.get_by_role('region', name='다른 곳에서 쓰던 글이 있습니다')
        expect(words).to_have_value('둘째 탭의 글')
        expect(other).to_contain_text('첫 탭의 글')
        other.get_by_role('button', name='다른 글로 바꾸기').click()
        expect(words).to_have_value('첫 탭의 글')
        expect(other).to_have_count(0)
        self.until(lambda: self.drafts('tabs') == ['첫 탭의 글'])

    def test_a_draft_waits_for_its_own_project_and_is_never_shown_in_another(self):
        from playwright.sync_api import expect

        self.queue_pictures('Shared')
        address = f'http://127.0.0.1:{self.server.server_port}/#inbox=Props%2FShared'
        context = self.browser.new_context(locale='ko-KR')
        self.addCleanup(context.close)
        first = context.new_page()
        first.goto(address)
        first.locator('#review-panel .review-note-add').click()
        first.route('**/api/review/draft', lambda route: route.abort())
        first.locator('#review-panel .review-text textarea').fill('첫 프로젝트의 글')
        expect(first.locator('#review-save-status')).to_have_text('이 기기에만 저장됨')
        # The hub of another project opens at the same address, with a picture of the same name. The page stays open.
        own, self.server.hub.identity = self.server.hub.identity, 'another-project'
        with first.expect_response('**/api/review/draft', timeout=30000) as refused:
            first.unroute('**/api/review/draft')
        self.assertEqual(refused.value.status, 409)
        page = context.new_page()
        page.goto(address)
        expect(page.locator('#review-panel .review-note-add')).to_be_visible()
        page.wait_for_timeout(1500)
        self.assertNotIn('drafts', self.get('/api/review', id='Props/Shared'))
        page.close()
        self.server.hub.identity = own
        again = context.new_page()
        again.goto(address)
        expect(again.locator('#review-panel .review-text textarea')).to_have_value('첫 프로젝트의 글')
        self.until(lambda: self.get('/api/review', id='Props/Shared').get('drafts'))
        # An answer saved from a page that stayed open. In both projects the picture has the same path, and nobody asked for
        # its review or gave one, so only the project tells the two apart.
        path = f'{ART}/Props/Twin/Review.png'
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        other_root = Path(temp.name).resolve()
        for root in (self.root, other_root):
            fixture(root, path, png((80, 40, 100), dimensions=(400, 300)))
        self.get('/api/assets', refresh=1)
        with create_server(other_root, 0, FIXTURE_CONFIG) as server:
            other = server.hub
        address = f'http://127.0.0.1:{self.server.server_port}/?{urlencode({"folder": path.rsplit("/", 1)[0], "file": path})}'
        stale = context.new_page()
        stale.goto(address)
        stale.locator('#review-tab').click()
        panel = stale.locator('#review-panel')
        panel.locator('.review-note-add').click()
        panel.locator('.review-buttons').get_by_role('button', name='수정요청').click()
        note = panel.locator('.review-text textarea')
        stale.route('**/api/review/draft', lambda route: route.abort())
        note.fill('첫 프로젝트의 답')
        expect(panel.locator('#review-save-status')).to_have_text('이 기기에만 저장됨')
        local = lambda: stale.evaluate('() => Object.keys(localStorage).filter(key => key.startsWith("asset-hub-draft:")).map(key => localStorage[key]).join()')
        with patch.object(self.server, 'hub', other):
            with stale.expect_response('**/api/review') as refused:
                panel.locator('#save-review').click()
            self.assertEqual(refused.value.status, 409)
            expect(stale.locator('#toast')).to_contain_text('다른 프로젝트의 허브가 열려 있습니다')
            stale.unroute('**/api/review/draft')
            stale.wait_for_timeout(1500)
            expect(note).to_have_value('첫 프로젝트의 답')
            self.assertIn('첫 프로젝트의 답', local())
            self.assertEqual(other.reviews(), {})
        self.assertNotIn('updated_at', self.get('/api/review', id='Props/Twin'))
        self.assertIn('첫 프로젝트의 답', local())
        # Back in its own project the same page saves it.
        with stale.expect_response('**/api/review') as saved:
            panel.locator('#save-review').click()
        self.assertEqual(saved.value.status, 200)
        self.until(lambda: '첫 프로젝트의 답' not in local())
        self.assertEqual((self.get('/api/review', id='Props/Twin')['notes'], other.reviews()), ('첫 프로젝트의 답', {}))

    def test_a_draft_stays_in_a_full_browser_until_what_replaces_it_is_safe(self):
        from playwright.sync_api import expect

        self.ask(question('full'))
        context = self.browser.new_context(locale='ko-KR')
        self.addCleanup(context.close)
        # The hub itself refuses: what a page sends while it closes passes by a route of the browser.
        away = patch.object(self.server.hub, 'save_draft', side_effect=HubError(503, 'away'))
        away.start()
        self.addCleanup(away.stop)
        first = context.new_page()
        form = self.open_question('full', first)
        form.get_by_role('textbox').fill('먼저 쓴 글')
        expect(form.get_by_role('status')).to_have_text('이 기기에만 저장됨')
        first.close()
        second = context.new_page()
        second.add_init_script("Storage.prototype.setItem = () => { throw new DOMException('', 'QuotaExceededError'); }")
        form = self.open_question('full', second)
        expect(form.get_by_role('textbox')).to_have_value('먼저 쓴 글')
        form.get_by_role('textbox').fill('먼저 쓴 글에 더함')
        expect(form.get_by_role('status')).to_have_text('아직 저장하지 않음')
        second.close()
        self.assertEqual(self.drafts('full'), [])
        form = self.open_question('full', context.new_page())
        expect(form.get_by_role('textbox')).to_have_value('먼저 쓴 글')

    def test_unsaved_picture_reviews_of_an_older_hub_are_all_taken_over(self):
        from playwright.sync_api import expect

        self.queue_pictures('Older', 'Earlier', 'Same', question='어느 쪽?', options=[dict(key='A', label='둥근 쪽'), dict(key='B', label='넓은 쪽')])
        self.request(f'/api/save-markup?{urlencode(dict(asset_id="Props/Older", kind="photo"))}', 'POST', png((1, 2, 3)), {'Content-Type': 'image/png'},
                     expected=201)
        record = self.get('/api/review', id='Props/Older')
        self.page.goto(f'http://127.0.0.1:{self.server.server_port}/#inbox=Props%2FOlder')
        panel = self.page.locator('#review-panel')
        note = panel.get_by_role('textbox', name='고칠 점')
        # As the page before this one wrote it: a phone for the device, a tab for itself. The other one was for an earlier state.
        form = dict(status='changes', notes='', tags=[], pendingTag='', base_updated_at=record['updated_at'], request=record['review_request'],
                    picked=['B'], other='', otherChecked=False, reason='', optionNotes={}, usedPrecheck=False, decided=True)
        texts = dict(localStorage='터치로 쓰던 글', sessionStorage='탭에서 쓰던 글')
        old = [['Props/Earlier', form | dict(notes='훨씬 전에 쓰던 글', picked=[], base_updated_at='2026-01-01T00:00:00.000000Z', request={})]]
        # The same text twice, once with an attachment more. And one of another project that was at this address.
        same = ['Props/Same', form | dict(notes='같은 글', base_updated_at=None, request=self.get('/api/review', id='Props/Same')['review_request'])]
        other_project = ['Props/OfAnotherProject', form]
        for store, text in texts.items():
            before = [['Props/Older', []], ['Props/Same', [] if store == 'localStorage' else [dict(path='a.png', kind='photo', note='')]]]
            self.page.evaluate('([store, value]) => window[store].setItem("asset-hub-review-drafts", value)', [store, json.dumps(
                dict(drafts=[['Props/Older', form | dict(notes=text)], same, *([*old, other_project] if store == 'sessionStorage' else [])], roundEdits=[],
                     attachmentsAtSave=before))])
        self.page.reload()
        other = panel.get_by_role('region', name='다른 곳에서 쓰던 글이 있습니다')
        expect(other).to_be_visible()
        shown = note.input_value()
        rest, = set(texts.values()) - {shown}
        expect(other).to_contain_text(rest)
        kept = [self.page.evaluate('store => window[store].getItem("asset-hub-review-drafts")', store) for store in texts]
        self.assertEqual((kept[0], json.loads(kept[1])['drafts']), (None, [other_project]))
        self.until(lambda: len(self.get('/api/review', id='Props/Same').get('drafts', [])) == 2)
        # The picture was attached after the last save, so it is still something unsaved, and stays that over a reload.
        stored = lambda: {draft['answer']['notes']: draft.get('attachments') for draft in self.get('/api/review', id='Props/Older').get('drafts', [])}
        self.until(lambda: stored() == dict.fromkeys(texts.values(), []))
        # Not looked at yet, and still there after another reload.
        self.page.reload()
        expect(other).to_contain_text(rest)
        other.get_by_role('button', name='다른 글로 바꾸기').click()
        expect(note).to_have_value(rest)
        expect(other).to_have_count(0)
        self.until(lambda: set(stored()) == {rest})
        self.page.goto('about:blank')
        self.page.goto(f'http://127.0.0.1:{self.server.server_port}/#inbox=Props%2FEarlier')
        expect(panel.get_by_role('region', name='지난번에 쓰던 글')).to_contain_text('훨씬 전에 쓰던 글')
        self.assertEqual(self.errors, [])

    def test_a_draft_brings_its_own_attachment_baseline_when_it_is_chosen(self):
        from playwright.sync_api import expect

        self.queue_pictures('PhotoIsNew', 'PhotoWasSaved')
        self.page.goto(f'http://127.0.0.1:{self.server.server_port}/#inbox')
        stores = 'localStorage', 'sessionStorage'
        drafts, attached = {store: [] for store in stores}, {store: [] for store in stores}
        baselines = {}
        for name in ('PhotoIsNew', 'PhotoWasSaved'):
            asset_id = f'Props/{name}'
            requested = self.get('/api/review', id=asset_id)['review_request']['requested_at']
            self.post_review(dict(asset_id=asset_id, status='changes', notes='저장한 글', base_requested_at=requested, base_updated_at=None))
            self.request(f'/api/save-markup?{urlencode(dict(asset_id=asset_id, kind="photo"))}', 'POST', png((1, 2, 3)), {'Content-Type': 'image/png'},
                         expected=201)
            record = self.get('/api/review', id=asset_id)
            photo = [{key: item.get(key) or '' for key in ('path', 'kind', 'note')} for item in record['markups']]
            # The page before this one left the same words twice. The one from the tab comes last, so it is in the form at first.
            baselines[name] = ([], photo) if name == 'PhotoIsNew' else (None, [])
            for store, baseline in zip(stores, baselines[name]):
                drafts[store].append([asset_id, dict(status='changes', notes='고친 글', tags=[], pendingTag='', base_updated_at=record['updated_at'],
                                                     request=record['review_request'], picked=[], other='', otherChecked=False, reason='',
                                                     optionNotes={}, usedPrecheck=False, decided=True)])
                if baseline is not None:
                    attached[store].append([asset_id, baseline])
        for store in stores:
            self.page.evaluate('([store, value]) => window[store].setItem("asset-hub-review-drafts", value)', [store, json.dumps(
                dict(drafts=drafts[store], roundEdits=[], attachmentsAtSave=attached[store]))])
        panel = self.page.locator('#review-panel')
        note, save = panel.get_by_role('textbox', name='고칠 점'), panel.locator('#save-review')
        other = panel.get_by_role('region', name='다른 곳에서 쓰던 글이 있습니다')
        kept = lambda name: [(draft['answer']['notes'], draft.get('attachments')) for draft in self.get('/api/review', id=f'Props/{name}').get('drafts', [])]
        for name, expected in baselines.items():
            with self.subTest(name):
                self.page.goto('about:blank')
                self.page.goto(f'http://127.0.0.1:{self.server.server_port}/#inbox=Props%2F{name}')
                expect(note).to_have_value('고친 글')
                self.until(lambda: kept(name) == [('고친 글', baseline) for baseline in expected])
                other.get_by_role('button', name='다른 글로 바꾸기').click()
                expect(other).to_have_count(0)
                self.until(lambda: len(kept(name)) == 1)
                note.fill('저장한 글')
                if name == 'PhotoIsNew':
                    # Only the photo is new since the last save, and that is still something to save.
                    self.until(lambda: kept(name) == [('저장한 글', [])])
                    expect(save).to_be_enabled()
                    save.click()
                    expect(panel.locator('#review-save-status')).to_contain_text('저장됨')
                else:
                    # Written after the photo was there: with the saved words again, nothing is left to save.
                    expect(save).to_be_disabled()
                self.until(lambda: kept(name) == [])
        self.assertEqual(self.errors, [])

    def test_a_withdrawn_question_shows_the_draft_of_the_round_before(self):
        from playwright.sync_api import expect

        for name, write in (('words', lambda form: form.get_by_role('textbox').fill('첫 판에 쓴 말')),
                            ('picks', lambda form: form.get_by_role('radio', name='세 단계').check())):
            with self.subTest(name):
                form = self.ask(question(name))
                write(form)
                self.until(lambda: self.record(name).get('drafts'))
                self.server.hub.ask_questions([question(name, replaces=1, options=[dict(key='A', label='새 보기'), dict(key='B', label='다른 보기')])],
                                              requester_id='21')
                self.server.hub.withdraw_question(name, '필요 없음')
                self.page.goto('about:blank')
                self.open_question(name)
                expect(form).to_contain_text('AI가 거둔 질문')
                expect(form).to_contain_text('첫 판에 쓴 말' if name == 'words' else '세 단계')

    def test_a_withdrawn_question_keeps_the_draft_until_the_user_deletes_it(self):
        from playwright.sync_api import expect

        form = self.ask(question('back'))
        form.get_by_role('textbox').fill('쓰던 말')
        self.until(lambda: self.drafts('back'))
        self.server.hub.withdraw_question('back', '그림으로 다시 묻습니다')
        # The page looks for changes every five seconds.
        expect(form).to_contain_text('AI가 거둔 질문', timeout=15000)
        for text in ('그림으로 다시 묻습니다', '쓰던 말'):
            expect(form).to_contain_text(text)
        self.assertEqual(self.errors, [])
        expect(form.get_by_role('radio')).to_have_count(0)
        form.get_by_role('button', name='질문과 쓰던 답 지우기').click()
        expect(self.page.locator('#inbox-cards .queue-row')).to_have_count(0)
        expect(self.page.locator('#review-empty')).to_be_visible()
        self.until(lambda: self.drafts('back') == [])

    def test_narrow_review_stacks_the_list_the_stage_and_the_answer(self):
        from playwright.sync_api import expect

        self.queue_pictures('Narrow')
        page = self.page
        for width in (900, 480):
            page.set_viewport_size({'width': width, 'height': 800})
            page.goto(f'http://127.0.0.1:{self.server.server_port}/#inbox')
            expect(page.locator('#review-strip strong')).to_have_text('Narrow')
            expect(page.locator('#stage-surface img')).to_have_attribute('alt', 'Review.png')
            boxes = page.evaluate("() => ['#review-list', '#stage-frame', '#review-strip', '#inspector']"
                                  ".map(part => document.querySelector(part).getBoundingClientRect().toJSON())")
            for above, below in zip(boxes, boxes[1:]):
                self.assertLessEqual(above['bottom'], below['top'] + 1)
            self.assertEqual({round(box['width']) for box in (boxes[0], boxes[3])}, {round(boxes[1]['width'])})
            # The buttons stay in reach while the answer is scrolled.
            page.locator('.review-note-add').click()
            expect(page.locator('#save-review')).to_be_in_viewport(ratio=1)
            self.assertLessEqual(page.evaluate('document.documentElement.scrollWidth'), width)
        self.assertEqual(self.errors, [])

    def test_approval_saves_untouched_and_explicitly_unchecked_recommendations(self):
        from playwright.sync_api import expect

        self.keep_reasons()
        options = [dict(key='ga', label='추천안'), dict(key='gb', label='다른 안')]
        for name in ('Prechecked', 'Unchecked'):
            fixture(self.root, f'{ART}/Props/{name}/Review.png', png((80, 90, 100)))
        self.get('/api/assets', refresh=1)
        self.request('/api/review-inbox', 'POST', dict(items=[dict(
            asset_id=f'Props/{name}', file=f'{ART}/Props/{name}/Review.png', options=options, recommended=['ga'])
            for name in ('Prechecked', 'Unchecked')]))

        self.open_preview(f'{ART}/Props/Prechecked/Review.png')
        self.page.locator('#review-tab').click()
        inspector = self.page.locator('#review-panel')
        expect(inspector.get_by_role('checkbox', name='추천안')).to_be_checked()
        inspector.get_by_role('button', name='리뷰 저장', exact=True).click()
        expect(self.page.locator('#review-save-status')).to_contain_text('저장됨')
        saved = self.get('/api/review', id='Props/Prechecked')
        accepted = saved['choice']
        self.assertEqual((saved['status'], accepted['picked'], accepted['used_precheck']), ('approved', ['ga'], True))

        self.page.locator('#pending').click()
        self.queue_row('Unchecked').locator('.queue-open').click()
        expect(self.page.locator('#review-strip strong')).to_have_text('Unchecked')
        recommended = inspector.get_by_role('checkbox', name='추천안')
        expect(recommended).to_be_checked()
        recommended.uncheck()
        inspector.get_by_role('button', name='리뷰 저장', exact=True).click()
        expect(self.page.locator('#review-result')).to_have_text('승인, 수정요청, 보류 중 하나를 골라 주세요.')
        self.assertEqual(self.get('/api/review', id='Props/Unchecked')['status'], 'unreviewed')
        inspector.get_by_role('textbox', name='이유', exact=True).fill('둘 다 어두워요')
        inspector.locator('.review-buttons').get_by_role('button', name='수정요청').click()
        inspector.get_by_role('button', name='리뷰 저장', exact=True).click()
        expect(self.page.locator('#pending-feedback')).to_contain_text('기다리던 요청에 모두 답했어요.')
        saved = self.get('/api/review', id='Props/Unchecked')
        self.assertEqual((saved['status'], saved['choice']['picked']), ('changes', []))
        self.assertFalse(saved['choice'].get('used_precheck', False))

    def open_collection_fixture(self, bulk=700):
        """Two small assets beside one with more files than a list draws at once, and a count of what one step costs."""
        store = self.root / STATE / 'collections.json'
        store.unlink(missing_ok=True)
        self.addCleanup(store.unlink, missing_ok=True)
        props = f'{ART}/Props'
        for name, count in (('CollectOne', 2), ('CollectTwo', 2), ('CollectBulk', bulk)):
            for index in range(count):
                fixture(self.root, f'{props}/{name}/Work/{name}{index:03}.txt', b'note')
            self.addCleanup(shutil.rmtree, self.root / props / name)
        page = self.page
        # The page's own look at the disk every few seconds would count as work of the step it falls into.
        page.add_init_script("""{
          const every = window.setInterval;
          window.setInterval = (run, wait, ...rest) => wait >= 5000 ? 0 : every(run, wait, ...rest);
          window.made = 0;
          new MutationObserver(records => {
            for (const {addedNodes} of records) for (const node of addedNodes) {
              if (node.nodeType === 1) window.made += 1 + node.querySelectorAll('*').length;
            }
          }).observe(document, {childList: true, subtree: true});
        }""")
        self.prompt, self.sent, self.waiting = '', [], set()
        page.on('request', lambda request: (self.sent.append(f'{request.method} {urlsplit(request.url).path}'), self.waiting.add(request)))
        for done in ('requestfinished', 'requestfailed'):
            page.on(done, lambda request: self.waiting.discard(request))
        page.on('dialog', lambda dialog: dialog.accept(self.prompt))
        self.open_preview(f'{props}/CollectOne/Work/CollectOne000.txt')
        page.locator('.collection-admin summary').click()

    def settle(self):
        """Waits until the page has sent nothing for a while and every answer is in."""
        still, count = 0, len(self.sent)
        while still < 6:
            self.page.wait_for_timeout(50)
            still = still + 1 if count == len(self.sent) and not self.waiting else 0
            count = len(self.sent)

    def cost(self, step):
        """Elements made, requests sent and disk scans for one step of the user."""
        inventory, scans = server_module.DiskInventory, []
        self.settle()
        self.sent.clear()
        self.page.evaluate('window.made = 0')
        with patch('server.DiskInventory', side_effect=lambda paths: scans.append(1) or inventory(paths)):
            step()
            self.settle()
        return SimpleNamespace(made=self.page.evaluate('window.made'), scans=len(scans),
                               sent=[request for request in self.sent if request != 'GET /api/update'])

    def test_a_collection_change_draws_only_what_it_changed(self):
        # BUG: every change read the whole library again and drew each of its files, so the page froze for up to ten seconds.
        from playwright.sync_api import expect

        self.open_collection_fixture()
        page = self.page
        press = lambda name: lambda: page.locator(f'#collection-{name}').click()
        rows, tiles = page.locator('#collection-list button'), page.locator('#grid .file-tile:not([data-folder])')
        only = ['POST /api/collections']
        for self.prompt in ('First', 'Second'):
            step = self.cost(press('create'))
            self.assertEqual((step.sent, step.scans), (only, 0))
            self.assertLess(step.made, 10)
        expect(rows).to_have_text(['모음 필터 해제', 'First0', 'Second0'])
        step = self.cost(press('add'))
        self.assertEqual((step.made, step.sent, step.scans), (0, only, 0))
        expect(rows.nth(2)).to_have_text('Second1')
        rows.nth(2).click()
        expect(tiles).to_have_count(2)
        kept = tiles.first.element_handle()
        # The collection on show gets another name: its files stay as they are.
        self.prompt = 'Renamed'
        step = self.cost(press('rename'))
        self.assertEqual((step.made, step.sent, step.scans), (0, only, 0))
        expect(rows.nth(2)).to_have_text('Renamed1')
        expect(rows.nth(2)).to_have_attribute('aria-pressed', 'true')
        self.assertTrue(kept.evaluate('node => node.isConnected'))
        step = self.cost(press('remove'))
        self.assertEqual((step.sent, step.scans), (only, 0))
        expect(tiles).to_have_count(0)
        # Without the collection every file of the library is listed again; only those near the screen are drawn.
        step = self.cost(press('delete'))
        self.assertEqual((step.sent, step.scans), (only, 0))
        expect(rows).to_have_text(['모음 필터 해제', 'First0'])
        self.assertLess(tiles.count(), 450)
        self.assertLess(step.made, 450 * 25)
        self.assertEqual(self.errors, [])

    def test_a_long_list_draws_its_files_as_they_come_close(self):
        from playwright.sync_api import expect

        self.open_collection_fixture()
        page = self.page
        page.locator('#catalog-sort').select_option('name-asc')
        page.locator('#categories .tree-choice[data-path$="/CollectBulk"]').click()
        self.settle()
        page.locator('#search-scope').select_option('recursive')
        tile = lambda index: page.locator(f'#grid [data-entry$="/CollectBulk{index:03}.txt"]')
        expect(tile(0)).to_be_visible()
        expect(tile(699)).to_have_count(0)
        expect(page.locator('#file-count')).to_contain_text('700')
        end = 'grid => { grid.scrollTop = grid.scrollHeight; }'
        self.assertGreater(page.locator('#grid').evaluate('grid => grid.scrollHeight'), 4000)
        # A jump into the part that is not drawn yet ends where it was aimed at.
        aimed = page.locator('#grid').evaluate('grid => grid.scrollTop = Math.round(grid.scrollHeight / 2)')
        self.settle()
        self.assertAlmostEqual(page.locator('#grid').evaluate('grid => grid.scrollTop'), aimed, delta=60)
        expect(tile(699)).to_have_count(0)
        page.locator('#grid').evaluate(end)
        expect(tile(699)).to_have_count(1)
        page.locator('#grid').evaluate(end)
        expect(tile(699)).to_be_in_viewport()
        # Files that are not drawn yet still take part in a selection.
        page.locator('#search').fill('CollectBulk')
        page.locator('#filter-button').click()
        page.locator('#select-filtered').click()
        expect(page.locator('#batch-count')).to_contain_text('700 파일')
        self.assertEqual(self.errors, [])

    def test_a_long_list_holds_few_tiles_and_what_is_on_the_screen_stays_there(self):
        # BUG: a jump or a repaint drew every file up to there, and the page froze for seconds.
        from playwright.sync_api import expect

        self.open_collection_fixture(3000)
        page, grid = self.page, self.page.locator('#grid')
        page.locator('#catalog-sort').select_option('name-asc')
        page.locator('#categories .tree-choice[data-path$="/CollectBulk"]').click()
        self.settle()
        page.locator('#search-scope').select_option('recursive')
        tile = lambda index: page.locator(f'#grid [data-entry$="/CollectBulk{index:03}.txt"]')
        expect(tile(0)).to_be_visible()
        page.evaluate("""() => {
          const grid = document.querySelector('#grid'), tiles = () => [...grid.querySelectorAll('.file-tile')];
          window.most = 0;
          new MutationObserver(() => { most = Math.max(most, tiles().length); }).observe(grid, {childList: true, subtree: true});
          window.top1 = () => {
            const top = grid.getBoundingClientRect().top;
            const tile = tiles().find(item => item.getBoundingClientRect().bottom > top);
            return [tile?.dataset.entry.slice(-8, -4), tile && Math.round(tile.getBoundingClientRect().top - top)];
          };
          window.where = path => {
            const tile = tiles().find(item => item.dataset.entry.endsWith(path));
            return tile && Math.round(tile.getBoundingClientRect().top - grid.getBoundingClientRect().top);
          };
        }""")
        jump = lambda to: lambda: grid.evaluate('(grid, to) => { grid.scrollTop = to * grid.scrollHeight; }', to)
        # Jumps to the end, the middle and back draw what is there and nothing in between.
        for to, index in ((1, None), (1, 2999), (.5, None), (0, 0)):
            step = self.cost(jump(to))
            self.assertLess(step.made, 700 * 25, to)
            if index is not None:
                expect(tile(index)).to_be_in_viewport()
        # Scrolling through the list: tiles come and go outside the screen, none on it moves.
        for direction in (1, -1):
            for _ in range(24):
                before = page.evaluate("""by => { document.querySelector('#grid').scrollTop += by; return top1(); }""", 900 * direction)
                page.wait_for_timeout(60)
                if before[0]:
                    now = page.evaluate('path => where(path)', f'{before[0]}.txt')
                    self.assertAlmostEqual(now, before[1], delta=2, msg=before)
        self.assertLessEqual(page.evaluate('most'), 600)

        # The list is read again in the middle: with new files before it, and without the one at its top.
        step = self.cost(jump(.5))
        first, at = page.evaluate('top1()')
        folder = f'{ART}/Props/CollectBulk/Work'
        for index in range(30):
            fixture(self.root, f'{folder}/CollectBulk000-{index}.txt', b'note')
        page.keyboard.press('Escape')
        step = self.cost(lambda: page.locator('#refresh').click())
        self.assertLess(step.made, 700 * 25)
        self.assertAlmostEqual(page.evaluate('path => where(path)', f'{first}.txt'), at, delta=2)
        (self.root / folder / f'CollectBulk{first}.txt').unlink()
        self.cost(lambda: page.locator('#refresh').click())
        self.assertIsNone(page.evaluate('path => where(path)', f'{first}.txt'))
        self.assertAlmostEqual(page.evaluate('path => where(path)', f'{int(first) + 1}.txt'), at, delta=2)
        self.assertLessEqual(page.evaluate('most'), 600)
        self.assertEqual(self.errors, [])

        # A link to a file far down opens the list there.
        page.goto(f'http://127.0.0.1:{self.server.server_port}/?' + urlencode({'folder': folder, 'file': f'{folder}/CollectBulk2500.txt'}))
        expect(tile(2500)).to_be_in_viewport()
        self.assertLessEqual(page.locator('#grid .file-tile').count(), 600)

    def test_a_refused_collection_change_shows_what_the_hub_has(self):
        from playwright.sync_api import expect

        self.open_collection_fixture()
        page = self.page
        rows, tiles = page.locator('#collection-list button'), page.locator('#grid .file-tile:not([data-folder])')
        self.prompt = 'Shared'
        page.locator('#collection-create').click()
        expect(rows).to_have_count(2)
        page.locator('#collection-add').click()
        expect(rows.nth(1)).to_have_text('Shared1')
        rows.nth(1).click()
        expect(tiles).to_have_count(2)
        page.locator('#search').fill('CollectTwo')
        expect(tiles).to_have_count(0)
        # Another tab deletes the collection this one shows.
        row = self.get('/api/organization')['collections'][0]
        self.request('/api/collections', 'POST', dict(op='delete', id=row['id']))
        self.prompt = 'Too late'
        page.locator('#collection-rename').click()
        expect(rows).to_have_text(['모음 필터 해제'])
        expect(page.locator('#toast')).to_have_attribute('data-error', 'true')
        expect(page.locator('#collection-rename')).to_be_disabled()
        # The search still holds, now for the whole library.
        expect(tiles).to_have_count(2)
        expect(page.locator('#grid [data-entry$="/CollectTwo000.txt"]')).to_be_visible()

    def test_kind_and_search_filters_keep_only_matching_folder_ancestors(self):
        from playwright.sync_api import expect

        root = f'{ART}/Props'
        outer = f'{root}/NestedFilter'
        inner = f'{outer}/Work'
        fixture(self.root, f'{inner}/Export/Needle.obj', b'v 0 0 0\n')
        fixture(self.root, f'{root}/ImageFilterOnly/Renders/Test.png', png((11, 22, 33)))
        self.page.goto(f'http://127.0.0.1:{self.server.server_port}/?' + urlencode({'folder': root}))
        folder = lambda path: self.page.locator(f'#grid [data-entry="{path}"]')
        tree = lambda path: self.page.locator(f'#categories .tree-choice[data-path="{path}"]')
        other = f'{root}/ImageFilterOnly'
        expect(folder(other)).to_be_visible()
        self.page.locator('#filter-button').click()
        self.page.locator('#kind-filters [data-value="model"]').click()
        self.page.locator('#filter-button').click()
        expect(folder(outer)).to_be_visible()
        expect(tree(outer)).to_be_visible()
        expect(folder(other)).not_to_be_visible()
        expect(tree(other)).not_to_be_visible()
        self.page.locator('#search').fill('Needle')
        expect(folder(outer)).to_be_visible()
        folder(outer).get_by_role('button', name='NestedFilter 폴더 들어가기').click()
        expect(folder(inner)).to_be_visible()
        expect(tree(inner)).to_be_visible()
        self.page.locator('#search').fill('not-a-matching-file')
        expect(folder(inner)).not_to_be_visible()
        expect(tree(inner)).not_to_be_visible()

    def test_a_review_without_a_request_is_delivered_from_the_review_mode(self):
        from playwright.sync_api import expect

        self.keep_reasons()
        path = f'{ART}/Props/Delivery/Review.png'
        image = fixture(self.root, path, preview_png(8, 8, bytes((44, 108, 96, 255)) * 64))
        self.page.set_default_timeout(6000)
        with ai_sessions(LOCAL_AI), patch.object(AIBridge, 'targets', return_value=('answered', [])) as discovery, \
                sending() as send:
            self.open_preview(path)
            self.page.locator('#review-tab').click()
            statuses = self.page.locator('.review-buttons button')
            expect(statuses).to_have_text(['승인', '수정요청', '보류'])
            fix = self.page.locator('#review-panel .review-text textarea')
            fix.fill('빛 방향 변경')
            statuses.nth(1).click()
            expect(statuses.nth(1)).to_have_attribute('aria-pressed', 'true')
            fix.press('Control+Enter')
            expect(self.page.locator('#pending-badge')).to_have_text('1')
            expect(self.page.locator('#review-save-status')).to_have_text('저장됨 · AI 전달 대기 1건')

            self.page.locator('#pending').click()
            expect(self.page.locator('#review-list')).to_be_visible()
            expect(self.page.locator('#ai-connection-message')).to_contain_text('연결된 AI가 없어요')
            expect(self.page.locator('#ai-target')).to_be_disabled()
            expect(self.page.locator('#inbox-send')).to_be_disabled()
            expect(self.page.locator('#inbox-copy-prompt')).to_be_enabled()
            expect(self.queue_row('Delivery')).to_have_attribute('data-state', 'saved')
            expect(fix).to_have_value('빛 방향 변경')
            discovery.return_value = 'answered', [LOCAL_AI]
            self.page.locator('#ai-refresh').click()
            expect(self.page.locator('#ai-target')).to_have_value('21')
            self.page.locator('#pending-close').click()
            self.page.locator('#hub-settings').click()
            self.page.locator('#mcp-setup summary').click()
            self.page.get_by_role('tab', name='Codex').click()
            expect(self.page.locator('#mcp-snippet')).to_have_value(re.compile(r'\[mcp_servers\.game-asset-hub\]'))
            self.page.get_by_role('tab', name='omp 확장').click()
            expect(self.page.locator('#mcp-location')).to_have_text('.omp/extensions/game-asset-hub.js')
            expect(self.page.locator('#mcp-snippet')).to_have_value(re.compile(r'^export \{default\} from "'))
            self.page.locator('#hub-settings').click()
            self.page.locator('#pending').click()
            expect(self.page.locator('#inbox-send')).to_be_enabled()
            expect(self.page.locator('#pending-badge')).to_have_text('1')
            send.assert_not_called()

            self.page.get_by_role('button', name='AI에 전달', exact=True).click()
            expect(self.page.locator('#pending-feedback')).to_have_text('"Local AI"로 리뷰 1건을 바로 전달했어요!')
            expect(self.page.locator('#pending-badge')).to_be_hidden()
            expect(self.page.locator('#inbox-cards .queue-row')).to_have_count(0)
            self.page.locator('#pending-close').click()
            send.assert_called_once()
            self.assertEqual(send.call_args.args[0], LOCAL_AI)
            self.assertIn('빛 방향 변경', send.call_args.args[1])

            self.page.get_by_role('button', name='답변 고치기').click()
            statuses.nth(0).click()
            self.page.locator('#save-review').click()
            expect(self.page.locator('#toast')).to_have_text('리뷰를 저장했습니다.')
            # The first save left the same words there. This button is back only when the second one is over.
            expect(self.page.get_by_role('button', name='저장하고 바로 전달', exact=True)).to_be_enabled()
            with self.page.expect_file_chooser() as chooser:
                self.page.get_by_role('button', name='이유 사진 첨부', exact=True).click()
            chooser.value.set_files(str(image))
            expect(self.page.locator('#pending-badge')).to_have_text('1')
            expect(self.page.locator('.attachment-chips img')).to_be_visible()
            expect(self.page.locator('.attachment-chips .attachment-ref')).to_have_text('#1')
            expect(fix).to_have_value(re.compile(r'#1'))
            expect(statuses.nth(0)).to_have_attribute('aria-pressed', 'true')
            self.page.locator('#review-attachment-strip .attachment-remove').click()
            expect(self.page.locator('.attachment-chips img')).to_have_count(0)
            expect(fix).not_to_have_value(re.compile(r'#1'))
            self.assertEqual(self.get('/api/asset', id='Props/Delivery')['review']['markups'], [])
        self.assertEqual(self.errors, [])

    def test_image_sketch_opens_full_image_then_crops_in_draw_mode(self):
        path = f'{ALPHA}/Renders/Preview.png'
        fixture(self.root, path, preview_png(120, 80, bytes((44, 108, 96, 255)) * 120 * 80))
        self.open_preview(path)
        self.page.locator('#stage-tools').get_by_role('button', name='스케치', exact=True).click()
        self.page.wait_for_function("() => document.querySelector('#studio-resolution').textContent === '120 × 80 px'")
        crop = self.page.get_by_role('button', name='영역 따기', exact=True)
        draw = self.page.locator('#studio-draw')
        self.assertEqual(draw.get_attribute('aria-pressed'), 'true')
        # Verify icon-only toolbar controls have crisp SVG icons and accessible names without redundant visible text.
        for btn_id in ('studio-fit', 'studio-crop', 'studio-undo', 'studio-redo', 'studio-clear'):
            btn = self.page.locator(f'#{btn_id}')
            self.assertGreaterEqual(btn.locator('svg').count(), 1)
            self.assertEqual(btn.inner_text().strip(), '')
        crop.click()
        box = self.page.locator('#studio-base').bounding_box()
        x, y, w, h = (box[key] for key in ('x', 'y', 'width', 'height'))
        mouse = self.page.mouse
        mouse.move(x + w / 4, y + h / 4)
        mouse.down()
        mouse.move(x + w * .75, y + h * .75, steps=4)
        mouse.up()
        self.page.get_by_role('heading', name='Preview.png · 영역 스케치').wait_for()
        self.page.wait_for_function("() => document.querySelector('#studio-resolution').textContent.includes('px')")
        width, height = map(int, re.findall(r'\d+', self.page.locator('#studio-resolution').inner_text()))
        self.assertTrue(59 <= width <= 62 and 39 <= height <= 42, (width, height))
        self.assertEqual(draw.get_attribute('aria-pressed'), 'true')
        self.page.locator('#studio-viewport').click()
        self.assertTrue(self.page.locator('#studio-undo').is_enabled())
        self.assertEqual(self.errors, [])

    def test_inbox_location_and_remembered_target_survive_reload(self):
        from playwright.sync_api import expect

        image = f'{ALPHA}/Renders/Alpha.png'
        text = f'{BETA}/Notes.txt'
        fixture(self.root, image, preview_png(12, 12, bytes((72, 132, 180, 255)) * 144))
        fixture(self.root, text, b'No thumbnail')
        self.get('/api/assets')
        self.request('/api/review-inbox', 'POST', dict(items=[
            dict(asset_id='Props/Alpha', summary='실루엣 확인 부탁', file=image),
            dict(asset_id='Props/Beta', file=text),
        ]))
        other = dict(LOCAL_AI, id='22', label='Alternate AI', tab='Other', recommended=False)
        with patch.object(AIBridge, 'targets', return_value=('answered', [LOCAL_AI, other])) as targets:
            self.page.goto(f'http://127.0.0.1:{self.server.server_port}/')
            target = self.page.locator('#ai-target')
            alpha, beta = self.queue_row('Alpha'), self.queue_row('Beta')
            self.page.locator('#pending').click()
            expect(target).to_have_value('21')
            expect(target.locator('[value="21"]')).to_contain_text('(추천)')
            expect(alpha.locator('.queue-line')).to_have_text('실루엣 확인 부탁')
            expect(alpha.get_by_role('button')).to_have_count(2)
            expect(alpha.locator('img')).to_be_visible()
            expect(beta.locator('span.picture-thumb-image')).to_be_visible()
            alpha.locator('.queue-open').press('Space')
            expect(self.page.locator('#stage-surface img')).to_have_attribute('alt', 'Alpha.png')
            beta.locator('.queue-open').press('Enter')
            expect(self.page.locator('#stage-surface')).to_contain_text('No thumbnail')

            target.select_option('22')
            targets.return_value = 'answered', [LOCAL_AI, dict(other, id='99', label='Renamed AI')]
            self.page.reload()
            expect(beta.locator('.queue-open')).to_have_attribute('aria-pressed', 'true')
            expect(self.page.locator('#stage-surface')).to_contain_text('No thumbnail')
            expect(target).to_have_value('99')

            # The choice is gone, and only the same AI fills it again by itself.
            targets.return_value = 'answered', [LOCAL_AI]
            self.page.locator('#ai-refresh').click()
            expect(target).to_have_value('')
            targets.return_value = 'answered', [dict(other, id='100', cwd=str(self.root.parent))]
            self.page.locator('#ai-refresh').click()
            expect(target).to_have_value('')
            targets.return_value = 'answered', [dict(other, id='100')]
            self.page.locator('#ai-refresh').click()
            expect(target).to_have_value('100')
            self.assertEqual(self.errors, [])

    def test_old_server_shows_a_single_restart_notice(self):
        from playwright.sync_api import expect

        self.page.route('**/api/build', lambda route: route.fulfill(status=404, json={'error': '주소를 찾을 수 없습니다.'}))
        self.page.goto(f'http://127.0.0.1:{self.server.server_port}/#inbox')
        notice = self.page.get_by_role('dialog', name='허브를 다시 시작해 주세요')
        expect(notice).to_have_count(1)
        expect(notice).to_be_visible()
        expect(notice.get_by_role('button', name='새로고침')).to_be_visible()
        expect(self.page.get_by_text('주소를 찾을 수 없습니다.', exact=True)).to_have_count(0)

    def test_restarted_server_tells_an_open_page_to_reload(self):
        from playwright.sync_api import expect

        token = 'first-build'
        self.page.route('**/api/build', lambda route: route.fulfill(json={'started': token, 'current': token}))
        self.page.goto(f'http://127.0.0.1:{self.server.server_port}/')
        expect(self.page.locator('#asset-count')).to_contain_text('불러옴')
        token = 'next-build'
        self.page.evaluate("dispatchEvent(new Event('focus'))")
        notice = self.page.get_by_role('dialog', name='페이지를 새로고침해 주세요')
        expect(notice).to_be_visible()
        expect(notice).to_contain_text('허브가 다시 시작됐어요.')

    def test_one_failed_request_leaves_the_review_list_and_says_nothing(self):
        # BUG: one request without an answer emptied the list and asked for a click.
        from playwright.sync_api import expect

        self.queue_pictures('Steady')
        page, row = self.page, self.page.locator('#inbox-cards .queue-row')
        page.goto(f'http://127.0.0.1:{self.server.server_port}/#inbox')
        expect(row).to_have_count(1)
        # Everything the page says from here on.
        page.evaluate("""() => {
          window.said = [];
          for (const id of ['inbox-count', 'connection', 'toast', 'ai-connection-message']) {
            new MutationObserver(() => said.push(document.getElementById(id).textContent))
              .observe(document.getElementById(id), {childList: true, characterData: true, subtree: true});
          }
          window.rows = [];
          new MutationObserver(() => rows.push(document.querySelectorAll('#inbox-cards .queue-row').length))
            .observe(document.getElementById('inbox-cards'), {childList: true});
        }""")
        failed = []
        page.route('**/api/review-queue', lambda route: (failed.append(1), route.abort()), times=1)
        self.queue_pictures('Later')
        # The page follows the change by itself, misses once, and has both requests a moment later without a click.
        expect(row).to_have_count(2, timeout=20_000)
        self.assertEqual((failed, page.evaluate('rows')), ([1], [2]))
        self.assertFalse([words for words in page.evaluate('said') if '못' in words or '않' in words])
        expect(page.locator('#inbox-retry')).to_be_hidden()

    def test_a_lost_connection_is_said_once_and_ends_without_a_click(self):
        # BUG: the list, the delivery history and the AI check each reported the same lost connection.
        from playwright.sync_api import expect

        self.queue_pictures('Kept')
        page, row, bar = self.page, self.page.locator('#inbox-cards .queue-row'), self.page.locator('#connection')
        page.clock.install()
        page.goto(f'http://127.0.0.1:{self.server.server_port}/#inbox')
        expect(row).to_have_count(1)
        expect(bar).to_be_hidden()
        page.route('**/api/**', lambda route: route.abort())
        page.locator('#ai-refresh').click()
        expect(bar).to_have_text('허브가 답하지 않아요. 저절로 다시 연결해요.', timeout=20_000)
        expect(row).to_have_count(1)
        expect(page.locator('#ai-connection-message')).to_be_hidden()
        page.get_by_role('tab', name='전달함').click()
        page.clock.run_for(5_000)
        expect(page.locator('#delivery-retry')).to_be_hidden()
        expect(page.locator('#pending-count')).to_have_text('')
        page.get_by_role('tab', name='검토 대기').click()
        page.clock.run_for(5_000)
        expect(row).to_have_count(1)
        expect(page.locator('#inbox-retry')).to_be_hidden()
        expect(page.locator('#inbox-count')).not_to_contain_text('못했어요')
        # A hub that stays away is named as such, in the same place.
        for _ in range(8):
            page.clock.run_for(15_000)
        expect(bar).to_contain_text('허브가 한동안 답하지 않아요.')
        expect(page.get_by_text('허브가 답하지 않')).to_have_count(0)
        self.queue_pictures('Meanwhile')
        page.unroute('**/api/**')
        page.clock.run_for(31_000)
        expect(row).to_have_count(2)
        expect(bar).to_be_hidden()

    def test_the_library_opens_by_itself_when_the_first_request_got_no_answer(self):
        from playwright.sync_api import expect

        page = self.page
        page.route('**/api/tree', lambda route: route.abort(), times=1)
        page.route('**/api/organization', lambda route: route.abort(), times=1)
        page.goto(f'http://127.0.0.1:{self.server.server_port}/')
        expect(page.locator('#asset-count')).to_contain_text('불러옴')
        expect(page.locator('#pending')).to_be_enabled()
        expect(page.locator('#collection-create')).to_be_enabled()
        expect(page.locator('#organization-warning')).to_have_text('')

    def test_the_library_starts_over_until_the_first_folder_is_there(self):
        # BUG: a first folder that failed left an empty page, and reviews without a library, until a reload.
        from playwright.sync_api import expect

        page, folder = self.page, f'{ART}/Props'
        fixture(self.root, f'{folder}/Opening/Renders/One.txt', b'note')
        address = f'http://127.0.0.1:{self.server.server_port}/?' + urlencode({'folder': folder})
        for fail in (lambda route: route.abort(), lambda route: route.fulfill(status=500, json={'error': 'raw service error'})):
            asked = []
            page.route('**/api/folder?*', lambda route: fail(route) if len(asked) < 2 and not asked.append(1) else route.continue_())
            page.goto(address)
            expect(page.locator('#pending')).to_be_disabled()
            expect(page.locator('#pending')).to_be_enabled(timeout=20_000)
            # The address still names the folder: nobody said that it is gone.
            expect(page.locator('#breadcrumb [aria-current]')).to_have_text('Props')
            self.assertGreater(page.locator('#grid .file-tile').count(), 0)
            page.unroute('**/api/folder?*')
        page.goto(f'http://127.0.0.1:{self.server.server_port}/?' + urlencode({'folder': f'{ART}/Gone'}))
        expect(page.locator('#pending')).to_be_enabled()
        self.assertGreater(page.locator('#grid .file-tile').count(), 0)

    def test_a_read_that_is_never_answered_ends_and_is_repeated(self):
        # BUG: a connection that hung left the page waiting for ever.
        from playwright.sync_api import expect

        page, held = self.page, []
        page.clock.install()
        page.route('**/api/tree', lambda route: held.append(route), times=1)
        page.goto(f'http://127.0.0.1:{self.server.server_port}/')
        self.until_held(held)
        page.clock.run_for(31_000)
        page.clock.run_for(5_000)
        expect(page.locator('#asset-count')).to_contain_text('불러옴')
        expect(page.locator('#pending')).to_be_enabled()

    def test_a_saved_review_is_said_to_be_saved_when_the_list_cannot_be_read(self):
        # BUG: the refresh after a save failed, and the page called that a failed save.
        from playwright.sync_api import expect

        page, picture = self.page, f'{ALPHA}/Renders/Alpha.png'
        fixture(self.root, picture, preview_png(12, 12, bytes((72, 132, 180, 255)) * 144))
        self.open_preview(picture)
        page.route('**/api/folder?*', lambda route: route.abort())
        page.locator('#review-tab').click()
        page.locator('#review-panel button[data-status=approved]').click()
        page.get_by_role('button', name='리뷰 저장', exact=True).click()
        expect(page.locator('#toast')).to_have_text('리뷰를 저장했습니다.')
        expect(page.locator('#toast')).to_have_attribute('data-error', 'false')
        self.assertEqual(self.get('/api/review?' + urlencode({'id': 'Props/Alpha'}))['status'], 'approved')

    def test_a_review_list_that_keeps_failing_says_so_and_can_be_retried(self):
        from playwright.sync_api import expect

        def fail(endpoint):
            self.page.route(f'**/api/{endpoint}', lambda route: route.fulfill(status=500, json={'error': 'raw service error'}))

        fail('review-queue')
        fail('review-deliveries')
        self.page.goto(f'http://127.0.0.1:{self.server.server_port}/')
        self.page.locator('#pending').click()
        expect(self.page.locator('#inbox-count')).to_have_text('검토 대기 목록을 불러오지 못했어요.', timeout=15_000)
        expect(self.page.locator('#connection')).to_be_hidden()
        expect(self.page.locator('#inbox-send')).to_be_disabled()
        expect(self.page.locator('#inbox-copy-prompt')).to_be_disabled()
        expect(self.page.get_by_text('raw service error')).to_have_count(0)
        self.page.unroute('**/api/review-queue')
        self.page.locator('#inbox-retry').click()
        expect(self.page.locator('#review-empty')).to_have_text('검토하거나 전달할 항목이 없어요.')
        expect(self.page.locator('#inbox-count')).to_have_text('')
        expect(self.page.locator('#inbox-retry')).to_be_hidden()
        self.page.get_by_role('tab', name='전달함').click()
        expect(self.page.locator('#pending-count')).to_have_text('전달함을 불러오지 못했어요.', timeout=15_000)
        self.page.unroute('**/api/review-deliveries')
        self.page.locator('#delivery-retry').click()
        expect(self.page.locator('#review-empty')).to_have_text('아직 AI에 전달한 리뷰가 없어요.')
        expect(self.page.locator('#pending-count')).to_have_text('')
        expect(self.page.locator('#delivery-retry')).to_be_hidden()

    def test_review_inbox_shows_queued_assets_and_sends_only_reviewed_subset(self):
        from playwright.sync_api import expect

        self.keep_reasons()
        alpha_img = f'{ALPHA}/Renders/Alpha.png'
        beta_img = f'{BETA}/Renders/Beta.png'
        alpha_file = fixture(self.root, alpha_img, preview_png(12, 12, bytes((72, 132, 180, 255)) * 144))
        beta_file = fixture(self.root, beta_img, preview_png(12, 12, bytes((180, 96, 72, 255)) * 144))
        self.get('/api/assets')
        self.request('/api/review-inbox', 'POST', dict(items=[
            dict(asset_id='Props/Alpha', summary='실루엣 확인 부탁', file=alpha_img),
            dict(asset_id='Props/Beta', summary='색감 확인 부탁'),
        ]))
        with ai_sessions(LOCAL_AI), sending() as send:
            self.page.goto(f'http://127.0.0.1:{self.server.server_port}/')
            expect(self.page.locator('#pending-badge')).to_have_text('2')
            # The button opens the requests without sending anything.
            self.page.locator('#pending').click()
            expect(self.page.locator('#ai-tab-inbox')).to_have_attribute('aria-selected', 'true')
            expect(self.page.locator('#inbox-cards .queue-row')).to_have_count(2)
            self.queue_row('Alpha').locator('.queue-open').click()
            expect(self.page.locator('#review-strip strong')).to_have_text('Alpha')
            expect(self.page.locator('#stage-surface img')).to_have_attribute('alt', 'Alpha.png')
            form = self.page.locator('#review-panel')
            note = form.get_by_role('textbox', name='이유', exact=True)
            # A sketch started from an answer field goes back to it, with #1 in the kept text.
            note.fill('손잡이')
            form.get_by_role('button', name='이유 스케치', exact=True).click()
            self.page.wait_for_function("() => document.querySelector('#studio-resolution').textContent === '12 × 12 px'")
            self.page.locator('#studio-viewport').click()
            self.page.locator('#studio-markup').click()
            expect(self.page.locator('#image-studio')).to_be_hidden()
            expect(form.locator('.attachment-ref')).to_have_text(['#1'])
            expect(note).to_have_value('손잡이 #1 ')
            note.fill('앞부분  뒷부분')
            note.evaluate("el => { el.focus(); el.setSelectionRange(4, 4); }")
            with self.page.expect_file_chooser() as chooser:
                form.get_by_role('button', name='이유 사진 첨부', exact=True).click()
            chooser.value.set_files([str(alpha_file), str(beta_file)])
            expect(form.locator('.attachment-ref')).to_have_text(['#1', '#2', '#3'])
            expect(note).to_have_value('앞부분 #2 #3 뒷부분')
            form.locator('.attachment-ref').first.click()
            expect(note).to_have_value('앞부분 #2 #3 #1 뒷부분')
            # × on the second preview drops #2 from the text and renumbers #3 to #2.
            form.locator('.attachment-remove').nth(1).click()
            expect(form.locator('.attachment-ref')).to_have_text(['#1', '#2'])
            expect(note).to_have_value('앞부분 #2 #1 뒷부분')
            form.locator('.review-buttons').get_by_role('button', name='승인', exact=True).click()
            note.fill('#1 비율 좋고 #2 색감 참고!')
            form.get_by_role('button', name='리뷰 저장', exact=True).click()
            expect(self.page.locator('#review-next')).to_have_text('다음 요청: Beta')
            expect(self.page.locator('#inbox-count')).to_have_text('남은 1건 · 저장됨 1건')
            expect(self.page.locator('#pending-badge')).to_have_text('2')
            self.page.locator('#inbox-send').click()
            expect(self.page.locator('#pending-badge')).to_have_text('1')
            expect(self.page.locator('#ai-mode-tabs').get_by_role('tab')).to_have_text(['검토 대기', '전달함'])
            expect(self.page.locator('#inbox-cards .queue-row')).to_have_count(1)
            expect(self.page.locator('#inbox-cards')).to_contain_text('Beta')
            self.page.get_by_role('tab', name='전달함').click()
            expect(self.page.locator('#pending-cards .queue-row')).to_have_count(1)
            expect(self.page.locator('#review-sent')).to_contain_text('#1 비율 좋고 #2 색감 참고!')
            # The mode, its view and the delivered answer come back after a reload.
            self.page.reload()
            expect(self.page.locator('#pending-cards .queue-row')).to_contain_text('Alpha')
            expect(self.page.locator('#review-sent')).to_be_visible()
            send.assert_called_once()
            self.assertIn('Alpha', send.call_args.args[1])
            self.assertIn('[#1]', send.call_args.args[1])
            self.assertIn('[#2]', send.call_args.args[1])
            self.assertIn('#1 비율 좋고 #2 색감 참고!', send.call_args.args[1])
            self.assertNotIn('Beta', send.call_args.args[1])
        self.assertEqual(self.errors, [])

    def test_disk_refresh_keeps_unchanged_tiles_preview_and_selection(self):
        from playwright.sync_api import expect

        folder = f'{ART}/Props/Refresh'
        kept_file, removed_file = (fixture(self.root, f'{folder}/Work/{name}.png', png((54, 76, 108)))
                                   for name in ('kept', 'removed'))
        self.addCleanup(shutil.rmtree, self.root / folder)
        page = self.page
        page.add_init_script("localStorage.setItem('asset-hub-auto-refresh', 'true')")
        self.open_preview(f'{folder}/Work/kept.png')
        tile = lambda name: page.locator(f'#grid [data-entry="{folder}/Work/{name}.png"]')
        preview = page.locator('#stage-surface img')
        expect(preview).to_be_visible()
        expect(tile('kept').locator('img')).to_be_visible()
        nodes = [locator.element_handle() for locator in (tile('kept'), tile('kept').locator('img'), preview)]
        fixture(self.root, f'{folder}/Work/added.png', png((108, 76, 54)))
        removed_file.unlink()
        expect(tile('added')).to_be_visible(timeout=15000)
        expect(tile('removed')).to_have_count(0)
        self.assertEqual([node.evaluate('node => node.isConnected') for node in nodes], [True] * 3)
        expect(tile('kept').locator('.tile-open')).to_have_attribute('aria-pressed', 'true')
        self.assertEqual(self.errors, [])

    def test_file_tile_menu_closes_with_the_same_trigger(self):
        from playwright.sync_api import expect

        path = f'{ALPHA}/Renders/Menu.png'
        fixture(self.root, path, png((46, 108, 84)))
        self.open_preview(path)
        trigger = self.page.get_by_role('button', name='Menu.png 동작', exact=True)
        tile = self.page.locator('.file-tile').filter(has=trigger)
        tile.hover()
        badge = tile.get_by_text('PNG', exact=True).bounding_box()
        menu_button = trigger.bounding_box()
        self.assertGreaterEqual(menu_button['y'], badge['y'] + badge['height'])
        self.assertAlmostEqual(menu_button['x'] + menu_button['width'], badge['x'] + badge['width'], delta=2)
        trigger.click()
        menu = self.page.get_by_role('menu', name='에셋 동작')
        expect(menu.get_by_role('menuitem').first).to_be_visible()
        expect(trigger).to_have_attribute('aria-expanded', 'true')
        trigger.click()
        expect(menu).not_to_be_visible()
        expect(trigger).to_have_attribute('aria-expanded', 'false')
        expect(trigger).to_be_focused()

    def test_no_engine_omits_filter_chip_and_inspector_section(self):
        from playwright.sync_api import expect

        path = f'{ALPHA}/Renders/NoEngine.png'
        fixture(self.root, path, png((40, 80, 100)))
        config = dict(FIXTURE_CONFIG, engine=None, state_dir=f'{STATE}-no-engine')
        with create_server(self.root, 0, config) as server:
            thread = Thread(target=server.serve_forever, kwargs={'poll_interval': .05}, daemon=True)
            thread.start()
            try:
                query = urlencode({'folder': path.rsplit('/', 1)[0], 'file': path})
                self.page.goto(f'http://127.0.0.1:{server.server_port}/?{query}')
                expect(self.page.locator('#inspector-info')).to_contain_text('NoEngine.png')
                expect(self.page.get_by_role('heading', name='엔진 경로', exact=True)).to_have_count(0)
                self.page.locator('#filter-button').click()
                expect(self.page.locator('#stage-filters [data-value="render"]')).to_be_visible()
                expect(self.page.locator('#stage-filters [data-value="engine"]')).to_have_count(0)
            finally:
                server.shutdown()
                thread.join(1)

    def test_file_menu_keeps_file_actions_and_metadata_copies_resource_paths(self):
        from playwright.sync_api import expect

        folder = f'{ART}/Props/ResourceCopy/Export'
        model, material, texture = [f'{folder}/{name}' for name in ('Surface.obj', 'Surface.mtl', 'Coat Space.png')]
        package = '/Game/Fixtures/ResourceCopy/SM_Surface'
        fixture(self.root, f'{QA}/ContentPaths.json', {'model': {'path': package, 'asset_id': 'Props/ResourceCopy'}})
        fixture(self.root, model, b'mtllib Surface.mtl\nv 0 0 0\nv 1 0 0\nv 1 1 0\nvt 0 0\nvt 1 0\nvt 1 1\nusemtl Coat\nf 1/1 2/2 3/3\n')
        fixture(self.root, material, b'newmtl Coat\nKd 1 1 1\nmap_Kd Coat Space.png\n')
        fixture(self.root, texture, png((46, 108, 84)))
        self.page.context.grant_permissions(['clipboard-read', 'clipboard-write'])
        self.open_preview(model)
        expect(self.page.locator('.meta-field', has_text='TRIS (삼각형)').locator('dd')).to_have_text('1')
        self.page.get_by_role('button', name='Surface.obj 동작', exact=True).click()
        menu = self.page.get_by_role('menu', name='에셋 동작')
        expect(menu.get_by_role('menuitem')).to_have_text([
            '파일 열기', '탐색기에서 폴더 열기', '절대 경로 복사', '저장소 상대 경로 복사', 'PNG 캡처',
        ])
        self.page.keyboard.press('Escape')
        for label, path in [
            ('텍스처 경로 복사: Coat Space.png', texture), ('재질 경로 복사: Coat', material),
            (f'엔진 경로 복사: {package}', package),
        ]:
            copy_button = self.page.get_by_role('button', name=label, exact=True)
            expect(copy_button).to_have_attribute('title', label.split(': ', 1)[0] + ': ' + path)
            copy_button.click()
            expect(self.page.locator('#toast')).to_have_text('경로를 복사했습니다.')
            self.assertEqual(self.page.evaluate('navigator.clipboard.readText()'), path)

    def test_wireframe_details_toggle_topology_and_xray_independently(self):
        from playwright.sync_api import expect

        path = f'{ALPHA}/Export/Quad.obj'
        fixture(self.root, path, b'v 0 0 0\nv 1 0 0\nv 1 1 0\nv 0 1 0\nf 1 2 3 4\n')
        self.open_preview(path)
        mode = self.page.get_by_role('button', name='와이어프레임', exact=True)
        mode.click()
        details = self.page.get_by_role('button', name='와이어프레임 상세 설정')
        xray = self.page.get_by_role('button', name='X-Ray', exact=True)
        expect(xray).not_to_be_visible()
        mode_box, details_box = mode.bounding_box(), details.bounding_box()
        self.assertAlmostEqual(mode_box['x'] + mode_box['width'], details_box['x'], delta=2)
        details.click()
        options = self.page.get_by_role('group', name='와이어프레임 모서리')
        quad = options.get_by_role('button', name='윤곽·사각')
        triangles = options.get_by_role('button', name='삼각형 전체')
        expect(quad).to_have_attribute('aria-pressed', 'true')
        expect(triangles).to_have_attribute('aria-pressed', 'false')
        expect(xray).to_have_attribute('aria-pressed', 'false')
        xray.click()
        triangles.click()
        expect(quad).to_have_attribute('aria-pressed', 'false')
        expect(triangles).to_have_attribute('aria-pressed', 'true')
        expect(xray).to_have_attribute('aria-pressed', 'true')
        quad.click()
        expect(triangles).to_have_attribute('aria-pressed', 'false')
        expect(xray).to_have_attribute('aria-pressed', 'true')
        details.click()
        expect(xray).not_to_be_visible()
        expect(mode).to_have_attribute('aria-pressed', 'true')

    def test_camera_flight_moves_camera_and_orbit_target_without_taking_search_keys(self):
        from math import dist
        from playwright.sync_api import expect

        path = f'{ALPHA}/Export/Quad.obj'
        fixture(self.root, path, b'v 0 0 0\nv 1 0 0\nv 1 1 0\nv 0 1 0\nf 1 2 3 4\n')
        self.open_preview(path)
        canvas = self.page.locator('#stage-surface canvas')
        expect(self.page.locator('#inspector-info')).to_contain_text('삼각형')
        self.page.evaluate("""async () => {
          const {three} = await import('/model-assets.js');
          const {PerspectiveCamera} = await three();
          const lookAt = PerspectiveCamera.prototype.lookAt;
          PerspectiveCamera.prototype.lookAt = function(target, ...args) {
            if (this.fov === 37 && target.isVector3) {
              window.flightPose = [this.position.toArray(), target.toArray()];
            }
            return lookAt.call(this, target, ...args);
          };
        }""")
        key = self.page.keyboard
        canvas.focus()
        canvas.hover()
        key.press('1')
        pose = lambda: self.page.evaluate('flightPose')

        def hold(letter):
            key.down(letter)
            self.page.evaluate('() => new Promise(resolve => setTimeout(resolve, 350))')
            key.up(letter)

        def displacement(before, after, axis, sign):
            deltas = [(end[axis] - start[axis]) * sign for start, end in zip(before, after)]
            self.assertGreater(deltas[0], .04)
            self.assertAlmostEqual(*deltas, delta=1e-5)
            for start, end in zip(before, after):
                for component in set(range(3)) - {axis}:
                    self.assertAlmostEqual(start[component], end[component], delta=1e-5)
            return deltas[0]

        initial = pose()
        hold('w')
        forward = pose()
        normal_distance = displacement(initial, forward, 2, -1)
        hold('d')
        displacement(forward, pose(), 0, 1)
        key.press('Home')
        key.press('1')
        initial = pose()
        key.down('Shift')
        hold('w')
        key.up('Shift')
        self.assertGreater(displacement(initial, pose(), 2, -1), 1.5 * normal_distance)

        # Pause frame time between pointer events so a translation cannot hide an orbit jump.
        self.page.clock.install()
        self.page.clock.pause_at(self.page.evaluate('Date.now() + 150'))
        mouse = self.page.mouse
        bounds = canvas.bounding_box()
        x, y = bounds['x'] + bounds['width'] / 2, bounds['y'] + bounds['height'] / 2

        def front():
            key.press('Home')
            key.press('1')
            return pose()

        def facing(current):
            camera, target = current
            radius = dist(camera, target)
            return [(b - a) / radius for a, b in zip(camera, target)]

        baseline = front()
        key.down('w')
        self.page.clock.run_for(192)
        key.up('w')
        straight = dist(baseline[0], pose()[0])
        self.assertGreater(straight, .06)

        for drag_first in (True, False):
            mouse.move(x, y)
            start = front()
            if drag_first:
                mouse.down()
            key.down('w')
            if not drag_first:
                mouse.down()
            self.assertEqual(pose(), start)
            self.page.clock.run_for(96)
            before_turn = pose()
            mouse.move(x + 30, y + 16)
            turned = pose()
            self.assertLess(dist(turned[0], before_turn[0]), 1e-5)
            self.assertGreater(dist(facing(turned), facing(before_turn)), .12)
            self.assertAlmostEqual(dist(*turned), dist(*start), delta=1e-5)
            self.page.clock.run_for(96)
            still_flying = pose()
            self.assertLess(dist(start[0], still_flying[0]), straight + .02)
            movement = [b - a for a, b in zip(turned[0], still_flying[0])]
            speed = dist(turned[0], still_flying[0])
            self.assertGreater(speed, .02)
            self.assertLess(dist([delta / speed for delta in movement], facing(turned)), 1e-4)

            if drag_first:
                key.up('w')
                self.assertEqual(pose(), still_flying)
                mouse.move(x + 53, y + 20)
                mouse.up()
            else:
                mouse.up()
                self.assertEqual(pose(), still_flying)
                key.up('w')
                self.assertEqual(pose(), still_flying)
                mouse.down()
                mouse.move(x + 53, y + 20)
                mouse.up()
            orbited = pose()
            self.assertLess(dist(orbited[1], still_flying[1]), 1e-5)
            self.assertGreater(dist(orbited[0], still_flying[0]), .15)
            self.assertAlmostEqual(dist(*orbited), dist(*still_flying), delta=1e-5)
        self.page.clock.resume()

        before_search = pose()
        search = self.page.locator('#search')
        search.focus()
        search.press_sequentially('wasd')
        expect(search).to_have_value('wasd')
        self.assertEqual(pose(), before_search)

    def test_hdr_shows_background_for_bundled_and_local_sources_and_restores_preview(self):
        from playwright.sync_api import expect

        path = f'{ALPHA}/Export/Quad.obj'
        fixture(self.root, path, b'v 0 0 0\nv 1 0 0\nv 1 1 0\nv 0 1 0\nf 1 2 3 4\n')
        # A different, flat HDR is sufficient to distinguish the local source from the room.
        fixture(self.root, f'{ALPHA}/Export/Local.hdr', b'#?RADIANCE\nFORMAT=32-bit_rle_rgbe\n\n-Y 4 +X 4\n' + bytes([25, 95, 160, 129]) * 16)
        self.open_preview(path)
        expect(self.page.locator('#inspector-info')).to_contain_text('삼각형')
        canvas = self.page.locator('#stage-surface canvas')
        clip = canvas.bounding_box()
        clip.update(x=clip['x'] + 8, y=clip['y'] + 50, width=50, height=32)
        settings = self.page.get_by_role('button', name='상세 3D 설정')
        settings.click()
        mode = self.page.get_by_role('group', name='배경', exact=True)
        toggle = self.page.get_by_role('switch', name='HDR 적용')
        source = self.page.get_by_role('combobox', name='HDR 환경')

        def background():
            self.page.evaluate('() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))')
            return self.page.screenshot(clip=clip)

        expect(toggle).not_to_be_checked()
        normal = background()
        toggle.click()
        expect(mode).to_be_disabled()
        bundled = background()
        self.assertNotEqual(bundled, normal)
        source.select_option(label='Export/Local.hdr')
        expect(mode).to_be_disabled()
        local = background()
        self.assertNotEqual(local, bundled)
        self.assertNotEqual(local, normal)
        toggle.click()
        expect(mode).to_be_enabled()
        self.assertEqual(background(), normal)

        self.page.set_viewport_size({'width': 640, 'height': 620})
        panel = self.page.locator('.viewer-settings-panel')
        viewport = self.page.locator('#stage-viewport')
        gear = settings.bounding_box()
        box, area = panel.bounding_box(), viewport.bounding_box()
        self.assertGreaterEqual(box['y'], gear['y'] + gear['height'])
        self.assertGreaterEqual(box['x'], area['x'])
        self.assertLessEqual(box['x'] + box['width'], area['x'] + area['width'])
        self.assertLessEqual(box['y'] + box['height'], area['y'] + area['height'])
        self.assertTrue(panel.evaluate('panel => panel.scrollHeight > panel.clientHeight'))
        units = panel.get_by_role('group', name='단위')
        units.get_by_role('button', name='cm', exact=True).click()
        rotation = panel.get_by_role('slider', name='환경 회전')
        expect(rotation).to_have_attribute('aria-valuetext', '145°')
        rotation.press('ArrowRight')
        expect(rotation).to_have_attribute('aria-valuetext', '146°')
        settings.click()
        self.page.get_by_role('button', name='크게 보기', exact=True).click()
        enlarged = self.page.locator('#model-dialog')
        expect(enlarged).to_be_visible()
        enlarged.get_by_role('button', name='상세 3D 설정').click()
        expect(enlarged.get_by_role('slider', name='환경 회전')).to_have_attribute('aria-valuetext', '146°')
        expect(enlarged.get_by_role('button', name='cm', exact=True)).to_have_attribute('aria-pressed', 'true')

    def test_file_scrollbar_and_splitter_use_separate_tracks(self):
        from playwright.sync_api import expect

        for index in range(80):
            fixture(self.root, f'{ALPHA}/Export/Note{index:02}.txt', b'fixture')
        self.open_preview(f'{ALPHA}/Export/Note00.txt')
        grid = self.page.locator('#grid')
        self.page.wait_for_function("""() => {
          const grid = document.querySelector('#grid');
          return grid.scrollHeight > grid.clientHeight;
        }""")
        point = grid.evaluate("""grid => {
          const rect = grid.getBoundingClientRect();
          return {x: rect.left + (grid.clientWidth + grid.offsetWidth) / 2, y: rect.top + 17,
                  gutter: grid.offsetWidth - grid.clientWidth};
        }""")
        self.assertGreater(point['gutter'], 0)
        center = self.page.get_by_role('main')
        right = self.page.get_by_role('complementary', name='에셋 상세')
        rail = self.page.get_by_role('complementary', name='폴더와 모음')
        divider = self.page.get_by_role('separator', name='상세 패널 너비')
        left_divider = self.page.get_by_role('separator', name='폴더 패널 너비').bounding_box()
        horizontal = self.page.get_by_role('separator', name='미리보기 높이').bounding_box()
        widths = lambda: [node.bounding_box()['width'] for node in (rail, center, right)]
        before = widths()
        split = divider.bounding_box()
        rail_box, center_box = rail.bounding_box(), center.bounding_box()
        self.assertLessEqual(rail_box['x'] + rail_box['width'], left_divider['x'])
        self.assertLessEqual(left_divider['x'] + left_divider['width'], center_box['x'])
        self.assertLess(point['x'], split['x'])
        self.assertLessEqual(horizontal['y'] + horizontal['height'], grid.bounding_box()['y'])

        def drag(x, y, dx, dy):
            mouse = self.page.mouse
            mouse.move(x, y)
            mouse.down()
            mouse.move(x + dx, y + dy, steps=8)
            mouse.up()

        drag(point['x'], point['y'], 0, 80)
        self.assertGreater(grid.evaluate('grid => grid.scrollTop'), 50)
        self.assertEqual(widths(), before)
        drag(split['x'] + split['width'] / 2, point['y'], -45, 0)
        expect(divider).to_have_attribute('aria-valuenow', '385')
        self.assertLess(widths()[1], before[1])
        self.assertGreater(widths()[2], before[2])

    def test_meshless_transform_animation_autoplays_and_scrubs(self):
        from playwright.sync_api import expect

        # A meshless scene with two keyed transforms and one static bridge.
        payload = struct.pack('<14f', 0, 1, 0, 0, 0, 0, 0, 0, 0, 1, 0, .7, 1.2, 0)
        model = {
            'asset': {'version': '2.0'}, 'scene': 0, 'scenes': [{'nodes': [0]}],
            'nodes': [{'name': 'Anchor', 'children': [1]}, {'name': 'Bridge', 'children': [2], 'translation': [0, .25, 0]},
                      {'name': 'Tip'}],
            'buffers': [{'byteLength': len(payload)}],
            'bufferViews': [{'buffer': 0, 'byteOffset': offset, 'byteLength': length}
                            for offset, length in ((0, 8), (8, 24), (32, 24))],
            'accessors': [{'componentType': 5126, 'count': 2, 'bufferView': i, 'type': kind}
                          for i, kind in enumerate(('SCALAR', 'VEC3', 'VEC3'))],
            'animations': [{'name': 'Reach', 'samplers': [{'input': 0, 'output': 1}, {'input': 0, 'output': 2}],
                            'channels': [{'sampler': sampler, 'target': {'node': node, 'path': 'translation'}}
                                         for sampler, node in ((0, 0), (1, 2))]}],
        }
        doc = json.dumps(model).encode()
        doc += b' ' * (-len(doc) % 4)
        glb = struct.pack('<4sIII4s', b'glTF', 2, 28 + len(doc) + len(payload), len(doc), b'JSON')
        glb += doc + struct.pack('<I4s', len(payload), b'BIN\0') + payload
        model['buffers'][0]['uri'] = 'data:application/octet-stream;base64,' + b64encode(payload).decode()
        for suffix, contents in (('glb', glb), ('gltf', model)):
            with self.subTest(format=suffix):
                path = f'{BETA}/Reach.{suffix}'
                fixture(self.root, path, contents)
                self.open_preview(path)
                for name, value in (('BONES (본)', '3'), ('CLIPS (클립)', '1')):
                    expect(self.page.locator('.meta-field', has_text=name).locator('dd')).to_have_text(value)
                self.page.wait_for_function("() => Number(document.querySelector('[aria-label=\"클립 탐색\"]').value) > .15")
                self.page.get_by_role('button', name='클립 일시 정지', exact=True).click()
                expect(self.page.get_by_role('button', name='클립 재생', exact=True)).to_be_visible()
                scrub = self.page.get_by_role('slider', name='클립 탐색')
                canvas = self.page.locator('#stage-surface canvas')
                scrub.press('Home')
                first = canvas.screenshot()
                scrub.press('End')
                self.assertNotEqual(first, canvas.screenshot())
                self.assertEqual(self.errors, [])


    def test_settings_link_to_the_preference_page_only_when_one_is_set(self):
        from playwright.sync_api import expect

        page, link = self.page, self.page.locator('#taste-link')
        for address in ('', 'http://127.0.0.1:4174/#taste'):
            with patch.object(self.server.hub.paths, 'taste_url', address):
                page.goto(f'http://127.0.0.1:{self.server.server_port}/')
                page.locator('#hub-settings').click()
                expect(page.locator('#taste-enabled')).to_be_enabled()
                expect(link).to_be_visible(visible=bool(address))
        expect(link).to_have_text('취향 화면 열기')
        expect(link).to_have_attribute('href', address)
        link.scroll_into_view_if_needed()
        self.snapshot('settings-preference-link')
        self.assertEqual(self.errors, [])

    def test_start_parameters_hold_for_one_page_load(self):
        from playwright.sync_api import expect

        path = f'{ALPHA}/Renders/Front.png'
        fixture(self.root, path, png((54, 76, 108), dimensions=(420, 260)))
        page = self.page
        shown = """() => [document.documentElement.lang, document.documentElement.dataset.theme,
            document.getElementById('library-panel').hidden, document.getElementById('inspector').hidden]"""
        saved = """() => ['language', 'theme', 'panel-left', 'panel-right'].map(key => localStorage.getItem('asset-hub-' + key))"""

        def start(**query):
            page.goto(f'http://127.0.0.1:{self.server.server_port}/?' + urlencode({'folder': f'{ALPHA}/Renders', 'file': path, **query}))
            expect(page.locator('#stage-surface img')).to_be_visible()
            return page.evaluate(shown)

        self.assertEqual(start(lang='ja', theme='light', folders='0', details='0'), ['ja', 'light', True, True])
        self.assertEqual(page.evaluate(saved), [None] * 4)
        self.assertEqual(start(), ['ko', 'dark', False, False])
        self.assertEqual(start(lang='xx', theme='none', folders='no', details=''), ['ko', 'dark', False, False])
        # What the user picks on such a page is saved as always.
        start(lang='zh', theme='light', folders='0')
        page.locator('#left-tab').click()
        page.locator('#hub-settings').click()
        page.locator('#theme-select').select_option('midnight')
        self.assertEqual(page.evaluate(saved), [None, 'midnight', 'true', None])
        self.assertEqual(start(theme='light'), ['ko', 'light', False, False])
        self.assertEqual(start(), ['ko', 'midnight', False, False])
        self.assertEqual(self.errors, [])

    def reset_plugins(self):
        def clear():
            for row in self.get('/api/plugins')['plugins']:
                self.request('/api/plugins/' + ('disable' if row['bundled'] else 'remove'), 'POST', {'id': row['id']})
            (self.root / STATE / 'plugins.json').unlink(missing_ok=True)
        clear()
        self.addCleanup(clear)

    def add_plugin(self, code, on=True, **changes):
        self.request('/api/plugins/install?replace=1', 'POST', zipped(plugin(code, **changes)),
                     {'Content-Type': 'application/zip'}, 201)
        key = changes.get('id', 'sample')
        if on:
            row, = (row for row in self.get('/api/plugins')['plugins'] if row['id'] == key)
            self.request('/api/plugins/enable', 'POST', {'id': key, 'fingerprint': row['fingerprint']})

    def snapshot(self, name):
        if folder := os.environ.get('ASSETHUB_SCREENSHOTS'):
            self.page.screenshot(path=Path(folder) / f'{name}.png')

    def test_plugin_is_installed_allowed_used_set_turned_off_and_removed(self):
        from playwright.sync_api import expect

        self.reset_plugins()
        path = f'{ALPHA}/Textures/T_Small.png'
        fixture(self.root, path, png((54, 76, 108), dimensions=(8, 6)))
        page = self.page
        self.open_preview(path)
        expect(page.locator('#stage-surface img')).to_be_visible()
        page.locator('#hub-settings').click()
        row = page.locator('.plugin-row[data-plugin="texture-check"]')
        expect(row.locator('.chip')).to_have_text('예제')
        self.assertEqual(page.locator('.plugin-row[data-state=on]').count(), 0)
        folder = HERE / 'static/plugins/texture-check'
        page.locator('#plugin-zip').set_input_files(dict(name='texture-check.zip', mimeType='application/zip', buffer=zipped(
            {'texture-check/' + file.name: file.read_bytes() for file in folder.iterdir()})))
        expect(page.locator('#plugin-feedback')).to_have_text('텍스처 검사 플러그인을 설치했습니다. 켜기 전까지는 꺼져 있습니다.')
        expect(row.locator('.chip')).to_have_count(0)
        self.snapshot('settings-plugins')

        switch = row.get_by_role('switch', name='텍스처 검사')
        switch.click()
        ask = page.locator('#plugin-about')
        expect(ask).to_contain_text('사용한 파일의 내용 읽기')
        expect(ask).to_contain_text('만든 사람이 적은 이유: 검사 결과를 글자로 복사합니다.')
        expect(switch).not_to_be_checked()
        self.assertEqual(page.locator('.plugin-panels iframe').count(), 0)
        self.snapshot('settings-plugin-permissions')
        ask.get_by_role('button', name='허용하고 켜기').click()
        expect(row).to_have_attribute('data-state', 'on')
        panel = page.frame_locator('.plugin-panels iframe')
        expect(panel.locator('body')).to_contain_text('크기: 8 × 6')
        expect(panel.locator('.bad')).to_have_text('✕ 2의 거듭제곱')

        row.get_by_role('button', name='텍스처 검사 자세히').click()
        page.locator('#plugin-texture-check-max_size').scroll_into_view_if_needed()
        self.snapshot('settings-plugin-options')
        ask.get_by_label('2의 거듭제곱').uncheck()
        expect(panel.locator('.ok')).to_have_text('✓ 4096 이하')
        expect(panel.locator('.bad')).to_have_count(0)
        ask.get_by_label('이름 접두어').fill('SM_')
        ask.get_by_label('이름 접두어').press('Tab')
        expect(panel.locator('.bad')).to_have_text('✕ SM_ 접두어')
        page.keyboard.press('Escape')
        expect(ask).to_be_hidden()
        expect(page.locator('#settings-menu')).to_be_visible()
        expect(row.locator('.plugin-more')).to_be_focused()
        page.keyboard.press('Escape')
        expect(page.locator('#settings-menu')).to_be_hidden()
        page.locator('.plugin-panels').scroll_into_view_if_needed()
        self.snapshot('plugin-panel')

        page.context.grant_permissions(['clipboard-read', 'clipboard-write'])
        tile = page.locator(f'[data-entry="{path}"]')
        tile.locator('.tile-open').click(button='right')
        page.get_by_role('menuitem', name='텍스처 검사 결과 복사').click()
        expect(page.locator('#toast')).to_have_text('텍스처 검사 플러그인이 클립보드에 복사했습니다.')
        self.assertEqual(page.evaluate('navigator.clipboard.readText()'), f'{path}\t8 × 6\tSM_ 접두어')

        tile.locator('.batch-checkbox').check()
        page.locator('#batch-plugins').get_by_role('button', name='텍스처 검사').click()
        report = page.frame_locator('#plugin-dialog iframe')
        expect(report.locator('body')).to_contain_text('문제가 있는 텍스처: 1 / 1')
        report.get_by_role('button', name='texture-check 태그 붙이기').click()
        expect(report.get_by_role('button', name='태그를 붙임')).to_be_visible()
        self.snapshot('plugin-batch-dialog')
        self.assertEqual(json.loads((self.root / STORE).read_text(encoding='utf-8'))['Props/Alpha']['tags'], ['texture-check'])
        report.get_by_role('button', name='T_Small.png').press('Escape')
        expect(page.locator('#plugin-dialog')).to_be_hidden()

        page.locator('#hub-settings').click()
        switch.click()
        expect(row).to_have_attribute('data-state', 'off')
        expect(page.locator('.plugin-panels iframe')).to_have_count(0)
        expect(page.locator('#batch-plugins button')).to_have_count(0)
        # Allowed before, so it turns on again without a question.
        switch.click()
        expect(row).to_have_attribute('data-state', 'on')
        expect(ask).to_be_hidden()
        expect(panel.locator('body')).to_contain_text('크기: 8 × 6')
        row.get_by_role('button', name='텍스처 검사 자세히').click()
        page.once('dialog', lambda dialog: dialog.dismiss())
        remove = ask.get_by_role('button', name='텍스처 검사 제거')
        remove.click()
        expect(row.locator('.chip')).to_have_count(0)
        page.once('dialog', lambda dialog: dialog.accept())
        remove.click()
        # Only the bundled example with the same id is left.
        expect(row.locator('.chip')).to_have_text('예제')
        self.assertEqual(self.errors, [])

    def test_starter_files_from_settings_make_a_working_plugin(self):
        from playwright.sync_api import expect

        self.reset_plugins()
        path = f'{ALPHA}/Renders/Front.png'
        fixture(self.root, path, png((54, 76, 108), dimensions=(420, 260)))
        page = self.page
        self.open_preview(path)
        page.locator('#hub-settings').click()
        page.locator('#plugin-new summary').click()
        page.locator('#plugin-new-id').fill('my-tool')
        page.locator('#plugin-new-name').fill('내 도구')
        page.locator('#plugin-create button').click()
        folder = self.root / STATE / 'plugins/my-tool'
        expect(page.locator('#plugin-feedback')).to_have_text(f'시작 파일을 만들었습니다: {folder}')
        row = page.locator('.plugin-row[data-plugin="my-tool"]')
        switch = row.get_by_role('switch', name='내 도구')
        switch.click()
        page.get_by_role('button', name='취소').click()
        expect(switch).to_be_focused()
        switch.click()
        page.locator('#plugin-about').get_by_role('button', name='허용하고 켜기').click()
        expect(switch).to_be_checked()
        expect(switch).to_be_focused()
        panel = page.frame_locator('.plugin-panels iframe')
        expect(panel.locator('body')).to_contain_text('Front.png: 0.9 KB')
        # Editing a file asks again, as the guide says.
        script = folder / 'main.js'
        script.write_text(script.read_text(encoding='utf-8').replace('Copy path', 'Copy it'), encoding='utf-8')
        page.locator('#plugins-reload').click()
        expect(row).to_have_attribute('data-state', 'changed')
        expect(page.locator('.plugin-panels iframe')).to_have_count(0)
        switch.click()
        page.locator('#plugin-about').get_by_role('button', name='허용하고 켜기').click()
        expect(panel.get_by_role('button', name='Copy it')).to_be_visible()
        page.locator('#language-select').select_option('ja')
        expect(row.locator('.plugin-more')).to_have_text('詳細')
        page.locator('#language-select').select_option('')
        self.assertEqual(self.errors, [])

    def test_viewer_plugin_previews_a_new_file_type_and_saves_a_sheet(self):
        from playwright.sync_api import expect

        self.reset_plugins()
        path = f'{ALPHA}/Export/Blink.aseprite'
        fixture(self.root, path, aseprite([(255, 0, 0, 255), (0, 0, 255, 255), (0, 255, 0, 255)]))
        page = self.page
        self.open_preview(path)
        expect(page.locator('#stage-surface')).to_contain_text('미리보기')
        page.locator('#hub-settings').click()
        row = page.locator('.plugin-row[data-plugin="aseprite-preview"]')
        row.get_by_role('switch').click()
        page.locator('#plugin-about').get_by_role('button', name='허용하고 켜기').click()
        view = page.frame_locator('#stage-surface iframe')
        expect(view.locator('footer')).to_contain_text('/ 3 · 4 × 4')
        page.keyboard.press('Escape')
        view.get_by_role('button', name='일시정지').click()
        slider = view.get_by_role('slider', name='프레임')
        for key, color in (('Home', [255, 0, 0, 255]), ('ArrowRight', [0, 0, 255, 255]), ('End', [0, 255, 0, 255])):
            slider.press(key)
            self.assertEqual(view.locator('canvas').evaluate(
                'canvas => [...canvas.getContext("2d").getImageData(1, 1, 1, 1).data]'), color)
        self.snapshot('plugin-viewer')
        page.locator('[data-action=large]').first.click()
        expect(view.locator('footer')).to_contain_text('/ 3 · 4 × 4')
        view.get_by_role('slider', name='프레임').press('Escape')
        expect(page.locator('#model-dialog')).to_be_hidden()
        page.locator(f'[data-entry="{path}"] .tile-open').click(button='right')
        with page.expect_download() as download:
            page.get_by_role('menuitem', name='PNG 스프라이트 시트로 저장').click()
        self.assertEqual(download.value.suggested_filename, 'Blink-sheet.png')
        self.assertEqual(struct.unpack('>II', Path(download.value.path()).read_bytes()[16:24]), (12, 4))
        self.assertEqual(self.errors, [])
        # A cel that unpacks to more than its own size is refused, not filled into memory.
        path = f'{ALPHA}/Export/Bomb.aseprite'
        fixture(self.root, path, aseprite([(255, 0, 0, 255)], extra=bytes(2**20)))
        self.open_preview(path)
        expect(page.locator('#stage-surface .plugin-error')).to_contain_text('The file is damaged')

    def test_broken_plugins_show_their_error_and_leave_the_hub_working(self):
        from playwright.sync_api import expect

        self.reset_plugins()
        path = f'{ALPHA}/Renders/Front.png'
        fixture(self.root, path, png((54, 76, 108), dimensions=(420, 260)))
        broken = fixture(self.root, f'{STATE}/plugins/bad-manifest/plugin.json', b'{"id": "bad-manifest"}')
        self.assertTrue(broken.is_file())
        self.add_plugin(b'export default {panel() { throw new Error("boom"); }};', id='thrower', name='Thrower')
        self.add_plugin(b'export default {panel() { return new Promise(() => { setTimeout(() => { nothing.here; }, 50); }); }};',
                        id='late', name='Late')
        self.add_plugin(b'this is not JavaScript', id='syntax', name='Syntax')
        self.add_plugin(b'export default {panel(hub) { document.body.textContent = hub.text({en: "fine", ko: "\xec\x9e\x98 \xeb\x90\xa8"}); }};',
                        id='works', name='Works')
        page = self.page
        self.open_preview(path)
        expect(page.locator('#stage-surface img')).to_be_visible()
        expect(page.locator('.plugin-panels .plugin-error')).to_have_count(3)
        expect(page.locator('.plugin-panels')).to_contain_text('Thrower 플러그인이 멈췄습니다: boom')
        expect(page.frame_locator('.plugin-panels iframe').locator('body')).to_have_text('잘 됨')
        page.locator('#hub-settings').click()
        bad = page.locator('.plugin-row[data-plugin="bad-manifest"]')
        expect(bad.locator('.plugin-line')).to_have_text('plugin.json의 “name” 항목을 확인해 주세요.')
        expect(bad.locator('.plugin-state')).to_have_text('오류')
        expect(bad.get_by_role('switch')).to_be_disabled()
        failed = page.locator('.plugin-row[data-plugin=thrower]')
        expect(failed.locator('.plugin-state')).to_have_text('오류')
        failed.locator('.plugin-more').click()
        expect(page.locator('#plugin-about .banner')).to_contain_text('boom')
        page.keyboard.press('Escape')
        page.locator('.plugin-row[data-plugin=thrower]').scroll_into_view_if_needed()
        self.snapshot('settings-plugin-errors')
        page.keyboard.press('Escape')
        # The page goes on: another file opens and a review is saved.
        other = f'{ALPHA}/Renders/Back.png'
        fixture(self.root, other, png((1, 2, 3), dimensions=(20, 20)))
        self.open_preview(other)
        page.locator('#review-tab').click()
        page.locator('#review-panel button[data-status="approved"]').click()
        page.get_by_role('button', name='리뷰 저장', exact=True).click()
        expect(page.locator('#review-save-status')).to_contain_text('저장됨')

    def tops(self, container, selector):
        """Where each element stands in its container, to the pixel, whatever is scrolled."""
        return self.page.locator(container).evaluate("""(box, selector) => {
          const top = box.getBoundingClientRect().top - box.scrollTop;
          return [...box.querySelectorAll(selector)].filter(node => node.checkVisibility() && !node.closest('dialog'))
            .map((node, index) => [`${index} ${node.id || node.className || node.tagName}`, Math.round(node.getBoundingClientRect().top - top)])
            .concat([['height', box.scrollHeight]]);
        }""", selector)

    def test_a_switch_in_the_settings_moves_nothing_around_it(self):
        # BUG: turning a plugin on opened its permissions inside the list and pushed everything below it.
        from playwright.sync_api import expect

        code = b'export default {panel() {}};'
        for width in (1280, 480):
            for lang in ('ko', 'en'):
                with self.subTest(width=width, lang=lang):
                    self.reset_plugins()
                    self.add_plugin(code, on=False, id='long-one', name='A plugin with a name far longer than its row can show',
                                    description='A long description. ' * 9, permissions={'files': 'Reads the file ' * 6},
                                    settings=[dict(key='size', type='number', label='Size', default=2)])
                    self.add_plugin(code, id='second', name='Second')
                    page = self.page
                    page.set_viewport_size(dict(width=width, height=800))
                    page.goto(f'http://127.0.0.1:{self.server.server_port}/?lang={lang}')
                    page.wait_for_selector('#pending:enabled')
                    page.locator('#hub-settings').click()
                    expect(page.locator('#taste-enabled')).to_be_enabled()
                    dialog, row = page.locator('#plugin-about'), page.locator('.plugin-row[data-plugin=long-one]')
                    switch = row.get_by_role('switch')
                    expect(row).to_be_visible()
                    page.locator('#language-issues').evaluate('node => document.fonts.ready')
                    where = lambda: self.tops('#settings-menu', '.settings-row, .plugin-row, .plugin-row *, h3, summary, .settings-tools, .settings-link')
                    before = where()

                    def same(what):
                        after = where()
                        if after != before:
                            self.fail(f'{what}: {[pair for pair in zip(before, after) if pair[0] != pair[1]][:4]}')
                    switch.click()
                    expect(dialog).to_be_visible()
                    expect(switch).not_to_be_checked()
                    same('question')
                    page.keyboard.press('Escape')
                    expect(dialog).to_be_hidden()
                    expect(switch).to_be_focused()
                    expect(switch).not_to_be_checked()
                    for state in ('on', 'off', 'on'):
                        switch.click()
                        if dialog.is_visible():
                            dialog.locator('.primary').click()
                        expect(row).to_have_attribute('data-state', state)
                        expect(dialog).to_be_hidden()
                        same(f'plugin {state}')
                    row.locator('.plugin-more').click()
                    expect(dialog.locator('#plugin-long-one-size')).to_be_visible()
                    same('details')
                    page.locator('#plugin-about-close').click()
                    for box in ('#taste-enabled', '#auto-refresh'):
                        for _ in range(2):
                            page.locator(box).click()
                            expect(page.locator('#taste-enabled')).to_be_enabled()
                            same(box)
                    snow = page.locator('#snow-falling')
                    for name in ('christmas', 'dark'):
                        page.locator('#theme-select').select_option(name)
                        expect(snow).to_be_enabled(enabled=name == 'christmas')
                        same(f'theme {name}')
                    self.assertEqual(self.errors, [])

    def slow_plugin(self):
        """Install a plugin that saves a file 20 seconds after its menu action; return what starts it in a page."""
        from playwright.sync_api import expect

        self.reset_plugins()
        path = f'{ALPHA}/Renders/Front.png'
        fixture(self.root, path, png((54, 76, 108), dimensions=(420, 260)))
        self.add_plugin(b'export default {actions: {async save(hub) { await hub.notify("started"); '
                        b'await new Promise(done => setTimeout(done, 20000)); await hub.download("late.txt", "x"); }}};',
                        id='slow', name='Slow', permissions={'download': 'Saves'},
                        contributes={'actions': [{'id': 'save', 'label': 'Save late'}]})

        def start(page):
            page.clock.install()
            page.goto(f'http://127.0.0.1:{self.server.server_port}/?' +
                      urlencode({'folder': path.rsplit('/', 1)[0], 'file': path}))
            page.locator(f'[data-entry="{path}"] .tile-open').click(button='right')
            page.get_by_role('menuitem', name='Save late').click()
            expect(page.locator('#toast')).to_have_text('Slow: started')
        return start

    def turn_off_slow(self, page):
        page.locator('#hub-settings').click()
        page.locator('.plugin-row[data-plugin=slow]').get_by_role('switch').click()

    def test_plugin_turned_off_while_it_works_gets_nothing_more(self):
        from playwright.sync_api import expect

        start = self.slow_plugin()
        page, downloads = self.page, []
        page.on('download', lambda item: downloads.append(item.suggested_filename))
        start(page)
        with page.expect_download():
            page.clock.fast_forward(21000)
        expect(page.locator('iframe')).to_have_count(0)
        start(page)
        self.turn_off_slow(page)
        expect(page.locator('#toast')).to_have_text('Slow 플러그인이 멈췄습니다: 꺼져 있는 플러그인입니다.')
        self.assertEqual(page.locator('iframe').count(), 0)
        page.clock.fast_forward(21000)
        page.wait_for_timeout(300)
        self.assertEqual(downloads, ['late.txt'])
        self.assertEqual(self.errors, [])

    def test_plugin_turned_off_in_another_window_gets_nothing_more(self):
        from playwright.sync_api import expect

        start, stopped = self.slow_plugin(), 'Slow 플러그인이 멈췄습니다: 꺼져 있는 플러그인입니다.'
        context = self.browser.new_context(viewport={'width': 1440, 'height': 900}, locale='ko-KR')
        self.addCleanup(context.close)
        here, beside, downloads = context.new_page(), context.new_page(), []
        here.on('download', lambda item: downloads.append(item.suggested_filename))
        # Another browser: nothing tells this window, so the server has to refuse.
        start(here)
        self.open_preview(f'{ALPHA}/Renders/Front.png')
        self.turn_off_slow(self.page)
        expect(self.page.locator('.plugin-row[data-plugin=slow]')).to_have_attribute('data-state', 'off')
        self.assertEqual(here.locator('iframe').count(), 1)
        here.clock.fast_forward(21000)
        expect(here.locator('#toast')).to_have_text(stopped)
        expect(here.locator('iframe')).to_have_count(0)
        # Another window of the same browser: it stops at once.
        row = self.get('/api/plugins')['plugins'][0]
        self.request('/api/plugins/enable', 'POST', {'id': row['id'], 'fingerprint': row['fingerprint']})
        beside.goto(f'http://127.0.0.1:{self.server.server_port}/')
        start(here)
        self.turn_off_slow(beside)
        expect(here.locator('#toast')).to_have_text(stopped)
        expect(here.locator('iframe')).to_have_count(0)
        here.wait_for_timeout(300)
        self.assertEqual(downloads, [])

    def test_plugin_that_never_starts_or_finishes_is_stopped(self):
        from playwright.sync_api import expect

        self.reset_plugins()
        path = f'{ALPHA}/Renders/Front.png'
        fixture(self.root, path, png((54, 76, 108), dimensions=(420, 260)))
        self.add_plugin(b'await new Promise(() => {}); export default {panel() {}};', id='never-loads', name='Loads')
        self.add_plugin(b'export default {panel() { document.body.textContent = "waiting"; return new Promise(() => {}); }};',
                        id='never-ends', name='Ends')
        self.add_plugin(b'export default {panel() { document.body.textContent = "fine"; }};', id='works', name='Works')
        page = self.page
        page.clock.install()
        self.open_preview(path)
        frames, errors = page.locator('.plugin-panels iframe'), page.locator('.plugin-panels .plugin-error')
        expect(frames).to_have_count(3)
        expect(page.frame_locator('.plugin-panels iframe[title=Works]').locator('body')).to_have_text('fine')
        expect(page.frame_locator('.plugin-panels iframe[title=Ends]').locator('body')).to_have_text('waiting')
        expect(errors).to_have_count(0)
        page.clock.fast_forward(11000)
        expect(errors).to_have_text(['Loads 플러그인이 멈췄습니다: 제시간에 응답하지 않았습니다.'])
        page.clock.fast_forward(61000)
        expect(errors).to_have_count(2)
        expect(frames).to_have_count(1)
        expect(page.frame_locator('.plugin-panels iframe').locator('body')).to_have_text('fine')
        self.assertEqual(self.errors, [])

    def test_plugin_frame_cannot_reach_the_hub_or_another_origin(self):
        from playwright.sync_api import expect

        self.reset_plugins()
        path = f'{ALPHA}/Renders/Front.png'
        fixture(self.root, path, png((54, 76, 108), dimensions=(420, 260)))
        with outside_page('') as (outside, asked):
            code = """
export default {async panel(hub, context) {
  const outside = '%s', tries = {
    hub: () => fetch(new URL('/api/assets', document.baseURI)), fetch: () => fetch(outside + '/fetch'),
    beacon: () => { if (!navigator.sendBeacon(outside + '/beacon', 'x')) throw 0; },
    script: () => import(outside + '/script.js'), parent: () => parent.document.title, storage: () => localStorage.length,
    socket: () => new Promise((resolve, reject) => { const s = new WebSocket(outside.replace('http', 'ws')); s.onopen = resolve; s.onerror = reject; }),
    image: () => new Promise((resolve, reject) => { const i = new Image(); i.onload = resolve; i.onerror = reject; i.src = outside + '/image.png'; }),
    frame: () => new Promise((resolve, reject) => { const f = document.createElement('iframe'); f.src = outside + '/frame'; document.body.append(f); setTimeout(reject, 300); }),
    top: () => { top.location = outside + '/top'; }, popup: () => { if (!open(outside + '/popup')) throw 0; },
    file: () => hub.readFile(context.file), tag: () => hub.addTag(context.assets[0].id, 'x'), other: () => hub.open('Outside.png'),
  }, open_ = [];
  for (const [name, run] of Object.entries(tries)) { try { await run(); open_.push(name); } catch {} }
  document.body.textContent = 'got: ' + open_.join(' ');
  if (hub.settings.leave) location = outside + '/leave?' + encodeURIComponent(context.file);
}};""" % outside
            settings = [dict(key='leave', type='boolean', label='Leave', default=False)]
            self.add_plugin(code.encode(), settings=settings)
            page = self.page
            self.open_preview(path)
            frame = page.frame_locator('.plugin-panels iframe')
            expect(frame.locator('body')).to_contain_text('got:')
            # sendBeacon reports that it queued the request; the policy still stops it, as the log below shows.
            self.assertIn(frame.locator('body').inner_text().split(':')[1].split(), ([], ['beacon'], ['top'], ['beacon', 'top']))
            self.assertIn('folder=', page.url)
            self.request('/api/plugins/settings', 'POST', dict(id='sample', values={'leave': True}))
            page.reload()
            expect(page.locator('.plugin-panels .plugin-error')).to_contain_text('다른 페이지를 열려고 했습니다.')
            self.assertEqual(asked, [])

    def test_hub_reviews_and_plugins_work_inside_an_allowed_page(self):
        from playwright.sync_api import expect

        self.reset_plugins()
        path = f'{ALPHA}/Renders/Front.png'
        fixture(self.root, path, png((54, 76, 108), dimensions=(420, 260)))
        query = urlencode({'folder': path.rsplit('/', 1)[0], 'file': path})
        self.request('/api/plugins/disable', 'POST', {'id': 'texture-check'})
        page = self.page
        address = f'http://127.0.0.1:{self.server.server_port}/?{query}'
        frame = f'<iframe id="hub" src="{address.replace("&", "&amp;")}" style="width:1400px;height:860px"></iframe>'
        with outside_page(frame) as (outside, _):
            page.goto(outside)
            page.wait_for_timeout(500)
            self.assertEqual(page.frame_locator('#hub').locator('#stage-surface').count(), 0)
            with patch.object(self.server.hub.paths, 'embed_origins', [outside]):
                page.goto(outside)
                hub = page.frame_locator('#hub')
                expect(hub.locator('#stage-surface img')).to_be_visible()
                hub.locator('#review-tab').click()
                hub.locator('#review-panel button[data-status="approved"]').click()
                hub.get_by_role('button', name='리뷰 저장', exact=True).click()
                expect(hub.locator('#review-save-status')).to_contain_text('저장됨')
                self.assertEqual(json.loads((self.root / STORE).read_text(encoding='utf-8'))['Props/Alpha']['status'], 'approved')
                hub.locator('#hub-settings').click()
                row = hub.locator('.plugin-row[data-plugin="texture-check"]')
                row.get_by_role('switch').click()
                hub.locator('#plugin-about').get_by_role('button', name='허용하고 켜기').click()
                expect(hub.frame_locator('.plugin-panels iframe').locator('body')).to_contain_text('크기: 420 × 260')
                self.snapshot('embedded-hub')


class ProjectAndCLI(unittest.TestCase):
    def start(self, cwd, *args):
        # Match Ctrl+C without requiring a Windows console.
        wrapper = ('import _thread,runpy,sys,threading; from pathlib import Path; '
                   'sys.argv=sys.argv[1:]; sys.path.insert(0,str(Path(sys.argv[0]).parent)); '
                   'threading.Thread(target=lambda: (sys.stdin.buffer.read(1),_thread.interrupt_main()),daemon=True).start(); '
                   'runpy.run_path(sys.argv[0],run_name="__main__")')
        child = subprocess.Popen(
            [sys.executable, '-B', '-c', wrapper, str(HERE / 'server.py'), '--no-browser', '--port', '0', *args], cwd=cwd,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
        def stop():
            with child:
                _, error = child.communicate(b'\n', timeout=5)
            self.assertEqual(child.returncode, 0, error)
        self.addCleanup(stop)
        queue = Queue()
        Thread(target=lambda: queue.put(child.stdout.readline()), daemon=True).start()
        startup = queue.get(timeout=60).decode()
        port = int(re.search(r'http://127\.0\.0\.1:(\d+)', startup)[1])
        return HTTPConnection('127.0.0.1', port, timeout=3), startup

    def temp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        return Path(temp.name).resolve()

    def fetch(self, connection, path, body=None, *, method=None, mime='application/json', expected=200):
        connection.request(method or ('POST' if body is not None else 'GET'), path,
                           json.dumps(body) if isinstance(body, dict) else body,
                           {'X-Asset-Hub': '1', 'Content-Type': mime})
        with connection.getresponse() as response:
            data = response.read()
            self.assertEqual(response.status, expected, data)
            return json.loads(data) if response.getheader('Content-Type').startswith('application/json') else data

    def test_embed_origin_and_no_plugins_options(self):
        root = self.temp()
        connection, _ = self.start(root, '--dir', str(root), '--embed-origin', 'http://127.0.0.1:4174',
                                   '--embed-origin', 'http://localhost:4175', '--no-plugins')
        with closing(connection):
            connection.request('GET', '/')
            with connection.getresponse() as response:
                response.read()
                self.assertTrue(response.getheader('Content-Security-Policy').endswith(
                    'frame-ancestors http://127.0.0.1:4174 http://localhost:4175'))
            self.assertTrue(self.fetch(connection, '/api/plugins')['disabled'])
        result = subprocess.run([sys.executable, '-B', str(HERE / 'server.py'), '--no-browser', '--port', '0', '--dir', str(root),
                                 '--embed-origin', 'http://example.com:4174'], cwd=root, capture_output=True, timeout=10)
        self.assertEqual(result.returncode, 1)
        self.assertIn(b'embed_origins', result.stderr)

    def test_a_second_hub_on_a_port_in_use_stops_and_names_it(self):
        # BUG: Windows let both hubs serve the same port, and whoever asked got either of them.
        first, second = self.temp(), self.temp()
        connection, _ = self.start(first, '--dir', str(first), '--title', 'First hub')
        with closing(connection):
            result = subprocess.run([sys.executable, '-B', str(HERE / 'server.py'), '--no-browser', '--port', str(connection.port),
                                     '--dir', str(second), '--title', 'Second hub'], cwd=second, capture_output=True, timeout=60)
            self.assertEqual((result.returncode, result.stdout), (1, b''), result.stderr)
            self.assertIn(f'Port {connection.port} cannot be used'.encode(), result.stderr)
            self.assertEqual(self.fetch(connection, '/api/config')['title'], 'First hub')

    # Tier 1: standalone mode scopes reads to the selected folder and writes state to its default directory.
    def test_dir_mode_catalog_reviews_and_hidden_folders_without_config(self):
        cwd = self.temp()
        root = cwd / 'DemoAssets'
        fixture(cwd, 'hub_config.json', dict(title='Not loaded in --dir mode', roots={'Other': 'Elsewhere'}))
        fixture(root, 'Props/Bench/Bench.obj', b'v 0 0 0')
        for name in ('.git', '.assethub', '__pycache__', 'node_modules'):
            fixture(root, f'{name}/hidden.png', png((10, 20, 30)))
        connection, startup = self.start(cwd, '--dir', str(root))
        with closing(connection):
            self.assertIn('GameAssetHub:', startup)
            self.assertIn(b'id="inspector"', self.fetch(connection, APP_PATH))
            self.assertEqual(self.fetch(connection, '/api/config'), {
                'title': 'GameAssetHub', 'engine': None, 'markup_prefix': '.assethub/markups/', 'project': project_identity(root.resolve())})
            catalog = self.fetch(connection, '/api/assets')
            self.assertEqual([asset['id'] for asset in catalog['assets']], ['Props/Bench'])
            self.assertNotIn('engine_sync', catalog)
            self.assertNotIn('engine', catalog['assets'][0]['stages'])
            library, = self.fetch(connection, '/api/tree')
            self.assertEqual((library['name'], library['path']), ('DemoAssets', '.'))
            self.assertEqual([folder['path'] for folder in self.fetch(connection, '/api/folder?path=.')['folders']], ['Props'])
            self.fetch(connection, '/api/engine-sync', expected=404)
            result = self.fetch(connection, '/api/review', dict(project=catalog['project'], asset_id='Props/Bench', status='approved'))
            self.assertEqual(read_json(root / '.assethub' / REVIEW_FILE)['Props/Bench'],
                             {key: value for key, value in result.items() if key != 'round_state'})
        self.assertFalse((root / 'hub_config.json').exists())

    def test_config_sets_title_state_and_defaults_to_unreal_registry(self):
        root = self.temp()
        fixture(root, 'hub_config.json', FIXTURE_CONFIG)
        fixture(root, f'{ALPHA}/SM_Alpha.obj')
        fixture(root, f'{CONTENT}/Props/Alpha/SM_Alpha.uasset')
        fixture(root, f'{QA}/ContentPaths.json', {'asset': {'path': '/Game/Props/Alpha/SM_Alpha'}})
        fixture(root, LEGACY_STORE, {'Props/Alpha': {'status': 'hold'}})
        connection, startup = self.start(root)
        with closing(connection):
            self.assertIn(FIXTURE_CONFIG['title'], startup)
            listing = self.fetch(connection, '/api/assets')
            self.assertEqual((listing['title'], listing['engine'], listing['markup_prefix'], listing['engine_sync']),
                             (FIXTURE_CONFIG['title'], {'id': 'unreal', 'name': 'Unreal Engine'}, f'{MARKUPS}/', 'ready'))
            self.assertEqual(listing['assets'][0]['status'], 'hold')
            result = self.fetch(connection, '/api/asset?id=Props%2FAlpha')
            self.assertEqual(result['links'], [{'path': '/Game/Props/Alpha/SM_Alpha', 'source': 'ContentPaths.json',
                                                'kind': 'package', 'exists': True}])
            self.fetch(connection, '/api/review', dict(project=listing['project'], asset_id='Props/Alpha', status='approved'))
            snippet = self.fetch(connection, '/api/ai/mcp-config')['omp']
            entry = json.loads(snippet)['mcpServers']['game-asset-hub']
            response, = mcp_exchange([entry['command'], *entry['args']], [mcp_call(1, 'get_asset_review',
                                                                                  asset_id_or_path='Props/Alpha')])
            self.assertEqual(mcp_result(response)['review']['status'], 'approved')
            self.assertEqual(mcp_result(response)['asset']['links'], result['links'])
            self.assertIn('engine', mcp_result(response)['asset']['stages'])
        self.assertEqual(read_json(root / STORE)['Props/Alpha']['status'], 'approved')
        self.assertEqual(read_json(root / LEGACY_STORE)['Props/Alpha']['status'], 'hold')

    def test_engine_adapters_link_exact_source_names_and_use_project_paths(self):
        cases = (
            ('unreal', 'Unreal Engine', 'Project/Content', 'Models/pArT.uasset', '/Game/Models/pArT', {}),
            ('unity', 'Unity', 'Project/Assets', 'Models/pArT.prefab', 'Assets/Models/pArT.prefab', {}),
            ('godot', 'Godot', 'Project/assets', 'Models/pArT.tscn', 'res://assets/Models/pArT.tscn', {}),
            ('custom', 'Custom', 'Project/Data', 'Models/pArT.BIN3D', 'asset://game/Models/pArT.BIN3D',
             {'engine_extensions': ['.bin3d'], 'engine_prefix': 'asset://game'}),
        )
        for engine, name, content, engine_file, path, options in cases:
            with self.subTest(engine=engine):
                root = self.temp()
                fixture(root, 'hub_config.json', dict(roots={'Art': 'Source'}, engine=engine, content=content, **options))
                fixture(root, 'Source/Props/Item/Part.fbx')
                fixture(root, 'Source/Props/Unlinked/Other.fbx')
                fixture(root, f'{content}/{engine_file}')
                fixture(root, f'{content}/Models/Part.meta')
                fixture(root, f'{content}/.internal/{engine_file}')
                if engine == 'godot':
                    fixture(root, 'Project/project.godot', b'')
                connection, _ = self.start(root)
                with closing(connection):
                    listing = self.fetch(connection, '/api/assets')
                    self.assertEqual(listing['engine'], {'id': engine, 'name': name})
                    self.assertEqual({row['id'] for row in listing['assets'] if 'engine' in row['stages']}, {'Props/Item'})
                    detail = self.fetch(connection, '/api/asset?id=Props%2FItem')
                    self.assertEqual([(row['path'], row['exists']) for row in detail['links']], [(path, True)])
                    context = self.fetch(connection, '/api/file-context?id=Props%2FItem')
                    self.assertEqual(context['engine_paths'], [path])
                    removed = root / content / engine_file
                    removed.unlink()
                    self.assertNotEqual(self.fetch(connection, '/api/catalog/signature')['signature'], listing['signature'])
                    self.assertEqual(self.fetch(connection, '/api/engine-sync')['assets'], {})

    def test_custom_no_prefix_and_explicit_no_engine(self):
        root = self.temp()
        source = 'Source/Props/Item/Part.obj'
        fixture(root, source)
        fixture(root, 'GameData/Part.pack')
        fixture(root, 'GameData/Part.meta')
        common = dict(roots={'Art': 'Source'}, content='GameData')
        config = fixture(root, 'hub_config.json', dict(common, engine='custom', engine_extensions=['.pack']))
        first, _ = self.start(root)
        with closing(first):
            detail = self.fetch(first, '/api/asset?id=Props%2FItem')
            self.assertEqual([row['path'] for row in detail['links']], ['Part.pack'])
        fixture(root, config.name, dict(common, engine=None, state_dir='.assethub-no-engine'))
        second, _ = self.start(root)
        with closing(second):
            listing = self.fetch(second, '/api/assets')
            self.assertIsNone(listing['engine'])
            self.assertNotIn('engine_sync', listing)
            self.assertNotIn('engine', listing['assets'][0]['stages'])
            self.fetch(second, '/api/engine-sync', expected=404)

    def test_external_state_attachment_uses_safe_relative_ref_and_persists(self):
        cwd = self.temp()
        root, state = cwd / 'Assets', cwd / 'SharedState'
        fixture(root, 'Props/Lamp/Lamp.obj')
        connection, _ = self.start(cwd, '--dir', str(root), '--title', 'Lighting', '--state-dir', str(state))
        with closing(connection):
            self.assertEqual(self.fetch(connection, '/api/config'), {
                'title': 'Lighting', 'engine': None, 'markup_prefix': '.assethub/markups/',
                'project': project_identity(root.resolve(), state_dir=state.resolve())})
            pixels = png((10, 20, 30))
            item = self.fetch(connection, '/api/save-markup?asset_id=Props%2FLamp&kind=reference', pixels,
                              mime='image/png', expected=201)['attachment']
            ref = item['path']
            self.assertTrue(ref.startswith('.assethub/markups/'))
            file = state / 'markups' / ref.rsplit('/', 1)[1]
            self.assertEqual(file.read_bytes(), pixels)
            self.assertEqual(self.fetch(connection, '/api/file?' + urlencode({'path': ref})), pixels)
            self.assertEqual(read_json(state / REVIEW_FILE)['Props/Lamp']['markups'], [item])
            self.fetch(connection, '/api/review-attachment?' + urlencode({'asset_id': 'Props/Lamp', 'path': ref}),
                       method='DELETE')
            self.assertFalse(file.exists())
            self.assertFalse((root / '.assethub').exists())

    def test_multi_root_namespaces_and_recent_library_filter(self):
        root = self.temp()
        fixture(root, 'hub_config.json', dict(roots={'Drafts': 'drafts', 'Approved': 'approved'},
                                             state_dir='drafts/local_state', content='Cooked'))
        for folder in ('drafts', 'approved'):
            fixture(root, f'{folder}/Props/Bench/Bench.obj', b'v 0 0 0')
        fixture(root, 'drafts/local_state/unlisted.png', png((10, 20, 30)))
        connection, _ = self.start(root)
        with closing(connection):
            result = self.fetch(connection, '/api/assets')
            self.assertEqual({asset['id'] for asset in result['assets']}, {'Drafts/Props/Bench', 'Approved/Props/Bench'})
            self.assertEqual(result['engine'], {'id': 'unreal', 'name': 'Unreal Engine'})
            self.assertEqual(result['engine_sync'], 'unconfigured')
            self.assertNotIn(msg('could_not_find_the_linked_projects_file'), result['warnings'])
            recent = self.fetch(connection, '/api/recent?root=Drafts')
            self.assertEqual([file['path'] for file in recent['files']], ['drafts/Props/Bench/Bench.obj'])


def mcp_message(method, request_id=None, **params):
    return {'jsonrpc': '2.0', 'method': method, 'params': params,
            **({'id': request_id} if request_id is not None else {})}


def mcp_call(request_id, name, **arguments):
    return mcp_message('tools/call', request_id, name=name, arguments=arguments)


def mcp_exchange(command, messages, *, framed=False, env=None, cwd=None):
    def packet(message):
        body = json.dumps(message, ensure_ascii=False).encode()
        return f'Content-Length: {len(body)}\r\n\r\n'.encode() + body if framed else body + b'\n'

    request = b''.join(packet(message) if not isinstance(message, bytes) else message for message in messages)
    result = subprocess.run(command, input=request, capture_output=True, timeout=60, env=env, cwd=cwd, check=True)
    if result.stderr:
        raise AssertionError(result.stderr.decode(errors='replace'))
    if not framed:
        return [json.loads(line) for line in result.stdout.splitlines()]
    replies = []
    stream = BytesIO(result.stdout)
    while header := stream.readline():
        length = int(header.removeprefix(b'Content-Length: '))
        if stream.readline() != b'\r\n':
            raise AssertionError('Missing MCP header separator')
        replies.append(json.loads(stream.read(length)))
    return replies


def mcp_result(reply):
    item, = reply['result']['content']
    return json.loads(item['text'])


class MCPServer(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name).resolve()
        self.config = fixture(self.root, 'hub_config.json', FIXTURE_CONFIG)
        self.command = [sys.executable, '-B', str(HERE / 'mcp_server.py')]
        self.alpha = 'Props/Alpha'
        self.beta = 'Props/Beta'
        self.model = fixture(self.root, f'{ALPHA}/Work/Alpha.obj')
        fixture(self.root, f'{BETA}/Renders/Beta.png')
        self.markups = []
        for kind in ('3d_sketch', 'image_markup', 'reference', 'photo'):
            ref = f'{MARKUPS}/{kind}.png'
            fixture(self.root, ref, png((10, 20, 30)))
            self.markups.append(dict(path=ref, kind=kind))
        # Exercise migration from the previous store inside the configured state directory.
        self.old_store = fixture(self.root, f'{STATE}/reviews.json', {
            self.alpha: dict(status='changes', notes='초기 메모', tags=['재질'], markups=self.markups),
            self.beta: dict(status='hold', sent_at='2026-01-01T00:00:00Z'),
        })

    def test_stdio_tools_share_catalog_and_preserve_previous_store(self):
        for framed, version in ((False, '2025-03-26'), (True, '2024-11-05')):
            with self.subTest(framed=framed):
                client = self.command + ['--config', str(self.config)] if framed else self.command + ['--root', str(self.root)]
                # Leave the status and note in their original state for the next transport.
                messages = [mcp_message('initialize', 1, protocolVersion=version, capabilities={}, clientInfo={'name': 'test', 'version': '1'}),
                            mcp_message('notifications/initialized'), mcp_message('ping', 'ping'), mcp_message('tools/list', 2),
                            mcp_call(3, 'list_pending_reviews'), mcp_call(4, 'get_asset_review', asset_id_or_path=str(self.model)),
                            mcp_call(5, 'list_assets', folder='Props', kind='model', query='재질 Alpha', sort='name-asc', limit=1),
                            mcp_call(6, 'get_hub_status'),
                            mcp_call(7, 'update_review_status', asset_id_or_path=f'{ALPHA}/Work/Alpha.obj',
                                     status='hold', note='메모 추가', append_note=True),
                            mcp_call(8, 'list_pending_reviews', status='hold', include_attachments=False, unsent_only=True),
                            mcp_call(9, 'update_review_status', asset_id_or_path=self.alpha, status='changes', note='초기 메모')]
                responses = {reply['id']: reply for reply in mcp_exchange(client, messages, framed=framed)}
                self.assertEqual(set(responses), {1, 'ping', 2, 3, 4, 5, 6, 7, 8, 9})
                self.assertEqual(responses[1]['result']['protocolVersion'], version)
                self.assertIn('tools', responses[1]['result']['capabilities'])
                self.assertEqual(responses['ping']['result'], {})
                tools = {tool['name']: tool['inputSchema'] for tool in responses[2]['result']['tools']}
                self.assertEqual(set(tools), {'list_pending_reviews', 'get_asset_review', 'list_assets',
                                              'get_hub_status', 'update_review_status', 'request_asset_review', 'acknowledge_review',
                                              'ask_questions', 'withdraw_question'})
                self.assertEqual(tools['update_review_status']['required'], ['asset_id_or_path', 'status'])
                row, = mcp_result(responses[3])['reviews']
                self.assertEqual((row['asset_id'], row['path'], row['status'], row['note'], row['tags'], row['sent_at']),
                                 (self.alpha, ALPHA, 'changes', '초기 메모', ['재질'], None))
                self.assertEqual({(item['kind'], item['absolute_path']) for item in row['attachments']},
                                 {(item['kind'], str(self.root / item['path'])) for item in self.markups})
                detail = mcp_result(responses[4])
                self.assertEqual(detail['asset']['files'][0]['path'], f'{ALPHA}/Work/Alpha.obj')
                self.assertEqual(detail['attachments'], row['attachments'])
                self.assertEqual(detail['review']['note'], row['note'])
                listing = mcp_result(responses[5])
                self.assertEqual([asset['id'] for asset in listing['assets']], [self.alpha])
                self.assertEqual(listing['total'], 1)
                status = mcp_result(responses[6])
                self.assertEqual((status['root'], status['roots']['SourceArt'], status['asset_count']),
                                 (str(self.root), str(self.root / ART), 2))
                self.assertEqual((status['pending_count'], status['unsent_count']), (2, 1))
                self.assertEqual(status['config']['config_path'], str(self.config))
                amended = mcp_result(responses[7])['review']
                self.assertEqual((amended['status'], amended['note'], amended['sent_at']), ('hold', '초기 메모\n메모 추가', None))
                self.assertTrue(amended['updated_at'])
                pending, = mcp_result(responses[8])['reviews']
                self.assertEqual(pending['asset_id'], self.alpha)
                self.assertNotIn('attachments', pending)
        self.assertEqual(read_json(self.old_store)[self.alpha]['status'], 'changes')
        saved = read_json(self.root / STORE)[self.alpha]
        self.assertEqual((saved['status'], saved['notes'], saved['markups']), ('changes', '초기 메모', self.markups))
        self.assertEqual(list((self.root / STATE).glob('.reviews-*.tmp')), [])

    def test_protocol_and_argument_errors_are_recoverable(self):
        messages = [b'{not JSON}\n', [], mcp_message('initialize', 1, protocolVersion='future'),
                    [mcp_message('notifications/initialized'), mcp_message('unknown', 2), mcp_message('ping', 3)],
                    mcp_call(4, 'update_review_status', asset_id_or_path=self.alpha, status='bad'),
                    mcp_call(5, 'list_assets', limit=True), mcp_call(6, 'get_asset_review', asset_id_or_path='../outside')]
        replies = mcp_exchange(self.command + ['--config', str(self.config)], messages)
        self.assertEqual([reply['error']['code'] for reply in replies[:2]], [-32700, -32600])
        self.assertEqual(replies[2]['result']['protocolVersion'], '2025-03-26')
        self.assertEqual([(reply['id'], reply.get('error', {}).get('code')) for reply in replies[3]], [(2, -32601), (3, None)])
        self.assertEqual([reply['error']['code'] for reply in replies[4:6]], [-32602, -32602])
        self.assertTrue(replies[-1]['result']['isError'])
        self.assertFalse((self.root / STORE).exists())

    def test_connection_accepts_both_formats_without_stdio_noise(self):
        body = json.dumps(mcp_message('ping', 'framed')).encode()
        request = (json.dumps(mcp_message('ping', 'line')).encode() + b'\n' +
                   b'Content-Type: application/json; charset=utf-8\r\n' +
                   f'content-length: {len(body)}\r\n\r\n'.encode() + body)
        result = subprocess.run([*self.command, '--config', str(self.config)], input=request, capture_output=True,
                                check=True, timeout=4)
        self.assertEqual(result.stderr, b'')
        line, rest = result.stdout.split(b'\n', 1)
        self.assertEqual(json.loads(line)['id'], 'line')
        headers, payload = rest.split(b'\r\n\r\n', 1)
        self.assertEqual(int(headers.removeprefix(b'Content-Length: ')), len(payload))
        self.assertEqual(json.loads(payload)['id'], 'framed')

    def test_environment_and_print_config_use_the_selected_config(self):
        command = self.command + ['--print-config']
        env = {**os.environ, 'GAMEASSETHUB_CONFIG': str(self.config)}
        for client in ('omp', 'claude', 'codex', 'cursor', 'generic'):
            with self.subTest(client=client):
                output = subprocess.run([*command, client], env=env, check=True, capture_output=True, timeout=4)
                options = json.loads(output.stdout)
                entry = options['mcp_servers' if client == 'codex' else 'mcpServers']['game-asset-hub']
                self.assertEqual(Path(entry['args'][1]), HERE / 'mcp_server.py')
                self.assertEqual(entry['args'][entry['args'].index('--config') + 1], str(self.config))
        reply, = mcp_exchange(self.command, [mcp_call(1, 'get_hub_status')], env=env)
        self.assertEqual(mcp_result(reply)['asset_count'], 2)


LOCAL_AI = dict(id='21', provider='tern', label='Local AI', session='Work', tab='Review', program='codex', cwd='',
                score=160, recommended=True, can_send=True, unknown=False)


def ai_sessions(*targets):
    """The hub finds these sessions, and the first one takes a delivery. In Tern they are omp with the hub's add-on."""
    return patch.multiple(AIBridge, targets=Mock(return_value=('answered', list(targets))),
                          confirm=Mock(return_value=targets[0] if targets else None),
                          omp_session=Mock(side_effect=lambda target: target['provider'] == 'tern' or None))


def sending(error=None):
    """Every session takes what it is sent, and then this happens."""
    def send(target, prompt, commit, **how):
        with commit():
            pass
        if error:
            raise error
    return patch.object(AIBridge, 'send', side_effect=send)


TERN_CLOSED = 'no Tern is running (no session daemon on tern.sock: Connection refused (os error 111)); start Tern'


class FakeTern:
    """Stands in for the `tern` program. Each command can be slow, fail, or let something else happen first.

    'send' stands for both steps of a delivery, 'paste' and 'keys' for one of them.
    """

    def __init__(self, document, **shells):
        self.document, self.shells = document, shells
        self.delays, self.failing, self.first, self.calls, self.screen = {}, set(), {}, [], ''
        # What happens in the last moment before a command starts, while its delivery is being stored.
        self.starting = {}
        # What a failing command says, and how many lookups ran at once.
        self.complaint, self.running, self.most = '', 0, 0

    def run(self, executable, action, *args, timeout, commit=nullcontext):
        with commit():
            if action == 'send':
                self.starting.get(args[1], lambda: None)()
            self.calls.append((action, *args))
        self.running += 1
        self.most = max(self.most, self.running)
        try:
            return self.answer(action, args, timeout)
        finally:
            self.running -= 1

    def answer(self, action, args, timeout):
        self.first.get(action, lambda: None)()
        step = args[1] if action == 'send' else action
        delay = self.delays.get((action, args[0]), self.delays.get(step, 0))
        time.sleep(min(delay, timeout))
        if delay > timeout:
            raise subprocess.TimeoutExpired(action, timeout)
        answer = (self.document if action == 'ls' else
                  dict(pane=args[0], child=dict(pid=self.shells[f'shell{args[0]}'])) if action == 'process' else None)
        return SimpleNamespace(returncode=int(not self.failing.isdisjoint((action, step))), stderr=self.complaint,
                               stdout=self.screen if action == 'capture' else json.dumps(answer))

    def pasted(self):
        return [call[3] for call in self.calls if call[0] == 'send' and call[2] == 'paste']


def tern_fixture(project):
    return dict(sessions=[dict(name='Work', tabs=[dict(name='Review', blocks=[
        dict(id=21, program='codex', title='Asset AI', live=True, cwd=str(project / 'assets'), focused=True),
        dict(id=22, program='pwsh', title='Shell', live=True, cwd=str(project)),
        dict(id=23, program='claude', live=True, cwd=str(project.parent / (project.name + '-other'))),
        dict(id=24, program='omp', live=False, cwd=str(project)),
    ]), dict(name='Lead Agent', shown=True, blocks=[
        dict(id='block-25', program='terminal', live=True, cwd=str(project.parent)),
        dict(id=20, program='pwsh.exe', live=True, cwd=str(project)),
    ])])],
                detached=[dict(id=26, program='aider', live=True, cwd=str(project))])


def omp_sessions(case):
    """A Tern whose sessions are all omp with the hub's add-on, and what each was given: its block and the text."""
    tern, given = FakeTern(tern_fixture(case.root)), []

    def take(block, text, commit):
        with commit():
            given.append((block, text))

    for fake in (patch('ai_bridge.tern_executable', return_value='tern'), patch('ai_bridge.tern_run', tern.run),
                 patch('ai_bridge.windows_processes', return_value={}), patch('ai_bridge.omp_session', lambda block: block),
                 patch('ai_bridge.give_to_omp', take)):
        fake.start()
        case.addCleanup(fake.stop)
    return tern, given


class AIBridgeTests(unittest.TestCase):
    def setUp(self):
        processes = patch('ai_bridge.windows_processes', return_value={})
        processes.start()
        self.addCleanup(processes.stop)

    def test_discovery_scores_live_blocks_and_avoids_recommending_other_projects(self):
        with TemporaryDirectory() as scratch:
            root = Path(scratch).resolve() / 'Project'
            tern = FakeTern(tern_fixture(root))
            with patch('ai_bridge.tern_executable', return_value='tern'), patch('ai_bridge.tern_run', tern.run):
                targets = tern_targets(look_up(5), root)
                self.assertEqual(tern.calls, [('ls', '--json')])
        self.assertEqual([(t['id'], t['score']) for t in targets],
                         [('20', 160), ('21', 160), ('26', 150), ('22', 100), ('block-25', 60), ('23', 50)])
        self.assertEqual([target['id'] for target in targets if target['recommended']], ['26'])
        direct = targets[1]
        self.assertEqual((direct['provider'], direct['label'], direct['session'], direct['tab']),
                         ('tern', 'Asset AI', 'Work', 'Review'))
        self.assertFalse(targets[0]['can_send'])
        self.assertFalse(next(target for target in targets if target['id'] == '22')['can_send'])

    @unittest.skipUnless(os.name == 'nt', 'Windows process discovery')
    def test_shell_targets_need_a_live_ai_descendant_and_requester_takes_priority(self):
        root = Path.cwd()
        document = tern_fixture(root)
        document['sessions'][0]['tabs'][1]['blocks'][1]['cwd'] = str(root / 'Nested')
        processes = {
            120: (1, 'pwsh'), 121: (120, 'wrapper'), 122: (121, 'omp'),
            220: (1, 'pwsh'), 221: (220, 'python'), 222: (1, 'codex'),
        }
        tern = FakeTern(document, shell20=120, shell22=220)
        with patch('ai_bridge.tern_executable', return_value='tern'), patch('ai_bridge.tern_run', tern.run), \
                patch('ai_bridge.windows_processes', return_value=processes):
            lookup = look_up(5)
            by_id = {target['id']: target for target in tern_targets(lookup, root, '20')}
            self.assertTrue(next(target for target in tern_targets(lookup, root) if target['id'] == '26')['recommended'])
            self.assertTrue(by_id['20']['can_send'])
            self.assertEqual(by_id['20']['program'], 'omp')
            self.assertTrue(by_id['20']['recommended'])
            self.assertFalse(by_id['22']['can_send'])
            self.assertFalse(by_id['23']['recommended'])
            processes.pop(122)
            target, = tern_targets(look_up(5, only_block='20'))
            self.assertEqual((target['can_send'], target['unknown']), (False, False))

    @unittest.skipUnless(os.name == 'nt', 'Windows process discovery')
    def test_a_shell_tern_says_nothing_about_is_unknown_and_never_pasted_into(self):
        # BUG: one slow answer turned a live AI session into a plain shell, which the page called disconnected.
        root = Path.cwd()
        tern = FakeTern(tern_fixture(root), shell20=120, shell22=220)
        tern.delays['process', '22'] = 60
        processes = {120: (1, 'pwsh'), 122: (120, 'omp'), 220: (1, 'pwsh'), 222: (220, 'claude')}
        with patch('ai_bridge.tern_executable', return_value='tern'), patch('ai_bridge.tern_run', tern.run), \
                patch('ai_bridge.windows_processes', return_value=processes), patch('ai_bridge.SEND_LIMIT', .5):
            lookup = look_up(.5)
            self.assertEqual(lookup.state, 'answered')
            by_id = {target['id']: target for target in tern_targets(lookup, root, '22')}
            self.assertEqual([(by_id[key]['can_send'], by_id[key]['unknown']) for key in ('20', '22')], [(True, False), (False, True)])
            # The one that asked may still be there, so no other session is recommended in its place.
            self.assertFalse(any(target['recommended'] for target in by_id.values()))
            bridge = AIBridge(root)
            for chosen in (dict(target_id='22'), dict(requester_id='22')):
                with self.subTest(chosen), self.assertRaises(HubError) as error:
                    bridge.confirm(**chosen)
                self.assertEqual(error.exception.message['id'], 'tern_did_not_answer_not_sent')
            self.assertEqual(bridge.confirm('20')['id'], '20')
        self.assertEqual(tern.pasted(), [])

    def test_send_checks_live_target_pastes_and_submits_without_shell(self):
        prompt = '# 리뷰 1건\n메모: 재질 수정 & 파일 참조'
        tern = FakeTern(tern_fixture(Path.cwd()))
        bridge = AIBridge(Path.cwd())
        with patch('ai_bridge.tern_executable', return_value='tern'), patch('ai_bridge.tern_run', tern.run):
            target = bridge.confirm('21')
            self.assertEqual(target['label'], 'Asset AI')
            bridge.send(target, prompt, nullcontext)
            self.assertEqual(tern.calls, [('ls', '--json'), ('send', '21', 'paste', prompt), ('send', '21', 'keys', 'Enter')])
            tern.calls.clear()
            for block in ('20', '22', '24', '@focused'):
                with self.assertRaises(HubError) as error:
                    bridge.confirm(block)
                self.assertEqual((error.exception.status, error.exception.message['id']),
                                 (409, 'the_selected_tern_ai_session_is_disconnected'))
            tern.failing.add('send')
            # Only a Tern that says so has certainly typed nothing. After any other failure the text may be there.
            for complaint, refused in ((TERN_CLOSED, True), ('tern send: no block is called `21`', True),
                                       ('tern send: the session daemon did not answer in time', False), ('', False)):
                with self.subTest(complaint):
                    tern.calls.clear()
                    tern.complaint = complaint
                    with self.assertRaises(HubError if refused else OutcomeUnknown):
                        bridge.send(target, prompt, nullcontext)
                    self.assertEqual(len(tern.calls), 1)  # Never send Enter after a failed paste.

    def test_only_a_command_that_never_started_has_certainly_typed_nothing(self):
        def breaks_before(*args, commit, **options):
            raise OSError('cannot start')

        def breaks_after(*args, commit, **options):
            with commit():
                pass
            raise OSError('cannot end it')

        for run, error in ((breaks_before, HubError), (breaks_after, OutcomeUnknown)):
            with self.subTest(run.__name__), patch('ai_bridge.tern_executable', return_value='tern'), \
                    patch('ai_bridge.tern_run', run), self.assertRaises(error):
                AIBridge(Path.cwd()).send(LOCAL_AI, 'answer', nullcontext)

    def test_a_command_at_its_limit_ends_with_everything_it_started(self):
        # BUG: ending `tern` at its limit waited for the program it had started, and then left that program running.
        child = ("import pathlib, sys, time\nbeat = pathlib.Path(sys.argv[1])\n"
                 "for _ in range(600):\n    beat.write_text(str(time.time())); time.sleep(.05)")
        script = ("import subprocess, sys, time\n"
                  "subprocess.Popen([sys.executable, '-c', *sys.argv[1:]])\ntime.sleep(30)")
        with TemporaryDirectory() as scratch, patch('tempfile.tempdir', scratch):
            beat = Path(scratch) / 'beat'
            started = time.monotonic()
            with self.assertRaises(subprocess.TimeoutExpired):
                tern_run(sys.executable, '-c', script, child, str(beat), timeout=4)
            self.assertLess(time.monotonic() - started, 12)
            self.assertTrue(beat.is_file(), 'the child never ran')
            time.sleep(.5)
            last = beat.read_text()
            time.sleep(.5)
            self.assertEqual(beat.read_text(), last)
            self.assertEqual([item.name for item in Path(scratch).iterdir()], ['beat'])

    def test_a_command_ends_when_the_hub_itself_is_gone(self):
        # BUG: a hub killed in the middle of a delivery left `tern` running. It could still paste after the hub had come
        # back and the user had sent the answer again.
        child = ("import pathlib, sys, time\nbeat = pathlib.Path(sys.argv[1])\n"
                 "for _ in range(600):\n    beat.write_text(str(time.time())); time.sleep(.05)")
        hub = ("import sys\nfrom ai_bridge import tern_run\n"
               "tern_run(sys.executable, '-c', sys.argv[1], sys.argv[2], timeout=30)")
        with TemporaryDirectory() as scratch:
            beat = Path(scratch) / 'beat'
            with subprocess.Popen([sys.executable, '-c', hub, child, str(beat)], cwd=HERE) as process:
                self.addCleanup(process.kill)
                until = time.monotonic() + 20
                while not (beat.is_file() and beat.read_text()) and time.monotonic() < until:
                    time.sleep(.05)
                self.assertTrue(beat.is_file(), 'the child never ran')
                process.kill()
            time.sleep(.5)
            last = beat.read_text()
            time.sleep(.5)
            self.assertEqual(beat.read_text(), last)

    def test_a_command_gives_back_its_output_and_what_it_complained_about(self):
        result = tern_run(sys.executable, '-X', 'utf8', '-c', "import sys; print('세션'); print('no', file=sys.stderr); sys.exit(3)", timeout=20)
        self.assertEqual((result.returncode, result.stdout.strip(), result.stderr.strip()), (3, '세션', 'no'))

    def test_custom_webhook_is_opt_in_and_does_not_follow_redirects(self):
        for url in ('file:///tmp/fixture', 'http://example.test', 'https://token@example.test/',
                    'https://example.test/?token=fixture', 'https://example.test:99999/'):
            with self.subTest(url=url), self.assertRaises(ValueError):
                AIBridge(Path.cwd(), dict(webhook_url=url))
        bridge = AIBridge(Path.cwd(), dict(webhook_url='http://127.0.0.1:9876/reviews', label='Team hook'))
        with patch('ai_bridge.look_up', return_value=Lookup('unanswered')), patch('ai_bridge.build_opener') as opener:
            state, (target,) = bridge.targets()
            self.assertEqual(state, 'unanswered')
            self.assertFalse(target['recommended'])
            self.assertEqual(target['id'], 'webhook')
            self.assertEqual(bridge.confirm('webhook')['label'], 'Team hook')
            bridge.send(target, '리뷰', nullcontext)
            handler = opener.call_args.args[0]
            self.assertIsNone(handler.redirect_request(None, None, 307, '', {}, 'https://example.test/'))
            request, = opener.return_value.open.call_args.args
            self.assertEqual(json.loads(request.data), {'text': '리뷰'})
            self.assertEqual(opener.return_value.open.call_args.kwargs['timeout'], 3)

    def test_a_webhook_that_broke_off_may_have_taken_the_delivery(self):
        # BUG: every webhook error counted as "not sent", so an answer it had taken before it broke off went out twice.
        class Hook(BaseHTTPRequestHandler):
            def do_POST(self):
                self.server.got.append(json.loads(self.rfile.read(int(self.headers['Content-Length'])))['text'])
                if self.server.reply:
                    self.send_response(self.server.reply)
                    self.send_header('Location', '/elsewhere')
                    self.send_header('Content-Length', '0')
                    self.end_headers()
                self.close_connection = True

            def log_message(self, *args):
                pass

        with ThreadingHTTPServer(('127.0.0.1', 0), Hook) as hook:
            thread = Thread(target=hook.serve_forever)
            thread.start()
            self.addCleanup(thread.join)
            self.addCleanup(hook.shutdown)
            bridge = AIBridge(Path.cwd(), dict(webhook_url=f'http://127.0.0.1:{hook.server_port}/reviews'))
            target = bridge.webhook_target()
            # Only an answer of 4xx says that it was not taken. A redirect may come after the text was.
            for reply, error in ((204, None), (302, OutcomeUnknown), (404, HubError), (502, OutcomeUnknown), (None, OutcomeUnknown)):
                with self.subTest(reply):
                    hook.got, hook.reply = [], reply
                    with self.assertRaises(error) if error else nullcontext():
                        bridge.send(target, 'answer', nullcontext)
                    self.assertEqual(hook.got, ['answer'])
            # BUG: an error of the connection while the request was being written counted as "not sent" too.
            with patch('http.client.HTTPConnection.endheaders', side_effect=ConnectionResetError), self.assertRaises(OutcomeUnknown):
                bridge.send(target, 'answer', nullcontext)
            # An answer that has changed when the connection stands is not written at all.
            hook.got = []
            with self.assertRaises(AnswersChanged):
                bridge.send(target, 'answer', Mock(side_effect=AnswersChanged))
            self.assertEqual(hook.got, [])
            hook.shutdown()
        begun = Mock(side_effect=nullcontext)
        with self.assertRaises(HubError):  # Nobody listens there any more.
            bridge.send(target, 'answer', begun)
        # BUG: a proxy Python cannot use fails before there is a connection, and that read as sent.
        with patch('urllib.request.getproxies', return_value={'http': 'socks5://127.0.0.1:9'}), \
                patch('urllib.request.proxy_bypass', return_value=False), self.assertRaises(HubError):
            bridge.send(target, 'answer', begun)
        begun.assert_not_called()


class OmpAddOn(unittest.TestCase):
    @unittest.skipUnless(shutil.which('node'), 'Node is optional for the omp add-on')
    def test_it_serves_the_main_session_of_its_terminal_and_nobody_without_the_password(self):
        script = r"""
import assert from 'node:assert/strict';
import {createHmac} from 'node:crypto';
import {existsSync, readFileSync} from 'node:fs';
import {homedir} from 'node:os';
const {default: addOn} = await import(process.argv[1]);
const servers = [], file = `${homedir()}/.gameassethub/omp/21.json`;
globalThis.Bun = {sleep: ms => new Promise(done => setTimeout(done, ms)), serve(options) {
  servers.push(options);
  return {port: 4000 + servers.length, unref() {}, stop() { servers.splice(servers.indexOf(options), 1); }};
}};
globalThis.fetch = async url => servers[new URL(url).port - 4001]?.fetch(new Request(url)) ?? Promise.reject(new Error('closed'));
process.env.TERN_PANE = '21';
const omp = () => {
  const events = {}, pi = {given: [], on: (name, run) => { events[name] = run; },
    async sendUserMessage(...message) { if (pi.refuses) throw new Error('no session'); pi.given.push(message); }};
  addOn(pi);
  return {pi, start: ctx => events.session_start({}, {mode: 'tui', agent: {kind: 'main'}, ...ctx}),
          end: ctx => events.session_shutdown({}, {agent: {kind: 'main'}, ...ctx})};
};
const one = omp();
await one.start({agent: {kind: 'sub'}});
await one.start({mode: 'print'});
assert.equal(servers.length, 0);
await one.start();
await one.start();
assert.equal(servers.length, 1);
// An omp started by a command of the first one, in the same terminal.
const inner = omp();
await inner.start();
await inner.start();
inner.end({agent: {kind: 'sub'}});
assert.deepEqual([servers.length, existsSync(file)], [1, false]);  // Nobody can say which of the two asked.
inner.end();
one.end({agent: {kind: 'sub'}});
assert.deepEqual([servers.length, existsSync(file)], [1, true]);
const {port, token} = JSON.parse(readFileSync(file, 'utf8'));
assert.equal(await (await servers[0].fetch(new Request(`http://127.0.0.1:${port}/?abc`))).text(),
             createHmac('sha256', token).update('abc').digest('hex'));
const post = async (body, key = token) => (await servers[0].fetch(new Request(`http://127.0.0.1:${port}/`, {
  method: 'POST', body, headers: {authorization: `Bearer ${key}`}}))).status;
assert.equal(await post('{"text": "답"}', 'wrong'), 401);
for (const wrong of ['{"text": ""}', '{"text": 1}']) assert.equal(await post(wrong), 400);
assert.deepEqual(one.pi.given, []);
assert.equal(await post('{"text": "답"}'), 204);
assert.deepEqual(one.pi.given, [['답', {deliverAs: 'aside'}]]);
one.pi.refuses = true;
assert.equal(await post('{"text": "답"}'), 409);
one.end();
assert.deepEqual([servers.length, existsSync(file)], [0, false]);
await inner.start();
assert.equal(servers.length, 1);
process.exit(0);
"""
        with TemporaryDirectory() as home:
            result = subprocess.run([shutil.which('node'), '--input-type=module', '-e', script, (HERE / 'static/omp/game-asset-hub.js').as_uri()],
                                    capture_output=True, timeout=60, env={**os.environ, 'HOME': home, 'USERPROFILE': home})
        self.assertEqual(result.returncode, 0, result.stderr.decode('utf-8', errors='replace'))


class TernDelivery(HTTPFixture):
    """The hub against a Tern that is slow, fails, or loses what it accepted."""
    alpha, beta = 'Props/Alpha', 'Props/Beta'
    late = patch('review_rounds.RECEIPT_LIMIT', timedelta(0))

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        fixture(cls.root, f'{ALPHA}/Alpha.obj')
        fixture(cls.root, f'{BETA}/Beta.obj')

    def setUp(self):
        self.clear_reviews()
        self.get('/api/assets')
        self.tern = FakeTern(tern_fixture(self.root))
        for fake in (patch('ai_bridge.tern_executable', return_value='tern'), patch('ai_bridge.tern_run', self.tern.run),
                     patch('ai_bridge.windows_processes', return_value={})):
            fake.start()
            self.addCleanup(fake.stop)

    def ask(self, *asset_ids):
        self.request('/api/review-inbox', 'POST', dict(items=[dict(asset_id=asset_id, summary='확인') for asset_id in asset_ids]))

    def save(self, asset_id, **fields):
        return self.post_review(dict(asset_id=asset_id, status='changes', **fields))[0]

    def edit(self, asset_id, **fields):
        return self.save(asset_id, base_updated_at=self.get('/api/review', id=asset_id)['updated_at'], **fields)

    def deliver(self, expected=200, **body):
        chosen = {} if 'review_versions' in body else dict(status='actionable')
        return self.request('/api/ai/send', 'POST', dict(target_id='21', **chosen) | body, expected=expected)[0]

    def resend(self, row, expected=200, **body):
        """What the page sends for this row of the delivery history."""
        return self.deliver(expected, review_versions={row['asset_id']: row['guard']}, **body)

    def overdue(self):
        return self.get('/api/catalog/signature')['overdue']

    def resend_all(self):
        return self.deliver(review_versions=self.overdue())

    def acknowledge(self, asset_id, state='received', delivery=None):
        info = self.get('/api/review', id=asset_id)['round_state']
        self.server.hub.acknowledge_review(asset_id, info['round'], info['answered_at'], state, '확인했어요', delivery)

    def told(self):
        """The text of the file that each line so far names, as the AI in that terminal reads it."""
        return [Path(re.search(r'`([^`]+)`$', line)[1]).read_text(encoding='utf-8') for line in self.tern.pasted()]

    def named_delivery(self, prompt=-1):
        """The number an AI reads next to the first answer in what it was told."""
        return int(re.search(r'전달 번호: (\d+)', self.told()[prompt])[1])

    def steps(self):
        """What was done in the terminals: each paste as its text, each key by its name."""
        return [call[3] for call in self.tern.calls if call[0] == 'send']

    def delivery(self, asset_id):
        return next(row for row in self.get('/api/review-deliveries')['reviews'] if row['asset_id'] == asset_id)

    def mcp(self, name, **arguments):
        config = fixture(self.root, 'hub_config.json', FIXTURE_CONFIG)
        reply, = mcp_exchange([sys.executable, '-B', str(HERE / 'mcp_server.py'), '--config', str(config)],
                              [mcp_call(1, name, **arguments)])
        return mcp_result(reply)

    def test_no_answer_missing_and_no_ai_are_told_apart(self):
        # BUG: a Tern slower than the limit was reported as "no AI session".
        status = self.get('/api/ai/status')
        self.assertEqual((status['tern'], status['recommended_id']), ('answered', '26'))
        self.tern.document = dict(sessions=[], detached=[])
        status = self.get('/api/ai/status')
        self.assertEqual((status['tern'], status['targets']), ('answered', []))
        self.tern.delays['ls'] = 60
        with patch('ai_bridge.CHECK_LIMIT', .2):
            self.assertEqual(self.get('/api/ai/status')['tern'], 'unanswered')
        self.tern.delays.clear()
        self.tern.failing.add('ls')
        self.assertEqual(self.get('/api/ai/status')['tern'], 'unanswered')
        # Tern says that it is closed. A session daemon that does not greet in time gets the same words, and is only busy.
        self.save(self.alpha)
        said = 'tern ls: no Tern is running (no session daemon on tern.sock: {}); start Tern, or run this inside a Tern pane'
        for reason, state, refusal in (('The system cannot find the file specified. (os error 2)', 'closed', (409, 'tern_is_closed_not_sent')),
                                       ('Connection refused (os error 111)', 'closed', (409, 'tern_is_closed_not_sent')),
                                       ('timed out', 'unanswered', (504, 'tern_did_not_answer_not_sent')),
                                       ('Resource temporarily unavailable (os error 11)', 'unanswered', (504, 'tern_did_not_answer_not_sent'))):
            with self.subTest(reason):
                self.tern.complaint = said.format(reason)
                self.assertEqual(self.get('/api/ai/status')['tern'], state)
                self.assertEqual(self.deliver(refusal[0])['error']['id'], refusal[1])
        self.assertEqual(self.get('/api/review', id=self.alpha)['round_state']['state'], 'unsent')
        with patch('ai_bridge.tern_executable', return_value=None):
            self.assertEqual(self.get('/api/ai/status')['tern'], 'missing')

    def test_checks_that_overlap_share_one_lookup_and_a_stuck_tern_holds_none_of_them(self):
        both, release = Barrier(2, timeout=3), Event()
        self.addCleanup(release.set)
        self.tern.first['ls'] = lambda: release.wait(20)
        targets = AIBridge.targets

        def together(bridge, requester_id=None):
            both.wait()
            return targets(bridge, requester_id)

        started = time.monotonic()
        with patch.object(AIBridge, 'targets', together), patch('ai_bridge.CHECK_LIMIT', .5), ThreadPoolExecutor(2) as pool:
            answers = [pool.submit(self.get, '/api/ai/status') for _ in range(2)]
            self.assertEqual([answer.result()['tern'] for answer in answers], ['unanswered'] * 2)
        self.assertLess(time.monotonic() - started, 10)
        self.assertEqual(self.tern.calls, [('ls', '--json')])

    def test_a_delivery_and_a_check_never_ask_tern_at_once_and_the_delivery_asks_anew(self):
        # BUG: a delivery during an automatic check ran a second `tern ls` against the same slow Tern.
        self.save(self.alpha)
        checking, release = Event(), Event()
        self.addCleanup(release.set)

        def check_takes_long():
            checking.set()
            release.wait(10)

        def session_ends():
            self.tern.document = dict(sessions=[], detached=[])

        looks = iter((check_takes_long, session_ends))
        self.tern.first['ls'] = lambda: next(looks)()
        with ThreadPoolExecutor(2) as pool:
            check = pool.submit(self.get, '/api/ai/status')
            self.assertTrue(checking.wait(5))
            # What the check under way will say about the session is already old for this delivery.
            refused = pool.submit(self.deliver, 409)
            time.sleep(.4)
            self.assertEqual(self.tern.calls, [('ls', '--json')])
            release.set()
            self.assertEqual((check.result()['tern'], check.result()['recommended_id']), ('answered', '26'))
            self.assertEqual(refused.result()['error']['id'], 'the_selected_tern_ai_session_is_disconnected')
        self.assertEqual((self.tern.most, self.tern.calls), (1, [('ls', '--json')] * 2))

    def test_a_delivery_outwaits_the_check_and_a_silent_tern_leaves_the_answer_unsent(self):
        self.save(self.alpha)
        self.tern.delays['ls'] = .6
        with patch('ai_bridge.CHECK_LIMIT', .2), patch('ai_bridge.SEND_LIMIT', .2):
            self.assertEqual(self.get('/api/ai/status')['tern'], 'unanswered')
            for target in (dict(target_id='21'), {}):
                with self.subTest(target):
                    refused, _ = self.request('/api/ai/send', 'POST', target, expected=504)
                    self.assertEqual(refused['error']['id'], 'tern_did_not_answer_not_sent')
        self.assertEqual(self.tern.pasted(), [])
        self.assertEqual(self.get('/api/review', id=self.alpha)['round_state']['state'], 'unsent')
        with patch('ai_bridge.CHECK_LIMIT', .2):
            self.assertEqual(self.deliver()['sent_count'], 1)
        self.assertEqual(len(self.tern.pasted()), 1)

    def test_an_answer_the_ai_never_confirms_is_shown_named_and_sent_again(self):
        # BUG: Tern accepted a paste that a question on the terminal swallowed, and nothing ever told that it was lost.
        self.ask(self.alpha, self.beta)
        self.save(self.alpha, notes='first answer')
        self.deliver()
        row = self.delivery(self.alpha)
        self.assertEqual((row['receipt']['state'], row['overdue'], row['target']['label'], row['target']['session']),
                         ('sent', False, 'Asset AI', 'Work'))
        self.assertEqual(self.overdue(), {})
        with self.late:
            counts = self.get('/api/catalog/signature')
            self.assertEqual((counts['overdue'].keys(), counts['badge_count'], counts['unsent_count']), ({self.alpha}, 1, 0))
            self.assertTrue(self.delivery(self.alpha)['overdue'])

        self.save(self.beta, notes='second answer')
        info = self.get('/api/review', id=self.alpha)['round_state']
        named = lambda: [line for line in self.deliver(dry_run=True)['prompt'].splitlines() if self.alpha in line]
        self.assertEqual(named(), [])  # It may simply not have been read yet.
        with self.late:
            line, = named()
        self.assertIn(f'판 {info["round"]} · 답변 버전: {info["answered_at"]}', line)
        self.deliver()
        self.acknowledge(self.beta, 'handled')
        for name in ('get_hub_status', 'list_pending_reviews'):
            answer, = self.mcp(name)['unconfirmed_answers']
            self.assertEqual((answer['asset_id'], answer['round'], answer['answer_version']),
                             (self.alpha, info['round'], info['answered_at']))
        self.assertEqual([answer['asset_id'] for answer in
                          self.mcp('request_asset_review', asset_id_or_path=self.beta)['unconfirmed_answers']], [self.alpha])

        with self.late:
            again = self.resend_all()
            self.assertEqual((again['sent_count'], again['review_versions'].keys()), (1, {self.alpha}))
            self.assertIn('first answer', self.told()[-1])
            seen = self.delivery(self.alpha)
            self.acknowledge(self.alpha)
            self.assertEqual(self.overdue(), {})
            row = self.delivery(self.alpha)
            self.assertEqual((row['receipt']['state'], row['receipt']['note']), ('acknowledged', '확인했어요'))
            self.assertEqual(self.resend(seen)['mode'], 'changed')
        self.assertEqual(self.mcp('get_hub_status')['unconfirmed_answers'], [])

    def test_each_delivery_is_one_short_line_with_a_file_of_its_own(self):
        # BUG: every answer pasted its whole text. The terminal turned a long one into an attachment that the Enter did not
        # send, and the next ones piled up on it in the input line.
        self.ask(self.alpha, self.beta)
        self.save(self.alpha, notes='긴 글\n' * 500)
        self.deliver()
        # The AI there may have read the first line or not. It never says so when it has no connection to this hub.
        self.save(self.beta, notes='둘째 답')
        self.deliver()
        self.edit(self.beta, notes='둘째 답, 고침')
        self.deliver()
        first, enter, second, _, third, _ = self.steps()
        for line in (first, second, third):
            self.assertEqual((enter, '\n' in line, len(line) < 500), ('Enter', False, True))
        # Each file has what its own line announced: nothing is missing, and nothing is told a second time.
        self.assertEqual([(text.count('긴 글'), text.count('둘째 답'), text.count('고침')) for text in self.told()],
                         [(500, 0, 0), (0, 1, 0), (0, 1, 1)])

    def test_nothing_is_typed_behind_a_line_whose_enter_failed(self):
        def mark():
            guards = {self.alpha: self.delivery(self.alpha)['guard']}
            self.request('/api/ai/send', 'POST', dict(review_versions=guards, mark_sent=True))

        # The user cleared the input, the AI got the line after all, or the user says that it did.
        for freed, slow in ((lambda: setattr(self.tern, 'screen', 'something else'), 0), (lambda: self.acknowledge(self.alpha), 0), (mark, 60)):
            with self.subTest(freed):
                self.clear_reviews()
                self.tern.calls.clear()
                self.ask(self.alpha, self.beta)
                self.save(self.alpha)
                self.tern.failing, self.tern.delays = set() if slow else {'keys'}, {'keys': slow}  # Refused, or no reply in time.
                with patch('ai_bridge.SEND_LIMIT', .2 if slow else 20):
                    self.assertEqual(self.deliver()['mode'], 'unknown')
                self.tern.delays = {}
                line, = self.tern.pasted()
                # The terminal breaks the line where its box ends.
                self.tern.screen = ''.join(f'│ {line[at:at + 30]} │\n' for at in range(0, len(line), 30))
                self.save(self.beta)
                for failing in ({'capture'}, set()):  # Nor when Tern cannot show the screen.
                    self.tern.failing = failing
                    self.assertEqual(self.deliver(409)['error']['id'], 'an_earlier_line_waits_in_that_terminal')
                self.resend(self.delivery(self.alpha), expected=409)
                self.assertEqual((self.tern.pasted(), self.get('/api/review', id=self.beta)['round_state']['state']), ([line], 'unsent'))
                freed()
                self.assertEqual((self.deliver()['mode'], len(self.tern.pasted())), ('tern', 2))

    def test_an_omp_with_the_add_on_gets_each_answer_without_its_input_line(self):
        # BUG: omp turned a long paste into an attachment and left it unsent, and the user found them in his input line.
        class Omp(BaseHTTPRequestHandler):
            protocol_version = 'HTTP/1.1'

            def do_GET(self):
                self.reply(200, hmac.new(self.server.key, self.path[2:].encode(), 'sha256').hexdigest().encode())
                self.close_connection = self.server.leaves

            def do_POST(self):
                self.server.posts += 1
                text = json.loads(self.rfile.read(int(self.headers['Content-Length'])))['text']
                if self.headers['Authorization'] != 'Bearer secret':
                    self.reply(401)
                elif self.server.status:
                    self.reply(self.server.status)
                    if self.server.status == 204:
                        self.server.got.append(text)
                self.close_connection = True

            def reply(self, status, body=b''):
                self.send_response(status)
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        omp = ThreadingHTTPServer(('127.0.0.1', 0), Omp)
        self.addCleanup(omp.server_close)
        thread = Thread(target=omp.serve_forever)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(omp.shutdown)
        omp.key, omp.got, omp.posts, omp.leaves = b'secret', [], 0, False
        with TemporaryDirectory() as scratch, patch('ai_bridge.OMP_SESSIONS', Path(scratch)):
            entry = fixture(Path(scratch), '21.json', dict(port=omp.server_port, token='secret'))
            state = lambda: self.get('/api/review', id=self.alpha)['round_state']['state']
            self.save(self.alpha, notes='첫 답\n' * 300)
            for status, code, after_it in ((409, 502, 'unsent'), (None, 200, 'unknown')):
                with self.subTest(status):
                    omp.status = status
                    self.deliver(code)
                    self.assertEqual((state(), omp.got), (after_it, []))
            omp.status = 204
            self.assertEqual(self.resend(self.delivery(self.alpha))['sent_count'], 1)
            self.save(self.beta, notes='둘째 답')
            self.deliver()
            first, second = omp.got
            self.assertEqual((first.count('첫 답'), '둘째 답' in first, second.count('둘째 답'), '첫 답' in second), (300, False, 1, False))
            self.acknowledge(self.alpha)
            self.assertEqual((state(), self.steps()), ('acknowledged', []))
            # One that ends right after it was recognised: the answer does not go to whatever listens there next.
            self.edit(self.alpha, notes='그사이')
            posts, omp.leaves = omp.posts, True
            self.assertEqual((self.deliver()['mode'], omp.posts), ('unknown', posts))
            omp.leaves = False
            # An omp that ended leaves its file, and the port may belong to another one by now.
            self.edit(self.alpha, notes='셋째 답')
            omp.key = b'another'
            self.deliver()
            entry.write_text('{"port": 1', encoding='utf-8')
            self.edit(self.alpha, notes='넷째 답')
            self.deliver()
            self.assertEqual((len(omp.got), len(self.tern.pasted()), self.delivery(self.alpha)['receipt']['state']), (2, 2, 'sent'))

    def test_a_confirmation_that_comes_while_sending_again_wins(self):
        self.ask(self.alpha)
        self.save(self.alpha)
        self.deliver()
        with self.late:
            self.tern.first['ls'] = lambda: self.acknowledge(self.alpha)
            self.assertEqual(self.resend_all()['mode'], 'changed')
            self.assertEqual(len(self.tern.pasted()), 1)
        self.ask(self.beta)
        self.save(self.beta)
        self.tern.first.clear()
        self.deliver()
        self.tern.first['send'] = lambda: self.acknowledge(self.beta)
        self.resend(self.delivery(self.beta))
        self.assertEqual(self.delivery(self.beta)['receipt']['state'], 'acknowledged')

    def test_a_confirmation_counts_for_the_delivery_it_names(self):
        # BUG: an answer sent again to another session read as received there when it was the first one that confirmed.
        def shown(asset_id=self.alpha):
            row = self.delivery(asset_id)
            return row['receipt']['state'], row['target']['label']

        self.ask(self.alpha)
        self.save(self.alpha)
        self.deliver()
        first = self.delivery(self.alpha)
        self.resend(first, target_id='26')
        self.assertEqual(shown(), ('sent', 'aider'))
        one, two = self.named_delivery(0), self.named_delivery(1)
        answer, = self.mcp('get_hub_status')['unconfirmed_answers']
        self.assertEqual(answer['delivery'], two)
        info = self.get('/api/review', id=self.alpha)['round_state']
        for wrong in (99, None):  # Two sessions have it, so it has to say which one it is.
            with self.assertRaises(HubError):
                self.acknowledge(self.alpha, delivery=wrong)
        self.mcp('acknowledge_review', asset_id_or_path=self.alpha, round=1, answer_version=info['answered_at'],
                 state='received', note='읽고 있어요', delivery=one)
        row = self.delivery(self.alpha)
        self.assertEqual((shown(), row['sent_at']), (('acknowledged', 'Asset AI'), first['sent_at']))
        # The other one, which has not said anything yet, is listed beside it.
        self.assertEqual([(other['target']['label'], other['receipt']['state']) for other in row['others']], [('aider', 'sent')])
        # That one reads it as well. The latest word is the one that shows.
        self.acknowledge(self.alpha, delivery=two)
        self.assertEqual(shown(), ('acknowledged', 'aider'))
        self.acknowledge(self.alpha, 'handled', delivery=two)
        self.assertEqual(shown(), ('handled', 'aider'))
        with self.assertRaises(HubError):
            self.acknowledge(self.alpha, delivery=two)

        # The first one confirms while the second is on its way, which then fails for certain or without a word.
        for asset_id, complaint in ((self.alpha, TERN_CLOSED), (self.beta, '')):
            with self.subTest(complaint):
                self.tern.calls.clear()
                self.tern.failing.clear()
                self.ask(asset_id)
                self.save(asset_id)
                self.deliver(asset_ids=[asset_id])
                one = self.named_delivery(0)
                self.tern.failing.add('send')
                self.tern.complaint = complaint
                self.tern.first['send'] = lambda: self.acknowledge(asset_id, delivery=one)
                result = self.resend(self.delivery(asset_id), target_id='26', expected=409 if complaint else 200)
                self.tern.first.clear()
                self.assertEqual(result.get('mode'), None if complaint else 'unknown')
                self.assertEqual(shown(asset_id), ('acknowledged', 'Asset AI'))
                self.assertEqual([other['receipt']['state'] for other in self.delivery(asset_id)['others']],
                                 [] if complaint else ['unknown'])

    def attach(self, asset_id, shade):
        query = urlencode(dict(asset_id=asset_id, kind='photo'))
        return self.request('/api/save-markup?' + query, 'POST', png((shade, shade, shade)), {'Content-Type': 'image/png'},
                            expected=201)[0]

    def open_round(self, asset_id, number, expected=200):
        body = dict(project=self.server.hub.identity, asset_id=asset_id, round=number)
        return self.request('/api/review/round', 'POST', body, expected=expected)[0]

    def finish(self, asset_id):
        """An answer with a picture that the AI has finished, as the hub shows it then."""
        self.ask(asset_id)
        self.attach(asset_id, 10)
        self.edit(asset_id, notes='first answer')
        self.deliver()
        self.acknowledge(asset_id, 'handled')
        review = self.get('/api/review', id=asset_id)
        self.assertEqual(review['round_state']['state'], 'handled')
        return review

    def assert_round_in_history(self, review, finished):
        old = [entry for entry in review['history'] if entry.get('kind') == 'round'][-1]
        for key in ('status', 'notes', 'markups', 'answered_at', 'sent_copy', 'handled_at'):
            self.assertEqual(old.get(key), finished.get(key), key)
        self.assertEqual((old['round'], old['round_state']['state']), (1, 'handled'))

    def test_a_reviewer_starts_a_round_of_his_own_which_is_delivered_confirmed_and_closed_like_any(self):
        finished = self.finish(self.alpha)
        opened = self.open_round(self.alpha, 1)['review']
        self.assertEqual((opened['round_state']['round'], opened['round_state']['state'], opened['status'], opened['notes']),
                         (2, 'open', 'unreviewed', ''))
        self.assertNotIn('review_request', opened)
        self.assertNotIn('markups', opened)
        self.assert_round_in_history(opened, finished)
        self.open_round(self.alpha, 1, expected=409)  # A second press opens no other one.
        self.open_round(self.alpha, 2, expected=409)  # Neither does one on the round that still takes words.
        row, = self.get('/api/review-queue')['items']
        self.assertEqual((row['asset_id'], row['inbox_state']), (self.alpha, 'waiting'))
        self.assertEqual(self.deliver(dry_run=True)['queued_count'], 0)

        saved = self.save(self.alpha, notes='second thoughts')
        self.assertEqual((saved['round_state']['round'], saved['round_state']['state']), (2, 'unsent'))
        self.open_round(self.alpha, 2, expected=409)  # What he has not sent yet is not put away.
        self.assertEqual(self.deliver()['sent_count'], 1)
        prompt = self.told()[-1]
        self.assertIn(f'판 2 · 에셋 ID: {self.alpha}', prompt)
        self.assertIn(f'답변 버전: {saved["round_state"]["answered_at"]}', prompt)
        self.assertIn('second thoughts', prompt)
        self.assertNotIn('first answer', prompt)
        pending = next(row for row in self.mcp('list_pending_reviews')['reviews'] if row['asset_id'] == self.alpha)
        self.assertEqual(pending['round_state']['round'], 2)
        self.acknowledge(self.alpha)
        read = self.mcp('get_asset_review', asset_id_or_path=self.alpha)['review']
        self.assertEqual((read['round_state']['round'], read['round_state']['state'], read['notes']),
                         (2, 'acknowledged', 'second thoughts'))

        self.ask(self.alpha)
        review = self.get('/api/review', id=self.alpha)
        self.assertEqual((review['round_state']['round'], review['round_state']['state']), (3, 'waiting'))
        self.assertEqual([(old['round'], old['round_state']['state']) for old in review['history'] if old.get('kind') == 'round'],
                         [(1, 'handled'), (2, 'closed')])

    def test_a_reviewer_takes_back_a_round_of_his_own_only_while_it_is_empty(self):
        finished = self.finish(self.alpha)
        cancel = dict(project=self.server.hub.identity, asset_id=self.alpha, round=2, cancel=True)
        self.open_round(self.alpha, 1)
        self.request('/api/review/round', 'POST', cancel)
        review = self.get('/api/review', id=self.alpha)
        self.assertEqual(review, finished)
        self.request('/api/review/round', 'POST', cancel, expected=409)  # A second press takes nothing else back.

        self.open_round(self.alpha, 1)
        self.attach(self.alpha, 20)
        self.request('/api/review/round', 'POST', cancel, expected=409)  # What he put into it is not thrown away.
        self.assertEqual(self.get('/api/review', id=self.alpha)['round_state']['round'], 2)

    def test_a_picture_attached_to_a_finished_answer_starts_the_next_round(self):
        finished = self.finish(self.alpha)
        reply = self.attach(self.alpha, 20)
        opened = reply['review']
        self.assertEqual((opened['round_state']['round'], opened['round_state']['state']), (2, 'open'))
        self.assertEqual(reply['markups'], [reply['attachment']])
        self.assert_round_in_history(opened, finished)
        self.assertEqual(self.attach(self.alpha, 30)['review']['round_state']['round'], 2)
        saved = self.edit(self.alpha, notes='#1 and #2')
        self.assertEqual(len(saved['markups']), 2)
        self.assertEqual(self.deliver()['sent_count'], 1)
        self.assertIn(Path(reply['attachment']['path']).name, self.told()[-1])
        self.assertNotIn(Path(finished['markups'][0]['path']).name, self.told()[-1])
        self.acknowledge(self.alpha, 'handled')
        review = self.get('/api/review', id=self.alpha)
        self.assertEqual((review['round_state']['round'], review['round_state']['state']), (2, 'handled'))
        self.assert_round_in_history(review, finished)

    def test_a_confirmation_that_comes_after_a_new_request_stays_with_its_own_round(self):
        # BUG: it was refused, so the history said for ever that the AI had not confirmed an answer it had.
        self.ask(self.alpha)
        old = self.save(self.alpha, notes='first')['round_state']
        self.deliver()
        self.ask(self.alpha)
        self.server.hub.acknowledge_review(self.alpha, 1, old['answered_at'], 'received', '읽었어요', self.named_delivery())
        self.assertEqual(self.delivery(self.alpha)['receipt']['state'], 'acknowledged')
        self.assertEqual(self.get('/api/review', id=self.alpha)['round_state']['state'], 'waiting')
        new = self.save(self.alpha, notes='second')['round_state']
        self.deliver()
        self.server.hub.acknowledge_review(self.alpha, 1, old['answered_at'], 'handled', '끝')
        review = self.get('/api/review', id=self.alpha)
        self.assertEqual((review['round_state']['state'], review['round_state']['answered_at']), ('sent', new['answered_at']))
        closed, = (item for item in review['history'] if item.get('kind') == 'round')
        self.assertEqual((closed['round_state']['state'], closed['round_state']['ai_note']), ('handled', '끝'))

    def test_an_answer_confirmed_once_stays_in_doubt_where_it_was_sent_after_that(self):
        # BUG: a confirmation of the first session covered a later delivery to another one that nobody knew about.
        self.ask(self.alpha)
        self.save(self.alpha)
        self.deliver()
        self.acknowledge(self.alpha)
        self.tern.failing.add('keys')
        self.assertEqual(self.resend(self.delivery(self.alpha), target_id='26')['mode'], 'unknown')
        row = self.delivery(self.alpha)
        self.assertEqual((row['receipt']['state'], row['target']['label'], row['overdue']), ('unknown', 'aider', True))
        self.assertEqual([other['receipt']['state'] for other in row['others']], ['acknowledged'])
        self.assertEqual(self.overdue().keys(), {self.alpha})
        answer, = self.mcp('get_hub_status')['unconfirmed_answers']
        self.assertEqual((answer['asset_id'], answer['delivery']), (self.alpha, 2))

    def test_a_confirmation_without_a_number_belongs_to_the_answer_version_it_names(self):
        # The hub stopped while the correction was going out, so that attempt never got an outcome.
        class Stopped(BaseException):
            pass

        def stop():
            raise Stopped

        self.save(self.alpha, notes='first')
        self.deliver()
        self.edit(self.alpha, notes='second')
        self.tern.starting['paste'] = stop
        with self.assertRaises(Stopped):
            self.server.hub.ai_send(dict(target_id='21', status='actionable'))
        self.acknowledge(self.alpha, 'handled')
        self.assertEqual(self.get('/api/review', id=self.alpha)['round_state']['state'], 'handled')
        entries = [*read_json(self.root / STORE)[self.alpha]['previous_deliveries'], self.delivery(self.alpha)['receipt']]
        self.assertEqual([entry.get('handled_note', entry.get('note')) for entry in entries], [None, '확인했어요'])

    def test_sending_all_again_names_each_delivery(self):
        # BUG: "Send all again" named nothing, so the same request once more pasted again what it had pasted already, and a
        # late one took along answers that had only then become late.
        self.ask(self.alpha, self.beta)
        self.save(self.alpha)
        self.deliver()
        with self.late:
            listed = self.overdue()
            self.save(self.beta, notes='later')
            self.deliver()
            self.tern.failing.add('keys')
            result = self.deliver(review_versions=listed)
            self.assertEqual((result['mode'], result['review_versions'].keys()), ('unknown', {self.alpha}))
            self.tern.failing.clear()
            pasted = len(self.tern.pasted())
            self.assertEqual(self.deliver(review_versions=listed)['mode'], 'changed')
            self.assertEqual(len(self.tern.pasted()), pasted)
            self.assertEqual(self.resend_all()['sent_count'], 2)
            # One that changed keeps all of them back, so what goes out is always the whole of what was asked for.
            mixed = self.overdue()
            self.acknowledge(self.beta)
            self.assertEqual(self.deliver(review_versions=mixed)['mode'], 'changed')
            self.assertEqual(len(self.tern.pasted()), pasted + 1)
        for wrong in ({}, [], {self.alpha: 1}):
            self.deliver(400, review_versions=wrong)
        for more in (dict(status='all'), dict(asset_ids=[self.alpha]), dict(unsent_only=True), dict(dry_run=True), dict(mark_sent=True)):
            self.deliver(400, review_versions=listed, **more)

    def test_a_confirmation_cannot_slip_between_the_last_look_and_the_paste(self):
        # The text is written from what the hub read before. What was confirmed since is seen when the delivery is stored, and
        # from then until the paste has begun a confirmation has to wait.
        # BUG: the answer was read, then confirmed, then pasted a second time all the same. Later the same could still
        # happen after the delivery was on record and before the paste began.
        # An AI tool's own process has a hub of its own; only the lock file is shared.
        other = create_server(self.root, port=0, config=FIXTURE_CONFIG)
        self.addCleanup(other.server_close)

        def confirm():
            nonlocal confirming
            confirming = pool.submit(other.hub.acknowledge_review, asset_id, 1, info['answered_at'], 'handled', '반영했어요')
            time.sleep(.5)
            stored.append(confirming.done())

        def last_look(*args, **options):
            prompts.append(build_prompt(*args, **options))
            if len(prompts) == 2:
                confirm()
            return prompts[-1]

        for asset_id, moment, stands in ((self.alpha, 'text', True), (self.beta, 'paste', False)):
            prompts, stored, confirming = [], [], None
            self.ask(asset_id)
            self.save(asset_id)
            self.deliver()
            info = self.get('/api/review', id=asset_id)['round_state']
            with self.subTest(moment), self.late, ThreadPoolExecutor(1) as pool:
                pasted = len(self.tern.pasted())
                if moment == 'paste':
                    self.tern.starting['paste'] = confirm
                    self.assertEqual(self.resend_all()['sent_count'], 1)
                else:
                    with patch('server.build_prompt', last_look):
                        self.resend(self.delivery(asset_id))
                        self.assertEqual(self.resend(self.delivery(asset_id))['mode'], 'changed')
                    pasted += 1
                confirming.result(15)
                self.assertEqual((stored, len(self.tern.pasted()) - pasted), ([stands], int(not stands)))
                self.assertEqual(self.delivery(asset_id)['receipt']['state'], 'handled')

    def test_a_delivery_names_the_answer_it_was_asked_for(self):
        # BUG: a delivery named only the asset, so an answer another window saved in between went out in its place.
        self.ask(self.alpha)
        mine = self.save(self.alpha, notes='mine')['round_state']['guard']
        theirs = self.edit(self.alpha, notes='theirs')['round_state']['guard']
        self.assertEqual(self.deliver(review_versions={self.alpha: mine})['mode'], 'changed')
        self.assertEqual(self.tern.calls, [])  # Not even a look for a session.
        self.assertEqual(self.deliver(review_versions={self.alpha: theirs})['sent_count'], 1)
        self.assertIn('theirs', self.told()[0])
        # The same request once more, as after a lost response, sends nothing.
        self.assertEqual(self.deliver(review_versions={self.alpha: theirs})['mode'], 'changed')
        self.assertEqual(len(self.tern.pasted()), 1)

    def test_a_mark_counts_only_for_the_delivery_the_user_was_looking_at(self):
        # BUG: a mark that came late was stored over a newer attempt.
        self.ask(self.alpha)
        self.save(self.alpha)
        self.tern.failing.add('keys')
        self.deliver()
        seen = self.delivery(self.alpha)
        self.resend(seen, target_id='26')
        mark = lambda row: self.request('/api/ai/send', 'POST', dict(mark_sent=True, review_versions={self.alpha: row['guard']}))[0]
        self.assertEqual(mark(seen)['sent_count'], 0)
        self.assertEqual(self.delivery(self.alpha)['receipt']['state'], 'unknown')
        self.assertEqual(mark(self.delivery(self.alpha))['sent_count'], 1)
        row = self.delivery(self.alpha)
        self.assertEqual((row['receipt']['state'], row['receipt']['marked'], row['target']['label'], row['overdue']),
                         ('sent', True, 'aider', False))

    def test_an_answer_cleared_while_it_is_sent_keeps_what_became_of_the_delivery(self):
        # BUG: the outcome was dropped with the answer. The page said "sent" although nobody knew, and the history said later
        # that nobody knew although Tern had taken it.
        def clear():
            self.tern.first.clear()
            self.request('/api/reviews/batch', 'POST', dict(project=self.server.hub.identity, asset_ids=[self.alpha], status='unreviewed'))

        def clear_and_ask():
            clear()
            self.ask(self.alpha)

        for change in (clear, clear_and_ask):
            for failing, mode, state in ((None, 'tern', 'sent'), ('keys', 'unknown', 'unknown')):
                with self.subTest(change=change.__name__, mode=mode):
                    self.clear_reviews()
                    info = self.save(self.alpha, notes='answer')['round_state']
                    self.tern.failing = {failing} - {None}
                    self.tern.first['send'] = change
                    self.assertEqual(self.deliver()['mode'], mode)
                    self.assertEqual(self.delivery(self.alpha)['receipt']['state'], state)
                    # The AI has that answer all the same, and may say so.
                    self.server.hub.acknowledge_review(self.alpha, info['round'], info['answered_at'], 'handled', '반영했어요', 1)
                    self.assertEqual(self.delivery(self.alpha)['receipt']['state'], 'handled')
        self.clear_reviews()
        self.save(self.alpha, notes='answer')
        self.tern.failing, self.tern.complaint, self.tern.first['send'] = {'send'}, TERN_CLOSED, clear
        self.deliver(409)
        self.assertEqual(self.get('/api/review-deliveries')['reviews'], [])

    def test_a_hub_that_stops_before_the_paste_leaves_a_delivery_nobody_knows_about(self):
        # BUG: the answer read as sent, "accepted by Tern", although the hub had stopped before it pasted anything.
        class Stopped(BaseException):
            pass

        def stop():
            raise Stopped

        # No AI has ever asked here, so a late confirmation would never be reported.
        self.save(self.alpha, notes='precious')
        self.tern.starting['paste'] = stop
        with self.assertRaises(Stopped):
            self.server.hub.ai_send(dict(target_id='21', status='actionable'))
        self.tern.starting.clear()
        after = create_server(self.root, port=0, config=FIXTURE_CONFIG)
        self.addCleanup(after.server_close)
        state = lambda: round_state(after.hub.reviews()[self.alpha])['state']
        self.assertEqual(state(), 'sending')
        with patch('review_rounds.SENDING_LIMIT', timedelta(0)):
            self.assertEqual(state(), 'unknown')
            row, = self.get('/api/review-deliveries')['reviews']
            self.assertEqual((row['receipt']['state'], row['overdue'], row['resend']), ('unknown', True, True))
            self.assertEqual(self.overdue().keys(), {self.alpha})
            # Never again by itself: only when the user says so.
            self.assertEqual(self.deliver()['mode'], 'empty')
            self.assertEqual(self.resend_all()['sent_count'], 1)
        self.assertEqual([('precious' in prompt) for prompt in self.told()], [True])
        self.assertEqual(state(), 'sent')

    def test_a_delivery_with_an_unknown_outcome_is_never_repeated_by_itself(self):
        # BUG: a paste that Tern took before it went silent was rolled back to "not sent", and the next delivery sent it twice.
        def check(asset_id, pasted):
            result = self.deliver(asset_ids=[asset_id])
            self.assertEqual((result['mode'], result['sent_count'], result['unsent_count']), ('unknown', 0, 0))
            self.assertIn('id', result['problem'])
            row = self.delivery(asset_id)
            self.assertEqual((row['receipt']['state'], row['overdue'], row['target']['label']), ('unknown', True, 'Asset AI'))
            self.assertEqual(self.deliver(asset_ids=[asset_id])['mode'], 'empty')
            self.assertEqual(len(self.tern.pasted()), pasted)
            return row

        self.save(self.alpha)
        self.tern.delays['paste'] = 60
        with patch('ai_bridge.SEND_LIMIT', .2):
            row = check(self.alpha, 1)
        self.tern.delays.clear()
        # The AI had it all the time.
        self.acknowledge(self.alpha)
        self.assertEqual(self.delivery(self.alpha)['receipt']['state'], 'acknowledged')
        self.assertNotIn(self.alpha, overdue_answers(self.server.hub.reviews()))

        self.save(self.beta)
        self.tern.failing.add('keys')
        row = check(self.beta, 2)
        # The user finds it there and says so, or sends it again.
        self.assertEqual(self.overdue().keys(), {self.beta})
        self.assertEqual(self.resend(row)['mode'], 'unknown')
        self.tern.failing.clear()
        self.assertEqual(self.resend(row)['mode'], 'changed')
        row = self.delivery(self.beta)
        marked, _ = self.request('/api/ai/send', 'POST', dict(mark_sent=True, review_versions={self.beta: row['guard']}))
        self.assertEqual((marked['sent_count'], marked['overdue']), (1, {}))
        row = self.delivery(self.beta)
        self.assertEqual((row['receipt']['state'], row['target']['label']), ('sent', 'Asset AI'))

    def test_a_confirmation_counts_whatever_the_terminal_reported_and_whatever_the_user_wrote_since(self):
        self.save(self.alpha)
        # Enter reached the AI, which answered before Tern did.
        self.tern.delays['keys'] = 60
        self.tern.first['send'] = lambda: self.tern.calls[-1][2] == 'keys' and self.acknowledge(self.alpha)
        with patch('ai_bridge.SEND_LIMIT', .2):
            result = self.deliver()
        self.assertEqual((result['mode'], result['sent_count']), ('tern', 1))
        self.assertEqual(self.delivery(self.alpha)['receipt']['state'], 'acknowledged')
        self.tern.delays.clear()
        self.tern.first.clear()

        # BUG: a confirmation of the delivered answer was refused once the user had begun a correction.
        sent = self.save(self.beta, notes='delivered')['round_state']
        self.deliver()
        self.edit(self.beta, notes='corrected')
        review = self.server.hub.acknowledge_review(self.beta, 1, sent['answered_at'], 'handled', '반영했어요')
        self.assertEqual((review['round_state']['state'], self.delivery(self.beta)['receipt']['state']), ('corrected', 'handled'))
        self.assertIn('corrected', self.deliver(dry_run=True)['prompt'])

    def test_deliveries_stored_by_older_hubs_read_as_they_did(self):
        # 1.3.1 kept no copy at first, 1.4.0 and 1.4.1 a copy without a target, an id or an outcome.
        at = lambda minute: f'2026-01-02T03:{minute:02}:00.000000+00:00'
        answer = dict(status='changes', notes='old', tags=[], starred=False, round=1, answered_at=at(1), updated_at=at(1), history=[])
        copy = dict(status='changes', notes='old', answered_at=at(1), sent_at=at(2))
        stored = {
            'Props/Plain': (dict(answer, sent_at=at(2)), 'sent'),
            'Props/Copied': (dict(answer, sent_at=at(2), sent_copy=copy), 'sent'),
            'Props/Received': (dict(answer, sent_at=at(2), sent_copy=copy, acknowledged_at=at(3), acknowledged_note='읽음'), 'acknowledged'),
            'Props/Handled': (dict(answer, sent_at=at(2), sent_copy=copy, handled_at=at(3), handled_note='끝'), 'handled'),
            'Props/Edited': (dict(answer, sent_at=None, sent_copy=copy, answered_at=at(4), updated_at=at(4)), 'corrected'),
            'Props/Unsent': (dict(answer, sent_at=None), 'unsent'),
            'Props/Twice': (dict(answer, sent_at=at(6), answered_at=at(5), updated_at=at(5), sent_copy=dict(copy, answered_at=at(5), sent_at=at(6)),
                                 previous_deliveries=[dict(copy, handled_at=at(3), handled_note='끝')]), 'sent'),
        }
        store = self.root / STORE
        store.write_text(json.dumps({key: record for key, (record, _) in stored.items()}), encoding='utf-8')
        before = store.read_bytes()
        for asset_id, (_, state) in stored.items():
            self.assertEqual((asset_id, self.get('/api/review', id=asset_id)['round_state']['state']), (asset_id, state))
        self.assertEqual({row['asset_id']: row['receipt']['state'] for row in self.get('/api/review-deliveries')['reviews']},
                         {'Props/Plain': 'sent', 'Props/Copied': 'sent', 'Props/Received': 'acknowledged',
                          'Props/Handled': 'handled', 'Props/Edited': 'sent', 'Props/Twice': 'sent'})
        self.assertEqual((self.overdue(), store.read_bytes()), ({}, before))
        # What is stored from now on leaves the earlier deliveries what they were.
        self.server.hub.acknowledge_review('Props/Twice', 1, at(5), 'handled', '다시 끝')
        review = self.get('/api/review', id='Props/Twice')
        self.assertEqual((review['round_state']['state'], review['handled_note']), ('handled', '다시 끝'))
        self.assertEqual([entry['handled_note'] for entry in review['previous_deliveries']], ['끝'])

    def test_an_answer_goes_only_to_the_session_confirmed_for_its_own_round(self):
        # BUG: the session was looked up for the old round, and a round another AI had asked for meanwhile went there.
        def request_from(pane, summary):
            self.server.hub.request_reviews([dict(asset_id=self.alpha, summary=summary)], requester_id=pane)
            self.save(self.alpha, notes=summary)

        request_from('21', 'first')
        self.tern.first['ls'] = lambda: request_from('26', 'second')
        self.assertEqual(self.request('/api/ai/send', 'POST', dict(status='actionable'))[0]['mode'], 'changed')
        self.assertEqual(self.tern.pasted(), [])
        info = self.get('/api/review', id=self.alpha)['round_state']
        self.assertEqual((info['round'], info['state']), (2, 'unsent'))
        self.tern.first.clear()
        self.request('/api/ai/send', 'POST', dict(status='actionable'))
        self.assertEqual([call[1] for call in self.tern.calls if call[0] == 'send'], ['26', '26'])
        # An edit in the meantime is a new version of the answer, and the user has not sent that one.
        self.save(self.beta, notes='old words')
        self.tern.first['ls'] = lambda: self.edit(self.beta, notes='new words')
        self.assertEqual(self.deliver(asset_ids=[self.beta])['mode'], 'changed')
        self.assertEqual(self.get('/api/review', id=self.beta)['round_state']['state'], 'unsent')

    def test_a_delivery_is_on_record_before_the_paste_and_a_refused_one_changes_nothing_the_user_sees(self):
        def record(asset_id=self.alpha):
            return read_json(self.root / STORE)[asset_id]

        def at_paste(change=lambda: None):
            seen = []

            def look():
                self.tern.first.clear()
                seen.append(round_state(record())['state'])
                change()
            self.tern.first['send'] = look
            return seen

        def seen_by_the_user():
            """All but the guard, which every attempt changes."""
            info = {key: value for key, value in round_state(record()).items() if key != 'guard'}
            return info, [{key: value for key, value in row.items() if key != 'guard'}
                          for row in self.get('/api/review-deliveries')['reviews']], self.get('/api/review-queue')['items'][0]['asset_id']

        self.ask(self.alpha)
        self.save(self.alpha, notes='answer')
        before = seen_by_the_user()
        self.tern.failing.add('send')
        self.tern.complaint = TERN_CLOSED
        seen = at_paste()
        self.deliver(409)
        self.assertEqual((seen, seen_by_the_user()), (['sending'], before))
        self.assertTrue(record()['review_request']['active'])
        self.tern.failing.clear()
        self.deliver()
        self.assertEqual(round_state(record())['state'], 'sent')

        # Sending again fails: the first delivery is what counts, also when the answer is edited at that moment.
        first, row = record(), self.delivery(self.alpha)
        self.tern.failing.add('send')
        self.resend(row, expected=409)
        again = self.delivery(self.alpha)
        self.assertEqual({**again, 'guard': None}, {**row, 'guard': None})
        self.assertEqual((record()['sent_copy'], record()['sent_at']), (first['sent_copy'], first['sent_at']))
        at_paste(lambda: self.edit(self.alpha, notes='corrected'))
        self.resend(again, expected=409)
        self.assertEqual((record()['sent_copy'], round_state(record())['state']), (first['sent_copy'], 'corrected'))
        self.assertEqual(self.delivery(self.alpha)['others'], [])

        # A new request closes the round at that moment.
        at_paste(lambda: self.ask(self.alpha))
        self.deliver(409)
        closed = next(item for item in record()['history'] if item.get('kind') == 'round')
        self.assertEqual((closed['sent_copy'], closed['sent_at']), (first['sent_copy'], None))

        # The same moments of a delivery nobody knows about: what the user did meanwhile stands, and the delivery stays in
        # doubt where it belongs.
        self.tern.complaint = ''
        self.save(self.beta)
        at_paste(lambda: self.edit(self.beta, notes='corrected'))
        self.assertEqual(self.deliver(asset_ids=[self.beta])['mode'], 'unknown')
        self.assertEqual((self.get('/api/review', id=self.beta)['round_state']['state'], self.delivery(self.beta)['receipt']['state']),
                         ('corrected', 'unknown'))
        at_paste(lambda: self.ask(self.beta))
        self.assertEqual(self.deliver(asset_ids=[self.beta])['mode'], 'unknown')
        self.assertEqual((self.get('/api/review', id=self.beta)['round_state']['state'], self.delivery(self.beta)['receipt']['state']),
                         ('waiting', 'unknown'))
        self.assertEqual(self.overdue(), {})

    def test_a_round_closed_by_a_new_request_is_not_a_confirmation(self):
        # BUG: closing a round wrote the time at which an AI finishes one, so a lost answer read as completed.
        self.ask(self.alpha, self.beta)
        for asset_id in (self.alpha, self.beta):
            self.save(asset_id)
        self.deliver()
        self.acknowledge(self.beta, 'handled')
        self.ask(self.alpha, self.beta)

        def check():
            for asset_id, receipt_state, state in ((self.alpha, 'sent', 'closed'), (self.beta, 'handled', 'handled')):
                with self.subTest(asset_id):
                    self.assertEqual(self.delivery(asset_id)['receipt']['state'], receipt_state)
                    old, = (item for item in self.get('/api/review', id=asset_id)['history'] if item.get('kind') == 'round')
                    self.assertEqual((old['round_state']['state'], old['round_state']['deliverable']), (state, False))

        check()
        # The files of 1.3.1 and 1.4.1 hold that time in every closed round.
        store = self.root / STORE
        reviews = read_json(store)
        for record in reviews.values():
            for old in record['history']:
                if old.get('kind') == 'round':
                    old.setdefault('handled_at', old['archived_at'])
                    old['sent_copy'].pop('target')
        store.write_text(json.dumps(reviews), encoding='utf-8')
        check()

    def test_only_a_delivery_an_ai_can_confirm_and_of_the_current_round_is_late(self):
        def late():
            with self.late:
                return len(self.overdue())

        # No AI has asked for a review or confirmed one here: it may not be connected to the hub.
        self.save(self.alpha)
        self.deliver()
        self.assertEqual(late(), 0)
        self.ask(self.beta)
        self.assertEqual(late(), 1)
        self.ask(self.alpha)
        self.assertEqual(late(), 0)
        copied = self.save(self.alpha)
        self.request('/api/ai/send', 'POST', dict(mark_sent=True, review_versions={self.alpha: copied['round_state']['guard']}))
        self.assertEqual((late(), self.delivery(self.alpha)['target']), (0, {'provider': 'copy'}))
        # A delivery stored before the hub kept its target.
        self.save(self.beta)
        self.deliver()
        self.assertEqual(late(), 1)
        store = self.root / STORE
        reviews = read_json(store)
        del reviews[self.beta]['sent_copy']['target']
        store.write_text(json.dumps(reviews), encoding='utf-8')
        self.assertEqual((late(), self.delivery(self.beta)['target'], self.delivery(self.beta)['receipt']['state']), (0, None, 'sent'))


def question(name, **fields):
    return dict(id=name, category='차고', question='수리는 몇 단계로 할까요?', summary='첫 줄입니다.\n둘째 줄입니다.', options=[
        dict(key='A', label='한 단계', good='빠릅니다', bad='단순합니다'), dict(key='B', label='세 단계')], recommended='A') | fields


class QuestionTests(HTTPFixture):
    """Questions in words: asked over MCP, answered and drafted over HTTP, sent to the session that asked."""
    alpha, picture = 'Props/Alpha', f'{ALPHA}/Look.png'

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        fixture(cls.root, f'{ALPHA}/Alpha.obj')
        fixture(cls.root, cls.picture, png((10, 20, 30)))
        fixture(cls.root, 'Outside.png', png((10, 20, 30)))
        config = fixture(cls.root, 'hub_config.json', FIXTURE_CONFIG)
        cls.command = [sys.executable, '-B', str(HERE / 'mcp_server.py'), '--config', str(config)]

    def setUp(self):
        self.clear_reviews()
        self.hub = self.server.hub
        self.tern, self.given = omp_sessions(self)

    def ask(self, *questions, pane='21', **fields):
        return self.hub.ask_questions([question(entry) if isinstance(entry, str) else entry for entry in questions],
                                      requester_id=pane, **fields)['queued']

    def review(self, name):
        return self.get('/api/review', id=f'question:{name}')

    def round(self, name):
        """What the page sends back with an answer or a draft, to say what it was written for."""
        record = self.review(name)
        return dict(asset_id=f'question:{name}', base_requested_at=record['review_request']['requested_at'],
                    base_updated_at=record.get('updated_at'))

    def answer(self, name, expected=200, **fields):
        return self.post_review(self.round(name) | fields, expected=expected)[0]

    def draft(self, at, key, notes, seq=1, expected=200, **fields):
        """What a page stores while somebody writes: its own draft, and the names of those to take out."""
        body = dict(project=self.hub.identity, asset_id=at['asset_id'], key=key, seq=seq, at=seq, requested_at=at.get('base_requested_at'), answered_at=None,
                    answer=dict(notes=notes), label='', used={})
        return self.request('/api/review/draft', 'POST', body | fields, expected=expected)[0]

    def drafts(self, name):
        return [(draft['key'], draft['answer']['notes']) for draft in self.review(name).get('drafts', [])]

    def send(self, *names, expected=200, **body):
        versions = {f'question:{name}': self.review(name)['round_state']['guard'] for name in names}
        return self.request('/api/ai/send', 'POST', dict(review_versions=versions) | body, expected=expected)[0]

    def rows(self, scope='queue'):
        path, query = ('/api/review-queue', dict(of='questions')) if scope == 'queue' else ('/api/review-inbox', dict(scope=scope, of='questions'))
        return {row['asset_id'].removeprefix('question:'): row for row in self.get(path, **query)['items']}


    def test_one_of_three_questions_is_answered_sent_and_confirmed_alone(self):
        replies = mcp_exchange(self.command, [mcp_call(
            1, 'ask_questions', group_title='차고 규칙', asker='차고 담당', questions=[
                question('repair-steps', files=[dict(path=self.picture, caption='지금 화면')],
                         cases=[dict(game='어느 게임', does='세 단계', fails='지루함', url='https://example.com/a?b=1')]),
                question('repair-cost', question='값은 얼마로 할까요?'), question('repair-place')])],
            env=dict(os.environ, TERN_PANE='21'))
        self.assertEqual([row['asset_id'] for row in mcp_result(replies[0])['queued']],
                         ['question:repair-steps', 'question:repair-cost', 'question:repair-place'])
        row = self.rows()['repair-steps']
        self.assertEqual((row['name'], row['category'], row['path'], row['inbox_state'], row['has_draft'], row['preview_file'],
                          row['preview_kind']),
                         ('수리는 몇 단계로 할까요?', '차고', 'question:repair-steps', 'waiting', False, self.picture, 'image'))
        self.assertEqual((row['question']['requester_id'], row['question']['asker'], row['question']['cases'][0]['url']),
                         ('21', '차고 담당', 'https://example.com/a?b=1'))
        group = row['question']['group']
        self.assertEqual((group['title'], group['index'], group['count']), ('차고 규칙', 1, 3))
        self.assertEqual(self.rows()['repair-place']['question']['group'], {**group, 'index': 3})
        self.assertEqual(group['answered'], 0)

        self.answer('repair-steps', picked=['A'], used_precheck=True)
        self.assertEqual([name for name, row in self.rows().items() if row['round_state']['deliverable']], ['repair-steps'])
        sent = self.request('/api/ai/send?of=questions', 'POST', dict(status='actionable'))[0]
        self.assertEqual((sent['mode'], sent['sent_count'], sent['deliveries'][0]['requester_id']), ('tern', 1, '21'))
        (pane, prompt), = self.given
        self.assertEqual(pane, '21')
        for text in ('질문 이름: question:repair-steps', '첫 줄입니다.', '둘째 줄입니다.', 'A 한 단계 (선택, 추천 그대로)', 'B 세 단계 (미선택)',
                     '「차고 규칙」 3개 중 1번째', '물은 대화: 차고 담당', '함께 물은 질문 가운데 2개는 아직'):
            self.assertIn(text, prompt)
        self.assertNotIn('repair-cost', prompt)
        info = self.review('repair-steps')['round_state']
        mcp_result(mcp_exchange(self.command, [mcp_call(
            1, 'acknowledge_review', asset_id_or_path='question:repair-steps', round=info['round'], answer_version=info['answered_at'],
            delivery=int(re.search(r'전달 번호: (\d+)', prompt)[1]), state='handled', note='반영했습니다')])[0])
        self.assertEqual([self.review(name)['round_state']['state'] for name in ('repair-steps', 'repair-cost', 'repair-place')],
                         ['handled', 'waiting', 'waiting'])
        # Only an answer counts: one that was taken back is not answered.
        self.server.hub.withdraw_question('repair-cost', '필요 없음')
        self.assertEqual(self.rows()['repair-place']['question']['group']['answered'], 1)

    def test_the_asset_inbox_and_its_counts_have_no_questions(self):
        self.hub.request_reviews([dict(asset_id=self.alpha, summary='그림', question='이대로 갈까요?')], requester_id='21')
        self.ask('steps', 'cost')
        self.answer('steps', picked=['A'])
        for path in ('/api/review-queue', '/api/review-inbox', '/api/catalog/signature', '/api/ai/status', '/api/reviews', '/api/review-deliveries'):
            with self.subTest(path):
                assets, questions = self.get(path), self.get(path, of='questions')
                self.assertEqual([(found['inbox_waiting_count'], found['inbox_sendable_count']) for found in (assets, questions)], [(1, 0), (1, 1)])
                self.request(f'{path}?of=other', expected=400)
        self.assertEqual([row['asset_id'] for row in self.get('/api/review-queue')['items']], [self.alpha])
        self.assertEqual(set(self.rows()), {'steps', 'cost'})
        self.assertEqual(len(self.get('/api/review-queue', of='all')['items']), 3)
        self.assertEqual(self.get('/api/notifications/waiting'), {'waiting': 1})

    def test_sending_what_is_answered_takes_no_question_unless_it_is_asked_for(self):
        self.hub.request_reviews([dict(asset_id=self.alpha, summary='그림', question='이대로 갈까요?')], requester_id='22')
        self.post_review(dict(asset_id=self.alpha, status='approved', base_requested_at=self.get('/api/review', id=self.alpha)['review_request']['requested_at'], base_updated_at=None))
        self.ask('steps')
        self.answer('steps', picked=['A'])
        self.assertEqual([row['asset_id'] for row in self.get('/api/reviews/handoff', status='all')['reviews']], [self.alpha])
        self.assertEqual([row['asset_id'] for row in self.get('/api/reviews/handoff', status='all', of='questions')['reviews']], ['question:steps'])
        sent = self.request('/api/ai/send', 'POST', dict(status='actionable', target_id='21'))[0]
        self.assertEqual((sent['sent_count'], list(sent['review_versions'])), (1, [self.alpha]))
        self.assertEqual(self.review('steps')['round_state']['state'], 'unsent')
        sent = self.request('/api/ai/send?of=questions', 'POST', dict(status='actionable', target_id='21'))[0]
        self.assertEqual(list(sent['review_versions']), ['question:steps'])

    def test_an_answer_sent_again_goes_to_the_one_that_got_it_last(self):
        # BUG: an answer the user had sent to another session went to the one that asked when it was sent again.
        self.hub.request_reviews([dict(asset_id=self.alpha, summary='그림', question='이대로 갈까요?')], requester_id='26')
        self.post_review(dict(asset_id=self.alpha, status='approved', base_requested_at=self.get('/api/review', id=self.alpha)['review_request']['requested_at'], base_updated_at=None))
        self.request('/api/ai/send', 'POST', dict(status='actionable', target_id='21'))
        self.ask('steps', 'cost')
        self.answer('steps', picked=['A'])
        self.send('steps', target_id='26')
        guards = lambda: {name: self.get('/api/review', id=name)['round_state']['guard'] for name in (self.alpha, 'question:steps')}
        again = self.request('/api/ai/send', 'POST', dict(review_versions=guards()))[0]
        self.assertEqual((again['sent_count'], [pane for pane, _ in self.given]), (2, ['21', '26', '26', '21']))
        self.send('steps', target_id='21')
        self.send('steps')
        self.assertEqual([pane for pane, _ in self.given][4:], ['21', '21'])
        # Nobody knows where one went that was copied by hand, so only the user can say where it goes.
        self.answer('cost', picked=['A'])
        self.send('cost', mark_sent=True)
        self.assertEqual(self.send('cost', expected=409)['error']['id'], 'the_last_receiver_is_unknown')
        self.send('cost', target_id='26')
        self.tern.document = dict(sessions=[], detached=[])
        self.assertEqual(self.send('cost', expected=409)['error']['id'], 'the_last_receiver_is_gone')
        self.assertEqual([pane for pane, _ in self.given][6:], ['26'])

    def test_saved_answers_of_different_calls_arrive_as_one_delivery(self):
        self.ask('steps')
        self.ask('cost')
        for name in ('steps', 'cost'):
            self.answer(name, picked=['A'])
        self.assertEqual(self.given, [])
        sent = self.send('steps', 'cost')
        self.assertEqual((sent['sent_count'], sent['inbox_sendable_count']), (2, 0))
        (pane, prompt), = self.given
        self.assertEqual((pane, all(f'질문 이름: question:{name}' in prompt for name in ('steps', 'cost'))), ('21', True))

    def test_every_way_to_answer_says_what_the_user_did_and_never_asks_to_be_shown_again(self):
        ways = {
            'kept': (dict(picked=['A'], used_precheck=True), 'kept', '추천 그대로, 적은 말 없음'),
            'noted': (dict(picked=['A'], used_precheck=True, notes='소리는 빼 주세요'), 'kept_with_note', '추천 그대로, 적은 말 있음'),
            'pressed': (dict(picked=['A']), 'chosen', '추천과 같은 보기를 직접 고름'),
            'other-pick': (dict(picked=['B']), 'chosen', '추천과 다르게 직접 고름'),
            'none-fits': (dict(other_checked=True), 'chosen', '이 중에 없다고 답함'),
            'words': (dict(notes='둘을 섞어 주세요'), 'chosen', '보기를 고르지 않고 글로 답함'),
        }
        for name, (answer, kind, verdict) in ways.items():
            with self.subTest(name):
                self.ask(name)
                record = self.answer(name, **answer)
                self.assertEqual(record['status'], 'approved')
                self.assertEqual(self.rows()[name]['choice']['answer_kind'], kind)
                self.send(name)
                prompt = self.given[-1][1]
                self.assertIn(f'결정: 정함 ({verdict})', prompt)
                for text in ('고쳐서', '다시 보여', '수정요청'):
                    self.assertNotIn(text, prompt)
                if note := answer.get('notes'):
                    self.assertLess(prompt.index(note), prompt.index('물은 내용'))
        self.ask(question('several', multiple=True, recommended=['A', 'B']))
        self.answer('several', picked=['B', 'A'])
        self.assertEqual(self.rows()['several']['choice']['picked'], ['A', 'B'])
        self.ask('refused')
        for wrong in ({}, dict(notes=' '), dict(picked=['A', 'B']), dict(picked=['C']), dict(picked=['B'], used_precheck=True),
                      dict(picked=['A'], other_checked=True), dict(notes='글' * 4001), dict(picked=['A'], status='changes')):
            self.answer('refused', expected=400, **wrong)
        self.answer('refused', expected=409, picked=['A'], base_requested_at='2026-01-01T00:00:00Z')

    def test_a_draft_outlives_a_restart_a_new_round_and_a_withdrawal_and_no_ai_reads_it(self):
        secret = '아직 보내지 않은 글'
        self.ask('steps')
        at = self.round('steps')
        self.draft(at, 'pc', secret)
        restarted = create_server(self.root, 0, FIXTURE_CONFIG)
        restarted.server_close()
        self.assertEqual([draft['answer'] for draft in restarted.hub.reviews()['question:steps']['drafts']], [dict(notes=secret)])
        self.assertTrue(self.rows()['steps']['has_draft'])
        self.assertEqual(self.review('steps')['round_state']['state'], 'waiting')

        self.ask(question('steps', replaces=1))
        # What was typed until the page heard of the new round.
        self.draft(at, 'pc', secret + ' 끝', seq=2)
        self.assertEqual(self.review('steps')['drafts'][0]['requested_at'], at['base_requested_at'])
        self.draft(self.round('steps'), 'pc-new', secret)
        self.hub.withdraw_question('steps', '다른 결정으로 풀렸습니다')
        row = self.rows()['steps']
        self.assertEqual((row['inbox_state'], row['round_state']['state'], row['question']['withdrawn_reason'], row['has_draft']),
                         ('withdrawn', 'withdrawn', '다른 결정으로 풀렸습니다', True))
        self.assertEqual(self.drafts('steps'), [('pc', secret + ' 끝'), ('pc-new', secret)])
        self.answer('steps', expected=409, picked=['A'])
        for reply in mcp_exchange(self.command, [mcp_call(1, 'get_asset_review', asset_id_or_path='question:steps'),
                                                 mcp_call(2, 'list_pending_reviews', status='all'), mcp_call(3, 'get_hub_status')]):
            self.assertNotIn('아직 보내지', json.dumps(mcp_result(reply), ensure_ascii=False))
        for path in ('/api/reviews/handoff?status=all', '/api/reviews/pending?status=all', '/api/review-deliveries'):
            self.assertNotIn('아직 보내지', json.dumps(self.request(path)[0], ensure_ascii=False))
        self.request('/api/review-inbox/dismiss', 'POST', dict(asset_ids=['question:steps']))
        self.assertNotIn('steps', self.rows())

    def test_a_question_taken_back_stays_while_an_earlier_round_holds_a_draft(self):
        self.ask('steps')
        self.draft(self.round('steps'), 'pc', '첫 판에 쓴 글')
        self.ask(question('steps', replaces=1))
        self.hub.withdraw_question('steps', '필요 없음')
        row = self.rows()['steps']
        self.assertEqual((row['inbox_state'], row['has_draft'], self.drafts('steps')), ('withdrawn', True, [('pc', '첫 판에 쓴 글')]))
        self.draft(self.round('steps'), 'any', None, answer=None, gone={'pc': 1})
        self.assertNotIn('steps', self.rows())

    def test_a_draft_leaves_only_when_it_is_named_as_it_is(self):
        self.ask('steps')
        first = self.round('steps')
        self.draft(first, 'phone', '전화에서 쓴 글')
        self.draft(first, 'pc', '컴퓨터에서 쓴 글', seq=3)
        self.draft(first, 'pc', '늦게 온 글', seq=2)
        self.assertEqual(self.drafts('steps'), [('phone', '전화에서 쓴 글'), ('pc', '컴퓨터에서 쓴 글')])
        # A page of another project, or one that does not say, neither answers nor takes a draft out.
        for project in ('another-project', None):
            refused = self.answer('steps', 409, project=project, picked=['A'], drafts={'pc': 3, 'phone': 1})
            self.assertEqual(refused['error']['id'], 'this_page_belongs_to_another_project')
        # Nor does one that leaves the name out, as scripts for older hubs do.
        for path, body in (('/api/review', dict(picked=['A'], drafts={'pc': 3, 'phone': 1})), ('/api/review/draft', dict(gone={'pc': 3, 'phone': 1}))):
            at = self.round('steps') if path == '/api/review' else dict(asset_id='question:steps')
            self.request(path, 'POST', at | body, expected=409)
        self.assertEqual((len(self.drafts('steps')), self.review('steps').get('updated_at')), (2, None))
        # Written on since the page with the answer saw it.
        self.draft(first, 'phone', '더 쓴 글', seq=2)
        self.answer('steps', picked=['A'], used_precheck=True, drafts={'pc': 3, 'phone': 1})
        self.assertEqual((self.drafts('steps'), self.rows()['steps']['has_draft']), ([('phone', '더 쓴 글')], True))
        self.send('steps')
        self.ask(question('steps', replaces=1))
        self.answer('steps', picked=['A'])
        self.send('steps')
        self.ask(question('steps', replaces=2))
        self.assertEqual(self.drafts('steps'), [('phone', '더 쓴 글')])
        # An AI client with the code of an older hub closes a round with all that is in it.
        with self.hub.review_transaction(write=True):
            reviews = self.hub.read_reviews()
            record = reviews['question:steps']
            record['history'][0]['drafts'] = record.pop('drafts')
            self.hub.write_reviews(reviews)
        self.assertEqual(self.drafts('steps'), [('phone', '더 쓴 글')])
        # Going on with it on another page puts it into the draft of that page.
        self.draft(first, 'pc-2', '이어서 쓴 글', gone={'phone': 2})
        self.assertEqual(self.drafts('steps'), [('pc-2', '이어서 쓴 글')])
        self.answer('steps', picked=['A'], drafts={'pc-2': 1})
        self.assertEqual(self.drafts('steps'), [])

        now = self.round('steps')
        self.assertEqual(self.draft(now, 'pc-3', '', requested_at='2026-01-01T00:00:00Z', expected=409)['error']['id'],
                         'the_review_request_changed_copy_your_draft')
        self.draft(now, 'pc-3', '', project='another', expected=409)
        for wrong in (dict(picked=[1]), dict(status='approved'), dict(notes=3), dict(notes='글' * 20000)):
            self.draft(now, 'pc-3', '', expected=400, answer=wrong)
        self.draft(now, 'k' * 65, '', expected=400)
        for wrong in (dict(seq=0), dict(seq='1'), dict(used=['pc']), dict(gone={'pc': '1'}), dict(more=1), dict(attachments=[1])):
            self.draft(now, 'pc-3', '', expected=400, **wrong)
        for number in range(50):
            self.draft(now, f'many-{number}', '글')
        self.draft(now, 'one-more', '글', expected=409)
        self.assertEqual(len(self.drafts('steps')), 50)

    def test_the_preference_log_takes_no_answers_to_questions(self):
        self.hub.save_taste_settings({'enabled': True})
        self.addCleanup(self.hub.save_taste_settings, {'enabled': False})
        self.ask('steps')
        self.answer('steps', picked=['A'], notes='메모')
        self.assertEqual(self.send('steps')['sent_count'], 1)
        self.assertFalse((self.root / STATE / TASTE_LOG).exists())

    def test_long_answers_arrive_together_and_whole(self):
        # To the session that asked, and to one the user chose because the other is closed.
        for asker, chosen, pane in (('21', {}, '21'), ('99', dict(target_id='26'), '26')):
            with self.subTest(pane=pane):
                names = [f'long-{pane}-{number}' for number in range(8)]
                self.ask(*names, pane=asker)
                for name in names:
                    self.answer(name, notes='글' * 4000)
                sent = self.request('/api/ai/send?of=questions', 'POST', dict(status='actionable') | chosen)[0]
                self.assertEqual(sent['sent_count'], 8)
                prompt, = (text for block, text in self.given if block == pane)
                self.assertEqual(sorted(re.findall(r'질문 이름: question:(\S+)\n.*전달 번호: 1\n', prompt)), names)
                self.assertEqual(prompt.count('글' * 4000), 8)
                self.assertEqual({self.review(name)['round_state']['state'] for name in names}, {'sent'})

    def test_a_draft_that_changes_an_answer_goes_with_it_when_something_is_attached(self):
        self.post_review(dict(asset_id=self.alpha, status='changes', notes='고쳐 주세요'))
        before = self.review_of_alpha()['round_state']['answered_at']
        self.draft(dict(asset_id=self.alpha), 'pc', '더 고칠 것', answered_at=before)
        self.draft(dict(asset_id=self.alpha), 'old', '전에 쓴 글')
        self.request(f'/api/save-markup?{urlencode(dict(asset_id=self.alpha, kind="photo"))}', 'POST', png((1, 2, 3)), {'Content-Type': 'image/png'},
                     expected=201)
        review = self.review_of_alpha()
        self.assertNotEqual(review['round_state']['answered_at'], before)
        self.assertEqual({draft['key']: draft['answered_at'] for draft in review['drafts']},
                         {'pc': review['round_state']['answered_at'], 'old': None})

    def test_a_picture_review_keeps_a_draft_without_becoming_a_review(self):
        written = dict(status='changes', notes='#1 손잡이', tags=['색'], pending_tag='모', picked=[], other='', other_checked=False, reason='',
                       option_notes={}, used_precheck=False, decided=True)
        self.draft(dict(asset_id=self.alpha), 'pc', '', answer=written)
        self.assertEqual([draft['answer'] for draft in self.get('/api/asset', id=self.alpha)['review']['drafts']], [written])
        self.assertEqual((self.get('/api/reviews/pending'), self.hub.review_rows('all'), self.rows()), ({}, [], {}))
        self.request('/api/review-inbox', 'POST', dict(items=[dict(asset_id=self.alpha, summary='확인')]))
        self.assertEqual(self.review_of_alpha()['drafts'][0]['answer'], written)
        self.post_review(dict(asset_id=self.alpha, status='changes', notes='고쳐 주세요', drafts={'pc': 1}))
        self.assertNotIn('drafts', self.review_of_alpha())
        self.assertNotIn('손잡이', json.dumps(self.get('/api/reviews/handoff', status='all'), ensure_ascii=False))

    def review_of_alpha(self):
        return self.get('/api/review', id=self.alpha)

    def test_an_answer_is_never_replaced_or_withdrawn_and_no_name_is_taken_over(self):
        self.ask('steps')
        self.ask('unknown', pane=None)
        for pane, wrong, message in (
                ('21', question('steps'), 'the_question_id_is_in_use'), ('21', question('steps', replaces=2), 'the_question_id_is_in_use'),
                ('26', question('steps'), 'the_question_may_belong_to_another_session'),
                ('26', question('steps', replaces=1), 'the_question_may_belong_to_another_session'),
                (None, question('unknown', replaces=1), 'the_question_may_belong_to_another_session'),
                ('26', question('new', replaces=1), 'there_is_no_question_to_replace')):
            with self.assertRaises(HubError) as refused:
                self.ask(question('beside'), wrong, pane=pane)
            self.assertEqual((refused.exception.status, refused.exception.message['id']), (409, message))
        self.assertEqual({name: (row['round_state']['round'], row['question']['requester_id']) for name, row in self.rows().items()},
                         {'steps': (1, '21'), 'unknown': (1, None)})
        self.hub.withdraw_question('unknown', '필요 없음')
        self.answer('steps', picked=['B'])
        for refuse in (lambda: self.ask(question('steps', replaces=1)), lambda: self.hub.withdraw_question('steps', '필요 없음')):
            with self.assertRaises(HubError) as refused:
                refuse()
            self.assertEqual(refused.exception.message['id'], 'the_question_has_an_answer')
        self.assertEqual(self.review('steps')['round_state']['state'], 'unsent')
        self.send('steps')
        self.ask(question('steps', replaces=1))
        self.assertEqual((self.review('steps')['round'], self.review('steps')['round_state']['state']), (2, 'waiting'))
        self.hub.withdraw_question('question:steps', '필요 없음')
        self.assertEqual((self.rows(), self.get('/api/reviews')['badge_count']), ({}, 0))
        # Nobody waits for it any more, so another session may go on with it.
        self.ask(question('steps', replaces=2), pane='26')
        self.assertEqual(self.rows()['steps']['question']['requester_id'], '26')

    def test_an_ai_cannot_answer_a_question(self):
        self.ask('steps')
        replies = mcp_exchange(self.command, [
            mcp_call(1, 'update_review_status', asset_id_or_path='question:steps', status='approved', note='A로 합니다'),
            mcp_call(2, 'request_asset_review', asset_id_or_path='question:steps', summary='다시')])
        self.assertEqual([reply['result']['isError'] for reply in replies], [True, True])
        for path, body in (('/api/reviews/batch', dict(project=self.hub.identity, asset_ids=['question:steps'], status='approved')),
                           ('/api/review-inbox', dict(items=[dict(asset_id='question:steps', summary='다시')]))):
            self.request(path, 'POST', body, expected=404)
        self.assertEqual((self.review('steps')['round_state']['state'], self.review('steps')['round']), ('waiting', 1))

    def test_answers_go_to_whoever_asked_and_one_for_a_closed_session_stays(self):
        self.ask('first', pane='21')
        self.ask('second', pane='26')
        self.ask('gone', pane='99')
        self.ask('nobody', pane=None)
        self.request('/api/review-inbox', 'POST', dict(items=[dict(asset_id=self.alpha, summary='확인')]))
        for name in ('first', 'second', 'gone', 'nobody'):
            self.answer(name, picked=['B'])
        self.post_review(dict(asset_id=self.alpha, status='approved'))
        sent = self.request('/api/ai/send?of=all', 'POST', dict(status='actionable'))[0]
        self.assertEqual((sent['mode'], sent['sent_count'], sent['queued_count']), ('split', 3, 5))
        self.assertEqual({row['asset_ids'][0]: (row['mode'], (row['problem'] or {}).get('id')) for row in sent['deliveries']},
                         {'question:first': ('tern', None), 'question:second': ('tern', None), self.alpha: ('tern', None),
                          'question:gone': ('refused', 'the_ai_that_asked_is_gone'), 'question:nobody': ('no_target', None)})
        where = {name: pane for pane, prompt in self.given for name in re.findall(r'질문 이름: question:(\w+)', prompt)}
        self.assertEqual(where, {'first': '21', 'second': '26'})
        self.assertFalse(any('질문' in prompt for _, prompt in self.given if self.alpha in prompt))
        self.assertEqual({name: row['round_state']['state'] for name, row in self.rows().items()}, {'gone': 'unsent', 'nobody': 'unsent'})
        # Alone it is an error, and the user can choose a session himself.
        self.assertEqual(self.send('gone', expected=409)['error']['id'], 'the_ai_that_asked_is_gone')
        self.assertEqual(self.send('gone', 'nobody', target_id='21')['sent_count'], 2)
        self.assertEqual(self.given[-1][0], '21')

    def test_one_thing_that_does_not_fit_refuses_all_questions(self):
        options = question('x')['options']
        case = dict(game='게임', does='함', fails='안 됨')
        wrong = [dict(cases=[{**case, 'url': url}]) for url in (
            'javascript:alert(1)', 'http://example.com', 'https://', 'https://user@example.com', 'https://example.com/\u202eab', 'https://a b')]
        wrong += [dict(cases=[{**case, 'url': 'https://example.com/' + 'a' * 81}]), dict(question='글' * 40 + ' '),
                  dict(question='글' * 41), dict(question='두\n줄'), dict(summary='글' * 401), dict(summary=' '), dict(category='글' * 13),
                  dict(options=options[:1]), dict(options=[options[0], options[0]]), dict(options=[options[0], dict(key='other', label='기타')]),
                  dict(options=[options[0], dict(key='B', label='글' * 61)]), dict(options=[options[0], dict(key='B', label='둘', result='changes')]),
                  dict(recommended=None), dict(recommended=['A', 'B']), dict(recommended='C'), dict(cases=[case] * 4),
                  dict(cases=[{**case, 'does': '글' * 101}]), dict(id='Bad Id'), dict(id='fine'), dict(extra=1), dict(replaces='1'),
                  dict(files=[dict(path='Outside.png', caption='')]), dict(files=[dict(path='../secret.png', caption='')]),
                  dict(files=[dict(path=str(self.root.parent / 'elsewhere.png'), caption='')]),
                  dict(files=[dict(path=f'{ALPHA}/Alpha.obj', caption='')]), dict(files=[dict(path=self.picture, caption='글' * 25)])]
        replies = mcp_exchange(self.command, [mcp_call(index, 'ask_questions', questions=[question('fine'), question('wrong', **fields)])
                                              for index, fields in enumerate(wrong)])
        for fields, reply in zip(wrong, replies, strict=True):
            with self.subTest(fields=fields):
                self.assertTrue(reply['result']['isError'])
        self.assertEqual(self.rows(), {})

    def attach(self, name, shade=1, expected=201):
        query = urlencode(dict(asset_id=f'question:{name}', kind='photo'))
        return self.request(f'/api/save-markup?{query}', 'POST', png((shade, shade, shade)), {'Content-Type': 'image/png'}, expected=expected)[0]

    def detach(self, name, path, expected=200):
        query = urlencode(dict(asset_id=f'question:{name}', path=path))
        return self.request(f'/api/review-attachment?{query}', 'DELETE', headers={'X-Asset-Hub': '1'}, expected=expected)[0]

    def annotate(self, name, path, kind, note, expected=200):
        body = dict(asset_id=f'question:{name}', path=path, kind=kind, note=note)
        return self.request('/api/review-attachment', 'POST', body, expected=expected)[0]

    def handle(self, name):
        """The AI that got the answer says it is done with it."""
        info = self.review(name)['round_state']
        mcp_result(mcp_exchange(self.command, [mcp_call(
            1, 'acknowledge_review', asset_id_or_path=f'question:{name}', round=info['round'], answer_version=info['answered_at'],
            delivery=int(re.search(r'전달 번호: (\d+)', self.given[-1][1])[1]), state='handled', note='반영했습니다')])[0])

    def test_a_question_takes_pictures_whose_kind_memo_and_number_can_change(self):
        self.ask('steps')
        first = self.attach('steps')['attachment']['path']
        both = self.attach('steps', 2)['markups']
        self.assertEqual((len(both), self.review('steps')['round_state']['state']), (2, 'waiting'))
        changed = self.annotate('steps', first, 'reference', '이 모양')
        self.assertEqual([(item['kind'], item['note']) for item in changed['markups']], [('reference', '이 모양'), ('photo', '')])
        self.answer('steps', notes='#2 처럼 해 주세요')
        removed = self.detach('steps', first)
        self.assertEqual(([item['path'] for item in removed['markups']], removed['review']['notes']),
                         ([both[1]['path']], '#1 처럼 해 주세요'))
        self.assertFalse(self.server.hub.paths.media(first).exists())

    def test_a_picture_alone_answers_a_question_and_the_ai_gets_it(self):
        self.ask('steps')
        self.answer('steps', expected=400)
        ref = self.attach('steps')['attachment']['path']
        self.annotate('steps', ref, 'photo', '손잡이 모양')
        path = str(self.server.hub.paths.media(ref))
        self.assertEqual(self.answer('steps')['status'], 'approved')
        # What the user copies by hand before anything is sent.
        handoff = self.get('/api/reviews/handoff', status='all', of='questions')
        self.assertIn(f'- [#1 · 사진] {path} — 손잡이 모양', handoff['markdown'])
        self.send('steps')
        prompt = self.given[-1][1]
        for text in (f'- [#1] 사진: {path} (손잡이 모양)', '보기를 고르지 않고 사진으로 답함', '붙인 사진을 먼저 보고'):
            self.assertIn(text, prompt)
        self.assertNotIn('이 보기들로는', prompt)
        replies = mcp_exchange(self.command, [mcp_call(1, 'get_asset_review', asset_id_or_path='question:steps'),
                                              mcp_call(2, 'list_pending_reviews', status='all')])
        read, listed = (mcp_result(reply) for reply in replies)
        for attachments in (read['attachments'], listed['reviews'][0]['attachments']):
            self.assertEqual([(item['ref'], item['absolute_path']) for item in attachments], [('#1', path)])

    def test_a_saved_answer_is_not_left_empty_by_removing_its_last_picture(self):
        self.ask('steps')
        path = self.attach('steps')['attachment']['path']
        self.answer('steps')
        self.assertEqual(self.detach('steps', path, expected=409)['error']['id'], 'a_saved_answer_cannot_be_left_empty')
        self.attach('steps', 2)
        self.assertEqual(len(self.detach('steps', path)['markups']), 1)

    def test_a_picture_added_to_or_removed_from_a_sent_answer_makes_a_new_version_to_send(self):
        self.ask('steps')
        self.answer('steps', picked=['A'])
        self.send('steps')
        before = self.review('steps')['round_state']
        path = self.attach('steps')['attachment']['path']
        after = self.review('steps')['round_state']
        self.assertEqual((before['state'], after['state'], after['round']), ('sent', 'corrected', before['round']))
        self.assertNotEqual(after['answered_at'], before['answered_at'])
        self.detach('steps', path)
        self.assertNotEqual(self.review('steps')['round_state']['answered_at'], after['answered_at'])
        sent = self.attach('steps', 2)['attachment']['path']
        self.send('steps')
        self.assertIn('[#1] 사진:', self.given[-1][1])
        # As with an asset, the file the AI was told about is not deleted.
        self.assertEqual(self.detach('steps', sent, expected=409)['error']['id'], 'this_attachment_is_used_by_another_or')

    def test_a_question_that_is_unknown_taken_back_or_handled_takes_no_picture(self):
        self.assertEqual(self.attach('nothing', expected=404)['error']['id'], 'question_not_found')
        self.assertNotIn('question:nothing', self.server.hub.reviews())
        self.ask('gone', 'done')
        paths = {name: self.attach(name)['attachment']['path'] for name in ('gone', 'done')}
        self.server.hub.withdraw_question('gone', '필요 없음')
        self.answer('done', picked=['A'])
        self.send('done')
        self.handle('done')
        for name, path in paths.items():
            with self.subTest(name):
                for refused in (self.attach(name, 2, expected=409), self.detach(name, path, expected=409),
                                self.annotate(name, path, 'reference', '', expected=409)):
                    self.assertEqual(refused['error']['id'], 'the_question_takes_no_pictures')
                self.assertEqual([item['path'] for item in self.review(name)['markups']], [path])

    def test_a_question_asked_again_starts_without_the_pictures_of_the_earlier_round(self):
        self.ask('steps')
        path = self.attach('steps')['attachment']['path']
        self.answer('steps')
        self.send('steps')
        self.ask(question('steps', replaces=1))
        review = self.review('steps')
        self.assertEqual(review.get('markups', []), [])
        self.assertEqual([item['path'] for item in review['history'][-1]['markups']], [path])
        self.assertTrue(self.server.hub.paths.media(path).is_file())


class TasteExport(HTTPFixture):
    alpha = 'Props/Alpha'
    request_picture = f'{ALPHA}/Front (day).png'
    reference_picture = f'{BETA}/Different angle.png'
    endpoint = '/api/settings/taste'

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        fixture(cls.root, cls.request_picture, png((20, 40, 60)))
        fixture(cls.root, cls.reference_picture, png((60, 40, 20)))
        cls.sound = f'{AUDIO}/Hits/Metal/Hit.WAV'
        fixture(cls.root, cls.sound, b'RIFF-test')

    def setUp(self):
        self.state = self.root / STATE
        self.log = self.state / TASTE_LOG
        self.addCleanup((self.state / SETTINGS_FILE).unlink, missing_ok=True)
        self.addCleanup(self.clear_reviews)

    def save(self, **fields):
        return self.post_review(dict(asset_id=self.alpha, status='changes', **fields))[0]

    @staticmethod
    def local_day(record):
        return datetime.fromisoformat(record['updated_at']).astimezone().date().isoformat()

    def test_markdown_uses_local_date_and_preserves_literal_multiline_answer(self):
        class SeoulTime(datetime):
            def astimezone(self, tz=None):
                return super().astimezone(timezone(timedelta(hours=9)) if tz is None else tz)

        folder = self.root / 'timezone notes'
        self.request(self.endpoint, 'POST', dict(enabled=True, folder=str(folder)))
        at = '2026-12-22T20:03:05.123456Z'
        reason = '파일은 LanternFront_r2.png 그대로.\n# 표제 아님\n\n> 인용 아님\n- 목록 아님\n1. 번호 아님\n`말 그대로` [연결](bad)'
        with patch('server.datetime', SeoulTime), patch('server.iso_time', return_value=at):
            self.save(reason=reason)
        note = (folder / '2026-12-23.md').read_text(encoding='utf-8')
        self.assertFalse((folder / '2026-12-22.md').exists())
        self.assertIn('## 05:03 · Alpha', note)
        self.assertIn('> 파일은 LanternFront_r2.png 그대로.  \n> \\# 표제 아님\n>\n> \\> 인용 아님  \n'
                      '> \\- 목록 아님  \n> 1\\. 번호 아님  \n> \\`말 그대로\\` \\[연결](bad)', note)
        (logged,) = map(json.loads, (folder / TASTE_LOG).read_text(encoding='utf-8').splitlines())
        self.assertEqual((logged['at'], logged['id'], logged['reason']), (at, f'hub:{self.alpha}:{at}', reason))

    def test_default_off_opt_in_and_opt_out_append_only(self):
        self.assertEqual(self.get(self.endpoint), dict(enabled=False, folder='', default_folder=str(self.state), url=''))
        before = self.save(reason='Off: initial answer')
        self.assertFalse(self.log.exists())
        self.assertFalse((self.state / f'{self.local_day(before)}.md').exists())

        self.request(self.endpoint, 'POST', dict(enabled=True))
        request = dict(asset_id=self.alpha, question='Which corner reads better?',
                       summary=f'Compare [[image:{self.reference_picture}]].',
                       options=[dict(key='A', label='Rounded'), dict(key='B', label='Square')],
                       recommended=['B'], file=self.request_picture)
        self.request('/api/review-inbox', 'POST', dict(items=[request]))
        upload_url = '/api/save-markup?' + urlencode(dict(asset_id=self.alpha, kind='photo'))
        photo, _ = self.request(upload_url, 'POST', png((9, 8, 7)), {'Content-Type': 'image/png'}, expected=201)
        saved = self.save(base_updated_at=photo['review']['updated_at'], picked=['A'],
                          other='Free answer', reason='Clear silhouette #1', option_notes={'A': 'Better edge'})
        self.assertNotIn('warning', saved)
        first, = self.log.read_text(encoding='utf-8').splitlines()
        fields = json.loads(first)
        at = saved['updated_at']
        self.assertEqual(fields, dict(schema=1, id=f'hub:{self.alpha}:{at}', at=at, source='hub',
            project=self.root.name, subject=request['question'], asset=self.alpha, images=[self.request_picture, photo['attachment']['path']],
            question=request['question'], options=request['options'], picked=['A'], other='Free answer',
            reason='Clear silhouette #1', option_notes={'A': 'Better edge'}, note='', status='changes', recommended=['B']))
        day = self.state / f'{self.local_day(saved)}.md'
        original = day.read_bytes()
        markdown = original.decode('utf-8')
        for content in (f'## {datetime.fromisoformat(at).astimezone():%H:%M} · Alpha', ALPHA,
                        request['question'], '- [x] A. Rounded', '- [ ] B. Square **(추천)**',
                        'Free answer', 'Clear silhouette #1', 'Better edge', '[`Front (day).png`](', '(markups/',
                        (self.root / self.request_picture).as_uri(), (self.root / self.reference_picture).as_uri()):
            self.assertIn(content, markdown)
        next_answer = self.save(base_updated_at=at, reason='Append another answer')
        next_day = self.state / f'{self.local_day(next_answer)}.md'
        if next_day == day:
            self.assertTrue(day.read_bytes().startswith(original))
        self.assertIn('Append another answer', next_day.read_text(encoding='utf-8'))
        self.assertEqual(self.log.read_text(encoding='utf-8').splitlines()[0], first)

        self.request(self.endpoint, 'POST', dict(enabled=False))
        before_files = {path: path.read_bytes() for path in (self.log, day, next_day)}
        last = self.save(base_updated_at=next_answer['updated_at'], reason='Off: later answer')
        self.assertEqual(last['choice']['reason'], 'Off: later answer')
        self.assertEqual({path: path.read_bytes() for path in before_files}, before_files)

    def test_reviewed_sound_is_logged_as_a_sound(self):
        self.addCleanup(self.log.unlink, missing_ok=True)
        self.request(self.endpoint, 'POST', dict(enabled=True))
        for asset, reason, file in (('SourceAudio/Hits', 'Too sharp', self.sound), (self.alpha, 'Good shape', self.request_picture)):
            self.post_review(dict(asset_id=asset, status='changes', reason=reason, focused_file=file))
        rows = [json.loads(line) for line in self.log.read_text(encoding='utf-8').splitlines()][-2:]
        self.assertEqual([(row['images'], row.get('sounds')) for row in rows],
                         [([], [self.sound]), ([self.request_picture], None)])

    def test_preference_page_link_comes_from_the_config(self):
        paths = Paths(self.root, {**FIXTURE_CONFIG, 'taste_url': 'http://127.0.0.1:4174/#taste'})
        with patch.object(self.server.hub, 'paths', paths):
            self.assertEqual(self.get(self.endpoint)['url'], 'http://127.0.0.1:4174/#taste')
        for value in ('javascript:alert(1)', 'file:///C:/a.html', '127.0.0.1:4174', 'http://', 'http://a b', None, 5):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, 'taste_url'):
                Paths(self.root, {**FIXTURE_CONFIG, 'taste_url': value})

    def test_custom_folder_validation_and_write_failure_keep_review(self):
        bad = fixture(self.root, 'not-a-folder')
        result, _ = self.request(self.endpoint, 'POST', dict(folder=str(bad)), expected=400)
        self.assertEqual(result['error'], msg('could_not_create_or_write_to_the'))
        self.assertEqual(self.get(self.endpoint)['folder'], '')

        folder = self.root / 'notes vault'
        self.request(self.endpoint, 'POST', dict(folder=str(folder), enabled=True))
        self.assertTrue(folder.is_dir())
        self.assertEqual(self.get(self.endpoint)['folder'], str(folder))
        saved = self.save(reason='Recorded in the notes vault')
        custom_log = folder / TASTE_LOG
        self.assertTrue(custom_log.is_file())
        self.assertIn('Recorded in the notes vault',
                      (folder / f'{self.local_day(saved)}.md').read_text(encoding='utf-8'))
        self.assertFalse(self.log.exists())

        log_before = custom_log.read_bytes()
        original_open = Path.open

        def deny_taste_write(path, mode='r', *args, **kwargs):
            if path == custom_log and mode == 'ab':
                raise PermissionError('folder access revoked')
            return original_open(path, mode, *args, **kwargs)

        with patch.object(Path, 'open', deny_taste_write):
            second = self.save(base_updated_at=saved['updated_at'], reason='Answer saved despite permissions')
        self.assertEqual(second['warning'], msg('the_review_was_saved_but_the_preference'))
        self.assertEqual(self.get('/api/review', id=self.alpha)['choice']['reason'], 'Answer saved despite permissions')
        self.assertEqual(custom_log.read_bytes(), log_before)

        folder.rename(self.root / 'moved vault')
        third = self.save(base_updated_at=second['updated_at'], reason='Answer saved despite moved folder')
        self.assertEqual(third['warning'], msg('the_review_was_saved_but_the_preference'))
        self.assertEqual(self.get('/api/review', id=self.alpha)['choice']['reason'], 'Answer saved despite moved folder')
        self.assertFalse(folder.exists())


class AIIntegration(HTTPFixture):
    alpha, beta = 'Props/Alpha', 'Props/Beta'

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        fixture(cls.root, f'{ALPHA}/Alpha.obj')
        fixture(cls.root, f'{BETA}/Beta.obj')
        fixture(cls.root, f'{STATE}/{SETTINGS_FILE}', {'taste': {'enabled': True}})

    def setUp(self):
        self.clear_reviews()
        self.taste_log = self.root / STATE / TASTE_LOG
        self.taste_log.unlink(missing_ok=True)
        self.get('/api/assets')

    def save(self, asset_id, status='changes', **fields):
        return self.post_review(dict(asset_id=asset_id, status=status, **fields))[0]

    def deliver(self, **body):
        return self.request('/api/ai/send', 'POST', body)[0]

    def counts(self):
        data = self.get('/api/reviews')
        return data['pending_count'], data['unsent_count']

    def test_queue_separates_waiting_answers_and_latest_actual_deliveries(self):
        picture = f'{BETA}/Renders/Front.png'
        fixture(self.root, picture, png((20, 40, 60)))
        self.get('/api/assets')
        self.request('/api/review-inbox', 'POST', dict(items=[dict(asset_id=self.beta, summary='확인 부탁', file=picture)]))
        self.save(self.alpha, notes='first answer')
        self.assertEqual([(r['asset_id'], r['inbox_state']) for r in self.get('/api/review-queue')['items']],
                         [(self.beta, 'waiting'), (self.alpha, 'reviewed')])
        self.assertEqual(self.get('/api/review-deliveries')['reviews'], [])
        with ai_sessions(LOCAL_AI), sending() as send:
            self.deliver(status='actionable', asset_ids=[self.alpha], target_id='21')
            self.save(self.beta, 'approved', notes='second answer')
            self.deliver(status='actionable', asset_ids=[self.beta], target_id='21')
            rows = self.get('/api/review-deliveries')['reviews']
            self.assertEqual([r['asset_id'] for r in rows], [self.beta, self.alpha])
            # The delivered tab links picture references, so each row carries what was asked.
            self.assertEqual([(r['request_summary'], r['request_files']) for r in rows],
                             [('확인 부탁', [dict(path=picture, caption='', description='')]), ('', [])])
            self.assertFalse(self.get('/api/review-queue')['items'])
            resend = dict(review_versions={self.alpha: rows[1]['guard']}, target_id='21')
            self.assertEqual(self.deliver(**resend)['sent_count'], 1)
            self.assertEqual(self.deliver(**resend)['sent_count'], 0)
            self.assertEqual(send.call_count, 3)
            self.assertIn('first answer', send.call_args.args[1])
            self.assertEqual([r['asset_id'] for r in self.get('/api/review-deliveries')['reviews']], [self.alpha, self.beta])
        current = self.get('/api/review?' + urlencode({'id': self.alpha}))
        self.save(self.alpha, notes='not yet delivered', base_updated_at=current['updated_at'])
        self.assertEqual([r['asset_id'] for r in self.get('/api/review-queue')['items']], [self.alpha])
        recent = self.get('/api/review-deliveries')['reviews'][0]
        self.assertEqual(recent['note'], 'first answer')
        self.assertFalse(recent['resend'])

    def test_status_configs_and_dry_run_then_targeted_send(self):
        self.save(self.alpha, notes='빛 방향 변경\u001b[201~', tags=['art'])
        self.save(self.beta, 'hold', notes='비교 렌더 확인')
        draft, headers = self.request('/api/save-markup?' + urlencode({'asset_id': self.alpha, 'kind': '3d_sketch'}),
                                      'POST', png((9, 8, 7)), {'Content-Type': 'image/png'}, expected=201)
        self.assertEqual(draft['unsent_count'], 2)
        self.assertEqual(headers.get_content_type(), 'application/json')
        configs = self.get('/api/ai/mcp-config')
        self.assertEqual(set(configs), {'omp', 'addon', 'claude', 'codex', 'cursor'})
        self.assertTrue(Path(re.fullmatch(r'export \{default\} from "(.+)";\n', configs['addon'])[1]).is_file())
        self.assertIn('[mcp_servers.game-asset-hub]', configs['codex'])
        for client in ('omp', 'claude', 'cursor'):
            entry = json.loads(configs[client])['mcpServers']['game-asset-hub']
            self.assertEqual(entry['args'][1], str(HERE / 'mcp_server.py'))
        with ai_sessions(LOCAL_AI), sending() as dispatch:
            status = self.get('/api/ai/status')
            self.assertEqual((status['targets'], status['recommended_id'], status['pending_count'], status['unsent_count']),
                             ([LOCAL_AI], '21', 2, 2))
            self.assertEqual(status['mcp_configs'], configs)
            preview = self.deliver(dry_run=True, asset_ids=[self.alpha])
            self.assertEqual((preview['mode'], preview['sent_count'], preview['queued_count']), ('dry_run', 0, 1))
            self.assertIn(ALPHA, preview['prompt'])
            self.assertIn('수정요청', preview['prompt'])
            self.assertIn('빛 방향 변경', preview['prompt'])
            self.assertNotIn('\x1b', preview['prompt'])
            self.assertIn(str(self.root / draft['attachment']['path']), preview['prompt'])
            self.assertIn('game-asset-hub', preview['prompt'])
            self.assertNotIn(BETA, preview['prompt'])
            dispatch.assert_not_called()
            sent = self.deliver(asset_ids=[self.alpha])
            dispatch.assert_called_once_with(LOCAL_AI, ANY, ANY, session=True)
            # What was shown, and the number of this delivery. Only the line about that number differs.
            pasted, shown = (text.splitlines() for text in (dispatch.call_args.args[1].replace(' · 전달 번호: 1', ''), preview['prompt']))
            self.assertEqual([line for line in pasted if line not in shown], ['전달 번호는 `delivery`로 함께 넘겨 주세요.'])
            self.assertEqual(len(pasted), len(shown))
            self.assertNotIn('전달 번호:', preview['prompt'])
        self.assertEqual((sent['mode'], sent['sent_count'], sent['target_label']), ('tern', 1, 'Local AI'))
        self.assertEqual(self.counts(), (2, 1))
        self.assertNotEqual(self.get('/api/review', id=self.alpha)['sent_at'], None)
        self.assertIsNone(self.get('/api/review', id=self.beta)['sent_at'])
        self.assertEqual(self.get('/api/assets')['unsent_count'], 1)

    def test_fallback_failed_send_copy_and_requeue_lifecycle(self):
        first = self.save(self.alpha)
        with ai_sessions(), sending() as dispatch:
            self.assertIsNone(self.get('/api/ai/status')['recommended_id'])
            fallback = self.deliver()
            self.assertEqual((fallback['mode'], fallback['unsent_count']), ('no_target', 1))
            dispatch.assert_not_called()
        with ai_sessions(LOCAL_AI), sending(HubError(502, 'no delivery')):
            self.request('/api/ai/send', 'POST', {'target_id': '21'}, expected=502)
        self.request('/api/ai/send', 'POST', {}, {'X-Asset-Hub': ''}, expected=403)
        self.request('/api/ai/send', 'POST', {'target_id': ['21']}, expected=400)
        self.assertEqual(self.counts(), (1, 1))
        # Something was tried since that text was written, so it no longer names the answer as it is.
        self.assertEqual(self.deliver(mark_sent=True, review_versions=fallback['review_versions'])['sent_count'], 0)
        fallback = self.deliver(dry_run=True)
        copied = self.deliver(mark_sent=True, review_versions=fallback['review_versions'])
        self.assertEqual((copied['mode'], copied['sent_count'], copied['unsent_count']), ('mark_sent', 1, 0))
        updated, headers = self.post_review(dict(asset_id=self.alpha, status='hold', notes='new note', base_updated_at=first['updated_at']))
        self.assertEqual((headers['X-Asset-Hub-Unsent-Count'], updated['sent_at']), ('1', None))
        ignored = self.deliver(mark_sent=True, review_versions=fallback['review_versions'])
        self.assertEqual((ignored['sent_count'], ignored['unsent_count']), (0, 1))
        self.deliver(mark_sent=True, review_versions={self.alpha: updated['round_state']['guard']})
        attachment = self.request('/api/save-markup?' + urlencode({'asset_id': self.alpha, 'kind': 'reference'}),
                                  'POST', png((9, 8, 7)), {'Content-Type': 'image/png'}, expected=201)[0]
        self.assertEqual((attachment['review']['status'], attachment['review']['sent_at'], attachment['unsent_count']), ('hold', None, 1))
        self.save(self.alpha, 'approved', base_updated_at=attachment['review']['updated_at'])
        self.assertEqual(self.counts(), (0, 0))
        self.assertEqual(self.deliver()['mode'], 'empty')

    def test_review_edited_during_delivery_stays_unsent(self):
        first = self.save(self.alpha, notes='old note')

        def edit_while_sending(target, prompt, commit, session):
            with commit():
                pass
            self.assertEqual(target, LOCAL_AI)
            self.assertIn('old note', prompt)
            self.save(self.alpha, notes='revised note', base_updated_at=first['updated_at'])

        with ai_sessions(LOCAL_AI), patch.object(AIBridge, 'send', side_effect=edit_while_sending):
            result = self.deliver(target_id='21')
        self.assertEqual((result['sent_count'], result['unsent_count']), (1, 1))
        self.assertEqual(self.get('/api/review', id=self.alpha)['notes'], 'revised note')

    def test_mcp_process_can_modify_the_same_catalog_and_review_store(self):
        first = self.save(self.alpha, notes='web note')
        self.deliver(mark_sent=True, review_versions={self.alpha: first['round_state']['guard']})
        config = fixture(self.root, 'hub_config.json', FIXTURE_CONFIG)
        command = [sys.executable, '-B', str(HERE / 'mcp_server.py'), '--config', str(config)]
        reply, = mcp_exchange(command, [mcp_call(1, 'update_review_status', asset_id_or_path=self.alpha,
                                                status='hold', note='MCP note', append_note=True)])
        self.assertEqual(mcp_result(reply)['review']['note'], 'web note\nMCP note')
        self.assertEqual(self.get('/api/asset', id=self.alpha)['review']['status'], 'hold')
        self.assertIsNone(self.get('/api/review', id=self.alpha)['sent_at'])
        self.assertEqual(self.counts(), (1, 1))

    def test_concurrent_mcp_appends_keep_both_review_notes(self):
        self.save(self.alpha, notes='original')
        config = fixture(self.root, 'hub_config.json', FIXTURE_CONFIG)
        command = [sys.executable, '-B', str(HERE / 'mcp_server.py'), '--config', str(config)]

        def append(note):
            reply, = mcp_exchange(command, [mcp_call(1, 'update_review_status', asset_id_or_path=self.alpha,
                                                    status='changes', note=note, append_note=True)])
            return mcp_result(reply)['review']['note']

        with ThreadPoolExecutor(max_workers=2) as pool:
            versions = list(pool.map(append, ('left', 'right')))
        final = self.get('/api/review', id=self.alpha)['notes']
        self.assertCountEqual(final.splitlines(), ['original', 'left', 'right'])
        self.assertIn(final, versions)
        self.assertEqual(self.counts(), (1, 1))

    def test_review_inbox_partial_review_sends_only_reviewed_items_and_keeps_waiting(self):
        queued, _ = self.request('/api/review-inbox', 'POST', dict(items=[
            dict(asset_id=self.alpha, summary='실루엣과 재질 확인 부탁'),
            dict(asset_id=self.beta, summary='손잡이 두께 확인 부탁'),
        ]))
        self.assertEqual((queued['inbox_count'], queued['inbox_waiting_count'], queued['inbox_reviewed_count']), (2, 2, 0))

        inbox_all = self.get('/api/review-inbox', scope='all')
        self.assertEqual(len(inbox_all['items']), 2)
        self.assertEqual({row['inbox_state'] for row in inbox_all['items']}, {'waiting'})

        # Review only Alpha (approved!) and leave Beta untouched.
        saved_alpha, headers = self.post_review(dict(asset_id=self.alpha, status='approved', notes='좋아요 통과'))
        self.assertEqual(headers.get('X-Asset-Hub-Inbox-Count'), '2')
        self.assertEqual(headers.get('X-Asset-Hub-Inbox-Waiting-Count'), '1')
        self.assertEqual(headers.get('X-Asset-Hub-Inbox-Reviewed-Count'), '1')
        self.assertEqual(headers.get('X-Asset-Hub-Badge-Count'), '2')

        # Sending reviewed inbox items must deliver ONLY Alpha, keeping Beta waiting in inbox.
        with ai_sessions(LOCAL_AI), sending() as dispatch:
            sent = self.deliver(status='inbox_reviewed', unsent_only=True, target_id='21')
        self.assertEqual(sent['sent_count'], 1)
        self.assertEqual((sent['inbox_count'], sent['inbox_waiting_count'], sent['inbox_reviewed_count']), (1, 1, 0))
        prompt = dispatch.call_args.args[1]
        self.assertIn('Alpha', prompt)
        self.assertIn('승인', prompt)
        self.assertIn('좋아요 통과', prompt)
        self.assertNotIn('Beta', prompt)
        self.assertIn('미확인 에셋 1건', prompt)

        # Re-requesting an already-approved asset and approving it again still marks it reviewed.
        self.request('/api/review-inbox', 'POST', dict(items=[dict(asset_id=self.alpha, summary='2차 재확인')]))
        self.assertEqual(self.get('/api/review-inbox', scope='waiting')['inbox_waiting_count'], 2)
        self.post_review(dict(asset_id=self.alpha, status='approved', notes='좋아요 통과',
                              base_updated_at=saved_alpha['updated_at']), expected=409)
        self.save(self.alpha, 'approved', notes='2차 확인 완료')
        reviewed = self.get('/api/review-inbox', scope='reviewed')
        self.assertEqual([row['asset_id'] for row in reviewed['items']], [self.alpha])

        # Dismissing Beta removes it from the inbox.
        dismissed, _ = self.request('/api/review-inbox/dismiss', 'POST', dict(asset_ids=[self.beta]))
        self.assertEqual((dismissed['dismissed'], dismissed['inbox_count'], dismissed['inbox_waiting_count']), (1, 1, 0))

    def test_requeue_starts_a_fresh_round_and_handoff_never_reuses_the_previous_answer(self):
        config = fixture(self.root, 'hub_config.json', FIXTURE_CONFIG)
        command = [sys.executable, '-B', str(HERE / 'mcp_server.py'), '--config', str(config)]
        first = [dict(key='A', label='원형'), dict(key='B', label='각형')]
        second = [dict(key='C', label='큰 모서리'), dict(key='D', label='작은 모서리')]
        old_file = f'{ALPHA}/Alpha.obj'
        new_file = f'{ALPHA}/Renders/SecondRound.png'
        fixture(self.root, new_file, png((3, 5, 7)))
        self.get('/api/assets', refresh=1)
        queued, = mcp_exchange(command, [mcp_call(1, 'request_asset_review', asset_id_or_path=self.alpha,
                         file=old_file, question='첫 질문', options=first, recommended=['A'])])
        base = mcp_result(queued)['queued'][0]['requested_at']
        upload = '/api/save-markup?' + urlencode(dict(asset_id=self.alpha, kind='image_markup'))
        image, _ = self.request(upload, 'POST', png((1, 2, 3)), {'Content-Type': 'image/png'}, expected=201)
        old = self.save(self.alpha, 'changes', base_requested_at=base, base_updated_at=image['review']['updated_at'],
                        notes='첫 메모', picked=['B'], other='첫 기타', reason='첫 이유 #1',
                        option_notes={'B': '첫 선택 메모 #1'})
        sent = self.deliver(status='actionable', dry_run=True)
        self.assertIn('첫 질문', sent['prompt'])
        history_log = self.taste_log.read_text(encoding='utf-8')

        queued, = mcp_exchange(command, [mcp_call(2, 'request_asset_review', asset_id_or_path=self.alpha,
                         file=new_file, question='둘째 질문', options=second, recommended=['D'])])
        base = mcp_result(queued)['queued'][0]['requested_at']
        waiting, = self.get('/api/review-inbox', scope='waiting')['items']
        self.assertEqual((waiting['preview_file'], waiting['status'], waiting['attachments']), (new_file, 'unreviewed', []))
        self.assertEqual(waiting['choice'], dict(question='둘째 질문', options=second, picked=[], other='',
                                                reason='', recommended=['D']))
        self.assertFalse(waiting['choice_saved'])
        self.assertEqual(self.get('/api/review-inbox', scope='reviewed')['items'], [])
        self.assertEqual(self.deliver(mark_sent=True, review_versions=sent['review_versions'])['sent_count'], 0)
        self.assertEqual(self.get('/api/reviews/handoff', id=self.alpha)['markdown'], '')
        mcp_exchange(command, [mcp_call(6, 'update_review_status', asset_id_or_path=self.alpha, status='changes')])
        self.assertEqual(self.get('/api/review-inbox', scope='waiting')['inbox_waiting_count'], 1)
        fresh, _ = self.request(upload, 'POST', png((6, 7, 8)), {'Content-Type': 'image/png'}, expected=201)
        batch, _ = self.request('/api/reviews/batch', 'POST', dict(project=self.server.hub.identity, asset_ids=[self.alpha], starred=True))
        self.assertEqual(batch['inbox_waiting_count'], 1)
        for scope in ('inbox_reviewed', 'actionable', 'pending', 'all'):
            self.assertEqual(self.deliver(status=scope, dry_run=True)['prompt'], '')
        self.assertEqual(self.taste_log.read_text(encoding='utf-8'), history_log)

        self.save(self.alpha, 'hold', base_requested_at=base, base_updated_at=batch['reviews'][self.alpha]['updated_at'],
                  picked=['C'], reason='둘째 이유 #1')
        result = self.deliver(status='actionable', dry_run=True)
        self.assertEqual(result['queued_count'], 1)
        self.assertIn('둘째 질문', result['prompt'])
        self.assertIn('둘째 이유 #1', result['prompt'])
        self.assertIn(Path(fresh['attachment']['path']).name, result['prompt'])
        self.assertNotIn('첫 질문', result['prompt'])
        self.assertNotIn('첫 기타', result['prompt'])
        self.assertNotIn(Path(image['attachment']['path']).name, result['prompt'])
        self.assertEqual(len(self.taste_log.read_text(encoding='utf-8').splitlines()), 2)

        detail, = mcp_exchange(command, [mcp_call(3, 'get_asset_review', asset_id_or_path=self.alpha)])
        record = mcp_result(detail)['review']
        previous, = (entry for entry in record['history'] if entry.get('kind') == 'round')
        self.assertEqual(previous['status'], 'changes')
        self.assertEqual(previous['updated_at'], old['updated_at'])
        self.assertEqual(previous['review_request']['requested_at'], old['review_request']['requested_at'])
        self.assertEqual(previous['review_request']['file'], old_file)
        self.assertEqual(previous['notes'], '첫 메모')
        self.assertEqual(previous['choice'], dict(question='첫 질문', options=first, picked=['B'], other='첫 기타',
                                                 reason='첫 이유 #1', option_notes={'B': '첫 선택 메모 #1'}, recommended=['A']))
        attachment, = previous['attachments']
        self.assertEqual((attachment['ref'], attachment['path']), ('#1', image['attachment']['path']))
        self.assertTrue((self.root / attachment['path']).is_file())

    def test_round_delivery_corrections_and_acknowledgement_across_surfaces(self):
        config = fixture(self.root, 'hub_config.json', FIXTURE_CONFIG)
        command = [sys.executable, '-B', str(HERE / 'mcp_server.py'), '--config', str(config)]

        def call(name, **params):
            reply, = mcp_exchange(command, [mcp_call(1, name, asset_id_or_path=self.alpha, **params)])
            return reply

        def state(expected, number=1):
            review = self.get('/api/review', id=self.alpha)
            info = review['round_state']
            self.assertEqual((info['state'], info['round']), (expected, number))
            self.assertEqual(self.get('/api/asset', id=self.alpha)['review']['round_state'], info)
            asset = next(asset for asset in self.get('/api/assets')['assets'] if asset['id'] == self.alpha)
            self.assertEqual(asset['round_state'], info)
            row = next(row for row in self.get('/api/review-inbox')['items'] if row['asset_id'] == self.alpha)
            self.assertEqual(row['round_state'], info)
            return review

        def copy_and_mark():
            preview = self.deliver(status='inbox_reviewed', dry_run=True)
            self.assertEqual(preview['queued_count'], 1)
            self.assertIn('판 1', preview['prompt'])
            self.assertIn('acknowledge_review', preview['prompt'])
            mark = self.deliver(mark_sent=True, review_versions=preview['review_versions'])
            self.assertEqual(mark['sent_count'], 1)
            self.assertEqual(self.deliver(mark_sent=True, review_versions=preview['review_versions'])['sent_count'], 0)
            self.assertEqual(self.deliver(status='all', dry_run=True, unsent_only=False)['prompt'], '')
            return preview['prompt']

        mcp_result(call('request_asset_review', question='첫 판 비교'))
        waiting = state('waiting')
        self.assertTrue(waiting['round_state']['requested_at'])
        self.assertEqual(self.deliver(status='all', dry_run=True)['queued_count'], 0)
        self.save(self.alpha, 'changes', reason='처음 저장한 답변')
        first = state('unsent')['round_state']['answered_at']
        self.assertTrue(call('acknowledge_review', round=1, answer_version=first, state='received', note='확인 중')['result']['isError'])
        self.assertIn(first, copy_and_mark())
        sent = state('sent')
        self.assertFalse(sent['round_state']['editable'])
        self.assertEqual(sent['sent_copy']['choice']['reason'], '처음 저장한 답변')
        tagged = self.save(self.alpha, 'changes', tags=['재질'], base_updated_at=sent['updated_at'])
        self.assertEqual(state('sent')['round_state']['answered_at'], first)
        self.assertEqual(len(self.taste_log.read_text(encoding='utf-8').splitlines()), 1)
        acknowledged = mcp_result(call('acknowledge_review', round=1, answer_version=first, state='received', note='모서리를 고치고 있어요'))
        self.assertEqual(state('acknowledged')['round_state'], acknowledged['round_state'])
        self.assertEqual(acknowledged['round_state']['ai_note'], '모서리를 고치고 있어요')
        self.assertTrue(call('acknowledge_review', round=1, answer_version=first, state='handled', note='첫 줄\n둘째 줄')['result']['isError'])
        finished = mcp_result(call('acknowledge_review', round=1, answer_version=first, state='handled', note='모서리를 고쳤어요'))
        self.assertEqual(state('handled')['round_state'], finished['round_state'])

        self.save(self.alpha, 'changes', reason='정정한 답변', base_updated_at=tagged['updated_at'])
        correction = state('corrected')
        self.assertEqual({**correction['sent_copy'], 'state': 'sent'}, sent['sent_copy'])
        second = correction['round_state']['answered_at']
        self.assertNotEqual(first, second)
        corrected_prompt = copy_and_mark()
        self.assertIn('같은 판', corrected_prompt)
        self.assertIn('정정한 답변', corrected_prompt)
        self.assertNotIn('처음 저장한 답변', corrected_prompt)
        self.assertTrue(call('acknowledge_review', round=1, answer_version=first, state='handled', note='오래된 답변')['result']['isError'])
        self.assertEqual(state('sent')['sent_copy']['choice']['reason'], '정정한 답변')
        mcp_result(call('request_asset_review', question='새 판 비교'))
        next_round = state('waiting', 2)
        old, = (entry for entry in next_round['history'] if entry.get('kind') == 'round')
        self.assertEqual((old['round_state']['round'], old['round_state']['state']), (1, 'closed'))
        self.assertEqual(old['previous_deliveries'][0]['handled_note'], '모서리를 고쳤어요')
        self.assertEqual(mcp_result(call('get_asset_review'))['review']['history'][-1]['round_state'], old['round_state'])
        # What the AI says about that round is kept there and leaves the new one alone.
        late = mcp_result(call('acknowledge_review', round=1, answer_version=second, state='handled', note='오래된 판'))
        self.assertEqual((late['round_state']['round'], late['round_state']['state']), (1, 'handled'))
        state('waiting', 2)

    def test_mcp_request_asset_review_queues_and_lists_inbox_scopes(self):
        config = fixture(self.root, 'hub_config.json', FIXTURE_CONFIG)
        command = [sys.executable, '-B', str(HERE / 'mcp_server.py'), '--config', str(config)]
        reply, = mcp_exchange(command, [mcp_call(1, 'request_asset_review', items=[
            dict(asset_id_or_path=self.alpha, summary='MCP 검토 요청 A'),
            dict(asset_id_or_path=self.beta, summary='MCP 검토 요청 B'),
        ])], env=dict(os.environ, TERN_PANE='21'))
        payload = mcp_result(reply)
        self.assertEqual((payload['inbox_count'], payload['inbox_waiting_count'], payload['inbox_hash']), (2, 2, '#inbox'))
        with patch.object(AIBridge, 'targets', return_value=('answered', [])) as targets:
            self.get('/api/ai/status')
            targets.assert_called_once_with('21')
        self.save(self.beta, 'changes', notes='색감 더 밝게')
        listed, = mcp_exchange(command, [mcp_call(2, 'list_pending_reviews', status='inbox_reviewed')])
        rows = mcp_result(listed)['reviews']
        self.assertEqual([row['asset_id'] for row in rows], [self.beta])
        self.assertEqual(rows[0]['inbox_state'], 'reviewed')
        self.assertNotIn('choice', rows[0])
        entry, = map(json.loads, self.taste_log.read_text(encoding='utf-8').splitlines())
        self.assertEqual((entry['picked'], entry['note']), ([], '색감 더 밝게'))

    def test_mcp_review_files_share_single_form_and_keep_order_and_captions_per_round(self):
        config = fixture(self.root, 'hub_config.json', FIXTURE_CONFIG)
        command = [sys.executable, '-B', str(HERE / 'mcp_server.py'), '--config', str(config)]
        paths = [f'{ALPHA}/Renders/{name}.png' for name in ('Front', 'Side', 'Back')]
        for path in paths:
            fixture(self.root, path, png((20, 40, 60)))
        self.get('/api/assets')
        single, multiple, detail = mcp_exchange(command, [
            mcp_call(1, 'request_asset_review', asset_id_or_path=self.alpha, file=paths[0]),
            mcp_call(2, 'request_asset_review', items=[dict(asset_id_or_path=self.alpha, files=[
                dict(path=path, caption=f'검토 각도 {index}', **({'description': '첫 줄\n둘째 줄'} if index == 1 else {}))
                for index, path in enumerate(reversed(paths), 1)])]),
            mcp_call(3, 'get_asset_review', asset_id_or_path=self.alpha),
        ])
        old_files = [dict(path=paths[0], caption='', description='')]
        new_files = [dict(path=path, caption=f'검토 각도 {index}', description='첫 줄\n둘째 줄' if index == 1 else '')
                     for index, path in enumerate(reversed(paths), 1)]
        self.assertEqual(mcp_result(single)['queued'][0]['files'], old_files)
        self.assertEqual(mcp_result(multiple)['queued'][0]['files'], new_files)
        review = mcp_result(detail)['review']
        self.assertEqual(review['review_request']['files'], new_files)
        rounds = [row for row in review['history'] if 'review_request' in row]
        self.assertEqual([row['review_request']['files'] for row in rounds], [old_files])
        inbox, = self.get('/api/review-inbox', scope='waiting')['items']
        self.assertEqual((inbox['preview_file'], inbox['request_files']), (paths[2], new_files))

    def test_review_files_refuse_paths_outside_asset_and_multiline_captions_without_queuing(self):
        image = f'{ALPHA}/Renders/Front.png'
        fixture(self.root, image, png((20, 40, 60)))
        invalid = [
            (403, dict(files=[dict(path='../outside.png', caption='확인')])),
            (400, dict(files=[dict(path=f'{BETA}/Renders/Beta.png', caption='확인')])),
            (400, dict(files=[dict(path=image, caption='확인\n각도')])),
            (400, dict(file=image, files=[dict(path=image, caption='확인')])),
            (400, dict(files=[dict(path=image, description='확인')])),
            (400, dict(files=[dict(path=image, caption='확인', note='확인')])),
            (400, dict(files=[dict(path=image, caption='확인', description='가' * 601)])),
        ]
        for status, fields in invalid:
            with self.subTest(fields=fields):
                self.request('/api/review-inbox', 'POST', dict(items=[dict(asset_id=self.alpha, **fields)]), expected=status)
        refused, _ = self.request('/api/review-inbox', 'POST', dict(items=[dict(
            asset_id=self.alpha, files=[dict(path=image, caption='가' * 25)])]), expected=400)
        self.assertEqual(refused['error']['id'], 'keep_the_caption_to_one_short_line')
        self.assertEqual(self.get('/api/review-inbox', scope='waiting')['items'], [])
        longest = dict(path=image, caption='가' * 24, description='나' * 600)
        self.request('/api/review-inbox', 'POST', dict(items=[dict(asset_id=self.alpha, files=[longest])]))
        inbox, = self.get('/api/review-inbox', scope='waiting')['items']
        self.assertEqual(inbox['request_files'], [longest])

    def test_a_round_stored_with_one_long_caption_reads_it_as_the_description_too(self):
        image = f'{ALPHA}/Renders/Front.png'
        fixture(self.root, image, png((20, 40, 60)))
        self.get('/api/assets')
        self.request('/api/review-inbox', 'POST', dict(items=[dict(asset_id=self.alpha, file=image)]))
        store = self.root / STORE
        reviews = read_json(store)
        long = '예전에는 카드와 미리보기가 같이 쓰던 긴 설명 한 줄이 그대로 저장돼 있어요.'
        for record in reviews.values():
            record['review_request']['files'] = [dict(path=image, caption=long)]
        store.write_text(json.dumps(reviews, ensure_ascii=False), encoding='utf-8')
        before = store.read_bytes()
        inbox, = self.get('/api/review-inbox', scope='waiting')['items']
        self.assertEqual(inbox['request_files'], [dict(path=image, caption=long, description=long)])
        self.assertEqual(store.read_bytes(), before)

    def test_structured_review_round_trip_and_single_append(self):
        config = fixture(self.root, 'hub_config.json', FIXTURE_CONFIG)
        command = [sys.executable, '-B', str(HERE / 'mcp_server.py'), '--config', str(config)]
        question = '어떤 모양이 더 읽기 쉬운가요?'
        options = [dict(key=key, label=label) for key, label in zip('ABC', ('둥근 모서리', '넓은 바닥', '가느다란 목'))]
        focused = f'{ALPHA}/Alpha.obj'
        queued, waiting = mcp_exchange(command, [
            mcp_call(1, 'request_asset_review', asset_id_or_path=self.alpha, file=focused,
                     question=question, options=options, recommended='B'),
            mcp_call(2, 'list_pending_reviews', status='inbox'),
        ])
        self.assertEqual(mcp_result(queued)['queued'][0]['options'], options)
        waiting_choice = dict(question=question, options=options, picked=[], other='', reason='', recommended=['B'])
        mcp_waiting, = mcp_result(waiting)['reviews']
        self.assertEqual(mcp_waiting['choice'], waiting_choice)

        inbox, = self.get('/api/review-inbox', scope='waiting')['items']
        self.assertEqual(inbox['choice'], waiting_choice)
        self.assertFalse(inbox['choice_saved'])
        asset = self.get('/api/asset', id=self.alpha)
        self.assertEqual(asset['review']['review_request']['options'], options)
        self.assertEqual(asset['review']['review_request']['recommended'], ['B'])
        self.assertNotIn('choice', asset['review'])

        note = '손잡이를 다시 보세요.'
        updated, = mcp_exchange(command, [mcp_call(6, 'update_review_status', asset_id_or_path=self.alpha,
                                                   status='unreviewed', note=note)])
        self.assertEqual(mcp_result(updated)['review']['note'], note)
        upload_url = '/api/save-markup?' + urlencode({'asset_id': self.alpha, 'kind': 'photo'})
        option_photo, _ = self.request(upload_url, 'POST', png((9, 8, 7)), {'Content-Type': 'image/png'}, expected=201)
        reason_photo, _ = self.request(upload_url, 'POST', png((7, 8, 9)), {'Content-Type': 'image/png'}, expected=201)
        self.assertFalse(self.get('/api/review-inbox', scope='waiting')['items'][0]['choice_saved'])
        answer = dict(picked=['A', 'C'], other=' 중간 두께 ', reason='  모양이 선명해요.\n멀리서도 보여요. #2  ',
                      option_notes={'A': '곡선 확인 #1 #1', 'B': '너무 넓어요.'})
        body = dict(asset_id=self.alpha, status='changes', base_requested_at=inbox['requested_at'],
                    base_updated_at=reason_photo['review']['updated_at'], **answer)
        self.post_review({**body, 'picked': ['D']}, expected=400)
        self.post_review({**body, 'picked': ['A', 'A']}, expected=400)
        self.post_review({**body, 'reason': '가' * 2001}, expected=400)
        self.post_review({**body, 'other': '가' * 501}, expected=400)
        self.post_review({**body, 'option_notes': {'D': '없는 선택지'}}, expected=400)
        self.post_review({**body, 'option_notes': {'other': '별도 기타 메모'}}, expected=400)
        self.post_review({**body, 'option_notes': {'A': '가' * 2001}}, expected=400)
        self.assertFalse(self.taste_log.exists())

        saved, _ = self.post_review(body)
        self.assertEqual(saved['choice'], answer)
        self.assertEqual(saved['notes'], note)
        self.assertEqual(saved['review_request']['recommended'], ['B'])
        self.post_review({**body, 'base_updated_at': saved['updated_at'], 'picked': ['C', 'A']})
        lines = self.taste_log.read_text(encoding='utf-8').splitlines()
        fields, = map(json.loads, lines)
        at = saved['updated_at']
        self.assertEqual(fields, dict(schema=1, id=f'hub:{self.alpha}:{at}', at=at, source='hub',
                         project=self.root.name, subject=question, asset=self.alpha, images=[focused, reason_photo['attachment']['path']],
                         question=question, options=options, **answer, note=note, status='changes', recommended=['B'],
                         option_images={'A': [option_photo['attachment']['path']]}))

        listed, detailed, status = mcp_exchange(command, [
            mcp_call(3, 'list_pending_reviews', status='inbox_reviewed'),
            mcp_call(4, 'get_asset_review', asset_id_or_path=self.alpha),
            mcp_call(5, 'get_hub_status'),
        ])
        expected = {**waiting_choice, **answer}
        self.assertEqual(mcp_result(listed)['reviews'][0]['choice'], expected)
        self.assertEqual(mcp_result(detailed)['review']['choice'], expected)
        self.assertEqual(mcp_result(detailed)['review']['note'], note)
        self.assertEqual(self.get('/api/asset', id=self.alpha)['review']['choice'], answer)
        reviewed, = self.get('/api/review-inbox', scope='reviewed')['items']
        self.assertTrue(reviewed['choice_saved'])
        self.assertEqual(reviewed['choice'], expected)
        prompt = self.deliver(status='inbox_reviewed', dry_run=True)['prompt']
        self.assertIn('A 둥근 모서리 (선택): 곡선 확인 #1', prompt)
        self.assertIn('B 넓은 바닥 (미선택, 추천): 너무 넓어요.', prompt)
        self.assertIn('기타 (선택): 중간 두께', prompt)
        self.assertIn('멀리서도 보여요. #2', prompt)
        self.assertIn('[#1]', prompt)
        # What the user decided comes before what the AI had asked, and before the files.
        self.assertLess(prompt.index(note), prompt.index('질문: '))
        self.assertLess(prompt.index('A 둥근 모서리'), prompt.index('B 넓은 바닥'))
        self.assertEqual(Path(mcp_result(status)['config']['taste_log']), self.taste_log)

        self.save(self.alpha, 'hold', notes=note, base_updated_at=at, **answer)
        first, second = self.taste_log.read_text(encoding='utf-8').splitlines()
        self.assertEqual(first, lines[0])
        self.assertEqual(json.loads(second)['status'], 'hold')

        path = option_photo['attachment']['path']
        removed, _ = self.request('/api/review-attachment?' + urlencode(dict(asset_id=self.alpha, path=path)),
                                  'DELETE', headers={'X-Asset-Hub': '1'})
        self.assertEqual(removed['review']['choice']['option_notes']['A'], '곡선 확인 ')
        self.assertIn('멀리서도 보여요. #1', removed['review']['choice']['reason'])
        self.assertEqual(self.taste_log.read_text(encoding='utf-8').splitlines(), [first, second])
        appended, = mcp_exchange(command, [mcp_call(7, 'update_review_status', asset_id_or_path=self.alpha,
                                                    status='hold', note='추가 참고', append_note=True)])
        self.assertEqual(mcp_result(appended)['review']['note'], note + '\n추가 참고')

    def test_legacy_other_note_moves_without_losing_text_or_adding_a_log_entry_on_read(self):
        options = [dict(key='A', label='원형'), dict(key='B', label='사각형')]
        self.request('/api/review-inbox', 'POST', dict(items=[dict(asset_id=self.alpha, options=options)]))
        saved = self.save(self.alpha, other='중간 두께', option_notes={'A': '곡선'})
        original = self.taste_log.read_text(encoding='utf-8')
        path = self.root / STORE
        reviews = json.loads(path.read_text(encoding='utf-8'))
        legacy = '중간 높이\n' + '가' * 500
        reviews[self.alpha]['choice']['option_notes']['other'] = legacy
        path.write_text(json.dumps(reviews, ensure_ascii=False), encoding='utf-8')

        migrated = {**saved['choice'], 'other': '중간 두께\n' + legacy}
        self.assertEqual(self.get('/api/review', id=self.alpha)['choice'], migrated)
        config = fixture(self.root, 'hub_config.json', FIXTURE_CONFIG)
        command = [sys.executable, '-B', str(HERE / 'mcp_server.py'), '--config', str(config)]
        reply, = mcp_exchange(command, [mcp_call(1, 'get_asset_review', asset_id_or_path=self.alpha)])
        self.assertEqual(mcp_result(reply)['review']['choice']['other'], migrated['other'])
        self.assertIn('기타 (선택): 중간 두께\n   중간 높이', self.deliver(status='inbox_reviewed', dry_run=True)['prompt'])
        self.assertEqual(self.taste_log.read_text(encoding='utf-8'), original)

        re_saved = self.save(self.alpha, 'hold', base_updated_at=saved['updated_at'], **migrated)
        self.assertEqual(re_saved['choice'], migrated)
        self.assertEqual(json.loads(path.read_text(encoding='utf-8'))[self.alpha]['choice'], migrated)
        first, newest = self.taste_log.read_text(encoding='utf-8').splitlines()
        self.assertEqual(first + '\n', original)
        self.assertEqual(json.loads(newest)['other'], migrated['other'])
        self.assertEqual(json.loads(newest)['option_notes'], {'A': '곡선'})

    def test_structured_request_validation_refuses_entire_batch(self):
        config = fixture(self.root, 'hub_config.json', FIXTURE_CONFIG)
        command = [sys.executable, '-B', str(HERE / 'mcp_server.py'), '--config', str(config)]
        options = [dict(key='A', label='첫째'), dict(key='B', label='둘째')]
        invalid = [
            dict(options=options[:1]), dict(options=[*options, options[0]]),
            dict(options=[options[0], dict(key='bad key', label='둘째')]),
            dict(options=[options[0], dict(key='B', label=' ')]),
            dict(options=options, recommended='C'), dict(options=options, recommended=['A', 'A']),
            dict(options=options, recommended=['A', 'C']), dict(question=27), dict(options=None),
            dict(options=[dict(key=str(index), label='선택') for index in range(9)]),
            dict(options=[options[0], dict(key='B', label='둘째', result='hold')]),
            dict(options=[options[0], dict(key='B', label='둘째', result=None)]),
        ]
        replies = mcp_exchange(command, [
            mcp_call(index, 'request_asset_review', items=[
                dict(asset_id_or_path=self.alpha, options=options),
                dict(asset_id_or_path=self.beta, **patch),
            ]) for index, patch in enumerate(invalid, 1)
        ])
        for params, reply in zip(invalid, replies, strict=True):
            with self.subTest(params=params):
                self.assertTrue(reply['result']['isError'])
        self.assertEqual(self.get('/api/review-inbox')['items'], [])
        queued, = mcp_exchange(command, [mcp_call(10, 'request_asset_review', items=[
            dict(asset_id_or_path=self.beta, question='어느 쪽?', options=options, recommended=['A', 'B']),
        ])])
        self.assertEqual(mcp_result(queued)['queued'][0]['options'], options)
        # An answer without a result is refused whole: stored, it could never be delivered.
        for reason in ('', '느낌이 좋아요'):
            self.post_review(dict(asset_id=self.beta, status='unreviewed', picked=[], other='', reason=reason), expected=400)
        self.assertEqual(self.get('/api/review', id=self.beta)['status'], 'unreviewed')
        self.assertEqual(self.get('/api/review-inbox', scope='reviewed')['items'], [])
        self.assertFalse(self.taste_log.exists())

    def test_a_pressed_result_is_stored_and_without_one_the_choice_decides(self):
        # BUG: a picked option with a reason was stored unreviewed, so it stayed waiting and nothing was sent.
        options = [dict(key='A', label='둥근 쪽'), dict(key='B', label='넓은 쪽'), dict(key='redo', label='새로 그린다', result='changes')]
        fixing = '결정: A로 정하고 고치기. 고른 안을 바탕으로 적은 내용만 반영한 뒤 다시 보여 주세요.'
        cases = [(dict(picked=['A'], reason='모서리만 고쳐 주세요'), 'approved', '결정: A로 정함. 이대로 진행해 주세요.'),
                 (dict(picked=['A'], option_notes={'A': '색만 어둡게'}), 'changes', fixing),
                 (dict(picked=['A'], option_notes={'B': '이것도 좋았어요'}), 'approved', '결정: A로 정함.'),
                 (dict(picked=['none']), 'changes', '결정: 수정 요청. 적은 내용을 반영한 뒤 다시 보여 주세요.'),
                 (dict(picked=['redo']), 'changes', '결정: 수정 요청.'),
                 (dict(picked=[], other='중간 높이'), 'changes', '결정: 수정 요청.')]
        pressed = {'approved': '이대로 진행해 주세요.', 'changes': '반영한 뒤 다시 보여 주세요.', 'hold': '결정: 보류. 나중에 다시 답합니다.'}
        for answer, suggested, sentence in cases:
            for status in ('unreviewed', *pressed):
                with self.subTest(answer=answer, status=status):
                    self.request('/api/review-inbox', 'POST', dict(items=[dict(asset_id=self.alpha, options=options)]))
                    saved = self.save(self.alpha, status, **{'notes': '', 'option_notes': {}, 'other': '', 'reason': '', **answer})
                    self.assertEqual((saved['status'], saved['choice']['picked']),
                                     (suggested if status == 'unreviewed' else status, answer['picked']))
                    self.assertTrue(saved['round_state']['deliverable'])
                    self.assertEqual(self.get('/api/review-inbox', scope='waiting')['items'], [])
                    prompt = self.deliver(status='inbox_reviewed', dry_run=True)['prompt']
                    self.assertIn(pressed.get(status, sentence), prompt)
                    self.assertEqual('다 별로예요' in prompt, answer['picked'] == ['none'])
        self.assertIn('- 판정: A로 정하고 고치기', self.taste_folder_text())
        self.assertIn('- [x] none. 다 별로예요', self.taste_folder_text())

    def taste_folder_text(self):
        return '\n'.join(path.read_text(encoding='utf-8') for path in self.taste_log.parent.rglob('*.md'))

    def test_status_only_approval_stores_and_delivers_untouched_precheck(self):
        options = [dict(key='ga', label='추천안'), dict(key='gb', label='다른 안')]
        self.request('/api/review-inbox', 'POST', dict(items=[
            dict(asset_id=asset_id, options=options, recommended=['ga']) for asset_id in (self.alpha, self.beta)
        ]))
        single = self.save(self.alpha, 'approved')
        batch, _ = self.request('/api/reviews/batch', 'POST', dict(project=self.server.hub.identity, asset_ids=[self.beta], status='approved'))
        for saved in (single, batch['reviews'][self.beta]):
            self.assertEqual(saved['choice']['picked'], ['ga'])
            self.assertIs(saved['choice']['used_precheck'], True)
        payload = self.deliver(status='inbox_reviewed', dry_run=True)
        self.assertEqual(payload['prompt'].count('ga 추천안 선택 (추천 그대로)'), 2)
        self.assertEqual(payload['prompt'].count('gb 다른 안 (미선택)'), 2)
        self.deliver(mark_sent=True, review_versions=payload['review_versions'])
        for asset_id in (self.alpha, self.beta):
            choice = self.get('/api/review', id=asset_id)['sent_copy']['choice']
            self.assertEqual(choice['picked'], ['ga'])
            self.assertIs(choice['used_precheck'], True)
        log = [json.loads(line) for line in self.taste_log.read_text(encoding='utf-8').splitlines()]
        self.assertEqual([(entry['picked'], entry['recommended'], entry['used_precheck']) for entry in log],
                         [(['ga'], ['ga'], True)] * 2)

    def test_unchecked_precheck_stays_empty_in_answer_taste_and_delivery(self):
        options = [dict(key='ga', label='추천안'), dict(key='gb', label='다른 안')]
        self.request('/api/review-inbox', 'POST', dict(items=[
            dict(asset_id=self.alpha, options=options, recommended=['ga'])
        ]))
        saved = self.save(self.alpha, 'changes', picked=[], used_precheck=False, notes='둘 다 어두워요')
        self.assertEqual(saved['choice']['picked'], [])
        self.assertFalse(saved['choice'].get('used_precheck', False))
        saved = self.save(self.alpha, 'changes', notes='메모만 변경', base_updated_at=saved['updated_at'])
        self.assertEqual(saved['choice']['picked'], [])
        payload = self.deliver(status='inbox_reviewed', dry_run=True)
        self.assertIn('ga 추천안 (미선택, 추천)', payload['prompt'])
        self.assertIn('gb 다른 안 (미선택)', payload['prompt'])
        self.assertNotIn('추천 그대로', payload['prompt'])
        self.deliver(mark_sent=True, review_versions=payload['review_versions'])
        self.assertEqual(self.get('/api/review', id=self.alpha)['sent_copy']['choice']['picked'], [])
        log = [json.loads(line) for line in self.taste_log.read_text(encoding='utf-8').splitlines()]
        self.assertEqual([(entry['picked'], entry.get('used_precheck', False)) for entry in log], [([], False)] * 2)

    def test_explicit_pick_matching_recommendation_is_not_a_precheck(self):
        options = [dict(key='ga', label='추천안'), dict(key='gb', label='다른 안')]
        self.request('/api/review-inbox', 'POST', dict(items=[
            dict(asset_id=self.alpha, options=options, recommended=['ga'])
        ]))
        saved = self.save(self.alpha, 'approved', picked=['ga'], used_precheck=False)
        self.assertEqual(saved['choice']['picked'], ['ga'])
        self.assertFalse(saved['choice'].get('used_precheck', False))
        prompt = self.deliver(status='inbox_reviewed', dry_run=True)['prompt']
        self.assertIn('ga 추천안 (선택, 추천)', prompt)
        self.assertNotIn('추천 그대로', prompt)

    def test_reason_without_request_and_requeue_does_not_reuse_answers(self):
        self.save(self.alpha, 'approved', reason='레이어가 읽혀요.')
        entry, = map(json.loads, self.taste_log.read_text(encoding='utf-8').splitlines())
        self.assertEqual((entry['subject'], entry['options'], entry['reason']), ('', [], '레이어가 읽혀요.'))
        self.assertIsNone(entry['question'])

        options = [dict(key='A', label='첫째'), dict(key='B', label='둘째')]
        body = dict(items=[dict(asset_id=self.alpha, summary='다시 비교', options=options)])
        queued, _ = self.request('/api/review-inbox', 'POST', body)
        requested_at = queued['queued'][0]['requested_at']
        inbox, = self.get('/api/review-inbox', scope='waiting')['items']
        self.assertEqual(inbox['choice']['reason'], '')
        self.request('/api/review-inbox', 'POST', body)
        self.post_review(dict(asset_id=self.alpha, status='approved', picked=['A'],
                     base_updated_at=inbox['updated_at'], base_requested_at=requested_at), expected=409)
        self.assertEqual(len(self.taste_log.read_text(encoding='utf-8').splitlines()), 1)


if __name__ == '__main__':
    unittest.main()
