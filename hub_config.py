"""How other programs and devices reach this hub: AI tools through MCP, a phone through a private Tailscale address.

An installed hub checks an update against its own list of file names, so a new module here would stop every
older install from updating. That is why the phone part lives in this file.
"""

from hashlib import sha256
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
from urllib.parse import urlsplit

from hub_i18n import msg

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
    """Whether the address a project turned on is still private.

    Asking starts a program, which can take seconds on a busy PC. So nobody waits once the answer was yes: it counts on while
    it is asked again beside the requests. A clear no ends it at once, and silence from Tailscale does after TRUST seconds.
    """
    FRESH, TRUST, DENIED = 10, 300, 2

    def __init__(self):
        self.lock = threading.Condition()
        self.known = None  # (address, port), private, when it was asked, when Tailscale last confirmed it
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
                    return True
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
            private, silent = key[0] in phone_addresses(key[1]), False
        except PhoneError:
            pass
        finally:
            with self.lock:
                now = time.monotonic()
                if last is None:
                    self.known = key, private, now, now
                elif self.known is last:
                    self.known = (key, True, now, last[3]) if silent else (key, private, now, now)
                self.asking = False
                self.lock.notify_all()
        return private


def project_identity(repo, config_path=None, state_dir=None):
    """A name for the project a hub shows, the same after every start and different for every project.

    A settings file inside the project names it. One shared from elsewhere needs the project folder too.
    """
    parts = [config_path] if config_path and config_path.is_relative_to(repo) else [config_path, repo] if config_path else [repo]
    return sha256('\0'.join(os.path.normcase(part) for part in (*parts, *([state_dir] if state_dir else []))).encode('utf-8', 'surrogatepass')).hexdigest()
