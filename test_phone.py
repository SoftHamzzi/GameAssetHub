"""The phone and tablet side: the private address, small answers for a slow line, and the touch layout.

The layout tests drive a real browser. They run when ASSETHUB_BROWSER_TESTS=1 with Playwright and Edge installed.
"""

import gzip
from base64 import b64encode
from importlib.util import find_spec
import json
import os
from pathlib import Path
import random
import re
import shutil
import socket
import socketserver
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import BoundedSemaphore, Event, Thread
import time
import unittest
from unittest.mock import patch
from urllib.parse import urlencode
from urllib.request import urlopen
import zlib

import hub_config
from hub_config import PhoneError, phone_addresses, phone_state, project_identity
from hub_i18n import LOCALES
from server import APP_PATH, FROM_AFAR, MAX_REQUESTS, create_server
from test_asset_hub import ALPHA, BETA, HERE, STORE, HTTPFixture, effect_recording, fixture, headless_edge, png

NAME = 'my-pc.example.ts.net'
AFAR = {'Host': NAME, 'X-Forwarded-For': '100.64.1.2'}
# Stands in for the real program: it keeps its answers beside itself and records every change it was asked for.
FAKE = '''
import json, sys, time
from pathlib import Path
place = Path(__file__).with_name('state.json')
state = json.loads(place.read_text('utf-8'))
words = sys.argv[1:]
if words[0] == 'status':
    if state['backend'] is None:
        sys.exit('failed to connect to local Tailscale service')
    print('Warning: client version differs from the service')
    print(json.dumps({'BackendState': state['backend'], 'AuthURL': '', 'Self': {'DNSName': state['name'] + '.'}, 'CertDomains': [state['name']]}))
elif words == ['serve', 'status', '--json']:
    if state.get('silent'):
        sys.exit('failed to get serve config')
    print(json.dumps(state['serve']))
else:
    state['changes'].append(words)
    port = next(word for word in words if word.startswith('--https=')).split('=')[1]
    if state.get('consent') and words[-1] != 'off':
        place.write_text(json.dumps(state), 'utf-8')
        print('Serve is not enabled on your tailnet.\\nTo enable, visit:\\n\\n         https://login.tailscale.com/f/serve?node=abc\\n', flush=True)
        time.sleep(20)
        sys.exit(1)
    site = f"{state['name']}:{port}"
    if words[-1] == 'off':
        state['serve']['Web'].pop(site)
        state['serve']['TCP'].pop(port)
    else:
        state['serve'].setdefault('TCP', {})[port] = {'HTTPS': True}
        state['serve'].setdefault('Web', {})[site] = {'Handlers': {'/': {'Proxy': words[-1]}}}
    place.write_text(json.dumps(state), 'utf-8')
'''


class FakeTailscale:
    def __init__(self, folder):
        self.folder = folder
        (folder / 'fake.py').write_text(FAKE, encoding='utf-8')
        if sys.platform == 'win32':
            (folder / 'tailscale.cmd').write_text(f'@"{sys.executable}" -B "{folder / "fake.py"}" %*\n', encoding='mbcs')
        else:
            program = folder / 'tailscale'
            program.write_text(f'#!/bin/sh\nexec "{sys.executable}" -B "{folder / "fake.py"}" "$@"\n', encoding='utf-8')
            program.chmod(0o755)
        self.write()

    def write(self, backend='Running', serve=None, **more):
        (self.folder / 'state.json').write_text(json.dumps(dict(backend=backend, name=NAME, serve=serve or {}, changes=[], **more)), encoding='utf-8')

    def read(self):
        return json.loads((self.folder / 'state.json').read_text(encoding='utf-8'))


def proxied(*rows):
    """What `tailscale serve status --json` says for (https port, target) rows."""
    return {'TCP': {str(port): {'HTTPS': True} for port, _ in rows},
            'Web': {f'{NAME}:{port}': {'Handlers': {'/': {'Proxy': target}}} for port, target in rows}}


class PhoneCase(unittest.TestCase):
    def setUp(self):
        super().setUp()
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.tailscale = FakeTailscale(Path(folder.name).resolve())
        for change in (patch.dict(os.environ, {'PATH': folder.name}), patch.object(hub_config, 'PLACES', {})):
            change.start()
            self.addCleanup(change.stop)


class AddressTests(PhoneCase):
    def test_what_is_missing_is_told_apart(self):
        for backend, state in ((None, 'stopped'), ('NeedsLogin', 'signed_out'), ('NeedsMachineAuth', 'approval'),
                               ('Stopped', 'stopped'), ('Starting', 'starting')):
            self.tailscale.write(backend)
            self.assertEqual(phone_state(8765)['state'], state, backend)
        with patch.dict(os.environ, {'PATH': str(HERE / 'static')}):
            self.assertEqual(phone_state(8765), {'state': 'missing'})
            self.assertRaises(PhoneError, phone_addresses, 8765)

    def test_a_free_port_is_proposed_and_nothing_is_changed_by_looking(self):
        self.tailscale.write(serve=proxied((443, 'http://127.0.0.1:3000')))
        found = phone_state(8765)
        self.assertEqual((found['state'], found['address']), ('ready', f'https://{NAME}:8443'))
        self.assertEqual(found['command'], 'tailscale serve --bg --https=8443 http://127.0.0.1:8765')
        self.assertEqual(self.tailscale.read()['changes'], [])

    def test_only_an_address_that_leads_to_this_hub_counts(self):
        self.tailscale.write(serve=proxied((443, 'http://127.0.0.1:87650'), (8443, 'http://192.168.0.2:8765'), (8444, 'http://localhost:8765')))
        self.assertEqual(phone_addresses(8765), [f'https://{NAME}:8444'])


    def test_no_settings_yet_is_not_the_same_as_no_answer(self):
        state = json.loads((self.tailscale.folder / 'state.json').read_text(encoding='utf-8'))
        (self.tailscale.folder / 'state.json').write_text(json.dumps({**state, 'serve': None}), encoding='utf-8')
        self.assertEqual((phone_addresses(8765), phone_state(8765)['address']), ([], f'https://{NAME}'))


class PhonePageTests(PhoneCase, HTTPFixture):
    def setUp(self):
        super().setUp()
        self.here = f'http://127.0.0.1:{self.server.server_port}'
        self.server.hub.keep_phone(None, None)
        self.server.hub.phone_door.known = None

    def turn(self, on, expected=200, **headers):
        return self.request('/api/phone', 'POST', {'on': on}, headers, expected)[0]

    def test_another_device_may_see_the_hub_in_the_named_dashboard_and_in_no_other_page_of_this_pc(self):
        dashboard = 'http://127.0.0.1:4174'
        self.tailscale.write(serve=proxied((8443, self.here), (443, dashboard), (9443, 'http://127.0.0.1:5000')))
        self.turn(True)
        doors = {4174: hub_config.DashboardDoor()}
        with patch.multiple(hub_config.DashboardDoor, TRUST=.3, DENIED=.3), patch.object(self.server.hub.paths, 'embed_origins', [dashboard]), patch.object(self.server.hub, 'dashboard_doors', doors):
            afar = {**AFAR, 'Host': f'{NAME}:8443'}
            frame = {'Sec-Fetch-Site': 'same-site', 'Sec-Fetch-Mode': 'navigate', 'Sec-Fetch-Dest': 'iframe'}
            policy = self.request(APP_PATH, headers={**afar, **frame})[1]['Content-Security-Policy']
            self.assertTrue(policy.endswith(f'frame-ancestors {dashboard} https://{NAME}'), policy)
            policy = self.request(APP_PATH, headers=frame)[1]['Content-Security-Policy']
            self.assertTrue(policy.endswith(f'frame-ancestors {dashboard}'), policy)
            named = proxied((8443, self.here), (443, dashboard))
            # BUG: an address that led to another program by now, or that nobody could look up, counted on for minutes.
            for why, now in (('another program has the address', dict(serve=proxied((8443, self.here), (443, 'http://127.0.0.1:5000')))),
                             ('nobody says where it leads', dict(serve=named, silent=True)),
                             ('it is open to the internet', dict(serve={**named, 'AllowFunnel': {f'{NAME}:443': True}}))):
                with self.subTest(why):
                    self.tailscale.write(serve=named)
                    time.sleep(.35)
                    policy = self.request(APP_PATH, headers={**afar, **frame})[1]['Content-Security-Policy']
                    self.assertTrue(policy.endswith(f'frame-ancestors {dashboard} https://{NAME}'), policy)
                    self.tailscale.write(**now)
                    time.sleep(.35)
                    policy = self.request(APP_PATH, headers={**afar, **frame})[1]['Content-Security-Policy']
                    self.assertTrue(policy.endswith(f'frame-ancestors {dashboard}'), policy)

    def test_turning_on_and_off_touches_only_the_address_it_made(self):
        theirs = proxied((443, 'http://127.0.0.1:3000'))
        self.tailscale.write(serve=theirs)
        self.server.hub.save_taste_settings({'enabled': True})
        on = self.turn(True)
        self.assertEqual((on['state'], on['added'], on['address']), ('on', True, f'https://{NAME}:8443'))
        self.assertEqual(self.turn(True)['added'], True)
        afar = {**AFAR, 'Host': f'{NAME}:8443'}
        self.request('/api/assets', headers=afar)
        self.assertEqual(self.turn(False)['state'], 'ready')
        self.request('/api/assets', headers=afar, expected=403)
        left = self.tailscale.read()
        self.assertEqual(left['serve'], theirs)
        self.assertEqual(left['changes'], [['serve', '--bg', '--https=8443', self.here], ['serve', '--https=8443', '--set-path=/', 'off']])
        self.assertTrue(self.server.hub.taste_settings()['enabled'], 'other settings in the same file stay')

    def test_an_address_someone_else_made_is_used_and_left_alone(self):
        self.tailscale.write(serve=proxied((10000, self.here)))
        afar = {**AFAR, 'Host': f'{NAME}:10000'}
        self.request('/api/assets', headers=afar, expected=403)
        ready = self.request('/api/phone')[0]
        self.assertEqual((ready['state'], ready['address'], ready['command']), ('ready', f'https://{NAME}:10000', None))
        on = self.turn(True)
        self.assertEqual((on['state'], on['added'], on['address']), ('on', False, f'https://{NAME}:10000'))
        self.request('/api/assets', headers=afar)
        self.assertEqual(self.turn(False)['state'], 'ready')
        self.request('/api/assets', headers=afar, expected=403)
        self.assertEqual(self.tailscale.read()['changes'], [])

    def test_a_hub_that_was_never_turned_on_refuses_an_address_left_by_another_project(self):
        self.tailscale.write(serve=proxied((443, self.here)))
        words, headers = self.request(APP_PATH, headers={**AFAR, 'Accept-Language': 'ko-KR,ko;q=0.9'}, expected=403)
        self.assertEqual(headers.get_content_type(), 'text/html')
        self.assertIn('휴대폰에서 쓰기', words.decode('utf-8'))

    def test_only_the_accepted_private_address_from_an_own_device_is_let_in(self):
        self.tailscale.write(serve=proxied((443, self.here), (8443, self.here)))
        self.turn(True)
        self.request('/api/assets', headers=AFAR)
        self.request('/api/assets', headers={**AFAR, 'X-Forwarded-For': 'fd7a:115c:a1e0::5'})
        for headers in ({'Host': NAME}, {**AFAR, 'Host': f'{NAME}:8443'}, {**AFAR, 'Host': '100.64.1.1'}, {'X-Forwarded-For': '100.64.1.2'},
                        {'X-Forwarded-Proto': 'https'}, {**AFAR, 'X-Forwarded-For': '203.0.113.9'}, {**AFAR, 'X-Forwarded-For': '100.64.1.2, 203.0.113.9'},
                        {**AFAR, 'X-Forwarded-For': ''}, {**AFAR, 'Tailscale-Funnel-Request': '?1'}):
            self.request('/api/assets', headers=headers, expected=403)

    def test_a_phone_drafts_and_answers_a_question_but_asks_none(self):
        asked = dict(id='steps', category='A', question='B?', summary='C', recommended='A', options=[dict(key='A', label='D'), dict(key='B', label='E')])
        row, = self.server.hub.ask_questions([asked])['queued']
        self.tailscale.write(serve=proxied((443, self.here)))
        self.turn(True)
        at = dict(asset_id='question:steps', base_requested_at=row['requested_at'], base_updated_at=None)
        draft = dict(project=self.server.hub.identity, asset_id='question:steps', key='phone', seq=1, at=1, requested_at=row['requested_at'], answered_at=None,
                     answer=dict(notes='F'), label='', used={})
        self.assertEqual(len(self.request('/api/review/draft', 'POST', draft, AFAR)[0]['drafts']), 1)
        self.request('/api/review-inbox', 'POST', dict(questions=[{**asked, 'id': 'more'}]), AFAR, expected=403)
        self.post_review(dict(at, picked=['A'], drafts={'phone': 1}), AFAR)
        record = self.request('/api/review?id=question:steps', headers=AFAR)[0]
        self.assertEqual((record['round_state']['state'], 'drafts' in record), ('unsent', False))

    def test_an_address_opened_to_the_internet_is_refused_and_never_offered(self):
        self.tailscale.write(serve=proxied((443, self.here)))
        self.turn(True)
        self.request('/api/assets', headers=AFAR)
        self.tailscale.write(serve={**proxied((443, self.here)), 'AllowFunnel': {f'{NAME}:443': True}})
        self.server.hub.phone_door.known = None  # The few seconds an answer counts have passed.
        self.request('/api/assets', headers=AFAR, expected=403)
        now = self.request('/api/phone')[0]
        self.assertEqual((now['state'], now['address']), ('ready', f'https://{NAME}:8443'))
        self.assertEqual(self.tailscale.read()['changes'], [])

    def test_a_slow_or_silent_tailscale_does_not_interrupt_an_open_phone(self):
        door, asked, go_on = hub_config.PhoneDoor(), Event(), Event()
        key, answers = ('https://pc.example.ts.net', 8765), [['https://pc.example.ts.net']]
        def ask(port):
            if len(answers) > 1:
                asked.set()
                go_on.wait(10)
            answer = answers[-1]
            if answer is None:
                raise PhoneError('no answer')
            return answer
        def age(seconds):
            door.known = (*door.known[:2], door.known[2] - seconds, door.known[3] - seconds)
        def settled():
            for _ in range(200):
                if not door.asking:
                    return
                time.sleep(.01)
            self.fail('the question never ended')
        with patch.object(hub_config, 'phone_addresses', ask):
            self.assertTrue(door.private(*key))
            answers.append(None)
            age(door.FRESH)
            started = time.monotonic()
            self.assertTrue(door.private(*key))
            self.assertTrue(asked.wait(5))
            self.assertTrue(door.private(*key))
            self.assertLess(time.monotonic() - started, 5, 'nobody waits for the question')
            go_on.set()
            settled()
            time.sleep(.05)
            self.assertTrue(door.private(*key), 'one missing answer does not shut the phone out')
            answers.append([])
            age(door.FRESH)
            door.private(*key)
            settled()
            time.sleep(.05)
            self.assertFalse(door.private(*key), 'a clear no does')
            answers.append([key[0]])
            age(2)
            self.assertTrue(door.private(*key))
            answers.append(None)
            age(door.TRUST)
            self.assertFalse(door.private(*key), 'silence does not count forever')

    def test_requests_that_wait_for_a_silent_tailscale_share_one_question(self):
        door, asked, questions = hub_config.PhoneDoor(), Event(), []
        def ask(port):
            questions.append(port)
            asked.set()
            time.sleep(2)
            raise PhoneError('no answer')
        with patch.object(hub_config, 'phone_addresses', ask), patch.object(hub_config.PhoneDoor, 'DENIED', 1.8):
            answers = []
            waiting = [Thread(target=lambda: answers.append(door.private('https://pc.example.ts.net', 8765))) for _ in range(6)]
            for thread in waiting:
                thread.start()
            for thread in waiting:
                thread.join(10)
        self.assertEqual((answers, len(questions)), ([False] * 6, 1))

    def test_no_answer_from_tailscale_keeps_other_devices_out(self):
        self.tailscale.write(serve=proxied((443, self.here)))
        self.turn(True)
        (self.tailscale.folder / 'state.json').write_text('{', encoding='utf-8')
        self.server.hub.phone_door.known = None
        self.request('/api/assets', headers=AFAR, expected=403)
        self.request('/api/assets')

    def test_nothing_is_changed_while_the_list_of_addresses_cannot_be_read(self):
        theirs = proxied((443, 'http://127.0.0.1:3000'))
        self.tailscale.write(serve=theirs, silent=True)
        answer = self.turn(True)
        self.assertEqual((answer['state'], answer['approved']), ('stopped', None))
        self.assertIn('problem', answer)
        self.assertEqual((self.tailscale.read()['serve'], self.tailscale.read()['changes']), (theirs, []))

    def test_an_approval_can_be_taken_back_while_its_address_does_not_work(self):
        served = proxied((443, self.here))
        for gone in ({'backend': None, 'serve': served}, {'backend': 'Stopped', 'serve': served}, {'silent': True, 'serve': served}, {'serve': {}}):
            with self.subTest(gone=gone):
                self.tailscale.write(serve=served)
                self.assertEqual(self.turn(True)['approved'], f'https://{NAME}')
                self.tailscale.write(**gone)
                found = self.request('/api/phone')[0]
                self.assertNotEqual(found['state'], 'on')
                self.assertEqual(found['approved'], f'https://{NAME}')
                self.assertIsNone(self.turn(False)['approved'])
                self.tailscale.write(serve=served)
                self.server.hub.phone_door.known = None
                self.request('/api/assets', headers=AFAR, expected=403)

    def test_projects_that_share_a_settings_file_do_not_share_the_approval(self):
        with TemporaryDirectory() as folder:
            place = Path(folder).resolve()
            config, port = {'state_dir': str(place / 'state')}, 0

            def ask(project, expected, turn=False):
                nonlocal port
                (place / project).mkdir(exist_ok=True)
                self.server = create_server(place / project, port, config)
                port = self.server.server_port
                thread = Thread(target=self.server.serve_forever, kwargs={'poll_interval': .05}, daemon=True)
                thread.start()
                try:
                    if turn:
                        self.tailscale.write(serve=proxied((443, f'http://127.0.0.1:{port}')))
                        self.turn(True)
                    self.request('/api/assets', headers=AFAR, expected=expected)
                finally:
                    self.server.shutdown()
                    thread.join(5)
                    self.server.server_close()
                    del self.server

            ask('one', 200, turn=True)
            ask('two', 403)
            ask('one', 200)
            # An approval from before projects were told apart belongs to nobody.
            saved = place / 'state/settings.json'
            settings = json.loads(saved.read_text(encoding='utf-8'))
            del settings['phone_project']
            saved.write_text(json.dumps(settings), encoding='utf-8')
            ask('one', 403)

    def test_the_owner_is_sent_to_allow_https(self):
        self.tailscale.write(consent=True)
        answer = self.turn(True)
        self.assertEqual((answer['state'], answer['allow']), ('ready', 'https://login.tailscale.com/f/serve?node=abc'))
        self.request('/api/assets', headers={**AFAR, 'Host': f'{NAME}:443'}, expected=403)

    def test_another_device_reviews_and_everything_else_stays_on_the_pc(self):
        self.tailscale.write(serve=proxied((443, self.here)))
        self.turn(True)
        source = (HERE / 'server.py').read_text(encoding='utf-8')
        listed = set(re.findall(r"'(/api/[\w/-]+[\w])'", source))
        self.assertLessEqual(set.union(*FROM_AFAR.values()), listed)
        for method, allowed in FROM_AFAR.items():
            for path in sorted(listed - allowed):
                with self.subTest(method=method, path=path):
                    # An announced body that never comes shows that the answer does not wait for it.
                    answer = self.request(path, method, headers={**AFAR, 'X-Asset-Hub': '1', 'Content-Length': '9'}, expected=403)[0]
                    self.assertEqual(answer['error']['id'], 'only_on_the_hub_pc')
        for path in ('/api/upload', '/api/save-image', '/api/action', '/api/plugins/install', '/api/plugins/enable', '/api/update/install',
                     '/api/phone', '/api/settings/taste', '/api/export-zip', '/api/thumb'):
            self.assertIn(path, listed - FROM_AFAR['POST'])
        fixture(self.root, f'{BETA}/Beta.obj', b'v 0 0 0\n')
        beta = next(asset['id'] for asset in self.request('/api/assets', headers=AFAR)[0]['assets'] if 'Beta' in asset['id'])
        self.assertEqual(self.post_review({'asset_id': beta, 'status': 'hold', 'notes': 'Later.'}, AFAR)[0]['status'], 'hold')
        self.request('/api/collections', 'POST', {'op': 'create', 'name': 'Mine'}, AFAR)
        self.assertIn(b'<html data-afar ', self.request(APP_PATH, headers=AFAR)[0])
        self.assertNotIn(b'data-afar', self.request(APP_PATH)[0])


class IdentityTests(unittest.TestCase):
    def test_a_project_keeps_its_name_and_no_two_share_one(self):
        one, two = Path('/work/one'), Path('/work/two')
        inside, shared = one / 'tools/hub_config.json', Path('/tools/hub_config.json')
        self.assertEqual(project_identity(one, inside), project_identity(one, inside))
        self.assertEqual(len({project_identity(one), project_identity(two), project_identity(one, inside), project_identity(one, shared),
                              project_identity(two, shared), project_identity(one, state_dir=Path('/state'))}), 6)


def noise(width, height):
    """A picture no compression can make small, so a smaller copy is always worth sending."""
    rows = random.Random(7)
    return png((), compressed=zlib.compress(b''.join(b'\0' + rows.randbytes(width * 3) for _ in range(height)), 1), dimensions=(width, height))


class SlowLineTests(PhoneCase, HTTPFixture):
    def test_the_app_has_a_path_of_its_own_and_old_links_still_work(self):
        _, headers = self.request('/?file=a%20b.png', expected=302)
        self.assertEqual(headers['Location'], f'{APP_PATH}?file=a%20b.png')

    def test_someone_who_opens_a_wrong_address_reads_a_page_with_a_way_home(self):
        visit = {'Sec-Fetch-Mode': 'navigate', 'Sec-Fetch-Dest': 'document', 'Accept-Language': 'en-US'}
        for path, status in (('/no-such-page', 404), ('/api/file?path=Missing%3Cb%3E.png', 403)):
            words, headers = self.request(path, headers=visit, expected=status)
            self.assertEqual(headers.get_content_type(), 'text/html')
            self.assertIn(f'href="{APP_PATH}"'.encode(), words)
            self.assertNotIn(b'<b>', words)
        self.assertEqual(self.request('/api/no-such-thing', expected=404)[1].get_content_type(), 'application/json')

    def test_text_is_packed_for_another_device_only(self):
        wants = {'Accept-Encoding': 'gzip'}
        self.tailscale.write(serve=proxied((443, f'http://127.0.0.1:{self.server.server_port}')))
        self.server.hub.phone(self.server.server_port, True)
        plain, headers = self.request('/app.js', headers=wants)
        self.assertIsNone(headers['Content-Encoding'])
        packed, headers = self.request('/app.js', headers={**wants, **AFAR})
        self.assertEqual((headers['Content-Encoding'], gzip.decompress(packed)), ('gzip', plain))
        self.request('/app.js', headers={'If-None-Match': headers['ETag']}, expected=304)

    @unittest.skipUnless(find_spec('PIL'), 'needs Pillow')
    def test_a_picture_can_be_asked_for_smaller(self):
        path = f'{ALPHA}/Renders/Noise.png'
        file = fixture(self.root, path, noise(900, 300))
        small, headers = self.request(f'/api/file/{path}?width=320&v=1')
        self.assertEqual((headers.get_content_type(), headers['Cache-Control']), ('image/jpeg', 'private, max-age=86400'))
        self.assertLess(len(small) * 5, file.stat().st_size)
        self.assertEqual(self.request(f'/api/file/{path}')[0], file.read_bytes())
        # Without a version the browser has to ask again, and a changed picture is never the old one.
        _, headers = self.request(f'/api/file/{path}?width=320')
        self.request(f'/api/file/{path}?width=320', headers={'If-None-Match': headers['ETag']}, expected=304)
        file.write_bytes(noise(800, 400))
        self.assertNotEqual(self.request(f'/api/file/{path}?width=320', headers={'If-None-Match': headers['ETag']})[0], small)
        broken = fixture(self.root, f'{ALPHA}/Renders/Broken.png', b'x' * 70_000)
        self.assertEqual(self.request(f'/api/file/{ALPHA}/Renders/Broken.png?width=320')[0], broken.read_bytes())

    def test_a_picture_being_made_holds_up_nobody_else(self):
        for name in ('Slow', 'Ready'):
            fixture(self.root, f'{ALPHA}/Renders/{name}.png', noise(200, 200))
        slow, ready = (f'/api/file/{ALPHA}/Renders/{name}.png?width=320' for name in ('Slow', 'Ready'))
        started, finish, made = Event(), Event(), []
        def make(path, info, width):
            made.append(path.name)
            if path.name == 'Slow.png':
                started.set()
                finish.wait(20)
            return b'small', 'image/jpeg'
        with patch('server.small_picture', make):
            self.assertEqual(self.request(ready)[0], b'small')
            answers = []
            waiting = [Thread(target=lambda: answers.append(self.request(slow)[0])) for _ in range(3)]
            for thread in waiting:
                thread.start()
            self.assertTrue(started.wait(5))
            try:
                self.assertEqual(self.request(ready)[0], b'small')
            finally:
                finish.set()
            for thread in waiting:
                thread.join(5)
        self.assertEqual((answers, sorted(made)), ([b'small'] * 3, ['Ready.png', 'Slow.png']))

    def test_too_many_open_connections_are_turned_away(self):
        # A connection of an earlier test that ends now would free a place that it never took.
        room = self.server.room
        for _ in range(MAX_REQUESTS):
            self.assertTrue(room.acquire(timeout=30))
        room.release(MAX_REQUESTS)
        with patch.object(self.server, 'room', BoundedSemaphore(2)):
            held = [socket.create_connection(('127.0.0.1', self.server.server_port)) for _ in range(2)]
            for line in held:
                line.sendall(b'GET /api/build HTTP/1.1\r\n')
            with socket.create_connection(('127.0.0.1', self.server.server_port), timeout=5) as extra:
                self.assertEqual(extra.recv(1), b'')
            for line in held:
                line.sendall(b'Host: localhost\r\n\r\n')
                while line.recv(65536):
                    pass
                line.close()
            for _ in held:
                self.assertTrue(self.server.room.acquire(timeout=5))

    def test_a_supervised_hub_without_its_launcher_never_says_it_is_ready(self):
        with TemporaryDirectory() as ipc:
            for stdin in (subprocess.DEVNULL, open(__file__, 'rb')):
                started = subprocess.run([sys.executable, '-B', str(HERE / 'server.py'), '--port', '0', '--repo-root', str(self.root), '--no-browser'],
                                         stdin=stdin, capture_output=True, timeout=20, env={**os.environ, 'ASSETHUB_SUPERVISED': ipc})
                self.assertNotEqual(started.returncode, 0)
                self.assertIn(b'ASSETHUB_SUPERVISED', started.stderr)
                self.assertEqual(os.listdir(ipc), [])
            stdin.close()

    @unittest.skipUnless(find_spec('PIL'), 'needs Pillow')
    def test_the_started_program_answers_after_making_its_first_small_picture(self):
        path = f'{ALPHA}/Renders/Noise.png'
        fixture(self.root, path, noise(900, 300))
        with socket.socket() as free:
            free.bind(('127.0.0.1', 0))
            port = free.getsockname()[1]
        hub = subprocess.Popen([sys.executable, '-B', str(HERE / 'server.py'), '--port', str(port), '--repo-root', str(self.root),
                                '--state-dir', str(self.root / 'started-state'), '--no-browser'], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            address = f'http://127.0.0.1:{port}'
            for _ in range(100):
                try:
                    urlopen(address + APP_PATH, timeout=2).close()
                    break
                except OSError:
                    time.sleep(0.1)
            with urlopen(f'{address}/api/file/{path}?width=320', timeout=10) as answer:
                self.assertEqual(answer.headers.get_content_type(), 'image/jpeg')
            urlopen(address + APP_PATH, timeout=5).close()
        finally:
            hub.stdin.close()
            hub.terminate()
            hub.wait(10)

    def test_the_worker_keeps_nothing_and_knows_every_language(self):
        worker = self.request('/sw.js')[0].decode('utf-8')
        self.assertNotIn('caches.', worker)
        self.assertNotIn('__WORDS__', worker)
        for lang in LOCALES:
            words = json.loads((HERE / f'static/locales/{lang}.json').read_text(encoding='utf-8'))
            self.assertIn(words['offline_title'], worker)


class Relay(socketserver.BaseRequestHandler):
    """What Tailscale does with a request from the owner's phone: it says for whom it asks and passes everything on."""

    def handle(self):
        head = b''
        while b'\r\n\r\n' not in head:
            part = self.request.recv(65536)
            if not part:
                return
            head += part
        line, rest = head.split(b'\r\n', 1)
        with socket.create_connection(('127.0.0.1', self.server.port)) as hub:
            hub.sendall(line + b'\r\nX-Forwarded-For: 100.64.1.2\r\nX-Forwarded-Proto: https\r\n' + rest)
            Thread(target=self.carry, args=(self.request, hub), daemon=True).start()
            self.carry(hub, self.request)

    @staticmethod
    def carry(source, target):
        try:
            while part := source.recv(65536):
                target.sendall(part)
            target.shutdown(socket.SHUT_WR)
        except OSError:
            pass


class RelayServer(socketserver.ThreadingTCPServer):
    daemon_threads = True
    request_queue_size = 128


PHONE = dict(viewport={'width': 411, 'height': 891}, device_scale_factor=2, is_mobile=True, has_touch=True)
SIZES = {'phone': (411, 891), 'phone on its side': (891, 411), 'tablet': (820, 1180), 'tablet on its side': (1180, 820)}
# Anything a finger is meant to hit and can see.
TARGETS = '''() => [...document.querySelectorAll('button,select,summary,input,textarea,a[href]')].filter(node => {
  const box = node.getBoundingClientRect();
  if (!box.width || !box.height || !node.checkVisibility({visibilityProperty: true}) || node.matches('input') && node.closest('label')) return false;
  const hit = document.elementFromPoint(Math.min(innerWidth - 1, Math.max(0, box.x + box.width / 2)), Math.min(innerHeight - 1, Math.max(0, box.y + box.height / 2)));
  return hit && (node.contains(hit) || hit.contains(node)) && (box.height < 43.5 || box.width < 43.5);
}).map(node => `${node.id || node.className || node.tagName} "${node.textContent.trim().slice(0, 20)}" ${Math.round(node.getBoundingClientRect().width)}x${Math.round(node.getBoundingClientRect().height)}`)'''
# Cards of unlike height, and controls or words that lie on each other.
CARDS = '''() => {
  const problems = [], grid = document.querySelector('#grid');
  const heights = new Set();
  for (const tile of grid.querySelectorAll('.file-tile')) {
    tile.scrollIntoView({block: 'center'});
    heights.add(Math.round(tile.offsetHeight));
    const shown = [...tile.querySelectorAll('strong span,.tile-meta>*,.round-badge,.tile-review,.file-badge,.latest-badge,.tile-parent,.tile-play,.tile-menu,.batch-checkbox')]
      .filter(node => node.checkVisibility() && node.getBoundingClientRect().width);
    const boxes = shown.map(node => {
      if (node.matches('button,input,.file-badge,.latest-badge')) return node.getBoundingClientRect();
      const range = document.createRange(); range.selectNodeContents(node);
      const words = range.getBoundingClientRect(), box = (node.closest('strong') ?? node).getBoundingClientRect();
      return new DOMRect(words.x, words.y, Math.min(words.right, box.right, node.getBoundingClientRect().right) - words.x, words.height);
    });
    const outer = tile.getBoundingClientRect();
    boxes.forEach((a, i) => {
      if (a.right > outer.right + 1 || a.bottom > outer.bottom + 1 || a.left < outer.left - 1) problems.push(`${tile.dataset.entry}: ${shown[i].className || shown[i].textContent} leaves the card`);
      boxes.slice(i + 1).forEach((b, j) => {
        const wide = Math.min(a.right, b.right) - Math.max(a.left, b.left), high = Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top);
        if (wide > 1.5 && high > 2.5) problems.push(`${tile.dataset.entry}: ${shown[i].className || shown[i].textContent} on ${shown[i + j + 1].className || shown[i + j + 1].textContent}`);
      });
    });
    const end = tile.querySelector('strong span:last-child');
    if (end && end.scrollWidth > end.clientWidth + 1) problems.push(`${tile.dataset.entry}: the end of the name is cut`);
  }
  if (heights.size !== 1) problems.push(`heights ${[...heights]}`);
  return problems;
}'''
# What floats over the stage and meets its neighbour or the edge, and controls wider than what holds them.
STAGE = '''() => {
  const problems = [], shown = node => node.checkVisibility() && node.getBoundingClientRect().width > 0;
  const name = node => node.className || node.tagName, part = document.querySelector('.stage-frame') ?? document.querySelector('#stage-viewport').parentElement;
  const stage = document.querySelector('#stage-viewport').getBoundingClientRect();
  const laid = [...document.querySelectorAll('.stage-overlay>:not(.stage-notes),.stage-notes>*,.sound-facts>*')].filter(shown);
  laid.forEach((node, i) => {
    const a = node.getBoundingClientRect();
    if (a.left < stage.left - 1 || a.right > stage.right + 1 || a.top < stage.top - 1 || a.bottom > stage.bottom + 1) problems.push(`${name(node)} leaves the stage`);
    for (const other of laid.slice(i + 1)) {
      const b = other.getBoundingClientRect();
      if (Math.min(a.right, b.right) - Math.max(a.left, b.left) > 1 && Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top) > 1) problems.push(`${name(node)} on ${name(other)}`);
    }
  });
  for (const node of part.querySelectorAll('button,select,summary,input,output,label')) {
    if (!shown(node) || node.matches('.axis-tip')) continue;
    const box = node.getBoundingClientRect();
    for (let host = node.parentElement; host !== part; host = host.parentElement) {
      if (/auto|scroll/.test(getComputedStyle(host).overflowX) && !host.matches('.viewer-popover-body')) break;
      const outer = host.getBoundingClientRect();
      if (host.matches('.clip-group,.viewer-row,.viewer-setting,.viewer-popover-body') && outer.width && (box.right > outer.right + 1 || box.left < outer.left - 1)) {
        problems.push(`${name(node)} "${node.textContent.slice(0, 20)}" is wider than ${name(host)}`); break;
      }
      if (getComputedStyle(host).position === 'absolute') break;
    }
  }
  return problems;
}'''
LONG = 'Signal_Tower_Rooftop_Beacon_Idle_Breathing_Loop_Variation_Final'


def moving_model(clip):
    """One triangle that a clip of this name moves, and a second clip."""
    data = struct.pack('<9f', -.5, 0, 0, .5, 0, 0, 0, 1.6, 0) + struct.pack('<2f', 0, 1) + struct.pack('<6f', 0, 0, 0, .4, 0, 0) + struct.pack('<6f', 0, 0, 1, 0, 0, 1)
    return {
        'asset': {'version': '2.0'}, 'scene': 0, 'scenes': [{'nodes': [0]}], 'nodes': [{'mesh': 0}],
        'meshes': [{'primitives': [{'attributes': {'POSITION': 0, 'TEXCOORD_0': 3}}]}],
        'buffers': [{'byteLength': len(data), 'uri': 'data:application/octet-stream;base64,' + b64encode(data).decode()}],
        'bufferViews': [{'buffer': 0, 'byteOffset': start, 'byteLength': size} for start, size in ((0, 36), (36, 8), (44, 24), (68, 24))],
        'accessors': [{'componentType': 5126, 'count': 3, 'bufferView': 0, 'type': 'VEC3', 'min': [-.5, 0, 0], 'max': [.5, 1.6, 0]},
                      {'componentType': 5126, 'count': 2, 'bufferView': 1, 'type': 'SCALAR'},
                      {'componentType': 5126, 'count': 2, 'bufferView': 2, 'type': 'VEC3'},
                      {'componentType': 5126, 'count': 3, 'bufferView': 3, 'type': 'VEC2'}],
        'animations': [{'name': name, 'samplers': [{'input': 1, 'output': 2}],
                        'channels': [{'sampler': 0, 'target': {'node': 0, 'path': 'translation'}}]} for name in (clip, 'Rest')]}


def tone():
    samples = struct.pack('<h', 4000) * 8000
    return b'RIFF' + struct.pack('<I', 36 + len(samples)) + b'WAVEfmt ' + struct.pack('<IHHIIHH', 16, 1, 1, 8000, 16000, 2, 16) + b'data' + struct.pack('<I', len(samples)) + samples


SIDEWAYS = '''() => [document.scrollingElement, ...document.querySelectorAll('#inspector,#review-inbox,#library,dialog[open]')]
  .filter(node => node.scrollWidth > node.clientWidth + 1).map(node => `${node.id || node.tagName} ${node.scrollWidth} > ${node.clientWidth}`)'''


@unittest.skipUnless(os.environ.get('ASSETHUB_BROWSER_TESTS') == '1', 'Set ASSETHUB_BROWSER_TESTS=1 with Playwright and Edge')
class TouchTests(PhoneCase, HTTPFixture):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        for index in range(1, 4):
            fixture(cls.root, f'{ALPHA}/Renders/Lantern_with_a_very_long_file_name_{index}.png', noise(1600 + index, 500))
        fixture(cls.root, f'{BETA}/Renders/Door.png', png((90, 60, 40), dimensions=(64, 64)))
        cls.relay = RelayServer(('127.0.0.1', 0), Relay)
        cls.relay.port = cls.server.server_port
        cls.addClassCleanup(cls.relay.server_close)
        Thread(target=cls.relay.serve_forever, kwargs={'poll_interval': .05}, daemon=True).start()
        cls.addClassCleanup(cls.relay.shutdown)
        headless_edge(cls, args=[
            f'--unsafely-treat-insecure-origin-as-secure=http://{NAME}', f'--host-resolver-rules=MAP {NAME} 127.0.0.1:{cls.relay.server_address[1]}'])

    def setUp(self):
        super().setUp()
        hub = self.server.hub
        self.tailscale.write(serve=proxied((443, f'http://127.0.0.1:{self.server.server_port}')))
        hub.phone(self.server.server_port, True)
        self.clear_reviews()
        assets = {asset.folder_ref: asset.id for asset in hub.catalog().assets.values()}
        self.lantern, self.door = assets[ALPHA], assets[BETA]
        hub.request_reviews([
            {'asset_id': self.lantern, 'summary': 'Two shapes for the lantern.', 'question': 'Which one?',
             'files': [{'path': f'{ALPHA}/Renders/Lantern_with_a_very_long_file_name_{index}.png', 'caption': caption,
                        'description': f'The whole story of shape {index}.'}
                       for index, caption in ((1, 'Shape 1'), (2, 'Shape 2 가나다라 마바사 아자차카 타'))],
             'options': [{'key': 'a', 'label': 'The light one'}, {'key': 'b', 'label': 'The heavy one'}]},
            {'asset_id': self.door, 'summary': 'A door.', 'files': [{'path': f'{BETA}/Renders/Door.png', 'caption': 'Door'}]}])

    def open(self, address=APP_PATH, size='phone', **device):
        """The page as another device sees it: by its private name."""
        width, height = SIZES[size]
        context = self.browser.new_context(**{**PHONE, 'viewport': {'width': width, 'height': height}, **device}, locale='en-US')
        self.addCleanup(context.close)
        page = context.new_page()
        page.set_default_timeout(15_000)
        self.problems = []
        page.on('pageerror', lambda error: self.problems.append(error.stack))
        page.goto(f'http://{NAME}{address}')
        page.wait_for_selector('#pending:enabled', state='attached')
        return page

    def fits(self, page, where):
        page.wait_for_timeout(250)
        self.assertEqual(page.evaluate(SIDEWAYS), [], where)
        self.assertEqual(page.evaluate(TARGETS), [], where)

    def until(self, page, condition):
        """Playwright's own wait needs eval, which the page's security policy forbids."""
        end = time.monotonic() + 15
        while not page.evaluate(condition):
            self.assertLess(time.monotonic(), end, condition)
            page.wait_for_timeout(50)

    def swipe(self, page, *paths):
        """Fingers that move together, each from one point to another."""
        tools = page.context.new_cdp_session(page)
        for step in range(7):
            kind = 'touchMove' if step else 'touchStart'
            tools.send('Input.dispatchTouchEvent', {'type': kind, 'touchPoints': [
                {'id': finger, 'x': a + (c - a) * step / 6, 'y': b + (d - b) * step / 6} for finger, ((a, b), (c, d)) in enumerate(paths)]})
            page.wait_for_timeout(16)
        tools.send('Input.dispatchTouchEvent', {'type': 'touchEnd', 'touchPoints': []})

    def test_every_screen_fits_and_can_be_tapped(self):
        for size in SIZES:
            page = self.open(size=size)
            page.locator('.queue-open').first.wait_for()
            self.fits(page, f'{size}: requests')
            page.locator('.queue-open', has_text='Which one?').tap()
            page.locator('.review-submit').wait_for()
            self.fits(page, f'{size}: one request')
            page.go_back()
            page.locator('#touch-nav [data-screen=folders]').tap()
            self.fits(page, f'{size}: folders')
            page.goto(f'http://{NAME}{APP_PATH}?folder={ALPHA}/Renders')
            page.locator('.tile-open').first.wait_for()
            self.fits(page, f'{size}: files')
            page.locator('#filter-button').tap()
            self.fits(page, f'{size}: filters')
            page.go_back()
            page.locator('#hub-settings').tap()
            self.fits(page, f'{size}: settings')
            page.context.close()
        self.assertEqual(self.problems, [])

    def test_a_review_is_answered_with_a_thumb(self):
        page = self.open()
        page.locator('.queue-open', has_text='Which one?').tap()
        picture = page.locator('#stage-surface img')
        self.until(page, "document.querySelector('#stage-surface img')?.naturalWidth > 0")
        self.assertIn('width=1440', picture.get_attribute('src'))
        note = page.locator('#stage-picture-note')
        self.until(page, "document.querySelector('#stage-picture-note p').textContent === 'The whole story of shape 1.'")
        box = page.locator('#stage-viewport').bounding_box()
        x, y = box['x'] + box['width'] / 2, box['y'] + box['height'] / 2
        self.swipe(page, ((x + 100, y), (x - 100, y)))
        self.until(page, "document.querySelector('.request-picture[aria-pressed=true]').textContent.includes('Shape 2')")
        self.assertEqual(note.inner_text().split(), 'Image 2 / 2 The whole story of shape 2.'.split())
        self.assertEqual(page.locator('.review-strip .request-picture>span:last-child').evaluate_all('''nodes => nodes.filter(node =>
          node.scrollWidth > node.clientWidth || node.scrollHeight > node.clientHeight).map(node => node.textContent)'''), [])
        self.until(page, '''(() => { const card = document.querySelector('.request-picture[aria-pressed=true]'), row = card.parentElement;
          return card.getBoundingClientRect().left >= row.getBoundingClientRect().left - 1
            && card.getBoundingClientRect().right <= row.getBoundingClientRect().right + 1; })()''')
        self.until(page, "document.querySelector('#stage-surface img')?.naturalWidth > 0")
        before = picture.bounding_box()['width']
        self.swipe(page, ((x - 30, y), (x - 110, y)), ((x + 30, y), (x + 110, y)))
        self.assertGreater(picture.bounding_box()['width'], before * 2)
        self.until(page, "!document.querySelector('#stage-surface img').src.includes('width=')")
        page.locator('.review-choice-options label', has_text='The heavy one').tap()
        page.locator('#review-panel button[data-status=approved]').tap()
        page.locator('.review-save-row button').first.tap()
        self.until(page, "!document.querySelector('#review-next').hidden")
        saved = json.loads((self.root / STORE).read_text(encoding='utf-8'))[self.lantern]
        self.assertEqual((saved['status'], saved['choice']['picked']), ('approved', ['b']))
        self.assertEqual(self.problems, [])

    def test_one_finger_moves_a_large_picture_after_a_pinch_that_ended_beside_it(self):
        page = self.open(size='tablet on its side')
        page.locator('.queue-open', has_text='Which one?').tap()
        self.until(page, "document.querySelector('#stage-surface img')?.naturalWidth > 0")
        page.locator('#stage-overlay [data-action=large]').tap()
        page.locator('#image-studio').wait_for()
        self.until(page, "document.querySelector('#studio-base').naturalWidth > 0")
        box, tools = page.locator('#studio-viewport').bounding_box(), page.context.new_cdp_session(page)
        x, y = box['x'] + box['width'] / 2, box['y'] + box['height'] / 2

        def touch(kind, *fingers):
            tools.send('Input.dispatchTouchEvent', {'type': kind, 'touchPoints': [{'id': finger, 'x': a, 'y': b} for finger, a, b in fingers]})
            page.wait_for_timeout(30)

        touch('touchStart', (0, x - 40, y))
        touch('touchStart', (0, x - 40, y), (1, x + 40, y))
        touch('touchMove', (0, x - 40, box['y'] - 20), (1, x + 80, y))
        touch('touchEnd', (1, x + 80, y))
        touch('touchEnd')
        sheet = page.locator('#studio-sheet')
        before = sheet.bounding_box()
        self.swipe(page, ((x, y), (x + 60, y + 30)))
        after = sheet.bounding_box()
        self.assertAlmostEqual(after['width'], before['width'], delta=.5)
        self.assertAlmostEqual(after['x'] - before['x'], 60, delta=1)
        self.assertEqual(self.problems, [])

    def test_the_save_button_stays_above_the_keyboard(self):
        page = self.open()
        page.locator('.queue-open', has_text='Which one?').tap()
        page.locator('.review-note-add').tap()
        note = page.locator('#review-panel .review-text textarea')
        page.evaluate("""() => {
          Object.defineProperty(visualViewport, 'height', {get: () => innerHeight - 336, configurable: true});
          visualViewport.dispatchEvent(new Event('resize'));
        }""")
        page.wait_for_timeout(400)
        save = page.locator('.review-save-row button').first.bounding_box()
        self.assertLessEqual(save['y'] + save['height'], 891 - 336)
        text = note.bounding_box()
        self.assertTrue(0 <= text['y'] and text['y'] + text['height'] <= save['y'] + 1, (text, save))
        self.assertGreaterEqual(note.evaluate('node => parseFloat(getComputedStyle(node).fontSize)'), 16, 'iPhones zoom in on smaller text')

    def test_the_bar_is_only_away_while_the_keyboard_is_up(self):
        page = self.open()
        page.evaluate('''() => {
          window.covered = 0;
          Object.defineProperty(visualViewport, 'height', {get: () => innerHeight - window.covered, configurable: true});
        }''')
        cover = lambda height, event='resize': page.evaluate(
            '([height, event]) => { window.covered = height; (event === "resize" ? visualViewport : window).dispatchEvent(new Event(event)); }', [height, event])
        there = lambda: self.until(page, '''(() => { const bar = document.querySelector('#touch-nav').getBoundingClientRect();
          return bar.height > 0 && Math.abs(bar.bottom - innerHeight) < 1; })()''')
        away = lambda: self.until(page, "document.querySelector('#touch-nav').offsetHeight === 0")
        page.locator('#touch-nav [data-screen=files]').tap()
        cover(336)
        page.wait_for_timeout(100)
        there()
        page.locator('#search').focus()
        away()
        cover(0)  # Android's Back closes the keyboard and the field keeps the focus.
        there()
        cover(336)
        away()
        page.locator('#search').blur()
        there()
        page.locator('#search').focus()
        away()
        cover(0, 'pageshow')
        there()

    def test_back_closes_what_is_open_before_it_leaves_a_screen(self):
        page = self.open()
        screen = lambda: page.evaluate("[document.documentElement.dataset.screen, 'detail' in document.documentElement.dataset]")
        page.locator('.queue-open', has_text='Which one?').tap()
        page.locator('.review-submit').wait_for()
        page.locator('.overlay-buttons button').first.tap()
        self.until(page, "document.querySelector('#workspace').dataset.big !== undefined")
        page.go_back()
        self.until(page, "document.querySelector('#workspace').dataset.big === undefined")
        self.assertEqual(screen(), ['review', True])
        page.go_back()
        self.until(page, "!('detail' in document.documentElement.dataset)")
        self.assertEqual(screen(), ['review', False])
        page.locator('#touch-nav [data-screen=files]').tap()
        page.locator('#hub-settings').tap()
        self.until(page, "document.querySelector('#settings-menu').matches(':popover-open')")
        page.go_back()
        self.until(page, "!document.querySelector('#settings-menu').matches(':popover-open')")
        self.assertEqual(screen(), ['files', False])
        page.go_back()
        self.until(page, "document.documentElement.dataset.screen === 'review'")
        self.assertEqual(self.problems, [])

    def test_an_unsaved_note_survives_the_system_closing_the_app(self):
        page = self.open()
        page.locator('.queue-open', has_text='Which one?').tap()
        page.locator('.review-note-add').tap()
        page.locator('#review-panel .review-text textarea').fill('Smaller handle, please.')
        page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
        again = page.context.new_page()
        page.close()
        again.goto(f'http://{NAME}{APP_PATH}')
        again.locator('.queue-open', has_text='Which one?').tap()
        self.until(again, "document.querySelector('#review-panel .review-text textarea')?.value === 'Smaller handle, please.'")

    def test_a_question_fits_every_size_and_its_draft_survives_the_system_closing_the_app(self):
        self.server.hub.ask_questions([{
            'id': f'lid-{index}', 'category': 'Sound', 'question': f'Open the lid by hand ({index})?', 'summary': 'The turntable has a lid.',
            'options': [{'key': 'a', 'label': 'By hand', 'good': 'Feels like the real one', 'bad': 'One more step'}, {'key': 'b', 'label': 'No lid'}],
            'recommended': 'a', 'cases': [{'game': 'Some game', 'does': 'Opens it', 'fails': 'Takes long', 'url': 'https://example.com/x'}]}
            for index in (1, 2)], requester_id='21', group_title='Turntable')
        self.server.hub.ask_questions([{'id': 'alone', 'category': 'Sound', 'question': 'Any sound?', 'summary': 'None yet.',
                                        'options': [{'key': 'a', 'label': 'Yes'}, {'key': 'b', 'label': 'No'}], 'recommended': 'a'}], requester_id='21')
        asked = f'{APP_PATH}?of=questions'
        for size in SIZES:
            with self.subTest(size=size):
                page = self.open(asked, size)
                page.locator('.queue-open', has_text='Turntable').tap()
                page.locator('.question-row[open] .question-fold summary').first.tap()
                self.fits(page, size)
                self.assertTrue(page.locator('.question-row[open]').get_by_role('radio', name='By hand').is_checked())
                page = self.open(asked, size)
                page.locator('.queue-open', has_text='Any sound?').tap()
                page.locator('.question-title', has_text='Any sound?').wait_for()
                self.fits(page, f'{size}, one question')
                self.assertEqual(self.problems, [])
        # The dashboard only changes the address of a page it already shows.
        page = self.open(asked)
        page.locator('.queue-open', has_text='Any sound?').wait_for()
        page.evaluate("location.hash = '#inbox=question%3Aalone'")
        page.locator('.question-title', has_text='Any sound?').wait_for()
        # A sent one is named by its category at the top, like one that waits.
        hub, alone = self.server.hub, 'question:alone'
        hub.save_review({'project': hub.identity, 'asset_id': alone, 'picked': ['b'], 'base_requested_at': hub.reviews()[alone]['review_request']['requested_at'], 'base_updated_at': None})
        hub.ai_send({'review_versions': {alone: self.get('/api/review', id=alone)['round_state']['guard']}, 'mark_sent': True})
        page = self.open(asked)
        page.locator('#ai-tab-delivery').tap()
        page.locator('#pending-cards .queue-open', has_text='Any sound?').tap()
        page.locator('.sent-answer-head strong', has_text='Any sound?').wait_for()
        self.assertEqual((page.locator('#touch-title').inner_text(), self.problems), ('Sound', []))
        page = self.open(asked)
        page.locator('.queue-open', has_text='Turntable').tap()
        page.locator('.question-row[open]').get_by_role('button', name='Save answer').tap()
        page.locator('.question-row[open]', has_text='(2)').get_by_role('textbox').fill('Only with two hands.')
        again = page.context.new_page()
        page.close()
        again.goto(f'http://{NAME}{asked}')
        again.locator('.queue-open', has_text='Turntable').tap()
        self.until(again, "document.querySelector('.question-row[open] textarea')?.value === 'Only with two hands.'")

    def test_the_app_can_be_installed_and_says_so_when_the_pc_is_off(self):
        page = self.open()
        page.evaluate('navigator.serviceWorker.ready.then(() => true)')
        page.reload()
        tools = page.context.new_cdp_session(page)
        # A private window is the only complaint a test browser may have.
        self.assertEqual([error['errorId'] for error in tools.send('Page.getInstallabilityErrors')['installabilityErrors'] if error['errorId'] != 'in-incognito'], [])
        manifest = tools.send('Page.getAppManifest')
        self.assertEqual((manifest['errors'], json.loads(manifest['data'])['id']), ([], APP_PATH))
        words = json.loads((HERE / 'static/locales/en.json').read_text(encoding='utf-8'))
        page.context.route('**/*', lambda route: route.abort())
        page.reload()
        page.get_by_text(words['offline_title']).wait_for()

    def test_a_link_from_the_other_hub_or_another_site_opens_the_installed_app(self):
        page = self.open()
        page.evaluate('navigator.serviceWorker.ready.then(() => true)')
        page.reload()
        self.until(page, 'Boolean(navigator.serviceWorker.controller)')
        for other in (f'http://{NAME}:4174/', 'http://another-site.example/'):
            page.route(other, lambda route: route.fulfill(content_type='text/html', body=f'<a href="http://{NAME}{APP_PATH}">Assets</a>'))
            page.goto(other)
            page.get_by_text('Assets').tap()
            page.wait_for_selector('#pending:enabled', state='attached')
        self.assertEqual(self.problems, [])

    def test_the_address_is_also_a_code_for_the_camera(self):
        try:
            import cv2
            import numpy
        except ImportError:
            self.skipTest('needs OpenCV to read the code')
        page = self.open()
        for text in (f'https://{NAME}:8443{APP_PATH}', 'a', 'x' * 60, 'x' * 130, 'x' * 200):
            page.evaluate("text => import('/qr.js').then(qr => { const code = qr.qrPicture(text, ''); code.id = 'code'; code.setAttribute('style', 'position:fixed;inset:0;width:400px;height:400px;z-index:99'); document.querySelector('#code')?.remove(); document.body.append(code); })", text)
            picture = cv2.imdecode(numpy.frombuffer(page.locator('#code').screenshot(), 'uint8'), cv2.IMREAD_GRAYSCALE)
            self.assertEqual(cv2.QRCodeDetector().detectAndDecode(picture)[0], text)

    def test_cards_are_one_height_and_no_control_covers_words(self):
        folder = f'{ALPHA}/Kinds'
        for name in ('R4_Na.wav', 'R4_Ga_Short.wav', 'Alt_Motor_Demo.wav', 'NameWithoutAnyPlaceToBreakIt_AtAll.wav'):
            fixture(self.root, f'{folder}/{name}', b'RIFF')
        for name in ('Door.png', '아주_긴_한국어_파일_이름이_붙은_그림_완성본.png', '아주긴한국어파일이름이붙은그림완성본.png'):
            fixture(self.root, f'{folder}/{name}', png((90, 60, 40), dimensions=(64, 64)))
        fixture(self.root, f'{folder}/SM_Lamp_With_A_Long_Name.obj', b'v 0 0 0\n')
        fixture(self.root, f'{folder}/Inside/A.png', png((90, 60, 40)))
        fixture(self.root, f'{folder}/Another_Folder_With_A_Long_Name/B.png', png((90, 60, 40)))
        self.addCleanup(shutil.rmtree, self.root / folder)
        self.server.hub.catalog(fresh=True)
        self.server.hub.request_reviews([{'asset_id': self.lantern, 'summary': 'Sounds.', 'files': [
            {'path': f'{folder}/{name}', 'caption': name[:24]} for name in ('SM_Lamp_With_A_Long_Name.obj', 'Door.png')]}])
        # The narrow one is what a larger system font leaves of a phone.
        for width, height, language in ((280, 700, 'ko'), (360, 780, 'ko'), (390, 844, 'ja'), (412, 891, 'en&theme=christmas'), (820, 1180, 'ko')):
            for view in ('grid', 'list'):
                for place in (f'folder={folder}', 'view=recent'):
                    with self.subTest(width=width, view=view, place=place):
                        page = self.open(f'{APP_PATH}?{place}&lang={language}', viewport={'width': width, 'height': height})
                        page.locator(f'#view-modes [data-view={view}]').tap()
                        page.locator('.tile-play').first.wait_for()
                        self.assertEqual(page.evaluate(CARDS), [])
                        page.context.close()

    def long_names(self):
        """One file of every kind with a name no phone has room for."""
        folder = f'{ALPHA}/Long'
        line = {'type': 'ribbon', 'material': 0, 'facing': 'camera', 'counts': [2, 2], 'constants': {'size': [.1]},
                'tracks': {'position': {'type': 'f32', 'size': 3, 'offset': 60}}}
        fixture(self.root, f'{folder}/{LONG}.gltf', moving_model(LONG))
        fixture(self.root, f'{folder}/{LONG}.fxrec', effect_recording(loop=True, emitters=[{'name': f'NE_{LONG}_{i}', 'renderers': [line]} for i in range(2)]))
        fixture(self.root, f'{folder}/{LONG}_8x8.png', noise(512, 512))
        for i in (1, 2):
            fixture(self.root, f'{folder}/{LONG}_{i}.wav', tone())
            fixture(self.root, f'{folder}/{LONG}_{i}.png', noise(400, 300))
        self.addCleanup(shutil.rmtree, self.root / folder)
        self.server.hub.catalog(fresh=True)
        return folder

    def test_nothing_on_the_stage_overlaps_or_outgrows_its_bar(self):
        folder = self.long_names()
        # The narrow one is what a larger system font leaves of a phone.
        for width, height, language in ((300, 650, 'ko'), (360, 780, 'ko'), (390, 844, 'en'), (412, 891, 'ko'), (820, 1180, 'en')):
            page = self.open(viewport={'width': width, 'height': height})
            for name, ready, menu in ((f'{LONG}.gltf', '.clip-group', None), (f'{LONG}.fxrec', '.clip-group', '.emitter-detail'),
                                      (f'{LONG}_8x8.png', '.flipbook-bar', '.flipbook-bar .viewer-popover'), (f'{LONG}_1.wav', '.sound-facts:visible', None)):
                with self.subTest(width=width, language=language, name=name):
                    page.goto(f'http://{NAME}{APP_PATH}?' + urlencode({'folder': folder, 'file': f'{folder}/{name}', 'lang': language}))
                    page.locator(ready).wait_for()
                    page.wait_for_timeout(200)
                    self.assertEqual(page.evaluate(STAGE), [])
                    if name.endswith('.gltf'):
                        page.locator('.stage-tools [data-value="UV Checker"]').tap()
                        page.locator('.uv-view[data-ready]').wait_for()
                        page.wait_for_timeout(300)
                        self.assertEqual(page.evaluate(STAGE), [], 'beside the UV layout')
                    if menu:
                        page.locator(f'{menu}>summary').tap()
                        self.assertEqual([problem for problem in page.evaluate(STAGE) if 'wider' in problem], [])
                        box, stage = page.locator(f'{menu}>.viewer-popover-body').bounding_box(), page.locator('#stage-viewport').bounding_box()
                        self.assertGreaterEqual(box['x'], 0)
                        self.assertLessEqual(box['x'] + box['width'], width)
                        if name.endswith('.png'):
                            self.assertGreaterEqual(box['y'], stage['y'])
            page.context.close()
        self.assertEqual(self.problems, [])

    def test_a_long_name_is_read_with_a_sideways_drag(self):
        folder = self.long_names()
        page = self.open(viewport={'width': 360, 'height': 780})

        def go(file=''):
            page.goto(f'http://{NAME}{APP_PATH}?' + urlencode({'folder': folder, **({'file': f'{folder}/{file}'} if file else {})}))

        def read(selector):
            """Drags the name to its end. What is open, and where the page stands, stay as they were."""
            place = page.locator(selector).first
            place.wait_for()
            page.wait_for_timeout(300)
            state = '''() => [location.href, history.length, document.documentElement.hasAttribute('data-detail'),
              document.querySelector('dialog[open]')?.id, document.querySelector('#touch-title').textContent, scrollY, document.querySelector('#inspector').scrollTop, window.taps].join()'''
            page.evaluate("() => { window.taps = 0; addEventListener('click', () => window.taps++, true); }")
            before, picked = page.evaluate(state), "node => node.querySelector('select')?.value"
            chosen = place.evaluate(picked)
            place.scroll_into_view_if_needed()
            place.evaluate('node => node.scrollLeft = 0')
            self.assertGreater(place.evaluate('node => node.scrollWidth - node.clientWidth'), 20, selector)
            fade = "node => ['--more-before', '--more-after'].map(side => parseFloat(getComputedStyle(node).getPropertyValue(side)) > 0)"
            page.wait_for_timeout(50)
            self.assertEqual(place.evaluate(fade), [False, True], selector)
            box = place.bounding_box()
            y = box['y'] + min(9, box['height'] / 2)
            for _ in range(20):
                self.swipe(page, ((box['x'] + box['width'] * .85, y), (box['x'] + box['width'] * .15, y)))
                page.wait_for_timeout(120)
                if place.evaluate('node => node.scrollLeft + node.clientWidth >= node.scrollWidth - 1'):
                    break
            else:
                self.fail(f'{selector}: the end of the name is never shown')
            page.wait_for_timeout(100)
            self.assertEqual(place.evaluate(fade), [True, False], selector)
            self.assertEqual((page.evaluate(state), place.evaluate(picked)), (before, chosen), selector)
            if chosen is not None:
                reach = "node => node.querySelector('select').getBoundingClientRect().right - node.getBoundingClientRect().right"
                self.assertGreaterEqual(place.evaluate(reach), -1, f'{selector}: the list ends before its name does')

        go()
        page.locator('.tile-open').first.wait_for()
        read('.breadcrumb')
        for view, name in (('grid', '.tile-lines strong'), ('list', '.tile-lines strong>span:first-child')):
            page.locator(f'#view-modes [data-view={view}]').tap()
            read(name)
        page.locator('.tile-lines strong').first.tap()
        self.until(page, "document.documentElement.hasAttribute('data-detail')")
        read('#touch-title')
        go(f'{LONG}.gltf')
        read('.clip-group .long-choice>span')
        self.assertEqual(page.locator('.meta-field', has_text=re.compile('clips', re.I)).locator('dd').inner_text(), '2')
        clip = page.locator('.clip-group select')
        clip.tap()
        self.assertEqual(page.evaluate('window.taps'), 1)
        clip.select_option('1')
        self.assertLessEqual(page.locator('.clip-group .long-choice>span').evaluate('node => node.scrollWidth - node.clientWidth'), 0)
        go(f'{LONG}_1.wav')
        read('.sound-facts strong')
        go(f'{LONG}_1.png')
        compare = page.locator('.stage-tools .image-compare-control>button:visible').first
        compare.tap()
        page.go_back()
        page.locator(f'.file-tile[data-entry$="{LONG}_2.png"] .tile-open').tap()
        read('.image-compare-name')
        compare.tap()
        read('#compare .long-choice>span')
        self.assertEqual(self.problems, [])

    def test_what_belongs_to_the_pc_is_not_offered_on_a_phone(self):
        page = self.open()
        page.locator('#touch-nav [data-screen=files]').tap()
        page.locator('#hub-settings').tap()
        self.until(page, "document.querySelector('#settings-menu').matches(':popover-open')")
        self.assertEqual(page.evaluate("[...document.querySelectorAll('[data-local]')].filter(node => node.checkVisibility()).length"), 0)
        self.assertGreater(page.locator('[data-local]').count(), 10)
        page.goto(f'http://{NAME}{APP_PATH}?file={ALPHA}/Renders/Lantern_with_a_very_long_file_name_1.png')
        page.locator('#touch-nav [data-screen=files]').tap()
        page.locator('.tile-open').first.dispatch_event('contextmenu')
        menu = page.locator('[role=menu] :is([role=menuitem], button)')
        menu.first.wait_for()
        words = json.loads((HERE / 'static/locales/en.json').read_text(encoding='utf-8'))
        self.assertNotIn(words['open_folder_in_file_explorer'], ' '.join(menu.all_inner_texts()))
        self.assertEqual(self.problems, [])

    def test_the_pc_offers_to_turn_off_while_tailscale_is_off(self):
        self.tailscale.write(backend=None)
        context = self.browser.new_context(locale='en-US')
        self.addCleanup(context.close)
        page = context.new_page()
        page.set_default_timeout(15_000)
        page.goto(f'http://127.0.0.1:{self.server.server_port}{APP_PATH}')
        page.locator('#hub-settings').click()
        page.locator('#phone-open').click()
        words = json.loads((HERE / 'static/locales/en.json').read_text(encoding='utf-8'))
        dialog = page.locator('#phone-setup')
        dialog.get_by_text(words['phone_stopped'], exact=True).wait_for()
        off = dialog.get_by_role('button', name=words['phone_turn_off'], exact=True)
        off.click()
        off.wait_for(state='detached')
        dialog.get_by_text(words['phone_stopped'], exact=True).wait_for()
        self.assertEqual(self.server.hub.phone_approval()[0], None)

    def test_a_pc_window_keeps_its_layout(self):
        page = self.open(size='tablet on its side', is_mobile=False, has_touch=False, device_scale_factor=1)
        self.assertEqual(page.evaluate("[...document.querySelectorAll('.touch-only')].filter(node => node.checkVisibility()).length"), 0)
        self.assertLess(page.locator('#hub-settings').bounding_box()['height'], 40)


if __name__ == '__main__':
    unittest.main()
