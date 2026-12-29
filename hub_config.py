"""How this hub and the outside reach each other: AI tools through MCP, a phone through a private Tailscale address,
and the notifications the hub sends to devices that asked for them.

An installed hub checks an update against its own list of file names, so a new module here would stop every
older install from updating. That is why the phone and notification parts live in this file.
"""

from base64 import urlsafe_b64encode
import ctypes
from functools import cached_property
from hashlib import sha256
from http.client import HTTPException
import ipaddress
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import threading
import time
from traceback import extract_tb
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from catalog import HubError
from hub_i18n import msg
from hub_update import read_object, write_object

HOME = Path(__file__).resolve().parent
TOOL_NAME = 'game-asset-hub'
CLIENTS = ('omp', 'claude', 'codex', 'cursor', 'generic')


def mcp_config(client, root, config_path=None, *, state_dir=None, title=None):
    args = ['-B', str(HOME / 'mcp_server.py'), '--root', str(root)]
    if config_path is not None:
        args.extend(('--config', str(config_path)))
    else:
        args.append('--no-config')
    if state_dir is not None:
        args.extend(('--state-dir', str(state_dir)))
    if title is not None:
        args.extend(('--title', title))
    entry = dict(command=sys.executable, args=args)
    if client in ('omp', 'claude'):
        entry['type'] = 'stdio'
    return {('mcp_servers' if client == 'codex' else 'mcpServers'): {TOOL_NAME: entry}}


def mcp_snippets(root, config_path=None, **overrides):
    snippets = {}
    for client in CLIENTS[:-1]:
        config = mcp_config(client, root, config_path, **overrides)
        if client == 'codex':
            entry = config['mcp_servers'][TOOL_NAME]
            snippets[client] = f'[mcp_servers.{TOOL_NAME}]\n' + '\n'.join(
                f'{key} = {json.dumps(value, ensure_ascii=False)}' for key, value in entry.items()) + '\n'
        else:
            snippets[client] = json.dumps(config, ensure_ascii=False, indent=2) + '\n'
    # One file of the project loads the add-on from here, so an update of the hub updates it too.
    addon = (HOME / 'static/omp/game-asset-hub.js').as_posix()
    snippets['addon'] = f'export {{default}} from {json.dumps(addon, ensure_ascii=False)};\n'
    return snippets


def cli_overrides(config, state_dir, title, embed_origins=None):
    return {**config, **{key: value for key, value in (('state_dir', state_dir), ('title', title),
                                                       ('embed_origins', embed_origins)) if value is not None}}


LOOPBACK = ('127.0.0.1', 'localhost')
HTTPS_PORTS = (443, *range(8443, 8463))
# The addresses Tailscale gives to the devices of a private network.
TAILNET = tuple(map(ipaddress.ip_network, ('100.64.0.0/10', 'fd7a:115c:a1e0::/48')))
# Places the installers use without adding them to PATH.
PLACES = {'win32': ('Tailscale/tailscale.exe',), 'darwin': ('/Applications/Tailscale.app/Contents/MacOS/Tailscale',)}
STATES = {'NeedsLogin': 'signed_out', 'NoState': 'signed_out', 'NeedsMachineAuth': 'approval', 'Running': 'ready', 'Starting': 'starting'}


class PhoneError(RuntimeError):
    """What Tailscale said. `link` is the page where the tailnet's owner allows HTTPS addresses."""

    def __init__(self, message, link=None):
        super().__init__(message)
        self.link = link


def tailscale():
    found = shutil.which('tailscale')
    for place in PLACES.get(sys.platform, ()):
        if not found and (path := Path(os.environ.get('ProgramFiles', '/'), place)).is_file():
            found = str(path)
    return found


def run_quietly(command):
    return subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            encoding='utf-8', errors='replace', creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == 'win32' else 0)


def ask_tailscale(*arguments, timeout=10):
    """One question to Tailscale, answered in JSON. None when its service does not answer."""
    program = tailscale()
    if program is None:
        return None
    process = run_quietly([program, *arguments])
    try:
        text, _ = process.communicate(timeout=timeout)
        if process.returncode:
            return None
        # Warnings come before the answer in the same stream. Without any settings the answer is the word null.
        return {} if text.split()[-1:] == ['null'] else json.loads(text[text.index('{'):])
    except (subprocess.TimeoutExpired, ValueError):
        return None
    finally:
        process.kill()
        process.wait()


def served():
    """Every web address Tailscale passes to this PC: (name, port, https, public, mount, target), and every port in use."""
    config = ask_tailscale('serve', 'status', '--json')
    if config is None:  # Not the same as nothing in use: a port that looks free here could be another program's.
        raise PhoneError(msg('phone_no_answer'))
    rows = []
    for part in (config, *(config.get('Foreground') or {}).values()):
        for address, site in (part.get('Web') or {}).items():
            name, _, port = address.rpartition(':')
            secure = bool(((part.get('TCP') or {}).get(port) or {}).get('HTTPS'))
            public = bool((part.get('AllowFunnel') or {}).get(address))
            rows += [(name, int(port), secure, public, mount, handler.get('Proxy') or '') for mount, handler in (site.get('Handlers') or {}).items()]
    taken = {int(port) for part in (config, *(config.get('Foreground') or {}).values()) for port in part.get('TCP') or {}}
    return rows, taken


def leads_here(target, port):
    try:
        found = urlsplit(target if '//' in target else f'http://{target}')
        return found.hostname in LOOPBACK and (found.port or 80) == port and found.path in ('', '/')
    except ValueError:
        return False


def leading_here(port):
    """Every HTTPS address that ends at a server on this PC: (public, address), the shortest first."""
    return sorted(((public, f'https://{name}' + ('' if https == 443 else f':{https}'))
                   for name, https, secure, public, mount, target in served()[0] if secure and mount == '/' and leads_here(target, port)),
                  key=lambda row: len(row[1]))


def phone_addresses(port):
    """The ones only the owner's own devices can open. An address that Funnel opened to the internet never counts."""
    return [address for public, address in leading_here(port) if not public]


def phone_state(port, accepted=None, made=None):
    """What stands between this app and a phone. `accepted` is the address this project turned on, `made` one this app added."""
    if tailscale() is None:
        return {'state': 'missing'}
    status = ask_tailscale('status', '--json', '--peers=false')
    if status is None:
        return {'state': 'stopped'}
    state = STATES.get(status.get('BackendState'), 'stopped')
    name = ((status.get('Self') or {}).get('DNSName') or '').rstrip('.')
    if state != 'ready':
        return {'state': state, 'login': status.get('AuthURL') or None}
    if not name:
        return {'state': 'no_name'}
    try:
        found, taken = phone_addresses(port), served()[1]
    except PhoneError:
        return {'state': 'stopped'}
    if accepted in found:
        return {'state': 'on', 'address': accepted, 'added': accepted == made}
    if found:
        return {'state': 'ready', 'address': found[0], 'command': None}
    https = next((number for number in HTTPS_PORTS if number not in taken), None)
    if https is None:
        return {'state': 'full'}
    return {'state': 'ready', 'address': f'https://{name}' + ('' if https == 443 else f':{https}'),
            'command': ' '.join(['tailscale', *turn_on_arguments(port, https)])}


def turn_on_arguments(port, https):
    return ['serve', '--bg', f'--https={https}', f'http://127.0.0.1:{port}']


def change_tailscale(arguments, timeout):
    """Run one change. Tailscale waits while its owner has not allowed HTTPS yet, so its link is passed on instead."""
    lines, process = [], run_quietly([tailscale(), *arguments])
    reader = threading.Thread(target=lambda: lines.extend(iter(process.stdout.readline, '')), daemon=True)
    reader.start()
    until, link = time.monotonic() + timeout, None
    while reader.is_alive() and time.monotonic() < until and link is None:
        reader.join(0.1)
        link = consent_link(lines)
    try:
        # It closes its output a moment before it ends.
        process.wait(0 if reader.is_alive() else 5)
        running = False
    except subprocess.TimeoutExpired:
        running = True
        process.kill()
        process.wait()
    reader.join(1)
    if not reader.is_alive():
        process.stdout.close()
    link = link or consent_link(lines)
    said = '\n'.join(line.strip() for line in lines if line.strip())
    if link:
        raise PhoneError(said, link)
    if running or process.returncode:
        raise PhoneError(said or msg('phone_no_answer'))


def consent_link(lines):
    # The line can still be arriving, so only a finished one counts.
    return next((match[0] for line in list(lines) if line.endswith('\n') and (match := re.search(r'https://\S+/f/\S+', line))), None)


def phone_on(port):
    """Return a private address of this server and whether it had to be added."""
    now = phone_state(port)
    if now['state'] != 'ready':
        raise PhoneError(msg('phone_not_ready'))
    if now['command']:
        change_tailscale(turn_on_arguments(port, https_port(now['address'])), 60)
        if now['address'] not in phone_addresses(port):
            raise PhoneError(msg('phone_no_answer'))
    return now['address'], bool(now['command'])


def phone_off(port, address):
    """Remove the address this app added, unless someone has pointed it elsewhere since."""
    if any(row[1] == address for row in leading_here(port)):
        change_tailscale(['serve', f'--https={https_port(address)}', '--set-path=/', 'off'], 20)


def https_port(address):
    return urlsplit(address).port or 443


def forwarded(headers):
    """Whether another program passed this request on. Tailscale always says for whom it asks."""
    return any(name.lower() == 'forwarded' or name.lower().startswith(('x-forwarded-', 'tailscale-')) for name in headers.keys())


def from_own_device(headers):
    """Whether Tailscale names a device of the private network, not a visitor from the internet.

    Older versions do not mark what comes through Funnel, but every version puts the visitor's address here itself.
    """
    if 'Tailscale-Funnel-Request' in headers:
        return False
    try:
        device = ipaddress.ip_address(', '.join(headers.get_all('X-Forwarded-For', [])))
    except ValueError:
        return False
    return any(device in network for network in TAILNET)


class PhoneDoor:
    """Whether the address a project turned on is still private. Without an address, the private ones that lead to a port.

    Asking starts a program, which can take seconds on a busy PC. So nobody waits once the answer was yes: it counts on while
    it is asked again beside the requests. A clear no ends it at once, and silence from Tailscale does after TRUST seconds.
    """
    FRESH, TRUST, DENIED = 10, 300, 2

    def __init__(self):
        self.lock = threading.Condition()
        self.known = None  # (address, port), the answer, when it was asked, when Tailscale last confirmed it
        self.asking = False

    def private(self, address, port):
        key = address, port
        with self.lock:
            while True:
                known, now = self.known, time.monotonic()
                mine = known is not None and known[0] == key
                if mine and known[1] and now - known[3] < self.TRUST:
                    if now - known[2] >= self.FRESH and not self.asking:
                        self.asking = True
                        threading.Thread(target=self.ask, args=(key, known), daemon=True).start()
                    return known[1]
                if mine and not known[1] and now - known[2] < self.DENIED:
                    return False
                if not self.asking:
                    self.asking = True
                    break
                self.lock.wait()  # One question at a time: its answer is for everyone.
        return self.ask(key, None)

    def ask(self, key, last):
        """Ask Tailscale once. `last` is the yes this question renews, which one missing answer does not end."""
        private, silent = False, True
        try:
            found = phone_addresses(key[1])
            private, silent = key[0] in found if key[0] else found, False
        except PhoneError:
            pass
        finally:
            with self.lock:
                now = time.monotonic()
                if last is None:
                    self.known = key, private, now, now
                elif self.known is last:
                    self.known = (key, last[1], now, last[3]) if silent else (key, private, now, now)
                self.asking = False
                self.lock.notify_all()
        return private


class DashboardDoor(PhoneDoor):
    """The private addresses of a dashboard that may show the hub. Another program can get one of them at any time, so an
    answer that is no longer fresh does not count: whoever comes then waits for the next one."""
    TRUST = PhoneDoor.FRESH


# Notifications (Web Push, RFC 8030 and RFC 8292). A push carries no content, so the service in between learns nothing
# about the project: the device wakes up and asks this hub itself.
PUSH_HOST = re.compile(r'fcm\.googleapis\.com|updates\.push\.services\.mozilla\.com'
                       r'|(?:[a-z0-9-]{1,63}\.)+(?:push\.apple\.com|notify\.windows\.com)')
PUSH_ENDPOINT = re.compile(r"(https://([a-z0-9.-]{1,253}))/[A-Za-z0-9._~:/?@!$&'()*+,;=%-]*")
PUSH_CONTACT = 'https://github.com/SoftHamzzi/GameAssetHub'
PUSH_TTL = 4 * 3600
TOKEN_LIFE = 12 * 3600
MAX_DEVICES = 20
MAX_TESTS = 4
MAX_TURNS = 100
MAX_CALLS = 4  # pushes that ran over SEND_LIMIT and may still hold a connection, over all services
SEND_LIMIT = 15


def push_origin(endpoint):
    """The push service an address belongs to. None unless it is one of the browsers' own: a page sends the address,
    and the hub must never contact anything else for it."""
    match = PUSH_ENDPOINT.fullmatch(endpoint) if isinstance(endpoint, str) and len(endpoint) <= 2048 else None
    return match[1] if match and PUSH_HOST.fullmatch(match[2]) else None


def write_private(path, data):
    """A new file only its owner can read, from its first moment."""
    path.unlink(missing_ok=True)
    with open(path, 'xb', opener=lambda name, flags: os.open(name, flags, 0o600)) as file:
        file.write(data)


class WindowsBlob(ctypes.Structure):
    _fields_ = [('size', ctypes.c_ulong), ('data', ctypes.POINTER(ctypes.c_char))]


class WindowsSigner:
    """P-256 signatures by Windows itself (CNG). The key at rest is encrypted for this Windows user (DPAPI)."""

    file = 'key.bin'

    def __init__(self):
        self.bcrypt = ctypes.WinDLL('bcrypt')
        self.algorithm = ctypes.c_void_p()
        self.ask('BCryptOpenAlgorithmProvider', ctypes.byref(self.algorithm), 'ECDSA_P256', None, 0)

    def ask(self, name, *arguments):
        if status := getattr(self.bcrypt, name)(*arguments):
            raise OSError(f'{name}: {status & 0xffffffff:#x}')

    @staticmethod
    def protect(name, data):
        kept = ctypes.create_string_buffer(data, len(data))
        source, result = WindowsBlob(len(data), kept), WindowsBlob()
        # 1: never show a window.
        if not getattr(ctypes.WinDLL('crypt32'), name)(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(result)):
            raise OSError(f'{name} failed')
        try:
            return ctypes.string_at(result.data, result.size)
        finally:
            ctypes.WinDLL('kernel32').LocalFree(result.data)

    def create(self, path):
        key, size = ctypes.c_void_p(), ctypes.c_ulong()
        self.ask('BCryptGenerateKeyPair', self.algorithm, ctypes.byref(key), 256, 0)
        try:
            self.ask('BCryptFinalizeKeyPair', key, 0)
            blob = ctypes.create_string_buffer(104)
            self.ask('BCryptExportKey', key, None, 'ECCPRIVATEBLOB', blob, len(blob), ctypes.byref(size), 0)
        finally:
            self.bcrypt.BCryptDestroyKey(key)
        write_private(path, self.protect('CryptProtectData', blob.raw))

    def read(self, path):
        blob = self.protect('CryptUnprotectData', path.read_bytes())
        if len(blob) != 104:
            raise OSError('not a P-256 key')
        return blob

    def public(self, path):
        return b'\4' + self.read(path)[8:72]  # The blob is a header of 8 bytes, then X, Y and the secret number.

    def sign(self, path, data):
        blob, key, size = self.read(path), ctypes.c_void_p(), ctypes.c_ulong()
        self.ask('BCryptImportKeyPair', self.algorithm, None, 'ECCPRIVATEBLOB', ctypes.byref(key), blob, len(blob), 0)
        try:
            signature = ctypes.create_string_buffer(64)
            self.ask('BCryptSignHash', key, None, sha256(data).digest(), 32, signature, 64, ctypes.byref(size), 0)
        finally:
            self.bcrypt.BCryptDestroyKey(key)
        return signature.raw


class OpensslSigner:
    """P-256 signatures by the openssl program, for systems without one of their own that Python can reach."""

    file = 'key.pem'

    def __init__(self, program):
        self.program = program

    def run(self, *arguments, data=b''):
        try:
            done = subprocess.run([self.program, *map(str, arguments)], input=data, capture_output=True, timeout=20,
                                  creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == 'win32' else 0)
        except subprocess.TimeoutExpired as exc:
            raise OSError('openssl does not answer') from exc
        if done.returncode or not done.stdout:
            raise OSError('openssl refused')
        return done.stdout

    def create(self, path):
        write_private(path, self.run('ecparam', '-name', 'prime256v1', '-genkey', '-noout'))

    def public(self, path):
        return self.run('ec', '-in', path, '-pubout', '-outform', 'DER')[-65:]

    def sign(self, path, data):
        # openssl writes two whole numbers in DER; the token holds both as 32 bytes.
        der, numbers, at = self.run('dgst', '-sha256', '-sign', path, data=data), [], 2
        for _ in range(2):
            end = at + 2 + der[at + 1]
            numbers.append(int.from_bytes(der[at + 2:end]).to_bytes(32))
            at = end
        return b''.join(numbers)


def push_signer():
    if sys.platform == 'win32':
        return WindowsSigner()
    program = shutil.which('openssl')
    return OpensslSigner(program) if program else None


def base64url(data):
    return urlsafe_b64encode(data).rstrip(b'=').decode('ascii')


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *_):
        return None


push_service = build_opener(NoRedirect)


def wake(endpoint, authorization, ttl, topic):
    """One empty push. Returns the answer's status, 0 without one, and how long the service asks to wait."""
    request = Request(endpoint, data=b'', method='POST', headers={
        'Authorization': authorization, 'TTL': str(ttl), 'Urgency': 'normal', 'Topic': topic,
        'Content-Type': 'application/octet-stream', 'User-Agent': 'GameAssetHub'})
    try:
        with push_service.open(request, timeout=10) as response:
            return response.status, 0
    except HTTPError as exc:
        with exc:
            after = exc.headers.get('Retry-After', '')
            return exc.code, int(after) if re.fullmatch(r'[0-9]{1,6}', after) else 0
    except (OSError, HTTPException, ValueError):
        return 0, 0


class Notifier:
    """The devices that asked to hear about new review requests, and the pushes to them.

    Requests are saved by this server and by the MCP processes of AI tools. The server alone sends, after it sees a
    new request in the review file, so one saved batch is one push to each device, whoever saved it. All pushes, tests
    too, are made one after another by the thread in `run`, so no request to the hub waits for a push service.
    `requests()` returns when each request came, all of them and those still waiting. `approval()` returns the
    private address that other devices may use now.
    """

    def __init__(self, folder, review_file, requests, approval):
        self.folder, self.review_file, self.requests, self.approval = folder, review_file, requests, approval
        self.lock = threading.RLock()
        self.changed = threading.Event()
        self.problems, self.tests, self.tokens, self.calls = {}, {}, {}, {}
        self.seen = self.stamp = None
        self.waiting = set()

    @cached_property
    def signer(self):
        return push_signer()

    @cached_property
    def kept(self):
        # `queue` holds the notices that are not settled yet, beside the time of the newest request they tell about.
        # Both are saved together, so a restart never loses a notice. At worst it is sent twice.
        # `turns` holds the number of the newest change each device made to its own registration. It stays after the
        # device has left, so a late copy of an older request brings nothing back.
        return {'devices': {}, 'turns': {}, 'expired': [], 'told': '', 'queue': {}, **read_object(self.folder / 'devices.json')}

    def keep(self):
        write_object(self.folder / 'devices.json', self.kept)

    @cached_property
    def key(self):
        """The public half of the key. None until a device first asks for notifications, or when it cannot be read."""
        path = self.signer and self.folder / self.signer.file
        try:
            return base64url(self.signer.public(path)) if path and path.is_file() else None
        except OSError:
            return None

    def status(self):
        with self.lock:
            address, turns = self.approval()[0], self.kept['turns']
            return {'available': self.signer is not None, 'key': self.key,
                    'expired': {device: turns.get(device, 0) for device in self.kept['expired']},
                    'devices': [{'id': device, 'turn': turns.get(device, 0), 'name': entry['name'], 'added': entry['added'],
                                 'paused': entry['address'] not in (None, address), 'problem': self.problems.get(device),
                                 'test': self.tests.get(device)}
                                for device, entry in self.kept['devices'].items()]}

    def make_key(self):
        with self.lock:
            if self.signer is None:
                raise HubError(409, msg('notify_no_openssl'))
            if self.key is None:
                self.folder.mkdir(mode=0o700, parents=True, exist_ok=True)
                (self.folder / '.gitignore').write_text('*\n', encoding='ascii')
                # Every device is tied to the key it was turned on with, so a new key starts a new list.
                for device in list(self.kept['devices']):
                    self.forget(device)
                self.keep()
                self.signer.create(self.folder / self.signer.file)
                self.tokens.clear()
                del self.key
            return {'key': self.key}

    def add(self, data, address):
        """`address` is the private address the device came through, None for this PC.

        A device picks its own `id` and counts its changes in `turn`. Only a higher number changes anything, so it does
        not matter how often, how late or in which order its requests arrive. A new address takes the place of the
        former one in the same entry, and a notice that still waits goes there.
        """
        endpoint, name, device = (data.get(key) for key in ('endpoint', 'name', 'id'))
        turn = self.turn_of(device, data.get('turn'))
        if push_origin(endpoint) is None:
            raise HubError(400, msg('notify_service_unknown'))
        if not isinstance(name, str) or not name.isprintable() or not 1 <= len(name.strip()) <= 60:
            raise HubError(400, msg('check_the_json_format'))
        with self.lock:
            devices, last = self.kept['devices'], self.kept['turns'].get(device, 0)
            if self.key is None:
                raise HubError(409, msg('notify_key_unreadable'))
            if turn == last and device in devices:
                return self.status()
            if turn <= last:
                raise HubError(409, msg('notify_device_unknown'))
            for other in [other for other, entry in devices.items() if other != device and entry['endpoint'] == endpoint]:
                self.forget(other)
            if device not in devices and len(devices) >= MAX_DEVICES:
                self.count(device, turn)
                self.keep()
                raise HubError(409, msg('notify_too_many', p1=MAX_DEVICES))
            if not devices:
                # Only what comes from now on is news.
                self.kept['told'] = max(self.requests()[0], default='')
                self.seen = None
            devices.setdefault(device, {'added': int(time.time())}).update(endpoint=endpoint, name=name.strip(), address=address)
            self.count(device, turn)
            if notice := self.kept['queue'].get(device):
                notice.update(due=0, tries=0)
            self.kept['expired'] = [item for item in self.kept['expired'] if item != device]
            self.problems.pop(device, None)
            self.tests.pop(device, None)
            self.keep()
            self.changed.set()
            return self.status()

    @staticmethod
    def turn_of(device, turn):
        """The number of a change, as JSON or an address carries it. A device of 1.4.1 has made none yet: 0."""
        if isinstance(turn, str) and re.fullmatch(r'[0-9]{1,9}', turn):
            turn = int(turn)
        if type(turn) is not int or not 0 <= turn < 10**9 or not isinstance(device, str) or not re.fullmatch(r'[0-9a-f-]{16,36}', device):
            raise HubError(400, msg('check_the_json_format'))
        return turn

    def count(self, device, turn):
        turns, devices = self.kept['turns'], self.kept['devices']
        turns.pop(device, None)
        turns[device] = turn
        for old in [item for item in turns if item not in devices][:max(0, len(turns) - MAX_TURNS)]:
            del turns[old]

    def forget(self, device):
        for held in (self.kept['devices'], self.kept['queue'], self.problems, self.tests):
            held.pop(device, None)

    def remove(self, device, turn, own):
        """`own`: the device turns itself off, which is a change of its own with the next number. Otherwise somebody
        takes it off the list as they see it there, which does not touch what it did meanwhile."""
        turn = self.turn_of(device, turn)
        with self.lock:
            last = self.kept['turns'].get(device, 0)
            if turn > last if own else turn == last and device in self.kept['devices']:
                self.forget(device)
                if own:
                    self.count(device, turn)
                self.keep()
            return self.status()

    def test(self, endpoint):
        """Queue a test for the device that asks. Only that device knows its own address, no answer of the hub names one.
        `status()` tells how it went."""
        with self.lock:
            device = next((device for device, entry in self.kept['devices'].items() if entry['endpoint'] == endpoint), None)
            if device is None:
                raise HubError(404, msg('notify_device_unknown'))
            if not self.tests.get(device, {}).get('waiting'):
                if sum(test['waiting'] for test in self.tests.values()) >= MAX_TESTS:
                    raise HubError(429, msg('notify_test_busy'))
                self.tests[device] = {'waiting': True, 'problem': None}
            self.changed.set()
            return self.status()

    def authorization(self, origin):
        now = time.time()
        token, until = self.tokens.get(origin, ('', 0))
        if not 3600 < until - now <= TOKEN_LIFE:
            until = int(now) + TOKEN_LIFE
            claims = {'typ': 'JWT', 'alg': 'ES256'}, {'aud': origin, 'exp': until, 'sub': PUSH_CONTACT}
            text = '.'.join(base64url(json.dumps(part, separators=(',', ':')).encode('ascii')) for part in claims)
            token = f'{text}.{base64url(self.signer.sign(self.folder / self.signer.file, text.encode("ascii")))}'
            self.tokens[origin] = token, until
        return f'vapid t={token}, k={self.key}'

    def call(self, origin, *push):
        """`wake`, with one limit for all of it: looking up a name, or an answer that comes in drops, has none of its own."""
        self.calls = {place: call for place, call in self.calls.items() if call.is_alive()}
        if origin in self.calls or len(self.calls) >= MAX_CALLS:
            return 0, 0
        answers = []
        self.calls[origin] = call = threading.Thread(target=lambda: answers.append(wake(*push)), daemon=True)
        call.start()
        call.join(SEND_LIMIT)
        return answers[0] if answers else (0, 0)

    def send(self, device, ttl, topic):
        """Wake one device. Returns None when that is settled, or how long the service wants to be left alone first."""
        with self.lock:
            entry = self.kept['devices'].get(device)
            if entry is None:
                return None
            endpoint = entry['endpoint']
            origin = push_origin(endpoint)
            try:
                if origin is None or self.key is None:
                    raise OSError
                authorization = self.authorization(origin)
            except OSError:
                self.problems[device] = msg('notify_key_unreadable')
                return None
        status, after = self.call(origin, endpoint, authorization, ttl, topic)
        with self.lock:
            entry = self.kept['devices'].get(device)
            if entry is None:
                return None
            if entry['endpoint'] != endpoint:
                # The device got another address meanwhile. Only a push that arrived says something about it now.
                return None if 200 <= status < 300 else 0
            if status in (404, 410):
                # The browser may not know yet that its registration ended. Its page asks here and registers again.
                self.forget(device)
                self.kept['expired'] = [*self.kept['expired'], device][-MAX_DEVICES:]
                self.keep()
                return None
            if 200 <= status < 300:
                self.problems.pop(device, None)
                return None
            again = status in (0, 408, 429) or status >= 500
            self.problems[device] = (msg('notify_offline') if not status else msg('notify_busy', p1=status) if again
                                     else msg('notify_refused', p1=status))
            return after if again else None

    def find_news(self, now):
        """Queue a notice for a request that was not there at the last look, and drop those that no longer matter."""
        with self.lock:
            devices, queue = self.kept['devices'], self.kept['queue']
            if not devices:
                return
            try:
                info = self.review_file.stat()
                stamp = info.st_mtime_ns, info.st_size, info.st_ino
            except FileNotFoundError:
                stamp = None
            if self.seen is None or stamp != self.stamp:
                known, self.waiting = self.requests()
                seen = {at for at in known if at <= self.kept['told']} if self.seen is None else self.seen
                new = self.waiting - seen
                self.seen, self.stamp = known, stamp
                if new:
                    # A newer request takes the place of one that is still being tried.
                    queue.update({device: {'at': max(new), 'until': now + PUSH_TTL, 'due': now, 'tries': 0} for device in devices})
                    self.kept['told'] = max(new)
                    self.keep()
            if not queue:
                return
            address = self.approval()[0]
            gone = [device for device, job in queue.items()
                    if job['at'] not in self.waiting or now >= job['until'] or devices[device]['address'] not in (None, address)]
            if gone:
                for device in gone:
                    del queue[device]
                self.keep()

    def next_push(self, now):
        """A test somebody waits for, then a notice that is due."""
        with self.lock:
            tests = ((device, test) for device, test in self.tests.items() if test['waiting'])
            notices = ((device, job) for device, job in self.kept['queue'].items() if job['due'] <= now)
            return next(tests, None) or next(notices, None)

    def look(self, now):
        """Make every push that is due. What a failure means is noted first, so one that ends this look is not the
        first thing the next one does again, and the other devices get theirs."""
        self.find_news(now)
        while push := self.next_push(now):
            device, job = push
            if 'waiting' in job:
                with self.lock:
                    job.update(problem=msg('notify_offline'))
                try:
                    self.send(device, 60, 'test')
                    job.update(problem=self.problems.get(device))
                finally:
                    job.update(waiting=False)
                continue
            with self.lock:
                job['due'] = now + min(5 * 4 ** job['tries'], 300)
                job['tries'] += 1
            after = self.send(device, max(1, int(job['until'] - now)), 'reviews')
            with self.lock:
                if self.kept['queue'].get(device) is not job:
                    continue
                if after is None:
                    del self.kept['queue'][device]
                else:
                    job['due'] = max(job['due'], now + after)
                self.keep()

    def run(self):
        said = set()
        while True:
            self.changed.clear()
            try:
                self.look(time.time())
            except Exception as exc:
                # The next look tries again. Each kind is said once, without its text, which may hold a device's address.
                place = extract_tb(exc.__traceback__)[-1]
                failure = f'{type(exc).__name__} in {place.name}, line {place.lineno}'
                if failure not in said:
                    said.add(failure)
                    print(f'Notifications: {failure}. Trying again.', file=sys.stderr, flush=True)
            self.changed.wait(1 if self.kept['devices'] else None)


def project_identity(repo, config_path=None, state_dir=None):
    """A name for the project a hub shows, the same after every start and different for every project.

    A settings file inside the project names it. One shared from elsewhere needs the project folder too.
    """
    parts = [config_path] if config_path and config_path.is_relative_to(repo) else [config_path, repo] if config_path else [repo]
    return sha256('\0'.join(os.path.normcase(part) for part in (*parts, *([state_dir] if state_dir else []))).encode('utf-8', 'surrogatepass')).hexdigest()
