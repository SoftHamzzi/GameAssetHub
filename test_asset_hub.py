"""Focused headless tests. Real-project access is read-only."""

from ast import FunctionDef, literal_eval, parse, walk
from base64 import b64decode, b64encode
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from datetime import datetime, timedelta, timezone
import gzip
from hashlib import file_digest, sha256
from html.parser import HTMLParser
from http.client import HTTPConnection
from io import BytesIO
import json
import os
from pathlib import Path, PurePosixPath
from queue import Queue
import re
import shutil
import sqlite3
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory
from textwrap import dedent
from types import SimpleNamespace
from threading import Event, Thread
import unittest
from unittest.mock import call, patch
from urllib.error import HTTPError
from urllib.parse import urlencode
import wave
from zipfile import ZipFile
import zlib

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from ai_bridge import AIBridge, discover_tern, send_to_tern  # noqa: E402
from batch_tools import open_record  # noqa: E402
from catalog import Catalog, HubError, Paths, read_json  # noqa: E402
from hub_i18n import LOCALES, msg  # noqa: E402
from language_packs import MAX_BYTES as MAX_LANGUAGE_BYTES, source_catalog  # noqa: E402
import hub_update as update  # noqa: E402
from index_cache import CACHE_FILE, MISS, SCHEMA_VERSION  # noqa: E402
from server import (MAX_IMAGE, MAX_TEXT, REVIEW_FILE, SETTINGS_FILE, TASTE_LOG,  # noqa: E402
                    blender_executable, create_server, valid_png)
from thumbnails import BLEND_THUMB_RENDERER, MAX_THUMB, extract_blend_preview, preview_png, thumb_key  # noqa: E402

ART = 'Project/SourceArt'
AUDIO = 'Project/SourceAudio'
QA = 'Project/Scripts/QA'
CONTENT = 'Project/Content'
STATE = 'Project/Saved/AssetHub'
STORE = f'{STATE}/{REVIEW_FILE}'
LEGACY_STORE = f'{ART}/_AssetHub/reviews.json'
MARKUPS = f'{STATE}/markups'
CACHE_PATH = Path(STATE) / 'thumbs'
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
        connection = HTTPConnection('127.0.0.1', self.server.server_port, timeout=4)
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
        self.request('/api/assets', headers={'Host': f'hamrang.tailcd6bbe.ts.net:{self.server.server_port}'}, expected=200)
        self.request('/api/assets', headers={'Host': 'hamrang.tailcd6bbe.ts.net'}, expected=200)
        self.request('/api/assets', headers={'Host': f'hamrang.tailcd6bbe.ts.net:{self.server.server_port + 1}'}, expected=403)
        self.request('/', headers={'Host': f'hamrang.tailcd6bbe.ts.net:{self.server.server_port}',
                                   'Sec-Fetch-Site': 'cross-site', 'Sec-Fetch-Mode': 'navigate',
                                   'Sec-Fetch-Dest': 'document'}, expected=200)
        self.request('/api/assets', headers={'Host': f'hamrang.tailcd6bbe.ts.net:{self.server.server_port}',
                                             'Sec-Fetch-Site': 'cross-site', 'Sec-Fetch-Mode': 'cors'}, expected=403)
        self.request('/api/review', 'POST', {}, {'X-Asset-Hub': ''}, expected=403)

    def test_review_persists_sorted_history_and_preserves_failed_replacement(self):
        b = self.request('/api/review', 'POST', {'asset_id': 'Props/Beta', 'status': 'hold', 'notes': '대기'})[0]
        a = self.request('/api/review', 'POST', {'asset_id': 'Props/Alpha', 'status': 'changes',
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
            self.request('/api/review', 'POST', change, expected=500)
        self.assertEqual(store.read_text(encoding='utf-8'), raw)
        self.assertEqual(list(store.parent.glob('.reviews-*.tmp')), [])
        updated = self.request('/api/review', 'POST', change)[0]
        self.assertEqual([event['status'] for event in updated['history']], ['changes', 'approved'])
        self.assertEqual(self.get('/api/reviews/pending'), {})
        self.request('/api/review', 'POST', change, expected=409)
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
        review = self.request('/api/review', 'POST', {'asset_id': asset_id, 'status': 'changes', 'notes': '기존 메모'})[0]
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
        saved = self.request('/api/review', 'POST', {'asset_id': asset_id, 'status': 'changes',
                             'notes': '수정한 메모', 'base_updated_at': record['updated_at']})[0]
        self.assertEqual(saved['markups'], [first, second])

    def test_reference_photo_preserves_png_jpeg_and_webp(self):
        asset_id, source = self.source()
        jpeg = b64decode('/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAAgGBgcGBQgHBwcJCQgKDBQNDAsLDBkSEw8UHRofHh0a'
                         'HBwgJC4nICIsIxwcKDcpLDAxNDQ0Hyc5PTgyPC4zNDL/2wBDAQkJCQwLDBgNDRgyIRwhMjIyMjIy'
                         'MjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjL/wAARCAABAAEDASIA'
                         'AhEBAxEB/8QAFQABAQAAAAAAAAAAAAAAAAAAAAX/xAAUEAEAAAAAAAAAAAAAAAAAAAAA/8QAFAEB'
                         'AAAAAAAAAAAAAAAAAAAABv/EABQRAQAAAAAAAAAAAAAAAAAAAAD/2gAMAwEAAhEDEQA/AKoAoQP/'
                         '2Q==')
        webp = b64decode('UklGRjgAAABXRUJQVlA4ICwAAADQAQCdASoBAAEAAUAmJaACdLoB+AADsAD+5+S/+fmXy3750//G7tzLtQAAAA==')
        for kind, data, mime, ext in (('reference', self.edited, 'image/png', '.png'),
                                       ('photo', jpeg, 'image/jpeg', '.jpg'), ('reference', webp, 'image/webp', '.webp')):
            with self.subTest(mime=mime):
                result = self.attach(asset_id, kind=kind, content_type=mime, data=data, note='빛 방향 참고')
                item = result['attachment']
                self.assertEqual(result['status'], 'changes')
                self.assertEqual((item['kind'], item['note']), (kind, '빛 방향 참고'))
                self.assertTrue(item['path'].endswith(ext))
                self.assertTrue(item['path'].startswith(MARKUPS + '/'))
                retrieved, headers = self.request('/api/file?' + urlencode({'path': item['path']}))
                self.assertEqual((retrieved, headers.get_content_type()), (data, mime))
                self.assertNotIn('source', item)
        self.assertEqual((self.root / source).read_bytes(), self.original)

    def test_attachment_rejects_invalid_data_and_paths(self):
        asset_id, source = self.source()
        for invalid in (b'not an image', self.edited[:-12], self.edited[:-1] + b'\x00',
                        png((), compressed=b'not deflate'), png((), compressed=zlib.compress(b'\x00\x01'))):
            self.attach(asset_id, data=invalid, expected=400)
        for mime in ('image/jpeg', 'image/webp'):
            self.attach(asset_id, content_type=mime, expected=400)
        self.attach(asset_id, content_type='image/gif', expected=415)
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
            '### 리뷰 메모', '모서리 정리\n톤 맞추기', '', '### 주요 원본 파일',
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
        self.addCleanup(self.store.unlink, missing_ok=True)

    def batch(self, ids, expected=200, **fields):
        return self.request('/api/reviews/batch', 'POST', {'asset_ids': ids, **fields}, expected=expected)[0]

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
        saved = self.request('/api/review', 'POST', {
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
                                capture_output=True, timeout=5)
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
        blend_url = '/api/thumb?' + urlencode({'path': self.blend})
        self.assertEqual(self.request(blend_url)[0], png)
        self.request('/api/thumb?' + urlencode({'path': self.no_preview}), expected=204)
        unrelated = fixture(self.root, CACHE_PATH / 'keep.txt')
        self.request('/api/thumb-cache', method='DELETE', expected=403)
        report, _ = self.request('/api/thumb-cache', method='DELETE', headers={'X-Asset-Hub': '1'})
        self.assertEqual(report['removed'], 2)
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
            if path.name == 'test_asset_hub.py':
                continue
            source = path.read_text(encoding='utf-8')
            keys.update(re.findall(r"""\b(?:t|msg)\(['"]([a-z0-9_]+)['"]""", source))
            keys.update(re.findall(r'\bdata-msg(?:-[a-z-]+)?="([a-z0-9_]+)"', source))
        self.assertEqual(keys - reference.keys(), set())

    def test_no_hangul_in_ui_sources(self):
        # Existing AI payload text, human-readable log output, and one tokenizer
        # example are not interface strings. Scope each exception to its owner.
        allowed = {
            'ai_bridge.py': (r'^(?:STATUS|ATTACHMENT)_LABELS\s*=', {'choice_lines', 'build_prompt'}),
            'mcp_server.py': (r"""\s*'(?:round|answer_version)':\s.*description=""", set()),
            'review_rounds.py': (r"""\s*'(?:waiting|unsent|sent|acknowledged|handled|corrected)':""", set()),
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
                       check=True, capture_output=True, timeout=5)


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

        home, _ = self.request('/')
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
                                capture_output=True, timeout=5)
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
  reason: 'why', optionNotes: {A: 'note', B: ''}, attachments: [shot]};
assert.equal(unsavedAnswer(stored, form, [shot]), false);
for (const edit of [{status: 'hold'}, {tags: ['a']}, {picked: ['A']}, {otherChecked: false}, {other: 'high'},
  {reason: 'why not'}, {optionNotes: {}}, {attachments: []}, {attachments: [{...shot, note: 'side'}]}]) {
  assert.equal(unsavedAnswer(stored, {...form, ...edit}, [shot]), true, JSON.stringify(edit));
}
assert.equal(unsavedAnswer({...stored, updated_at: undefined}, form, [shot]), true);
const waiting = {...stored, round_state: {state: 'waiting'}};
assert.equal(unsavedAnswer(waiting, form, [shot]), true);
assert.equal(unsavedAnswer({...waiting, status: 'unreviewed'}, {...form, status: 'unreviewed'}, [shot]), false);
"""
        result = subprocess.run(['node', '--input-type=module', '-e', script, module],
                                capture_output=True, timeout=5)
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
                                 (HERE / 'static/model-assets.js').as_uri()], capture_output=True, timeout=5)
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
                                 (HERE / 'static/uv-layout.js').as_uri()], capture_output=True, timeout=5)
        self.assertEqual(result.returncode, 0, result.stderr.decode('utf-8', errors='replace'))

    @unittest.skipUnless(shutil.which('node'), 'Node is optional for ES module syntax checks')
    def test_all_static_js_syntax(self):
        for path in (HERE / 'static').glob('*.js'):
            with self.subTest(script=path.name):
                result = subprocess.run(['node', '--input-type=module', '--check'], input=path.read_bytes(),
                                        capture_output=True, timeout=5)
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
        from playwright.sync_api import sync_playwright

        super().setUpClass()
        playwright = sync_playwright().start()
        cls.addClassCleanup(playwright.stop)
        cls.browser = playwright.chromium.launch(
            channel='msedge', ignore_default_args=['--hide-scrollbars'],
            args=['--enable-unsafe-swiftshader', '--disable-features=OverlayScrollbar,FluentOverlayScrollbar'])
        cls.addClassCleanup(cls.browser.close)

    def setUp(self):
        (self.root / STORE).unlink(missing_ok=True)
        self.page = self.browser.new_page(viewport={'width': 1440, 'height': 900}, ignore_https_errors=True, locale='ko-KR')
        self.addCleanup(self.page.close)
        self.errors = []
        self.page.on('pageerror', lambda error: self.errors.append(str(error)))
        self.page.on('console', lambda message: self.errors.append(message.text) if message.type == 'error' else None)

    def open_preview(self, path):
        query = urlencode({'folder': path.rsplit('/', 1)[0], 'file': path})
        self.page.goto(f'http://127.0.0.1:{self.server.server_port}/?{query}')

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

    def test_blend_timeout_shows_hub_error_and_embedded_preview(self):
        from playwright.sync_api import expect

        path = f'{ALPHA}/Blend/Timeout.blend'
        fixture(self.root, path, preview_blend(PREVIEW))
        message = 'Blender 3D 미리보기 변환 시간이 초과되었습니다.'
        self.page.route('**/api/blend-preview?*', lambda route: route.fulfill(
            status=504, json={'error': msg('blender_3d_preview_conversion_timed_out')}))
        self.open_preview(path)
        expect(self.page.locator('#stage-warning')).to_have_text(message)
        self.page.wait_for_function("document.querySelector('#stage-surface .blend-preview')?.naturalHeight === 2")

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
                    ('폴더', '폴더와 모음', True, '←', '→'), ('상세', '애셋 상세', False, '→', '←')):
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
        right = self.page.get_by_role('complementary', name='애셋 상세')
        pane = self.page.locator('#inspector-review')

        def check_review_fits():
            expect(left).to_be_visible()
            expect(right).to_be_visible()
            expect(pane.get_by_role('button', name='리뷰 저장', exact=True)).to_be_visible()
            expect(pane.get_by_role('button', name='미검토', exact=True)).to_be_in_viewport()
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
        reason = form.locator('textarea[data-choice-field=""]')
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
        card = self.page.locator('.inbox-card[data-asset="Props/Alpha"]')
        inbox_reason = card.locator('textarea[data-choice-field=""]')
        inbox_reason.fill('대기함에서 작성 중')
        card.locator('.review-prose').get_by_role('link', name='그림 2').click()
        expect(preview).to_have_attribute('alt', 'Side.png')
        expect(card.get_by_role('button', name='그림 2 각도 2')).to_have_attribute('aria-pressed', 'true')
        expect(inbox_reason).to_have_value('대기함에서 작성 중')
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
        self.request('/api/review', 'POST', dict(asset_id=asset_id, status='approved', picked=['A'],
                     reason='사진 #1을 참고하세요.', option_notes={'A': '입구 오른쪽'}, notes='예전 메모',
                     base_updated_at=attachment['review']['updated_at']))
        delivery, _ = self.request('/api/ai/send', 'POST', dict(status='inbox_reviewed', dry_run=True))
        self.request('/api/ai/send', 'POST', dict(mark_sent=True, review_versions=delivery['review_versions']))
        self.open_preview(path)
        self.page.locator('#review-tab').click()
        inspector = self.page.locator('#review-panel')
        self.page.locator('#pending').click()
        expect(self.page.locator('.inbox-card', has_text='LockedRound')).to_have_count(0)
        self.page.get_by_role('tab', name='전달함').click()
        delivered = self.page.locator('#pending-cards .handoff-card', has_text='LockedRound')
        expect(delivered.get_by_text('둥근 모서리 (선택)', exact=False)).to_contain_text('입구 오른쪽')
        expect(delivered.get_by_role('img', name='AI 추천')).to_be_visible()
        expect(delivered.get_by_role('textbox')).to_have_count(0)

        def verify_locked(host, state):
            expect(host.locator(f'.round-badge[data-round-state="{state}"]')).to_have_css('filter', 'none')
            form = host.locator('.round-locked[inert]')
            expect(form).to_have_css('filter', 'grayscale(1)')
            expect(form.get_by_text('입구 오른쪽', exact=True)).to_be_visible()
            expect(form.get_by_text('예전 메모', exact=True)).to_be_visible()
            expect(form.locator('input[type=checkbox]').first).to_be_checked()
            reason = form.locator('textarea[data-choice-field=""]')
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

    def test_review_choices_and_recommendations_agree_in_both_editors(self):
        from playwright.sync_api import expect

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
        expect(inspector.locator('textarea:visible')).to_have_count(1)
        expect(inspector.locator('.review-note-preview')).to_have_text(['+ 메모 수정'] * 2)
        expect(inspector.get_by_role('button', name='기타 메모 수정')).to_have_count(0)
        inspector.get_by_role('checkbox', name='기타', exact=True).check()
        expect(inspector.get_by_role('textbox', name='기타 내용')).to_be_visible()
        inspector.get_by_role('checkbox', name='기타', exact=True).uncheck()
        self.page.locator('#pending').click()
        card = self.page.locator('.inbox-card', has_text='Recommendation')
        expect(card.get_by_role('checkbox', name='둥근 모서리')).to_be_checked()
        expect(card.get_by_role('checkbox', name='넓은 바닥')).to_be_checked()
        expect(card.get_by_role('img', name='AI 추천')).to_have_count(2)
        expect(card.locator('textarea:visible')).to_have_count(1)
        self.page.locator('#pending-close').click()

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
        expect(self.page.locator('#review-save-status')).to_have_text('저장되지 않은 변경')
        self.assertNotIn('choice', self.get('/api/review', id=asset_id))
        toggle.click()
        expect(memo).to_have_value(long_line + '\n둘째 줄')
        memo.press('Escape')
        expect(memo).to_be_hidden()
        toggle.click()
        inspector.get_by_role('textbox', name=re.compile('^이유')).click()
        expect(memo).to_be_hidden()

        inspector.get_by_role('button', name='리뷰 저장', exact=True).click()
        expect(self.page.locator('#review-save-status')).to_contain_text('저장됨')
        answer = self.get('/api/review', id=asset_id)['choice']
        self.assertEqual(answer['picked'], ['A'])
        self.assertEqual(answer['option_notes'], {'B': long_line + '\n둘째 줄'})

        self.page.reload()
        self.page.locator('#pending').click()
        if not card.is_visible():
            self.page.locator('#ai-tab-inbox').click()
        expect(card.get_by_role('checkbox', name='둥근 모서리')).to_be_checked()
        expect(card.get_by_role('checkbox', name='넓은 바닥')).not_to_be_checked()
        inbox_toggle = card.get_by_role('button', name='넓은 바닥 메모 수정')
        inbox_memo = card.get_by_role('textbox', name='넓은 바닥 메모', include_hidden=True)
        expect(inbox_memo).to_be_hidden()
        expect(inbox_toggle.locator('.review-note-preview')).to_have_text('+ ' + long_line[:38].rstrip() + '...')
        inbox_toggle.click()
        expect(inbox_memo).to_have_value(long_line + '\n둘째 줄')
        inbox_memo.press('Escape')
        expect(inbox_memo).to_be_hidden()
        expect(card).to_be_visible()

        expect(card.get_by_role('button', name='기타 메모 수정')).to_have_count(0)
        card.get_by_role('checkbox', name='기타', exact=True).check()
        card.get_by_role('textbox', name='기타 내용').fill('중간 높이')
        card.get_by_role('button', name='리뷰 저장', exact=True).click()
        expect(self.page.locator('#pending-feedback')).to_contain_text('저장 완료')
        answer['other'] = '중간 높이'
        self.assertEqual(self.get('/api/review', id=asset_id)['choice'], answer)

    def test_approval_saves_untouched_and_explicitly_unchecked_recommendations(self):
        from playwright.sync_api import expect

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
        inspector.locator('button[data-status="approved"]').click()
        inspector.get_by_role('button', name='리뷰 저장', exact=True).click()
        expect(self.page.locator('#review-save-status')).to_contain_text('저장됨')
        accepted = self.get('/api/review', id='Props/Prechecked')['choice']
        self.assertEqual((accepted['picked'], accepted['used_precheck']), (['ga'], True))

        self.page.locator('#pending').click()
        card = self.page.locator('.inbox-card', has_text='Unchecked')
        recommended = card.get_by_role('checkbox', name='추천안')
        expect(recommended).to_be_checked()
        recommended.uncheck()
        card.locator('button[data-status="approved"]').click()
        card.get_by_role('button', name='리뷰 저장', exact=True).click()
        expect(self.page.locator('#pending-feedback')).to_contain_text('저장 완료')
        empty = self.get('/api/review', id='Props/Unchecked')['choice']
        self.assertEqual(empty['picked'], [])
        self.assertFalse(empty.get('used_precheck', False))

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

    def test_review_opens_delivery_dialog_before_sending(self):
        from playwright.sync_api import expect

        path = f'{ART}/Props/Delivery/Review.png'
        image = fixture(self.root, path, preview_png(8, 8, bytes((44, 108, 96, 255)) * 64))
        self.page.set_default_timeout(6000)
        target = dict(id='21', label='Local AI', provider='tern', session='Work', tab='Review', program='codex',
                      cwd=str(self.root), score=160, recommended=True, can_send=True)
        with patch.object(AIBridge, 'targets', return_value=[]) as discovery, patch.object(AIBridge, 'send', return_value=target) as send:
            self.open_preview(path)
            self.page.locator('#review-tab').click()
            statuses = self.page.locator('.review-buttons button')
            expect(statuses).to_have_text(['수정요청', '승인', '보류', '미검토'])
            reason = self.page.locator('#review-panel textarea[data-choice-field=""]')
            reason.fill('빛 방향 변경')
            expect(statuses.first).to_have_attribute('aria-pressed', 'true')
            reason.press('Control+Enter')
            expect(self.page.locator('#pending-badge')).to_have_text('1')
            expect(self.page.locator('#review-save-status')).to_have_text('저장됨 · AI 전달 대기 1건')

            self.page.locator('#pending').click()
            expect(self.page.locator('#pending-dialog')).to_be_visible()
            expect(self.page.locator('#ai-connection-message')).to_contain_text('연결된 AI가 없어요')
            expect(self.page.locator('#ai-target')).to_be_disabled()
            expect(self.page.locator('#inbox-send')).to_be_disabled()
            expect(self.page.locator('#inbox-copy-prompt')).to_be_enabled()
            expect(self.page.locator('#inbox-cards').get_by_role('textbox')).to_have_value('빛 방향 변경')
            discovery.return_value = [target]
            self.page.locator('#ai-refresh').click()
            expect(self.page.locator('#ai-target')).to_have_value('21')
            self.page.locator('#pending-close').click()
            self.page.locator('#hub-settings').click()
            self.page.locator('#mcp-setup summary').click()
            self.page.get_by_role('tab', name='Codex').click()
            expect(self.page.locator('#mcp-snippet')).to_have_value(re.compile(r'\[mcp_servers\.game-asset-hub\]'))
            self.page.locator('#hub-settings').click()
            self.page.locator('#pending').click()
            expect(self.page.locator('#pending-dialog')).to_be_visible()
            expect(self.page.locator('#inbox-cards').get_by_role('textbox')).to_have_value('빛 방향 변경')
            expect(self.page.locator('#pending-badge')).to_have_text('1')
            send.assert_not_called()

            self.page.get_by_role('button', name='AI에 전달', exact=True).click()
            expect(self.page.locator('#pending-feedback')).to_have_text('"Local AI"로 리뷰 1건을 바로 전달했어요!')
            expect(self.page.locator('#pending-badge')).to_be_hidden()
            self.page.locator('#pending-close').click()
            send.assert_called_once()
            self.assertEqual(send.call_args.args[0], '21')
            self.assertIn('빛 방향 변경', send.call_args.args[1])

            self.page.get_by_role('button', name='답변 고치기').click()
            statuses.last.click()
            self.page.locator('#save-review').click()
            expect(statuses.last).to_have_attribute('aria-pressed', 'true')
            expect(self.page.locator('#toast')).to_have_text('리뷰를 저장했습니다.')
            with self.page.expect_file_chooser() as chooser:
                self.page.get_by_role('button', name='이유 (한 줄이면 충분해요) 사진 첨부', exact=True).click()
            chooser.value.set_files(str(image))
            expect(statuses.first).to_have_attribute('aria-pressed', 'true')
            expect(self.page.locator('#pending-badge')).to_have_text('1')
            expect(self.page.locator('.attachment-chips img')).to_be_visible()
            expect(self.page.locator('.attachment-chips .attachment-ref')).to_have_text('#1')
            expect(reason).to_have_value(re.compile(r'#1'))
            self.page.locator('#review-attachment-strip .attachment-remove').click()
            expect(self.page.locator('.attachment-chips img')).to_have_count(0)
            expect(reason).not_to_have_value(re.compile(r'#1'))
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
        primary = dict(id='21', label='Local AI', provider='tern', session='Work', tab='Review', program='codex',
                       cwd=str(self.root), score=160, recommended=True, can_send=True)
        other = dict(primary, id='22', label='Alternate AI', tab='Other', recommended=False)
        with patch.object(AIBridge, 'targets', return_value=[primary, other]) as targets:
            self.page.goto(f'http://127.0.0.1:{self.server.server_port}/')
            panel = self.page.locator('#pending-dialog')
            target = self.page.locator('#ai-target')
            card = panel.locator('[data-asset="Props/Alpha"]')
            opener = self.page.locator('#pending')
            opener.click()
            expect(target).to_have_value('21')
            expect(target.locator('[value="21"]')).to_contain_text('(추천)')
            expect(panel.get_by_role('button', name='찾아가기', exact=True)).to_have_count(0)
            expect(card.locator('.review-prose')).to_have_text('실루엣 확인 부탁')
            thumb = card.locator('.inbox-thumb')
            thumb.hover()
            expect(thumb.locator('.picture-thumb-image')).to_have_css('filter', 'brightness(0.55) blur(1px)')
            expect(thumb.locator('svg')).to_have_css('opacity', '1')
            thumb.click()
            expect(panel).to_be_hidden()
            expect(self.page.locator('#breadcrumb')).to_contain_text('Renders')

            opener.click()
            card.locator('.inbox-path').click()
            expect(panel).to_be_hidden()
            expect(self.page.locator('#breadcrumb')).to_contain_text('Renders')

            opener.click()
            thumb.press('Tab')
            self.page.keyboard.press('Shift+Tab')
            expect(thumb.locator('svg')).to_have_css('opacity', '1')
            thumb.press('Space')
            expect(panel).to_be_hidden()

            opener.click()
            placeholder = panel.locator('[data-asset="Props/Beta"] .inbox-thumb')
            expect(placeholder.locator('span.picture-thumb-image')).to_be_visible()
            placeholder.hover()
            expect(placeholder.locator('svg')).to_have_css('opacity', '1')
            placeholder.press('Enter')
            expect(self.page.locator('#breadcrumb')).to_contain_text('Beta')

            opener.click()
            target.select_option('22')
            targets.return_value = [primary, dict(other, id='99', label='Renamed AI')]
            self.page.reload()
            opener.click()
            expect(target).to_have_value('99')

            targets.return_value = [primary]
            self.page.locator('#ai-refresh').click()
            expect(target).to_have_value('21')
            targets.return_value = [dict(other, id='100', cwd=str(self.root.parent))]
            self.page.locator('#ai-refresh').click()
            expect(target).to_have_value('')
            targets.return_value = [dict(other, id='100')]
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

    def test_review_dialog_list_failures_replace_loading_and_can_be_retried(self):
        from playwright.sync_api import expect

        def fail_once(endpoint):
           self.page.route(f'**/api/{endpoint}', lambda route: route.fulfill(
               status=503, json={'error': 'raw service error'}), times=1)

        fail_once('review-queue')
        fail_once('review-deliveries')
        self.page.goto(f'http://127.0.0.1:{self.server.server_port}/')
        self.page.locator('#pending').click()
        expect(self.page.locator('#inbox-count')).to_have_text('검토 대기 목록을 불러오지 못했어요.')
        expect(self.page.locator('#inbox-send')).to_be_disabled()
        expect(self.page.locator('#inbox-copy-prompt')).to_be_disabled()
        expect(self.page.get_by_text('raw service error')).to_have_count(0)
        self.page.locator('#inbox-retry').click()
        expect(self.page.locator('#inbox-count')).to_have_text('검토하거나 전달할 항목이 없어요.')
        expect(self.page.locator('#inbox-retry')).to_be_hidden()
        self.page.get_by_role('tab', name='전달함').click()
        expect(self.page.locator('#pending-count')).to_have_text('전달함을 불러오지 못했어요.')
        self.page.locator('#delivery-retry').click()
        expect(self.page.locator('#pending-count')).to_have_text('아직 AI에 전달한 리뷰가 없어요.')
        expect(self.page.locator('#delivery-retry')).to_be_hidden()

    def test_review_inbox_shows_queued_assets_and_sends_only_reviewed_subset(self):
        from playwright.sync_api import expect

        alpha_img = f'{ALPHA}/Renders/Alpha.png'
        beta_img = f'{BETA}/Renders/Beta.png'
        alpha_file = fixture(self.root, alpha_img, preview_png(12, 12, bytes((72, 132, 180, 255)) * 144))
        beta_file = fixture(self.root, beta_img, preview_png(12, 12, bytes((180, 96, 72, 255)) * 144))
        self.get('/api/assets')
        self.request('/api/review-inbox', 'POST', dict(items=[
            dict(asset_id='Props/Alpha', summary='실루엣 확인 부탁', file=alpha_img),
            dict(asset_id='Props/Beta', summary='색감 확인 부탁'),
        ]))
        target = dict(id='21', label='Local AI', provider='tern', session='Work', tab='Review', program='codex',
                      cwd=str(self.root), score=160, recommended=True, can_send=True)
        with patch.object(AIBridge, 'targets', return_value=[target]), patch.object(AIBridge, 'send', return_value=target) as send:
            self.page.goto(f'http://127.0.0.1:{self.server.server_port}/')
            expect(self.page.locator('#pending-badge')).to_have_text('2')
            # Clicking the unified button when waiting items exist opens the inbox tab directly without sending.
            self.page.locator('#pending').click()
            expect(self.page.locator('#pending-dialog')).to_be_visible()
            expect(self.page.locator('#ai-tab-inbox')).to_have_attribute('aria-selected', 'true')
            expect(self.page.locator('#inbox-cards .inbox-card')).to_have_count(2)
            alpha_card = self.page.locator('#inbox-cards .inbox-card', has_text='Alpha')
            note = alpha_card.locator('textarea')
            # Sketching from the card leaves the dialog, and saving the sketch returns to it with #1 in the kept text.
            note.fill('손잡이')
            alpha_card.get_by_role('button', name='이유 (한 줄이면 충분해요) 스케치', exact=True).click()
            expect(self.page.locator('#pending-dialog')).to_be_hidden()
            self.page.wait_for_function("() => document.querySelector('#studio-resolution').textContent === '12 × 12 px'")
            self.page.locator('#studio-viewport').click()
            self.page.locator('#studio-markup').click()
            expect(self.page.locator('#image-studio')).to_be_hidden()
            expect(self.page.locator('#pending-dialog')).to_be_visible()
            expect(alpha_card.locator('.attachment-ref')).to_have_text(['#1'])
            expect(note).to_have_value('손잡이 #1 ')
            note.fill('앞부분  뒷부분')
            note.evaluate("el => { el.focus(); el.setSelectionRange(4, 4); }")
            with self.page.expect_file_chooser() as chooser:
                alpha_card.get_by_role('button', name='이유 (한 줄이면 충분해요) 사진 첨부', exact=True).click()
            chooser.value.set_files([str(alpha_file), str(beta_file)])
            expect(alpha_card.locator('.attachment-ref')).to_have_text(['#1', '#2', '#3'])
            expect(note).to_have_value('앞부분 #2 #3 뒷부분')
            alpha_card.locator('.attachment-ref').first.click()
            expect(note).to_have_value('앞부분 #2 #3 #1 뒷부분')
            # × on the second preview drops #2 from the text and renumbers #3 to #2.
            alpha_card.locator('.attachment-remove').nth(1).click()
            expect(alpha_card.locator('.attachment-ref')).to_have_text(['#1', '#2'])
            expect(note).to_have_value('앞부분 #2 #1 뒷부분')
            alpha_card.get_by_role('button', name='승인', exact=True).click()
            note.fill('#1 비율 좋고 #2 색감 참고!')
            alpha_card.get_by_role('button', name='리뷰 저장', exact=True).click()
            expect(self.page.locator('#inbox-count')).to_have_text('미확인 1건 · 검토 완료 1건')
            expect(self.page.locator('#pending-badge')).to_have_text('2')
            self.page.locator('#inbox-send').click()
            expect(self.page.locator('#pending-badge')).to_have_text('1')
            expect(self.page.locator('#ai-mode-tabs').get_by_role('tab')).to_have_text(['검토 대기', '전달함'])
            expect(self.page.locator('#inbox-cards .inbox-card')).to_have_count(1)
            expect(self.page.locator('#inbox-cards')).to_contain_text('Beta')
            self.page.get_by_role('tab', name='전달함').click()
            expect(self.page.locator('#pending-cards .handoff-card')).to_have_count(1)
            expect(self.page.locator('#pending-cards')).to_contain_text('Alpha')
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
        menu = self.page.get_by_role('menu', name='애셋 동작')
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
        expect(self.page.locator('.stats-hud')).to_contain_text('삼각형 1')
        self.page.get_by_role('button', name='Surface.obj 동작', exact=True).click()
        menu = self.page.get_by_role('menu', name='애셋 동작')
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
        expect(self.page.locator('.stats-hud')).to_contain_text('삼각형')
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
        expect(self.page.locator('.stats-hud')).to_contain_text('삼각형')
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
        right = self.page.get_by_role('complementary', name='애셋 상세')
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
                expect(self.page.locator('.stats-hud')).to_have_text('스켈레톤 · 본 3 · 클립 1')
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
        startup = queue.get(timeout=5).decode()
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
            self.assertIn(b'id="inspector"', self.fetch(connection, '/'))
            self.assertEqual(self.fetch(connection, '/api/config'), {
                'title': 'GameAssetHub', 'engine': None, 'markup_prefix': '.assethub/markups/'})
            catalog = self.fetch(connection, '/api/assets')
            self.assertEqual([asset['id'] for asset in catalog['assets']], ['Props/Bench'])
            self.assertNotIn('engine_sync', catalog)
            self.assertNotIn('engine', catalog['assets'][0]['stages'])
            library, = self.fetch(connection, '/api/tree')
            self.assertEqual((library['name'], library['path']), ('DemoAssets', '.'))
            self.assertEqual([folder['path'] for folder in self.fetch(connection, '/api/folder?path=.')['folders']], ['Props'])
            self.fetch(connection, '/api/engine-sync', expected=404)
            result = self.fetch(connection, '/api/review', dict(asset_id='Props/Bench', status='approved'))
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
            self.fetch(connection, '/api/review', dict(asset_id='Props/Alpha', status='approved'))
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
                'title': 'Lighting', 'engine': None, 'markup_prefix': '.assethub/markups/'})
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
    result = subprocess.run(command, input=request, capture_output=True, timeout=6, env=env, cwd=cwd, check=True)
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
                                              'get_hub_status', 'update_review_status', 'request_asset_review', 'acknowledge_review'})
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


class AIBridgeTests(unittest.TestCase):
    def setUp(self):
        processes = patch('ai_bridge.windows_processes', return_value={})
        processes.start()
        self.addCleanup(processes.stop)

    def test_discovery_scores_live_blocks_and_avoids_recommending_other_projects(self):
        with TemporaryDirectory() as scratch:
            root = Path(scratch).resolve() / 'Project'
            result = SimpleNamespace(returncode=0, stdout=json.dumps(tern_fixture(root)))
            with patch('ai_bridge.tern_executable', return_value='tern'), patch('ai_bridge.subprocess.run', return_value=result) as run:
                targets = discover_tern(root)
                run.assert_called_once()
                self.assertEqual(run.call_args.args[0], ['tern', 'ls', '--json'])
                self.assertEqual(run.call_args.kwargs['timeout'], 3)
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

        def query(executable, action, *args):
            data = document if action == 'ls' else dict(pane=args[0], child=dict(pid={'20': 120, '22': 220}[args[0]]))
            return SimpleNamespace(returncode=0, stdout=json.dumps(data))

        with patch('ai_bridge.tern_run', side_effect=query), patch('ai_bridge.time.monotonic', return_value=99999), \
                patch('ai_bridge.windows_processes', return_value=processes):
            targets = discover_tern(root, executable='tern-fixture', requester_id='20')
            by_id = {target['id']: target for target in targets}
            self.assertTrue(next(target for target in discover_tern(root, executable='tern-fixture')
                                 if target['id'] == '26')['recommended'])
            self.assertTrue(by_id['20']['can_send'])
            self.assertEqual(by_id['20']['program'], 'omp')
            self.assertTrue(by_id['20']['recommended'])
            self.assertFalse(by_id['22']['can_send'])
            self.assertFalse(by_id['23']['recommended'])
        processes.pop(122)
        with patch('ai_bridge.tern_run', side_effect=query), patch('ai_bridge.windows_processes', return_value=processes):
            self.assertFalse(discover_tern(executable='tern-fixture', only_block='20')[0]['can_send'])

    def test_send_checks_live_target_pastes_and_submits_without_shell(self):
        prompt = '# 리뷰 1건\n메모: 재질 수정 & 파일 참조'
        result = SimpleNamespace(returncode=0, stdout=json.dumps(tern_fixture(Path.cwd())))
        with patch('ai_bridge.tern_executable', return_value='tern'), \
                patch('ai_bridge.tern_run', return_value=result) as run, patch('ai_bridge.time.sleep') as wait:
            self.assertEqual(send_to_tern('21', prompt)['label'], 'Asset AI')
            self.assertEqual(run.call_args_list, [call('tern', 'ls', '--json'), call('tern', 'send', '21', 'paste', prompt),
                                                  call('tern', 'send', '21', 'keys', 'Enter')])
            wait.assert_called_once_with(.12)
        with patch('ai_bridge.tern_executable', return_value='tern'), patch('ai_bridge.tern_run', return_value=result) as run:
            for block in ('20', '22', '24', '@focused'):
                with self.assertRaises(HubError) as error:
                    send_to_tern(block, prompt)
                self.assertEqual(error.exception.status, 409)
            self.assertTrue(all(invocation.args == ('tern', 'ls', '--json') for invocation in run.call_args_list))
        with patch('ai_bridge.tern_executable', return_value='tern'), \
                patch('ai_bridge.tern_run', side_effect=[result, SimpleNamespace(returncode=1)]) as run:
            with self.assertRaises(HubError):
                send_to_tern('21', prompt)
            self.assertEqual(run.call_count, 2)  # Never send Enter after a failed paste.

    def test_missing_timeout_and_invalid_json_discovery_fail_closed(self):
        with patch('ai_bridge.shutil.which', return_value=None), patch('ai_bridge.subprocess.run') as run:
            self.assertEqual(discover_tern(Path.cwd()), [])
            run.assert_not_called()
        with patch('ai_bridge.tern_executable', return_value='tern'):
            with patch('ai_bridge.subprocess.run', side_effect=subprocess.TimeoutExpired('tern', 3)):
                self.assertEqual(discover_tern(Path.cwd()), [])
            with patch('ai_bridge.subprocess.run', return_value=SimpleNamespace(returncode=0, stdout='log noise')):
                self.assertEqual(discover_tern(Path.cwd()), [])

    def test_custom_webhook_is_opt_in_and_does_not_follow_redirects(self):
        for url in ('file:///tmp/fixture', 'http://example.test', 'https://token@example.test/',
                    'https://example.test/?token=fixture', 'https://example.test:99999/'):
            with self.subTest(url=url), self.assertRaises(ValueError):
                AIBridge(Path.cwd(), dict(webhook_url=url))
        bridge = AIBridge(Path.cwd(), dict(webhook_url='http://127.0.0.1:9876/reviews', label='Team hook'))
        with patch('ai_bridge.discover_tern', return_value=[]), patch('ai_bridge.build_opener') as opener:
            target, = bridge.targets()
            self.assertFalse(target['recommended'])
            self.assertEqual(target['id'], 'webhook')
            response = opener.return_value.open.return_value.__enter__.return_value
            response.status = 204
            self.assertEqual(bridge.send('webhook', '리뷰')['label'], 'Team hook')
            handler, = opener.call_args.args
            self.assertIsNone(handler.redirect_request(None, None, 307, '', {}, 'https://example.test/'))
            request, = opener.return_value.open.call_args.args
            self.assertEqual(json.loads(request.data), {'text': '리뷰'})
            self.assertEqual(opener.return_value.open.call_args.kwargs['timeout'], 3)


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

    def setUp(self):
        self.state = self.root / STATE
        self.log = self.state / TASTE_LOG
        self.addCleanup((self.state / SETTINGS_FILE).unlink, missing_ok=True)
        self.addCleanup((self.root / STORE).unlink, missing_ok=True)

    def save(self, **fields):
        return self.request('/api/review', 'POST', dict(asset_id=self.alpha, status='changes', **fields))[0]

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
        self.assertEqual(self.get(self.endpoint), dict(enabled=False, folder='', default_folder=str(self.state)))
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
        (self.root / STORE).unlink(missing_ok=True)
        self.taste_log = self.root / STATE / TASTE_LOG
        self.taste_log.unlink(missing_ok=True)
        self.get('/api/assets')

    def save(self, asset_id, status='changes', **fields):
        return self.request('/api/review', 'POST', dict(asset_id=asset_id, status=status, **fields))[0]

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
        target = dict(id='21', label='Local AI', provider='tern', recommended=True)
        with patch.object(AIBridge, 'send', return_value=target) as send:
            self.deliver(status='actionable', asset_ids=[self.alpha], target_id='21')
            self.save(self.beta, 'approved', notes='second answer')
            self.deliver(status='actionable', asset_ids=[self.beta], target_id='21')
            rows = self.get('/api/review-deliveries')['reviews']
            self.assertEqual([r['asset_id'] for r in rows], [self.beta, self.alpha])
            # The delivered tab links picture references, so each row carries what was asked.
            self.assertEqual([(r['request_summary'], r['request_files']) for r in rows],
                             [('확인 부탁', [dict(path=picture, caption='')]), ('', [])])
            self.assertFalse(self.get('/api/review-queue')['items'])
            resend = dict(status='all', resend_at=rows[1]['sent_at'], asset_ids=[self.alpha], target_id='21')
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
        self.assertEqual(set(configs), {'omp', 'claude', 'codex', 'cursor'})
        self.assertIn('[mcp_servers.game-asset-hub]', configs['codex'])
        for client in ('omp', 'claude', 'cursor'):
            entry = json.loads(configs[client])['mcpServers']['game-asset-hub']
            self.assertEqual(entry['args'][1], str(HERE / 'mcp_server.py'))
        target = dict(id='21', label='Local AI', provider='tern', recommended=True)
        with patch.object(AIBridge, 'targets', return_value=[target]), patch.object(AIBridge, 'send', return_value=target) as dispatch:
            status = self.get('/api/ai/status')
            self.assertEqual((status['targets'], status['recommended_id'], status['pending_count'], status['unsent_count']),
                             ([target], '21', 2, 2))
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
            dispatch.assert_called_once_with('21', preview['prompt'])
        self.assertEqual((sent['mode'], sent['sent_count'], sent['target_label']), ('tern', 1, 'Local AI'))
        self.assertEqual(self.counts(), (2, 1))
        self.assertNotEqual(self.get('/api/review', id=self.alpha)['sent_at'], None)
        self.assertIsNone(self.get('/api/review', id=self.beta)['sent_at'])
        self.assertEqual(self.get('/api/assets')['unsent_count'], 1)

    def test_fallback_failed_send_copy_and_requeue_lifecycle(self):
        first = self.save(self.alpha)
        with patch.object(AIBridge, 'targets', return_value=[]), patch.object(AIBridge, 'send') as dispatch:
            self.assertIsNone(self.get('/api/ai/status')['recommended_id'])
            fallback = self.deliver()
            self.assertEqual((fallback['mode'], fallback['unsent_count']), ('no_target', 1))
            dispatch.assert_not_called()
        with patch.object(AIBridge, 'send', side_effect=HubError(502, 'no delivery')):
            self.request('/api/ai/send', 'POST', {'target_id': '21'}, expected=502)
        self.request('/api/ai/send', 'POST', {}, {'X-Asset-Hub': ''}, expected=403)
        self.request('/api/ai/send', 'POST', {'target_id': ['21']}, expected=400)
        self.assertEqual(self.counts(), (1, 1))
        copied = self.deliver(mark_sent=True, review_versions=fallback['review_versions'])
        self.assertEqual((copied['mode'], copied['sent_count'], copied['unsent_count']), ('mark_sent', 1, 0))
        updated, headers = self.request('/api/review', 'POST',
                                        dict(asset_id=self.alpha, status='hold', notes='new note', base_updated_at=first['updated_at']))
        self.assertEqual((headers['X-Asset-Hub-Unsent-Count'], updated['sent_at']), ('1', None))
        ignored = self.deliver(mark_sent=True, review_versions=fallback['review_versions'])
        self.assertEqual((ignored['sent_count'], ignored['unsent_count']), (0, 1))
        self.deliver(mark_sent=True, review_versions={self.alpha: updated['updated_at']})
        attachment = self.request('/api/save-markup?' + urlencode({'asset_id': self.alpha, 'kind': 'reference'}),
                                  'POST', png((9, 8, 7)), {'Content-Type': 'image/png'}, expected=201)[0]
        self.assertEqual((attachment['review']['status'], attachment['review']['sent_at'], attachment['unsent_count']), ('hold', None, 1))
        self.save(self.alpha, 'approved', base_updated_at=attachment['review']['updated_at'])
        self.assertEqual(self.counts(), (0, 0))
        self.assertEqual(self.deliver()['mode'], 'empty')

    def test_review_edited_during_delivery_stays_unsent(self):
        first = self.save(self.alpha, notes='old note')

        def edit_while_sending(target_id, prompt):
            self.assertEqual(target_id, '21')
            self.assertIn('old note', prompt)
            self.save(self.alpha, notes='revised note', base_updated_at=first['updated_at'])
            return dict(label='Local AI', provider='tern')

        with patch.object(AIBridge, 'send', side_effect=edit_while_sending):
            result = self.deliver(target_id='21')
        self.assertEqual((result['sent_count'], result['stamped_count'], result['unsent_count']), (1, 0, 1))
        self.assertEqual(self.get('/api/review', id=self.alpha)['notes'], 'revised note')

    def test_mcp_process_can_modify_the_same_catalog_and_review_store(self):
        first = self.save(self.alpha, notes='web note')
        self.deliver(mark_sent=True, review_versions={self.alpha: first['updated_at']})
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
        saved_alpha, headers = self.request('/api/review', 'POST', dict(asset_id=self.alpha, status='approved', notes='좋아요 통과'))
        self.assertEqual(headers.get('X-Asset-Hub-Inbox-Count'), '2')
        self.assertEqual(headers.get('X-Asset-Hub-Inbox-Waiting-Count'), '1')
        self.assertEqual(headers.get('X-Asset-Hub-Inbox-Reviewed-Count'), '1')
        self.assertEqual(headers.get('X-Asset-Hub-Badge-Count'), '2')

        # Sending reviewed inbox items must deliver ONLY Alpha, keeping Beta waiting in inbox.
        target = dict(id='21', label='Local AI', provider='tern', recommended=True)
        with patch.object(AIBridge, 'targets', return_value=[target]), patch.object(AIBridge, 'send', return_value=target) as dispatch:
            sent = self.deliver(status='inbox_reviewed', unsent_only=True, target_id='21')
        self.assertEqual(sent['sent_count'], 1)
        self.assertEqual((sent['inbox_count'], sent['inbox_waiting_count'], sent['inbox_reviewed_count']), (1, 1, 0))
        prompt = dispatch.call_args.args[1]
        self.assertIn('Alpha', prompt)
        self.assertIn('승인', prompt)
        self.assertIn('좋아요 통과', prompt)
        self.assertNotIn('Beta', prompt)
        self.assertIn('미확인 애셋 1건', prompt)

        # Re-requesting an already-approved asset and approving it again still marks it reviewed.
        self.request('/api/review-inbox', 'POST', dict(items=[dict(asset_id=self.alpha, summary='2차 재확인')]))
        self.assertEqual(self.get('/api/review-inbox', scope='waiting')['inbox_waiting_count'], 2)
        self.request('/api/review', 'POST', dict(asset_id=self.alpha, status='approved', notes='좋아요 통과',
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
        batch, _ = self.request('/api/reviews/batch', 'POST', dict(asset_ids=[self.alpha], starred=True))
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
        self.assertEqual(correction['sent_copy'], sent['sent_copy'])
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
        self.assertEqual((old['round_state']['round'], old['round_state']['state']), (1, 'handled'))
        self.assertEqual(old['previous_deliveries'][0]['handled_note'], '모서리를 고쳤어요')
        self.assertEqual(mcp_result(call('get_asset_review'))['review']['history'][-1]['round_state'], old['round_state'])
        self.assertTrue(call('acknowledge_review', round=1, answer_version=second, state='handled', note='오래된 판')['result']['isError'])

    def test_mcp_request_asset_review_queues_and_lists_inbox_scopes(self):
        config = fixture(self.root, 'hub_config.json', FIXTURE_CONFIG)
        command = [sys.executable, '-B', str(HERE / 'mcp_server.py'), '--config', str(config)]
        reply, = mcp_exchange(command, [mcp_call(1, 'request_asset_review', items=[
            dict(asset_id_or_path=self.alpha, summary='MCP 검토 요청 A'),
            dict(asset_id_or_path=self.beta, summary='MCP 검토 요청 B'),
        ])], env=dict(os.environ, TERN_PANE='21'))
        payload = mcp_result(reply)
        self.assertEqual((payload['inbox_count'], payload['inbox_waiting_count'], payload['inbox_hash']), (2, 2, '#inbox'))
        with patch.object(AIBridge, 'targets', return_value=[]) as targets:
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
                dict(path=path, caption=f'검토 각도 {index}') for index, path in enumerate(reversed(paths), 1)])]),
            mcp_call(3, 'get_asset_review', asset_id_or_path=self.alpha),
        ])
        old_files = [dict(path=paths[0], caption='')]
        new_files = [dict(path=path, caption=f'검토 각도 {index}') for index, path in enumerate(reversed(paths), 1)]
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
        ]
        for status, fields in invalid:
            with self.subTest(fields=fields):
                self.request('/api/review-inbox', 'POST', dict(items=[dict(asset_id=self.alpha, **fields)]), expected=status)
        self.assertEqual(self.get('/api/review-inbox', scope='waiting')['items'], [])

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
        self.request('/api/review', 'POST', {**body, 'picked': ['D']}, expected=400)
        self.request('/api/review', 'POST', {**body, 'picked': ['A', 'A']}, expected=400)
        self.request('/api/review', 'POST', {**body, 'reason': '가' * 2001}, expected=400)
        self.request('/api/review', 'POST', {**body, 'other': '가' * 501}, expected=400)
        self.request('/api/review', 'POST', {**body, 'option_notes': {'D': '없는 선택지'}}, expected=400)
        self.request('/api/review', 'POST', {**body, 'option_notes': {'other': '별도 기타 메모'}}, expected=400)
        self.request('/api/review', 'POST', {**body, 'option_notes': {'A': '가' * 2001}}, expected=400)
        self.assertFalse(self.taste_log.exists())

        saved, _ = self.request('/api/review', 'POST', body)
        self.assertEqual(saved['choice'], answer)
        self.assertEqual(saved['notes'], note)
        self.assertEqual(saved['review_request']['recommended'], ['B'])
        self.request('/api/review', 'POST', {**body, 'base_updated_at': saved['updated_at'], 'picked': ['C', 'A']})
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
        self.assertGreater(prompt.index(note), prompt.index('[#2]'))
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
        # The reviewer can leave all fields blank, even for a request with options.
        empty = self.save(self.beta, 'approved', picked=[], other='', reason='')
        self.assertEqual(empty['choice']['picked'], [])
        self.assertTrue(self.get('/api/review-inbox', scope='reviewed')['items'][0]['choice_saved'])
        entry, = map(json.loads, self.taste_log.read_text(encoding='utf-8').splitlines())
        self.assertEqual(entry['picked'], [])

    def test_status_only_approval_stores_and_delivers_untouched_precheck(self):
        options = [dict(key='ga', label='추천안'), dict(key='gb', label='다른 안')]
        self.request('/api/review-inbox', 'POST', dict(items=[
            dict(asset_id=asset_id, options=options, recommended=['ga']) for asset_id in (self.alpha, self.beta)
        ]))
        single = self.save(self.alpha, 'approved')
        batch, _ = self.request('/api/reviews/batch', 'POST', dict(asset_ids=[self.beta], status='approved'))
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
        saved = self.save(self.alpha, 'approved', picked=[], used_precheck=False)
        self.assertEqual(saved['choice']['picked'], [])
        self.assertFalse(saved['choice'].get('used_precheck', False))
        saved = self.save(self.alpha, 'approved', notes='메모만 변경', base_updated_at=saved['updated_at'])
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
        self.request('/api/review', 'POST', dict(asset_id=self.alpha, status='approved', picked=['A'],
                     base_updated_at=inbox['updated_at'], base_requested_at=requested_at), expected=409)
        self.assertEqual(len(self.taste_log.read_text(encoding='utf-8').splitlines()), 1)


if __name__ == '__main__':
    unittest.main()
