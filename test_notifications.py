"""Notifications: who is told about a new review request, what leaves the PC for that, and what the device then shows.

A local server stands in for the browser makers' push services; nothing here reaches a real one.
The page and worker tests in a real browser run when ASSETHUB_BROWSER_TESTS=1 with Playwright and Edge installed.
"""

from base64 import urlsafe_b64decode
from collections import deque
from contextlib import redirect_stderr
from hashlib import sha256
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import StringIO
import json
import os
from pathlib import Path
import shutil
import socket
import socketserver
import ssl
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Event, Thread
import time
import unittest
from unittest.mock import patch
from urllib.request import HTTPSHandler, Request, build_opener, urlopen

import hub_config
from hub_config import Notifier, OpensslSigner, push_origin
from hub_i18n import LOCALES
from mcp_server import Tools
from server import APP_PATH, Hub
from test_asset_hub import ALPHA, BETA, HERE, STORE, HTTPFixture, fixture, headless_edge
from test_phone import AFAR, NAME, PHONE, SIDEWAYS, SIZES, TARGETS, PhoneCase

NODE, OPENSSL = shutil.which('node'), shutil.which('openssl')
CHROME = 'https://fcm.googleapis.com/fcm/send/'
EDGE = 'https://wns2-db5p.notify.windows.com/w/?token='
APPLE = 'https://web.push.apple.com/'
HOUR = 3600

# P-256 by the textbook, to check signatures without the code that made them. FIPS 186-4, section 6.4.2 and D.1.2.3.
P = 2**256 - 2**224 + 2**192 + 2**96 - 1
ORDER = 0xffffffff00000000ffffffffffffffffbce6faada7179e84f3b9cac2fc632551
CURVE_B = 0x5ac635d8aa3a93e7b3ebbd55769886bc651d06b0cc53b0f63bce3c3e27d2604b
BASE = (0x6b17d1f2e12c4247f8bce6e563a440f277037d812deb33a0f4a13945d898c296,
        0x4fe342e2fe1a7f9b8ee7eb4a7c0f9e162bce33576b315ececbb6406837bf51f5)


def add_points(a, b):
    if a is None or b is None:
        return a or b
    if a[0] == b[0]:
        if (a[1] + b[1]) % P == 0:
            return None
        slope = (3 * a[0] * a[0] - 3) * pow(2 * a[1], -1, P)
    else:
        slope = (b[1] - a[1]) * pow(b[0] - a[0], -1, P)
    x = (slope * slope - a[0] - b[0]) % P
    return x, (slope * (a[0] - x) - a[1]) % P


def times(number, point):
    total = None
    while number:
        if number & 1:
            total = add_points(total, point)
        point, number = add_points(point, point), number >> 1
    return total


def verified(public, data, signature):
    x, y = int.from_bytes(public[1:33], 'big'), int.from_bytes(public[33:], 'big')
    r, s = int.from_bytes(signature[:32], 'big'), int.from_bytes(signature[32:], 'big')
    if len(public) != 65 or public[0] != 4 or len(signature) != 64 or (y * y - x**3 + 3 * x - CURVE_B) % P or not (0 < r < ORDER and 0 < s < ORDER):
        return False
    inverse = pow(s, -1, ORDER)
    point = add_points(times(int.from_bytes(sha256(data).digest(), 'big') * inverse % ORDER, BASE), times(r * inverse % ORDER, (x, y)))
    return point is not None and point[0] % ORDER == r


def unpacked(text):
    return urlsafe_b64decode(text + '=' * (-len(text) % 4))


def signers():
    found = {'windows': hub_config.WindowsSigner()} if sys.platform == 'win32' else {}
    return {**found, 'openssl': OpensslSigner(OPENSSL)} if OPENSSL else found


class SignatureTests(unittest.TestCase):
    def test_the_checker_itself_agrees_with_a_published_signature(self):
        # RFC 6979, A.2.5: P-256 with SHA-256, message "sample".
        public = bytes.fromhex('04' '60FED4BA255A9D31C961EB74C6356D68C049B8923B61FA6CE669622E60F29FB6'
                               '7903FE1008B8BC99A41AE9E95628BC64F2F1B20C2D7E9F5177A3C294D4462299')
        signature = bytes.fromhex('EFD48B2AACB6A8FD1140DD9CD45E81D69D2C877B56AAF991C34D0EA84EAF3716'
                                  'F7CB1C942D657C41D436C7A1B6E29F65F3E900DBB9AFF4064DC4AB2F843ACDA8')
        self.assertTrue(verified(public, b'sample', signature))
        self.assertFalse(verified(public, b'Sample', signature))

    def test_every_signer_makes_signatures_others_accept_and_keeps_its_key_to_itself(self):
        self.assertTrue(signers(), 'neither Windows nor openssl')
        for name, signer in signers().items():
            with self.subTest(name), TemporaryDirectory() as folder:
                path = Path(folder) / signer.file
                signer.create(path)
                public = signer.public(path)
                for index in range(8):
                    data = f'message {index}'.encode()
                    self.assertTrue(verified(public, data, signer.sign(path, data)), index)
                if name == 'windows':
                    self.assertNotIn(public[1:33], path.read_bytes())  # Encrypted for this user, header and all.
                elif os.name == 'posix':
                    self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    @unittest.skipUnless(OPENSSL, 'needs openssl')
    def test_short_numbers_from_openssl_get_their_zeros_back(self):
        der = bytes.fromhex('3007' '0201' '05' '0202' '00ff')
        with patch.object(OpensslSigner, 'run', return_value=der):
            self.assertEqual(OpensslSigner(OPENSSL).sign('key', b''), bytes(31) + b'\5' + bytes(31) + b'\xff')


class Provider(ThreadingHTTPServer):
    """What every push service address leads to here. `answers` are given in turn, then 201."""

    def __init__(self):
        super().__init__(('127.0.0.1', 0), ProviderAnswer)
        self.asked, self.answers = [], deque()

    def opener(self):
        port = self.server_port

        class Here(HTTPSHandler):
            def https_open(self, request):
                return self.do_open(lambda host, **_: HTTPConnection('127.0.0.1', port, timeout=5), request)

        return build_opener(Here, hub_config.NoRedirect)


class ProviderAnswer(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_POST(self):
        body = self.rfile.read(int(self.headers['Content-Length']))
        self.server.asked.append((f'https://{self.headers["Host"]}{self.path}', dict(self.headers.items()), body))
        status, headers = self.server.answers.popleft() if self.server.answers else (201, {})
        if callable(status):
            status = status(self)  # Something that happens while the hub waits for this answer.
        if status is None:
            return self.connection.close()
        self.send_response(status)
        for name, value in {'Content-Length': '0', **headers}.items():
            self.send_header(name, value)
        self.end_headers()

    do_GET = do_POST


def named(endpoint):
    """An id for the device with this address. Up to 1.4.1 this was the id."""
    return sha256(str(endpoint).encode()).hexdigest()[:16]


def serving(case, server):
    Thread(target=server.serve_forever, kwargs={'poll_interval': .05}, daemon=True).start()
    case.addCleanup(server.server_close)
    case.addCleanup(server.shutdown)
    return server


class NotifyCase(PhoneCase, HTTPFixture):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        for asset in (ALPHA, BETA):
            fixture(cls.root, f'{asset}/Renders/Final.png', b'render')

    def setUp(self):
        super().setUp()
        self.provider = serving(self, Provider())
        change = patch.object(hub_config, 'push_service', self.provider.opener())
        change.start()
        self.addCleanup(change.stop)
        self.hub = self.server.hub
        self.hub.keep_phone(None, None)
        self.hub.phone_door.known = None
        (self.root / STORE).unlink(missing_ok=True)
        shutil.rmtree(self.hub.notifier.folder, ignore_errors=True)
        self.start()
        self.alpha, self.beta = ({asset.folder_ref: asset.id for asset in self.hub.catalog().assets.values()}[ref] for ref in (ALPHA, BETA))

    def start(self):
        """The hub as it is after a start: it knows only what its folder keeps."""
        old = self.hub.notifier
        self.hub.notifier = Notifier(old.folder, old.review_file, old.requests, old.approval)
        if (OPENSSL and sys.platform != 'win32'):
            self.hub.notifier.signer = OpensslSigner(OPENSSL)  # The test's own PATH holds only a fake Tailscale.
        self.look = self.hub.notifier.look

    def push_test(self, endpoint=CHROME + 'one', expected=200):
        return self.request('/api/notifications/test', 'POST', {'endpoint': endpoint}, expected=expected)[0]

    def names(self):
        return [item['name'] for item in self.get('/api/notifications')['devices']]

    def device(self, name='Phone'):
        return next(item for item in self.get('/api/notifications')['devices'] if item['name'] == name)

    def approve(self, on=True):
        """Phone access as its own tests check it, without asking Tailscale."""
        self.hub.keep_phone(f'https://{NAME}' if on else None, None)
        change = patch.object(self.hub.phone_door, 'private', return_value=True)
        change.start()
        self.addCleanup(change.stop)

    def answer(self, asset):
        self.request('/api/review', 'POST', {'asset_id': asset, 'status': 'approved', 'notes': ''})

    def ask(self, *assets, **more):
        return self.request('/api/review-inbox', 'POST', {'items': [{'asset_id': asset, 'summary': 'Secret lantern', **more} for asset in assets or [self.alpha]]})[0]

    def turn_on(self, endpoint=CHROME + 'one', name='Phone', expected=200, headers=None, id=None, turn=None):
        """The next change of one device, or the change numbered `turn`."""
        self.request('/api/notifications/key', 'POST', {'on': True}, headers=headers and {'X-Asset-Hub': '1', **headers})
        id = id or named(endpoint)
        turn = turn or self.hub.notifier.kept['turns'].get(id, 0) + 1
        return self.request('/api/notifications/device', 'POST', {'id': id, 'turn': turn, 'endpoint': endpoint, 'name': name},
                            headers=headers and {'X-Asset-Hub': '1', **headers}, expected=expected)[0]

    def ids(self):
        return [item['id'] for item in self.get('/api/notifications')['devices']]

    def drop(self, device):
        """Taken off the list on another device."""
        return self.hub.notifier.remove(device, self.hub.notifier.kept['turns'].get(device, 0), False)

    def woken(self):
        found = [address for address, _, _ in self.provider.asked]
        self.provider.asked.clear()
        return found


class SendingTests(NotifyCase):
    def test_one_batch_is_one_empty_signed_push_to_each_device(self):
        for endpoint in (CHROME + 'one', EDGE + 'a%2bb%3d'):
            self.turn_on(endpoint)
        self.ask(self.alpha, self.beta)
        now = time.time()
        for later in range(3):
            self.look(now + later)
        self.assertEqual({address for address, _, _ in self.provider.asked}, {CHROME + 'one', EDGE + 'a%2bb%3d'})
        self.assertEqual(len(self.provider.asked), 2)
        for address, headers, body in self.provider.asked:
            self.assertEqual((body, headers['Content-Length']), (b'', '0'))
            self.assertNotIn('Content-Encoding', headers)
            self.assertTrue(0 < int(headers['Ttl']) <= 4 * HOUR)
            scheme, token, key = headers['Authorization'].replace(',', '').split()
            public = unpacked(key.removeprefix('k='))
            head, claims, signature = token.removeprefix('t=').split('.')
            self.assertTrue(verified(public, f'{head}.{claims}'.encode(), unpacked(signature)))
            self.assertEqual((scheme, json.loads(unpacked(head))), ('vapid', {'typ': 'JWT', 'alg': 'ES256'}))
            claims = json.loads(unpacked(claims))
            self.assertEqual(claims['aud'], push_origin(address))
            self.assertTrue(now < claims['exp'] <= now + 24 * HOUR)
            # Nothing about the project: not a name, a note, the count or the private address.
            sent = json.dumps([address, headers, claims])
            for secret in ('lantern', 'Alpha', 'Beta', NAME, str(self.root), self.hub.config()['project']):
                self.assertNotIn(secret.lower(), sent.lower())

    def test_a_request_saved_by_an_ai_tools_own_process_counts_too(self):
        self.turn_on()
        self.look(1)
        other = Tools(Hub(self.hub.paths))
        other.request_asset_review(items=[{'asset_id_or_path': self.alpha, 'summary': 'One'}, {'asset_id_or_path': self.beta, 'summary': 'Two'}])
        self.look(2)
        self.look(3)
        self.assertEqual(self.woken(), [CHROME + 'one'])
        other.request_asset_review(self.alpha, 'Again')
        self.look(4)
        self.assertEqual(self.woken(), [CHROME + 'one'])

    def test_nothing_is_sent_while_it_is_off_and_old_requests_are_no_news(self):
        self.ask()
        self.look(1)
        self.turn_on()
        self.look(2)
        self.assertEqual(self.woken(), [])
        self.ask(self.beta)
        self.look(3)
        self.assertEqual(self.woken(), [CHROME + 'one'])
        device = self.get('/api/notifications')['devices'][0]
        self.assertEqual(self.request(f'/api/notifications/device?id={device["id"]}&turn={device["turn"]}', 'DELETE', headers={'X-Asset-Hub': '1'})[0]['devices'], [])
        self.ask()
        self.look(4)
        self.start()
        self.look(5)
        self.assertEqual(self.woken(), [])

    def test_answering_is_no_news(self):
        self.turn_on()
        self.ask(self.alpha, self.beta)
        self.look(1)
        self.woken()
        self.answer(self.alpha)
        self.look(2)
        self.assertEqual(self.woken(), [])

    def test_a_request_saved_while_the_hub_was_closed_is_told_once(self):
        self.turn_on()
        self.look(1)
        self.ask()
        self.start()
        self.look(2)
        self.assertEqual(self.woken(), [CHROME + 'one'])
        self.start()
        self.look(3)
        self.assertEqual(self.woken(), [])

    def test_a_device_whose_registration_ended_is_dropped_and_can_come_back(self):
        for status in (404, 410):
            with self.subTest(status):
                self.turn_on(CHROME + 'old', 'Old phone')
                self.turn_on(APPLE + 'tablet', 'Tablet')
                self.provider.answers.append((status, {}))
                self.ask()
                self.look(1)
                self.assertEqual(self.woken(), [CHROME + 'old', APPLE + 'tablet'])
                found = self.get('/api/notifications')
                self.assertEqual([item['name'] for item in found['devices']], ['Tablet'])
                self.assertEqual(list(found['expired']), [named(CHROME + 'old')])
                self.ask()
                self.look(2)
                self.assertEqual(self.woken(), [APPLE + 'tablet'])
                self.assertEqual(self.turn_on(CHROME + 'old', 'Old phone')['expired'], {})
                for device in self.ids():
                    self.drop(device)

    def test_a_busy_or_unreachable_service_is_asked_again_until_it_no_longer_matters(self):
        self.turn_on()
        self.provider.answers.extend([(None, {}), (503, {'Retry-After': '100'})])
        self.ask()
        for now, calls in ((0, 1), (4, 0), (5, 1), (104, 0), (105, 1), (HOUR, 0)):
            self.look(now)
            self.assertEqual(len(self.woken()), calls, now)
        # Answered in the meantime, and too old.
        for later, answered in ((HOUR, True), (4 * HOUR, False)):
            self.provider.answers.append((500, {}))
            self.ask()
            self.look(10_000)
            self.assertEqual(len(self.woken()), 1)
            if answered:
                self.answer(self.alpha)
            self.look(10_000 + later)
            self.assertEqual(self.woken(), [])

    def test_a_restart_does_not_lose_a_notice_that_was_not_delivered_yet(self):
        self.turn_on()
        self.turn_on(EDGE + 'pc', 'PC')
        self.provider.answers.append((503, {}))
        self.ask()
        self.look(1)
        self.assertEqual(len(self.woken()), 2)
        self.start()
        self.look(10)
        self.assertEqual(self.woken(), [CHROME + 'one'])  # Only the one that was refused.
        self.start()
        self.look(20)
        self.assertEqual(self.woken(), [])

    def test_a_waiting_notice_moves_with_a_device_that_gets_another_address(self):
        # BUG: the swap forgot the old registration together with the notice that still waited for it.
        phone = named('phone')
        for change in ('waiting', 'restarted', 'under way', 'arrives meanwhile'):
            with self.subTest(change):
                self.turn_on(CHROME + 'former', id=phone)
                swap = {'id': phone, 'turn': self.hub.notifier.kept['turns'][phone] + 1, 'endpoint': CHROME + 'new', 'name': 'Phone'}

                def meanwhile(_):
                    self.hub.notifier.add(swap, None)
                    return 503 if change == 'under way' else 201

                self.provider.answers.append((503 if change in ('waiting', 'restarted') else meanwhile, {}))
                self.ask()
                self.look(1)
                if change in ('waiting', 'restarted'):
                    self.assertEqual(self.woken(), [CHROME + 'former'])
                    self.hub.notifier.add(swap, None)
                if change == 'restarted':
                    self.start()
                for now in (2, 3, HOUR):
                    self.look(now)
                # BUG: a push that arrived at the former address during the swap was made a second time to the new one.
                self.assertEqual(self.woken().count(CHROME + 'new'), int(change != 'arrives meanwhile'))
                self.assertEqual((self.names(), self.hub.notifier.kept['queue']), (['Phone'], {}))

    def test_a_push_goes_where_it_was_started_for(self):
        # BUG: a device that moved between the choice of an address and the push took the outcome of the former address.
        phone, call = named('phone'), self.hub.notifier.call
        self.turn_on(CHROME + 'former', id=phone)

        def moves(*push):
            answer = call(*push)
            if push[1] == CHROME + 'former':
                self.turn_on(CHROME + 'new', id=phone)
            return answer

        self.provider.answers.append((410, {}))
        self.ask()
        with patch.object(self.hub.notifier, 'call', moves):
            for now in (1, 2):
                self.look(now)
        self.assertEqual(self.woken(), [CHROME + 'former', CHROME + 'new'])
        found = self.get('/api/notifications')
        self.assertEqual((self.names(), found['expired'], self.device()['problem']), (['Phone'], {}, None))

    def test_the_same_change_twice_changes_nothing(self):
        # BUG: a page that got no answer asked again, and a push that was under way then was made a second time.
        self.turn_on()

        def meanwhile(_):
            self.turn_on(turn=1)
            return 201

        self.provider.answers.append((meanwhile, {}))
        self.ask()
        for now in (1, 2, HOUR):
            self.look(now)
        self.assertEqual((self.woken(), self.names()), ([CHROME + 'one'], ['Phone']))

    def test_a_change_that_is_over_never_comes_back_with_a_late_request(self):
        # BUG: a request that arrived late took the device as it was then: it turned notifications on again after they had
        # been turned off, or put a dead address in the place of a newer one.
        phone, other, remove = named('phone'), named('other'), self.hub.notifier.remove
        self.turn_on(CHROME + 'other', 'Other', id=other)

        def late(turn, name='late', expected=409):
            return self.turn_on(CHROME + name, expected=expected, id=phone, turn=turn)

        # Turned off before the request that turned it on came in.
        remove(phone, '2', True)
        self.start()
        late(1)
        late(2)
        self.assertEqual(self.ids(), [other])
        # It moved on.
        late(3, 'a', 200)
        late(4, 'b', 200)
        late(3, 'a')
        self.assertEqual(self.hub.notifier.kept['devices'][phone]['endpoint'], CHROME + 'b')
        # A late request to turn it off, and somebody whose list is out of date.
        remove(phone, 2, True)
        remove(phone, 3, False)
        self.assertEqual(self.ids(), [other, phone])
        # Taken off the list, or given up by its service.
        for status in (None, 410):
            turn = self.hub.notifier.kept['turns'][phone]
            if status:
                self.provider.answers.extend([(201, {}), (status, {})])
                self.ask()
                self.look(1)
            else:
                self.drop(phone)
            self.start()
            late(turn)
            self.assertEqual(self.ids(), [other])
            late(turn + 1, expected=200)
        # Another browser profile that was given the same address takes its place.
        self.turn_on(CHROME + 'late', id=named('third'))
        self.assertEqual(self.ids(), [other, named('third')])
        for wrong in ({'id': 'x'}, {'id': None}, {'turn': 0.5}, {'turn': True}, {'turn': -1}, {'turn': '1x'}, {'turn': None}):
            body = {'id': phone, 'turn': 99, 'endpoint': CHROME + 'x', 'name': 'Phone', **wrong}
            self.request('/api/notifications/device', 'POST', body, expected=400)

    def test_the_hub_forgets_the_oldest_numbers_and_never_those_of_a_listed_device(self):
        self.turn_on()
        with patch.object(hub_config, 'MAX_TURNS', 3):
            for index in range(5):
                self.hub.notifier.remove(named(index), 7, True)
        self.assertEqual(self.hub.notifier.kept['turns'], {named(CHROME + 'one'): 1, named(3): 7, named(4): 7})

    def test_a_full_list_refuses_a_new_device_and_still_lets_a_listed_one_register_anew(self):
        with patch.object(hub_config, 'MAX_DEVICES', 1):
            self.turn_on(CHROME + 'former', id=named('phone'))
            self.assertEqual(self.turn_on(CHROME + 'other', expected=409)['error']['id'], 'notify_too_many')
            self.assertEqual(self.ids(), [named('phone')])
            self.turn_on(CHROME + 'new', 'New', id=named('phone'))
            self.assertEqual(self.names(), ['New'])
            # Refused is refused: room later does not let the same request in.
            self.drop(named('phone'))
            self.turn_on(CHROME + 'other', turn=1, expected=409)
            self.assertEqual(self.names(), [])

    def test_what_1_4_1_kept_goes_on(self):
        """Its devices have no number and its queue waits; the next change of the device is number 1."""
        old = named(CHROME + 'one')
        self.turn_on()
        self.provider.answers.append((503, {}))
        self.ask()
        self.look(1)
        self.woken()
        path = self.hub.notifier.folder / 'devices.json'
        kept = json.loads(path.read_text(encoding='utf-8'))
        del kept['turns']
        path.write_text(json.dumps({**kept, 'expired': [named('gone')]}), encoding='utf-8')
        self.start()
        found = self.get('/api/notifications')
        self.assertEqual((found['devices'][0]['id'], found['devices'][0]['turn'], found['expired']), (old, 0, {named('gone'): 0}))
        self.turn_on(CHROME + 'new', id=old, turn=1)
        self.look(2)
        self.assertEqual((self.woken(), self.ids()), ([CHROME + 'new'], [old]))
        self.drop(old)
        self.assertEqual(self.ids(), [])

    def test_a_removal_while_a_push_is_under_way_harms_nobody(self):
        notifier, send = self.hub.notifier, self.hub.notifier.send
        for endpoint in (CHROME + 'one', EDGE + 'pc'):
            self.turn_on(endpoint, endpoint[-2:])

        def removed_first(device, *more):
            if notifier.kept['devices'].get(device, {}).get('name') == 'ne':
                self.drop(device)
            return send(device, *more)

        self.ask()
        with patch.object(notifier, 'send', removed_first):
            self.look(1)
        self.assertEqual(self.woken(), [EDGE + 'pc'])
        # Its service says that it ended, but the device has another address by now.
        self.turn_on()

        def again(_):
            self.drop(named(CHROME + 'one'))
            self.turn_on(CHROME + 'again', 'Again', id=named(CHROME + 'one'))
            return 410

        self.provider.answers.extend([(201, {}), (again, {})])
        self.ask()
        self.look(2)
        self.assertEqual(self.names(), ['pc', 'Again'])

    def test_the_sender_outlives_a_failure_and_says_it_once(self):
        failures = [KeyError('secret-address')] * 3 + [SystemExit]  # The last one ends the thread.
        log = StringIO()
        with patch.object(self.hub.notifier, 'look', side_effect=failures) as look, redirect_stderr(log):
            sender = Thread(target=self.hub.notifier.run, daemon=True)
            sender.start()
            end = time.monotonic() + 10
            while sender.is_alive() and time.monotonic() < end:
                self.hub.notifier.changed.set()
                time.sleep(.02)
        self.assertEqual(look.call_count, 4)
        self.assertEqual((log.getvalue().count('KeyError'), 'secret-address' in log.getvalue()), (1, False))

    def test_a_failure_with_one_device_does_not_keep_the_others_waiting(self):
        self.turn_on()
        self.turn_on(EDGE + 'pc', 'PC')
        self.ask()
        self.push_test()
        wake = hub_config.wake

        def broken(endpoint, *more):
            if endpoint == CHROME + 'one':
                raise KeyError(endpoint)
            return wake(endpoint, *more)

        with patch.object(self.hub.notifier, 'call', lambda origin, *push: broken(*push)):
            for now in (1, 2, 3):
                try:
                    self.look(now)
                except KeyError:
                    pass
        self.assertEqual(self.woken(), [EDGE + 'pc'])
        self.assertEqual(self.device()['test'], {'waiting': False, 'problem': {'id': 'notify_offline', 'params': {}}})
        self.look(10)
        self.assertEqual(self.woken(), [CHROME + 'one'])

    def test_a_slow_service_holds_up_neither_the_hub_nor_the_sender(self):
        for index in range(hub_config.MAX_TESTS + 1):
            self.turn_on(f'{CHROME}{index}', str(index))

        def drops(answer):
            for _ in range(60):  # A byte in time every time, so no single wait runs out.
                try:
                    answer.wfile.write(b'H')
                except OSError:
                    break
                time.sleep(.1)

        self.provider.answers.extend([(drops, {})] * 20)
        start = time.monotonic()
        for index in range(hub_config.MAX_TESTS):
            self.assertTrue(self.push_test(f'{CHROME}{index}')['devices'][index]['test']['waiting'])
        self.assertEqual(self.push_test(f'{CHROME}{hub_config.MAX_TESTS}', expected=429)['error']['id'], 'notify_test_busy')
        self.assertLess(time.monotonic() - start, 3)
        with patch.object(hub_config, 'SEND_LIMIT', .3):
            start = time.monotonic()
            self.look(1)
        self.assertLess(time.monotonic() - start, 4)
        tests = [item['test'] for item in self.get('/api/notifications')['devices']][:hub_config.MAX_TESTS]
        self.assertEqual({(test['waiting'], test['problem']['id']) for test in tests}, {(False, 'notify_offline')})

    def test_services_that_never_answer_hold_only_a_few_connections(self):
        notifier, release = self.hub.notifier, Event()
        self.addCleanup(release.set)
        with patch.object(hub_config, 'SEND_LIMIT', .01), patch.object(hub_config, 'wake', side_effect=lambda *_: (release.wait(30), (201, 0))[1]) as wake:
            for index in range(hub_config.MAX_CALLS * 3):
                self.assertEqual(notifier.call(f'https://{index}.example'), (0, 0))
            self.assertEqual(wake.call_count, hub_config.MAX_CALLS)
            held = list(notifier.calls.values())
            release.set()
            for call in held:
                call.join(5)
        with patch.object(hub_config, 'wake', return_value=(201, 0)):
            self.assertEqual(notifier.call('https://late.example'), (201, 0))
        self.assertEqual(list(notifier.calls), ['https://late.example'])

    def test_a_refusal_or_a_redirect_is_neither_repeated_nor_followed(self):
        self.turn_on()
        for status, headers in ((403, {}), (307, {'Location': CHROME + 'elsewhere'}), (302, {'Location': 'https://127.0.0.1/api/config'})):
            self.provider.answers.append((status, headers))
            self.ask()
            for now in range(0, HOUR, 600):
                self.look(now)
            self.assertEqual(self.woken(), [CHROME + 'one'], status)
            self.assertEqual(self.get('/api/notifications')['devices'][0]['problem']['params'], {'p1': status})
        self.ask()
        self.look(HOUR)
        self.assertIsNone(self.get('/api/notifications')['devices'][0]['problem'])

    def test_a_device_that_came_through_the_private_address_waits_while_that_is_off(self):
        self.approve()
        self.turn_on(APPLE + 'phone', headers=AFAR)
        self.turn_on(CHROME + 'pc', 'PC')
        self.approve(False)
        self.assertEqual({item['name']: item['paused'] for item in self.get('/api/notifications')['devices']}, {'Phone': True, 'PC': False})
        self.ask()
        self.look(1)
        self.assertEqual(self.woken(), [CHROME + 'pc'])
        self.approve()
        self.ask()
        self.look(2)
        self.assertEqual(sorted(self.woken()), [CHROME + 'pc', APPLE + 'phone'])

    def test_a_lost_key_starts_over_instead_of_failing_for_ever(self):
        first = self.turn_on() and self.get('/api/notifications')['key']
        (self.hub.notifier.folder / self.hub.notifier.signer.file).write_bytes(b'broken')
        self.start()
        self.ask()
        self.look(1)
        found = self.get('/api/notifications')
        self.assertEqual((self.woken(), found['key'], found['devices'][0]['problem']['id']), ([], None, 'notify_key_unreadable'))
        self.assertEqual(len(self.turn_on(CHROME + 'new')['devices']), 1)
        second = self.get('/api/notifications')['key']
        self.assertTrue(second and second != first)
        self.ask()
        self.look(2)
        self.assertEqual(self.woken(), [CHROME + 'new'])


class AccessTests(NotifyCase):
    def test_only_the_browsers_own_push_services_are_ever_contacted(self):
        for address in ('https://fcm.googleapis.com/fcm/send/a:b-c_d', EDGE + 'x', APPLE + 'x', 'https://updates.push.services.mozilla.com/wpush/v2/x'):
            self.assertEqual(push_origin(address), '/'.join(address.split('/')[:3]))
        refused = ('http://fcm.googleapis.com/x', 'https://fcm.googleapis.com:8443/x', 'https://fcm.googleapis.com.evil.example/x',
                   'https://evil.example/fcm.googleapis.com', 'https://user@fcm.googleapis.com/x', 'https://evil.example#.notify.windows.com/x',
                   'https://notify.windows.com.evil.example/x', 'https://evilpush.apple.com/x', 'https://127.0.0.1/x', 'https://[::1]/x',
                   'https://my-pc.example.ts.net/x', 'https://fcm.googleapis.com/x y', 'https://fcm.googleapis.com/x\r\nHost: a', 'https://fcm.googleapis.com/x\n',
                   'https://fcm.googleapis.com/x#y', 'https://fcm.googleapis.com/' + 'x' * 2048, 'https://fcm.googleapis.com', '', None, 5, ['https://fcm.googleapis.com/x'])
        for address in refused:
            with self.subTest(address):
                self.assertIsNone(push_origin(address))
                self.assertEqual(self.turn_on(address, expected=400)['error']['id'], 'notify_service_unknown')
        self.assertEqual(self.get('/api/notifications')['devices'], [])

    def test_a_kept_address_that_was_edited_is_not_contacted(self):
        self.turn_on()
        path = self.hub.notifier.folder / 'devices.json'
        path.write_text(path.read_text(encoding='utf-8').replace('fcm.googleapis.com', 'evil.example'), encoding='utf-8')
        self.start()
        self.ask()
        self.look(1)
        self.assertEqual(self.woken(), [])

    def test_only_the_hubs_page_on_an_approved_device_can_register(self):
        body = {'id': named('x'), 'turn': 1, 'endpoint': CHROME + 'x', 'name': 'Phone'}
        own = {**AFAR, 'X-Asset-Hub': '1'}
        self.assertEqual(self.request('/api/notifications/device', 'POST', body, own, 403)[0]['error']['id'], 'phone_access_off')
        self.approve()
        self.request('/api/notifications/key', 'POST', {'on': True}, own)
        self.request('/api/notifications/device', 'POST', body, own)
        for headers in ({'X-Asset-Hub': ''}, {'X-Asset-Hub': '1', 'Origin': 'https://evil.example'}, {**own, 'X-Forwarded-For': '8.8.8.8'},
                        {**own, 'Host': 'other.example.ts.net'}, {**own, 'Origin': 'https://evil.example'}):
            with self.subTest(headers):
                self.request('/api/notifications/device', 'POST', {**body, 'id': named('y'), 'endpoint': CHROME + 'y'}, headers, 403)
                self.request('/api/notifications/device?id=x', 'DELETE', headers=headers, expected=403)
        self.assertEqual(len(self.get('/api/notifications')['devices']), 1)

    def test_neither_answers_nor_the_log_hold_an_address_or_the_key(self):
        log = StringIO()
        with redirect_stderr(log):
            answers = [self.turn_on(CHROME + 'private-token'), self.get('/api/notifications')]
            for status in (201, 500, 403, None):
                self.provider.answers.append((status, {}))
                answers.append(self.push_test(CHROME + 'private-token'))
                self.look(1)
                answers.append(self.get('/api/notifications'))
            self.assertEqual(len(self.woken()), 4)
            answers.append(self.get('/api/notifications/waiting'))
        said = json.dumps(answers) + log.getvalue()
        self.assertNotIn('private-token', said)
        self.assertNotIn('googleapis', said)
        self.assertNotIn('vapid', said)
        self.assertEqual({key for key in answers[0]['devices'][0]}, {'id', 'turn', 'name', 'added', 'paused', 'problem', 'test'})
        # The folder keeps itself out of the project's own history.
        self.assertEqual((self.hub.notifier.folder / '.gitignore').read_text().strip(), '*')

    def test_a_device_can_test_only_itself(self):
        self.approve()
        self.turn_on(CHROME + 'pc', 'PC')
        self.turn_on(APPLE + 'phone', headers=AFAR)
        own = {**AFAR, 'X-Asset-Hub': '1'}
        # All a phone can learn about the others is the list.
        for item in self.get('/api/notifications')['devices']:
            for body in ({'id': item['id']}, {'endpoint': item['id']}, {'endpoint': CHROME + 'p'}, {'endpoint': None}):
                self.request('/api/notifications/test', 'POST', body, own, 404)
        self.look(1)
        self.assertEqual(self.woken(), [])
        self.request('/api/notifications/test', 'POST', {'endpoint': APPLE + 'phone'}, own)
        self.look(2)
        self.assertEqual(self.woken(), [APPLE + 'phone'])
        self.assertEqual((self.device('PC')['test'], self.device()['test']), (None, {'waiting': False, 'problem': None}))
        self.provider.answers.append((410, {}))
        self.push_test(APPLE + 'phone')
        self.look(3)
        self.assertEqual([item['name'] for item in self.get('/api/notifications')['devices']], ['PC'])
        self.assertEqual(self.push_test(APPLE + 'phone', expected=404)['error']['id'], 'notify_device_unknown')

    def test_a_test_never_takes_the_place_of_a_notice(self):
        self.turn_on()
        self.ask(self.alpha, self.beta)
        self.push_test()
        self.look(1)
        topics = {headers['Topic'] for _, headers, _ in self.provider.asked}
        self.assertEqual((len(self.provider.asked), len(topics)), (2, 2))
        # Whichever arrives first, the device is told the same.
        for _ in range(2):
            self.assertEqual(self.get('/api/notifications/waiting'), {'waiting': 2})

    def test_a_changed_registration_takes_the_place_of_the_old_one(self):
        self.turn_on(id=named('phone'))
        self.assertEqual([item['name'] for item in self.turn_on(CHROME + 'two', 'New', id=named('phone'))['devices']], ['New'])
        for index in range(hub_config.MAX_DEVICES - 1):
            self.turn_on(f'{CHROME}more-{index}')
        self.assertEqual(self.turn_on(CHROME + 'too-many', expected=409)['error']['id'], 'notify_too_many')
        self.turn_on(CHROME + 'two', 'Same place again', id=named('phone'))

    def test_a_system_without_a_signer_says_so(self):
        self.hub.notifier.signer = None
        self.assertFalse(self.get('/api/notifications')['available'])
        self.assertEqual(self.request('/api/notifications/key', 'POST', {'on': True}, expected=409)[0]['error']['id'], 'notify_no_openssl')


class SecureProvider(socketserver.ThreadingTCPServer):
    """A proxy that leads fcm.googleapis.com, and nothing else, to a provider with a certificate of its own."""
    daemon_threads = True


class Tunnel(socketserver.StreamRequestHandler):
    def handle(self):
        words = self.rfile.readline().split()
        while self.rfile.readline().strip():
            pass
        if words[:2] != [b'CONNECT', b'fcm.googleapis.com:443']:
            return
        self.wfile.write(b'HTTP/1.1 200 OK\r\n\r\n')
        with self.server.context.wrap_socket(self.request, server_side=True) as line:
            ProviderAnswer(line, self.client_address, self.server)


class ProgramTests(PhoneCase, HTTPFixture):
    @unittest.skipUnless(OPENSSL, 'needs openssl for a certificate')
    def test_the_started_hub_tells_a_device_about_a_request_from_a_separate_ai_process(self):
        fixture(self.root, f'{ALPHA}/Renders/Final.png', b'render')
        certificate, key = self.root / 'cert.pem', self.root / 'cert.key'
        settings = fixture(self.root, 'openssl.cnf', b'[req]\ndistinguished_name=dn\nx509_extensions=ext\nprompt=no\n[dn]\nCN=fcm.googleapis.com\n'
                           b'[ext]\nsubjectAltName=DNS:fcm.googleapis.com\nbasicConstraints=critical,CA:TRUE\n')
        subprocess.run([OPENSSL, 'req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-days', '2', '-config', str(settings),
                        '-keyout', str(key), '-out', str(certificate)], check=True, capture_output=True, timeout=30)
        proxy = SecureProvider(('127.0.0.1', 0), Tunnel)
        proxy.context = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
        proxy.context.load_cert_chain(certificate, key)
        proxy.asked, proxy.answers = [], deque()
        serving(self, proxy)
        with socket.socket() as free:
            free.bind(('127.0.0.1', 0))
            port = free.getsockname()[1]
        state = ['--state-dir', str(self.root / 'program-state')]
        environment = {**os.environ, 'PATH': os.pathsep.join([os.environ['PATH'], str(Path(OPENSSL).parent)]), 'SSL_CERT_FILE': str(certificate),
                       'HTTPS_PROXY': f'http://127.0.0.1:{proxy.server_address[1]}', 'NO_PROXY': ''}
        hub = subprocess.Popen([sys.executable, '-B', str(HERE / 'server.py'), '--port', str(port), '--dir', str(self.root), *state, '--no-browser'],
                               stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=environment)
        try:
            address = f'http://127.0.0.1:{port}'

            def post(path, body):
                request = Request(address + path, json.dumps(body).encode(), {'X-Asset-Hub': '1', 'Content-Type': 'application/json'})
                with build_opener().open(request, timeout=10) as answer:
                    return json.load(answer)

            for _ in range(150):
                try:
                    urlopen(address + APP_PATH, timeout=2).close()
                    break
                except OSError:
                    time.sleep(0.1)
            post('/api/notifications/key', {'on': True})
            post('/api/notifications/device', {'id': named('real'), 'turn': 1, 'endpoint': CHROME + 'real', 'name': 'Phone'})
            messages = [{'jsonrpc': '2.0', 'id': 1, 'method': 'initialize',
                         'params': {'protocolVersion': '2025-06-18', 'capabilities': {}, 'clientInfo': {'name': 'test', 'version': '1'}}},
                        {'jsonrpc': '2.0', 'method': 'notifications/initialized'},
                        {'jsonrpc': '2.0', 'id': 2, 'method': 'tools/call', 'params': {
                            'name': 'request_asset_review', 'arguments': {'asset_id_or_path': f'{ALPHA}/Renders/Final.png', 'summary': 'Secret'}}}]
            asked = subprocess.run([sys.executable, '-B', str(HERE / 'mcp_server.py'), '--root', str(self.root), '--no-config', *state], timeout=30,
                                   input=''.join(json.dumps(message) + '\n' for message in messages).encode(), capture_output=True)
            self.assertNotIn(b'"isError": true', asked.stdout, asked.stderr)
            end = time.monotonic() + 15
            while not proxy.asked and time.monotonic() < end:
                time.sleep(.05)
            time.sleep(2.5)  # Two more looks at the same file.
            self.assertEqual([(place, body) for place, _, body in proxy.asked], [(CHROME + 'real', b'')], asked.stdout)
        finally:
            hub.stdin.close()
            hub.terminate()
            hub.wait(10)


WORKER = r"""
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import vm from 'node:vm';
const {source, search = '', languages = ['en'], answer = null, pages = []} = JSON.parse(readFileSync(0, 'utf8'));
const handlers = {}, seen = {shown: [], asked: [], opened: [], told: [], focused: []};
const self = {
  location: {href: 'https://hub.example/sw.js' + search}, addEventListener: (name, run) => { handlers[name] = run; }, skipWaiting() {},
  registration: {showNotification: async (title, options) => { seen.shown.push([title, options]); }},
  clients: {claim() {}, openWindow: async url => { seen.opened.push(url); }, matchAll: async options => {
    assert.deepEqual({...options}, {type: 'window', includeUncontrolled: true});
    return pages.map(page => ({...page, postMessage: data => seen.told.push([page.url, data]), focus: async () => { seen.focused.push(page.url); }}));
  }},
};
const fetch = async url => {
  seen.asked.push(url);
  if (answer === null) throw new Error('offline');
  if (answer === 'never') return new Promise(() => {});
  return {ok: answer.ok ?? true, json: async () => answer};
};
vm.runInNewContext(source, {self, fetch, URL, navigator: {languages}, setTimeout: (run, time, value) => setTimeout(run, time / 20, value), Response});
const event = more => ({...more, waitUntil(work) { this.work = work; }});
const push = event({data: null}); handlers.push(push); await push.work;
let closed = false;
const click = event({notification: {close() { closed = true; }}}); handlers.notificationclick(click); await click.work;
assert.ok(closed);
console.log(JSON.stringify(seen));
process.exit(0);
"""


class WorkerTests(HTTPFixture):
    def run_worker(self, **case):
        source = self.request('/sw.js')[0].decode('utf-8')
        done = subprocess.run([NODE, '--input-type=module', '-e', WORKER], input=json.dumps({'source': source, **case}).encode(), capture_output=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr.decode('utf-8', 'replace'))
        return json.loads(done.stdout)

    def words(self, lang):
        return json.loads((HERE / f'static/locales/{lang}.json').read_text(encoding='utf-8'))

    @unittest.skipUnless(NODE, 'needs Node')
    def test_a_push_always_shows_something_in_the_chosen_language(self):
        cases = [(lang, {'waiting': 3}, 'push_waiting') for lang in LOCALES]
        cases += [('ko', answer, 'push_open') for answer in ({'waiting': 0}, {'ok': False}, None, 'never')]
        for lang, answer, body in cases:
            with self.subTest(lang=lang, answer=answer):
                words = self.words(lang)
                seen = self.run_worker(search=f'?lang={lang}', languages=['fr'], answer=answer)
                self.assertEqual([(shown[0], shown[1]['body']) for shown in seen['shown']], [(words['push_title'], words[body].replace('{p1}', '3'))])
                self.assertEqual(seen['asked'], ['/api/notifications/waiting'])
        # Android fills the outline of the badge with one colour, so the picture is white on nothing.
        self.assertEqual((seen['shown'][0][1]['icon'], seen['shown'][0][1]['badge']), ('/icon-192.png', '/badge-96.png'))
        badge = self.request('/badge-96.png')[0]
        self.assertEqual((badge[:8], struct.unpack('>IIBB', badge[16:26])), (b'\x89PNG\r\n\x1a\n', (96, 96, 8, 4)))
        self.assertEqual(self.run_worker(languages=['de', 'ja-JP'])['shown'][0][0], self.words('ja')['push_title'])
        self.assertEqual(self.run_worker(search='?lang=pt', languages=['de'])['shown'][0][0], self.words('en')['push_title'])

    @unittest.skipUnless(NODE, 'needs Node')
    def test_a_tap_opens_the_inbox_in_the_window_that_is_there_or_a_new_one(self):
        hub, framed = {'url': 'https://hub.example/assethub/?file=a', 'frameType': 'top-level'}, {'url': 'https://hub.example/assethub/', 'frameType': 'nested'}
        seen = self.run_worker(pages=[framed, hub])
        self.assertEqual((seen['told'], seen['focused'], seen['opened']), ([[hub['url'], {'open': 'inbox'}]], [hub['url']], []))
        for pages in ([], [framed], [{'url': 'https://hub.example/api/file/a.png', 'frameType': 'top-level'}]):
            seen = self.run_worker(pages=pages)
            self.assertEqual((seen['told'], seen['opened']), ([], ['/assethub/#inbox']))


# A browser under test has no push service, so the page gets one that keeps its registration in the tab.
PUSH_SERVICE = '''(() => {
  // The registration of the whole address, as hubs before 1.4.2 made it, has a subscription of its own.
  const place = registration => new URL(registration.scope).pathname === '/' ? 'former-endpoint' : 'test-endpoint';
  const bytes = key => Uint8Array.from(atob(key.replaceAll('-', '+').replaceAll('_', '/')), item => item.charCodeAt(0));
  const made = where => {
    const value = localStorage.getItem(where), key = localStorage.getItem(where + '-key');
    return value && {endpoint: value, options: {applicationServerKey: key && bytes(key).buffer},
      unsubscribe: async () => { localStorage.removeItem(where); return true; }};
  };
  Object.defineProperty(ServiceWorkerRegistration.prototype, 'pushManager', {get() { const where = place(this); return {
  getSubscription: async () => made(where),
  subscribe: async options => {
    if (!options.userVisibleOnly || bytes(options.applicationServerKey).length !== 65) throw new Error('bad key');
    if (localStorage.getItem(where)) {
      if (localStorage.getItem(where + '-key') !== options.applicationServerKey) throw new DOMException('another key', 'InvalidStateError');
      return made(where);
    }
    localStorage.setItem(where + '-key', options.applicationServerKey);
    const count = Number(localStorage.getItem('test-count') || 0) + 1;
    localStorage.setItem('test-count', count);
    localStorage.setItem(where, 'https://fcm.googleapis.com/fcm/send/browser-' + count);
    return made(where);
  }}; }});
})()'''


@unittest.skipUnless(os.environ.get('ASSETHUB_BROWSER_TESTS') == '1', 'Set ASSETHUB_BROWSER_TESTS=1 with Playwright and Edge')
class PageTests(NotifyCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        headless_edge(cls)

    def open(self, address=APP_PATH, size=None, allowed=True, script=PUSH_SERVICE, **device):
        site = f'http://127.0.0.1:{self.server.server_port}'
        if size:
            device = {**PHONE, 'viewport': dict(zip(('width', 'height'), SIZES[size])), **device}
        context = self.browser.new_context(**{'locale': 'en-US', **device})
        self.addCleanup(context.close)
        if allowed:
            context.grant_permissions(['notifications'], origin=site)
        context.add_init_script(script)
        page = context.new_page()
        page.set_default_timeout(15_000)
        self.problems = []
        page.on('pageerror', lambda error: self.problems.append(error.stack))
        page.goto(site + address)
        page.wait_for_selector('#pending:enabled', state='attached')
        return page

    def until(self, check):
        end = time.monotonic() + 15
        while not check():
            self.assertLess(time.monotonic(), end)
            self.browser.contexts[-1].pages[0].wait_for_timeout(50)

    def test_the_switch_the_test_and_the_list_work_on_every_screen(self):
        for size in (None, *SIZES):
            with self.subTest(size=size):
                page = self.open(APP_PATH + '#notifications', size)
                toggle, feedback = page.locator('#notify-on'), page.locator('#notify-feedback')
                toggle.wait_for()
                self.assertFalse(toggle.is_checked())
                self.assertNotIn('#notifications', page.url)
                toggle.check()
                self.until(lambda: len(self.names()) == 1)
                for answer, words in ((201, 'Sent.'), (403, 'code 403')):
                    self.provider.answers.append((answer, {}))
                    page.locator('#notify-test:enabled').click()
                    feedback.get_by_text('Sending').wait_for()
                    self.look(time.time())
                    feedback.get_by_text(words).wait_for()
                    self.assertEqual(len(self.woken()), 1)
                for more in page.locator('.notify-more>summary').all():
                    more.click()
                page.locator('#notify-devices').get_by_text('(this device)').wait_for()
                if size:
                    page.wait_for_timeout(250)
                    self.assertEqual((page.evaluate(SIDEWAYS), page.evaluate(TARGETS)), ([], []))
                    self.assertEqual(page.evaluate('() => { const menu = document.querySelector("#settings-menu"); return menu.scrollWidth - menu.clientWidth; }'), 0)
                page.locator('#notify-devices button').click()
                self.until(lambda: not self.names())
                page.locator('#notify-on:not(:checked)').wait_for()
                self.assertIsNone(page.evaluate('localStorage.getItem("test-endpoint")'))
                self.assertEqual(self.problems, [])
                page.context.close()

    def test_coming_back_repairs_what_the_browser_or_the_hub_lost_and_respects_a_removal(self):
        page = self.open(APP_PATH + '#notifications')
        page.locator('#notify-on').check()
        self.until(lambda: len(self.names()) == 1)
        address = lambda: next(iter(self.hub.notifier.kept['devices'].values()), {}).get('endpoint')

        def back():
            page.evaluate('document.dispatchEvent(new Event("visibilitychange"))')

        # The browser gave the registration another address.
        page.evaluate('localStorage.setItem("test-endpoint", "https://fcm.googleapis.com/fcm/send/moved")')
        back()
        self.until(lambda: address() == CHROME + 'moved')
        self.assertEqual(len(self.names()), 1)
        # The service said that it ended.
        self.provider.answers.append((410, {}))
        self.ask()
        self.look(1)
        self.assertEqual(self.names(), [])
        back()
        self.until(lambda: len(self.names()) == 1)
        self.provider.answers.append((410, {}))
        page.locator('#notify-test:enabled').click()
        page.locator('#notify-feedback').get_by_text('Sending').wait_for()
        self.look(time.time())
        page.locator('#notify-feedback').get_by_text('was renewed').wait_for()
        self.assertEqual(len(self.names()), 1)
        # The hub lost its state.
        shutil.rmtree(self.hub.notifier.folder)
        self.start()
        page.reload()
        self.until(lambda: len(self.names()) == 1)
        # Somebody took it off the list: it stays off.
        self.drop(self.ids()[0])
        back()
        self.until(lambda: page.evaluate('localStorage.getItem("test-endpoint")') is None)
        page.reload()
        page.wait_for_selector('#pending:enabled', state='attached')
        page.wait_for_timeout(500)
        self.assertEqual((self.names(), self.problems), ([], []))

    def test_a_device_of_an_older_hub_moves_to_the_apps_own_worker(self):
        # BUG: the worker was registered for the whole address, so Android showed its notifications as the browser's.
        scopes = "navigator.serviceWorker.getRegistrations().then(list => list.map(item => new URL(item.scope).pathname).sort())"
        former = CHROME + 'former'
        former_id, kept, ids = named(former), self.hub.notifier.kept, self.ids
        key = self.request('/api/notifications/key', 'POST', {'on': True})[0]['key']

        def older_hub(page, on=True):
            """What 1.4.1 left behind in this browser, on a page of the hub that has no script."""
            page.goto(f'http://127.0.0.1:{self.server.server_port}/api/config')
            page.evaluate("""async mine => {
              localStorage.clear();
              for (const item of await navigator.serviceWorker.getRegistrations()) await item.unregister();
              const {installing} = await navigator.serviceWorker.register('/sw.js');
              await new Promise(resolve => { installing.onstatechange = () => installing.state === 'activated' && resolve(); });
              if (!mine) return;
              localStorage.setItem('former-endpoint', mine.endpoint);
              localStorage.setItem('asset-hub-notifications', JSON.stringify({id: mine.id, key: mine.key}));
            }""", {'endpoint': former, 'id': former_id, 'key': key} if on else None)
            self.assertEqual(page.evaluate(scopes), ['/'])

        def app(page):
            page.goto(f'http://127.0.0.1:{self.server.server_port}{APP_PATH}')
            page.wait_for_selector('#pending:enabled', state='attached')

        def moved(page):
            self.until(lambda: page.evaluate(scopes) == ['/assethub/'])
            self.assertIsNone(page.evaluate('localStorage.getItem("former-endpoint")'))
            now = page.evaluate('localStorage.getItem("test-endpoint")')
            self.assertEqual((ids(), self.names()), ([former_id], ['Windows · Edge']))
            self.assertEqual(kept['devices'][former_id]['endpoint'], now)
            # BUG: every try registered with the browser anew, and an earlier one could still arrive.
            self.assertEqual(page.evaluate('localStorage.getItem("test-count")'), '1')
            self.assertEqual(page.evaluate('JSON.parse(localStorage.getItem("asset-hub-notifications")).id'), ids()[0])
            self.assertEqual(page.evaluate('navigator.serviceWorker.ready.then(ready => new URL(ready.scope).pathname)'), '/assethub/')
            self.look(1)
            self.woken()
            self.ask()
            self.look(time.time())
            self.assertEqual(self.woken(), [now])
            page.locator('#hub-settings').click()
            page.locator('#notify-on:checked').wait_for(state='attached')

        page = self.open()
        context = page.context
        # What gets lost on the way: the page or the connection, before or after the hub has made the change.
        for lost, arrives in ((None, True), ('page', False), ('page', True), ('connection', False), ('connection', True)):
            with self.subTest(lost=lost, arrives=arrives):
                for device in ids():
                    self.drop(device)
                older_hub(page)
                self.turn_on(former, 'Windows · Edge')
                kept['turns'].clear()
                if lost:
                    stopped = []

                    def stop(route):
                        if arrives:
                            route.fetch()
                        stopped.append(route)
                        if lost == 'connection':
                            route.abort()

                    page.route('**/api/notifications/device', stop)
                    app(page)
                    self.until(lambda: stopped)
                    self.assertEqual((ids(), kept['devices'][former_id]['endpoint'] == former), ([former_id], not arrives))
                    self.assertEqual(page.evaluate(scopes), ['/', '/assethub/'])
                    # BUG: the browser gave the new one up when the answer got lost, so what the hub sent went nowhere.
                    page.wait_for_timeout(300)
                    self.look(1)
                    self.woken()
                    self.ask()
                    self.look(time.time())
                    self.assertEqual(self.woken(), [page.evaluate(f'localStorage.getItem("{"test" if arrives else "former"}-endpoint")')])
                    page.close()
                    page = context.new_page()
                    page.on('pageerror', lambda error: self.problems.append(error.stack))
                app(page)
                moved(page)
                if lost:
                    # The first request comes through after all.
                    before = dict(kept['devices'][former_id])
                    self.turn_on(**stopped[0].request.post_data_json)
                    self.assertEqual((ids(), kept['devices'][former_id]), ([former_id], before))
        with self.subTest('removed on another device, so it stays off'):
            for device in ids():
                self.drop(device)
            older_hub(page)
            app(page)
            self.until(lambda: page.evaluate(scopes) == ['/assethub/'])
            self.assertEqual((ids(), page.evaluate('localStorage.getItem("former-endpoint")')), ([], None))
        with self.subTest('never turned on'):
            older_hub(page, on=False)
            app(page)
            self.until(lambda: page.evaluate(scopes) == ['/assethub/'])
            self.assertEqual((ids(), page.evaluate('localStorage.getItem("test-endpoint")')), ([], None))
        self.assertEqual(self.problems, [])

    def test_a_lost_answer_while_turning_on_is_settled_by_itself(self):
        # BUG: the switch went off when the answer got lost, while the hub had this device on its list.
        for arrives in (True, False):
            with self.subTest(arrives=arrives):
                page = self.open(APP_PATH + '#notifications')
                away, sent = [True], []

                def lose(route):
                    sent.append(route.request.post_data_json)
                    if arrives and away:
                        route.fetch()
                    route.abort() if away else route.continue_()

                page.route('**/api/notifications/device', lose)
                page.locator('#notify-on').click()
                page.locator('#notify-help').get_by_text('has not answered yet').wait_for()
                self.assertTrue(page.locator('#notify-on').is_checked())
                self.assertTrue(page.locator('#notify-test').is_disabled())
                self.assertTrue(page.locator('#notify-feedback').is_hidden())
                away.clear()
                page.locator('#notify-test:enabled').wait_for()
                self.assertEqual({(body['id'], body['turn']) for body in sent}, {(self.ids()[0], 1)})
                self.assertEqual(self.problems, [])
                self.drop(self.ids()[0])
                page.context.close()

    def test_turning_off_also_ends_a_request_that_is_still_on_its_way(self):
        # BUG: the switch went off, and the request it had given up turned notifications on again when it came in.
        page = self.open(APP_PATH + '#notifications')
        away, sent = [True], []

        def lose(route):
            sent.append(route.request)
            route.abort() if away else route.continue_()

        for address in ('**/api/notifications/device', '**/api/notifications/device?*'):
            page.route(address, lose)
        page.locator('#notify-on').click()
        page.locator('#notify-help').get_by_text('has not answered yet').wait_for()
        # Off at once, also while the hub does not answer.
        page.locator('#notify-on').click()
        page.locator('#notify-on:not(:checked)').wait_for()
        self.until(lambda: page.evaluate('localStorage.getItem("test-endpoint")') is None)
        self.until(lambda: sent[-1].method == 'DELETE')
        away.clear()
        self.until(lambda: not page.evaluate('JSON.parse(localStorage.getItem("asset-hub-notifications")).pending'))
        self.turn_on(expected=409, **sent[0].post_data_json)
        self.assertEqual(self.names(), [])
        # Turning it on again is a change of its own.
        page.locator('#notify-on').check()
        self.until(lambda: self.names())
        self.assertEqual(self.device(self.names()[0])['turn'], 3)

    def test_a_refused_device_keeps_nothing_and_a_failed_move_counts_as_on(self):
        with patch.object(hub_config, 'MAX_DEVICES', 0):
            page = self.open(APP_PATH + '#notifications')
            page.locator('#notify-on').click()
            page.locator('#notify-feedback').get_by_text('devices can have').wait_for()
            self.assertFalse(page.locator('#notify-on').is_checked())
            self.until(lambda: page.evaluate('localStorage.getItem("test-endpoint")') is None)
        page.locator('#notify-on').check()
        self.until(lambda: self.names())
        page.locator('#notify-test:enabled').wait_for()
        page.evaluate('localStorage.setItem("test-endpoint", "https://fcm.googleapis.com/fcm/send/moved")')
        page.route('**/api/notifications/device', lambda route: route.abort(), times=1)
        page.evaluate('document.dispatchEvent(new Event("visibilitychange"))')
        page.locator('#notify-test:disabled').wait_for()
        self.assertTrue(page.locator('#notify-on').is_checked())
        # Without anything the user does.
        self.until(lambda: next(iter(self.hub.notifier.kept['devices'].values()))['endpoint'] == CHROME + 'moved')
        page.locator('#notify-test:enabled').wait_for()

    def test_what_stands_in_the_way_is_explained(self):
        denied = PUSH_SERVICE + ';Object.defineProperty(Notification, "permission", {get: () => "denied"})'
        ipad = PUSH_SERVICE + ';Object.defineProperty(navigator, "maxTouchPoints", {get: () => 5})'
        safari = 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Safari/605.1.15'
        for words, options in (('blocks', {'script': denied}), ('Home Screen', {'script': ipad, 'user_agent': safari}),
                               ('cannot show', {'script': 'delete window.PushManager'})):
            page = self.open(APP_PATH + '#notifications', **options)
            page.locator('#notify-help').get_by_text(words).wait_for()
            self.assertTrue(page.locator('#notify-on').is_disabled())
            page.context.close()
        self.hub.notifier.signer = None
        self.open(APP_PATH + '#notifications').locator('#notify-help').get_by_text('openssl').wait_for()

    def test_a_push_reaches_the_worker_and_a_tap_brings_the_open_app_to_its_inbox(self):
        self.ask()
        page = self.open(size='phone')
        page.evaluate('navigator.serviceWorker.ready.then(() => true)')
        page.reload()
        page.wait_for_selector('#pending:enabled', state='attached')
        self.until(lambda: page.evaluate('Boolean(navigator.serviceWorker.controller)'))
        tools = page.context.new_cdp_session(page)
        versions = []
        tools.on('ServiceWorker.workerRegistrationUpdated', lambda event: versions.extend(event['registrations']))
        tools.send('ServiceWorker.enable')
        self.until(lambda: versions)
        worker = page.context.service_workers[0]
        # The worker's notifications stay in the worker: a real one would appear on the PC that runs the tests.
        worker.evaluate('''() => {
          let shown = [];
          registration.showNotification = async title => { shown = [{title, close() { shown = []; }}]; };
          registration.getNotifications = async () => shown;
        }''')
        site = f'http://127.0.0.1:{self.server.server_port}'
        tools.send('ServiceWorker.deliverPushMessage', {'origin': site, 'registrationId': versions[0]['registrationId'], 'data': ''})
        shown = 'registration.getNotifications().then(list => list.map(item => item.title))'
        self.until(lambda: worker.evaluate(shown) == ['Review requests'])
        # On the files, then with a request open: both times the tap ends at the list.
        page.locator('#touch-nav [data-screen=files]').click()
        tap = '''async () => {
          WindowClient.prototype.focus = async function() { return this; };
          const [notification] = await registration.getNotifications();
          dispatchEvent(Object.assign(new ExtendableEvent('notificationclick'), {notification}));
        }'''
        worker.evaluate(tap)
        page.locator('#inbox-cards .queue-open').wait_for()
        self.assertEqual(page.evaluate('document.documentElement.dataset.screen'), 'review')
        page.locator('#inbox-cards .queue-open').click()
        self.until(lambda: page.evaluate('"detail" in document.documentElement.dataset'))
        page.evaluate('navigator.serviceWorker.dispatchEvent(new MessageEvent("message", {data: {open: "inbox"}}))')
        self.until(lambda: not page.evaluate('"detail" in document.documentElement.dataset'))
        self.assertEqual((page.evaluate('document.documentElement.dataset.screen'), self.problems), ('review', []))

    def test_inside_another_page_the_hub_offers_its_own_window(self):
        page = self.open()
        page.set_content('<p>Other tool</p>')
        site = f'http://127.0.0.1:{self.server.server_port}'
        with patch.object(self.hub.paths, 'embed_origins', [site]):
            page.goto(site + '/api/config')
            page.evaluate(f'''() => {{ const frame = document.createElement('iframe'); frame.src = '{site}{APP_PATH}#notifications'; frame.width = 900; frame.height = 700; document.body.append(frame); }}''')
            frame = page.frame_locator('iframe')
            frame.locator('#notify-window').wait_for()
            self.assertTrue(frame.locator('#notify-on').is_disabled())
            self.assertEqual(frame.locator('#notify-window').get_attribute('href'), APP_PATH + '#notifications')


if __name__ == '__main__':
    unittest.main()
