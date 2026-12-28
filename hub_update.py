"""Local release discovery and installation. The web worker never replaces itself."""

import argparse
from contextlib import contextmanager
import hashlib
from http.client import HTTPConnection, HTTPException
import json
import os
from pathlib import Path, PurePosixPath
import re
import secrets
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
from threading import Event, Lock, Thread
import time
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from zipfile import BadZipFile, ZIP_DEFLATED, ZipFile

from hub_i18n import korean, msg

HOME = Path(__file__).resolve().parent
REPO = 'SoftHamzzi/GameAssetHub'
LATEST = f'https://api.github.com/repos/{REPO}/releases/latest'
ARCHIVE = 'GameAssetHub.zip'
CHECKSUM = ARCHIVE + '.sha256'
PORT_LIMIT = 60  # Seconds.
RELEASE_MARKER = '.assethub-release'
MAX_ARCHIVE = 64 * 1024 * 1024
CHECK_INTERVAL = 6 * 60 * 60
RETRY_INTERVAL = 15 * 60
UPDATE_EXIT = 77
CORE = frozenset(('VERSION', 'server.py', 'hub_update.py', 'mcp_server.py', 'catalog.py',
                  'hub_config.py', 'batch_tools.py', 'ai_bridge.py', 'image_headers.py', 'thumbnails.py',
                  'review_rounds.py', 'index_cache.py', 'language_packs.py',
                  'launch_hub.bat', 'hub_config.example.json', 'README.md', 'README.ko.md', 'LICENSE',
                  'CHANGELOG.md', 'static/index.html', 'static/daylight-interior.hdr', 'hub_i18n.py',
                  'static/i18n.js', 'static/locales/ko.json', 'static/locales/en.json',
                  'static/locales/ja.json', 'static/locales/zh.json'))
VERSION_RE = re.compile(r'(0|[1-9][0-9]{0,8})\.(0|[1-9][0-9]{0,8})\.(0|[1-9][0-9]{0,8})')


class UpdateError(RuntimeError):
    @property
    def message(self):
        return self.args[0]

    def __str__(self):
        return korean(self.message)


def update_issue(value):
    if isinstance(value, dict) or not value:
        return value
    # Releases before localization persisted preformatted strings.
    return msg('could_not_update', p1=msg('check_the_launcher_window'))


def version_key(text):
    match = VERSION_RE.fullmatch(text)
    return tuple(map(int, match.groups())) if match else ()


def version(home=HOME):
    text = (home / 'VERSION').read_text(encoding='ascii').strip()
    if not version_key(text):
        raise UpdateError('VERSION must contain a stable major.minor.patch version.')
    return text


def asset_url(tag, name):
    return f'https://github.com/{REPO}/releases/download/{tag}/{name}'


class GitHubRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urlsplit(newurl)
        if (req.full_url == LATEST or target.scheme != 'https'
                or target.netloc not in ('release-assets.githubusercontent.com', 'objects.githubusercontent.com')):
            raise UpdateError(msg('could_not_verify_the_github_download_url'))
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def github_read(url, limit, *, etag=None, output=None):
    headers = {'User-Agent': 'GameAssetHub', 'Accept': 'application/vnd.github+json'} if url == LATEST else {
        'User-Agent': 'GameAssetHub', 'Accept': 'application/octet-stream'}
    if etag:
        headers['If-None-Match'] = etag
    try:
        with build_opener(GitHubRedirect()).open(Request(url, headers=headers), timeout=8) as response:
            if output is None:
                contents = response.read(limit + 1)
                if len(contents) > limit:
                    raise UpdateError(msg('the_release_response_is_too_large'))
                return contents, response.headers
            remaining = limit
            with output.open('xb') as stream:
                while chunk := response.read(min(remaining + 1, 128 * 1024)):
                    remaining -= len(chunk)
                    if remaining < 0:
                        raise UpdateError(msg('the_update_file_is_too_large'))
                    stream.write(chunk)
            return None, response.headers
    except HTTPError as exc:
        exc.close()
        raise


def read_object(path):
    try:
        value = json.loads(path.read_text(encoding='utf-8'))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def write_object(path, data, *, indent=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent, delete=False) as stream:
        temp = Path(stream.name)
        try:
            json.dump(data, stream, ensure_ascii=False, indent=indent)
            stream.flush()
            stream.close()
            os.replace(temp, path)
        finally:
            temp.unlink(missing_ok=True)


def parse_release(document):
    """Return a stable release, marked incomplete when it lacks the files needed to install it."""
    tag = document.get('tag_name', '')
    if (document.get('draft') is not False or document.get('prerelease') is not False
            or not isinstance(tag, str) or not tag.startswith('v') or not version_key(tag[1:])):
        return None
    notes = document.get('body')
    release = {'tag': tag, 'notes': notes[:24000] if isinstance(notes, str) else ''}
    assets = document.get('assets')
    for name in (ARCHIVE, CHECKSUM):
        matches = [item for item in assets if isinstance(item, dict) and item.get('name') == name] if isinstance(
            assets, list) else []
        if len(matches) != 1 or matches[0].get('browser_download_url') != asset_url(tag, name):
            release['incomplete'] = True
    return release


def newer(release, current):
    tag = release.get('tag', '') if isinstance(release, dict) else ''
    return isinstance(tag, str) and tag.startswith('v') and version_key(tag[1:]) > version_key(current)


def backoff(headers, now):
    def seconds(value):
        try:
            return max(0, int(value))
        except (TypeError, ValueError):
            return 0
    return max(now + RETRY_INTERVAL, now + seconds(headers.get('Retry-After')),
               seconds(headers.get('X-RateLimit-Reset')))


def git(home, *args, permitted=(0,)):
    # Do not let inherited plumbing variables redirect a check or update to someone else's tree.
    env = {key: value for key, value in os.environ.items() if key not in {
        'GIT_DIR', 'GIT_WORK_TREE', 'GIT_COMMON_DIR', 'GIT_INDEX_FILE', 'GIT_NAMESPACE', 'GIT_CONFIG_PARAMETERS',
        'GIT_CONFIG_COUNT'}}
    env.update(GIT_TERMINAL_PROMPT='0', GIT_OPTIONAL_LOCKS='0')
    try:
        result = subprocess.run(['git', '-c', 'core.hooksPath=/dev/null', '-c', 'submodule.recurse=false',
                                 '-C', str(home), *args],
                                stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding='utf-8', errors='replace',
                                env=env, timeout=30, check=False)
    except FileNotFoundError as exc:
        raise UpdateError(msg('install_git_and_reopen_the_launcher_window')) from exc
    except subprocess.TimeoutExpired as exc:
        raise UpdateError(msg('git_did_not_respond_in_time_check')) from exc
    if result.returncode not in permitted:
        raise UpdateError(msg('check_the_git_repository_status_or_remote'))
    return result


def official_remote(url):
    return url.rstrip('/').lower() in {
        f'https://github.com/{REPO}'.lower(), f'https://github.com/{REPO}.git'.lower(),
        f'git@github.com:{REPO}'.lower(), f'git@github.com:{REPO}.git'.lower(),
        f'ssh://git@github.com/{REPO}'.lower(), f'ssh://git@github.com/{REPO}.git'.lower(),
    }


def install_source(home):
    git_dir = next((folder for folder in (home, *home.parents) if os.path.lexists(folder / '.git')), None)
    if git_dir is None:
        if not (home / RELEASE_MARKER).is_file():
            raise UpdateError(msg('copied_installations_are_not_updated_automatically_clone'))
        return 'zip', None
    if git_dir != home or Path(git(home, 'rev-parse', '--show-toplevel').stdout.strip()).resolve() != home:
        raise UpdateError(msg('this_is_a_copy_inside_another_repository'))
    if git(home, 'status', '--porcelain', '--untracked-files=all', '--ignore-submodules=none').stdout.strip():
        raise UpdateError(msg('save_or_commit_your_local_changes_before'))
    branch = git(home, 'symbolic-ref', '--quiet', '--short', 'HEAD', permitted=(0, 1))
    if branch.returncode:
        raise UpdateError(msg('no_git_branch_is_checked_out_switch'))
    if any(Path(git(home, 'rev-parse', '--path-format=absolute', '--git-path', marker).stdout.strip()).exists()
           for marker in ('MERGE_HEAD', 'CHERRY_PICK_HEAD', 'REVERT_HEAD', 'rebase-merge', 'rebase-apply', 'sequencer')):
        raise UpdateError(msg('finish_the_current_git_operation_then_try'))
    remote = git(home, 'config', '--get', f'branch.{branch.stdout.strip()}.remote', permitted=(0, 1)).stdout.strip() or 'origin'
    result = git(home, 'remote', 'get-url', '--', remote, permitted=(0, 2, 128))
    if result.returncode or not official_remote(result.stdout.strip()):
        raise UpdateError(msg('set_the_official_gameassethub_git_repository_as'))
    return 'git', remote


def git_candidate(home, tag, remote, verified=None):
    old = git(home, 'rev-parse', 'HEAD').stdout.strip()
    ref = f'refs/tags/{tag}'
    if verified is None:
        git(home, 'fetch', '--tags', '--no-recurse-submodules', '--', remote)
        # Verify the tag against the configured remote, not a local-only tag of the same name.
        refs = git(home, 'ls-remote', '--exit-code', '--', remote, ref, ref + '^{}').stdout.splitlines()
        remote_refs = dict(line.split('\t', 1)[::-1] for line in refs)
        verified = remote_refs.get(ref + '^{}', remote_refs.get(ref))
    target = git(home, 'rev-parse', '--verify', ref + '^{commit}').stdout.strip()
    if target != verified:
        raise UpdateError(msg('the_current_tag_differs_from_the_official'))
    if git(home, 'merge-base', '--is-ancestor', old, target, permitted=(0, 1)).returncode:
        raise UpdateError(msg('the_release_and_current_branch_have_different'))
    if git(home, 'show', f'{target}:VERSION').stdout.strip() != tag[1:]:
        raise UpdateError(msg('the_git_tag_and_release_version_differ'))
    return old, target


def program_file(name):
    if name == RELEASE_MARKER:
        return True
    parts = name.split('/')
    if (not all(re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_.-]*', part) and not part.endswith('.')
                and part.split('.')[0].upper() not in {'CON', 'PRN', 'AUX', 'NUL',
                        *(f'COM{i}' for i in range(10)), *(f'LPT{i}' for i in range(10))} for part in parts)):
        return False
    if name in CORE:
        return True
    suffix = PurePosixPath(name).suffix
    return parts[0] == 'static' and len(parts) > 1 and suffix in ('.js', '.css', '.html', '.md', '.txt', '.json', '.svg', '.woff2')


def verify_archive(archive, checksum, release, dest):
    match = re.fullmatch(rb'([a-fA-F0-9]{64})(?:[ \t]+\*?GameAssetHub\.zip)?\r?\n?', checksum)
    with archive.open('rb') as stream:
        digest = hashlib.file_digest(stream, 'sha256').hexdigest().encode('ascii')
    if not match or match[1].lower() != digest:
        raise UpdateError(msg('the_update_zips_sha_256_does_not'))
    with ZipFile(archive) as package:
        entries = package.infolist()
        names = {entry.filename for entry in entries}
        if (not (CORE | {RELEASE_MARKER}) <= names or len({name.lower() for name in names}) != len(entries)
                or len(entries) > 1000 or sum(entry.file_size for entry in entries) > MAX_ARCHIVE
                or any(not program_file(entry.filename) or stat.S_IFMT(entry.external_attr >> 16)
                       not in (0, stat.S_IFREG) or entry.flag_bits & 1 for entry in entries)):
            raise UpdateError(msg('the_update_zip_contains_a_disallowed_file'))
        if (package.read('VERSION').decode('ascii').strip() != release['tag'][1:]
                or package.read(RELEASE_MARKER) != b'zip\n'):
            raise UpdateError(msg('the_update_zip_and_release_version_differ'))
        for entry in entries:
            path = dest / entry.filename
            path.parent.mkdir(parents=True, exist_ok=True)
            with package.open(entry) as source, path.open('xb') as target:
                shutil.copyfileobj(source, target)
    return names


def package_release(home, ref, out):
    current = version(home)
    if ref != 'v' + current:
        raise UpdateError('Release tag must match VERSION.')
    log = (home / 'CHANGELOG.md').read_text(encoding='utf-8')
    match = re.search(rf'^## \[{re.escape(current)}\][^\n]*\n(.*?)(?=^## |\Z)', log, re.M | re.S)
    if not match or not match[1].strip():
        raise UpdateError('Add a non-empty release section to CHANGELOG.md.')
    all_files = CORE | {path.relative_to(home).as_posix() for path in (home / 'static').rglob('*') if path.is_file()}
    out.mkdir(parents=True, exist_ok=True)
    with ZipFile(out / ARCHIVE, 'w', compression=ZIP_DEFLATED) as package:
        package.writestr(RELEASE_MARKER, 'zip\n')
        for name in sorted(all_files):
            file = home / name
            if not program_file(name) or file.is_symlink() or not file.is_file():
                raise UpdateError(f'Unexpected packaged file: {name}')
            package.write(file, name)
    with (out / ARCHIVE).open('rb') as stream:
        digest = hashlib.file_digest(stream, 'sha256').hexdigest()
    (out / CHECKSUM).write_text(f'{digest}  {ARCHIVE}\n', encoding='ascii')
    (out / 'release-notes.md').write_text(match[1].strip() + '\n', encoding='utf-8')


class UpdateState:
    def __init__(self, state_dir, home=HOME, reader=None, clock=time.time):
        self.path = state_dir / 'updates.json'
        self.home, self.reader, self.clock = home, reader or github_read, clock
        self.current = version(home)
        self.data = read_object(self.path)
        self.lock = Lock()

    def save(self, **changes):
        self.data.update(changes)
        write_object(self.path, self.data)

    def offer(self):
        release = self.data.get('release')
        return release if newer(release, self.current) and not release.get('incomplete') else None

    def notice(self):
        """Say why a newer release is not offered."""
        release = self.data.get('release')
        if newer(release, self.current) and release.get('incomplete'):
            return msg('the_newer_release_has_no_download_files', p1=release['tag'])
        return ''

    def check(self):
        now = int(self.clock())
        with self.lock:
            next_check = self.data.get('next_check', 0)
            if isinstance(next_check, int) and now < next_check:
                return
            etag = self.data.get('etag')
        try:
            body, headers = self.reader(LATEST, 512 * 1024, etag=etag)
            parsed = json.loads(body)
            release = parse_release(parsed) if isinstance(parsed, dict) else None
            changes = dict(next_check=now + CHECK_INTERVAL, release=release, etag=headers.get('ETag'))
        except HTTPError as exc:
            changes = dict(next_check=backoff(exc.headers, now))
            if exc.code == 404:
                changes.update(release=None, etag=None, next_check=now + CHECK_INTERVAL)
            elif exc.code == 304:
                changes.update(next_check=now + CHECK_INTERVAL)
        except (OSError, ValueError, UpdateError):
            changes = dict(next_check=now + RETRY_INTERVAL)
        with self.lock:
            self.save(**changes)

    def permit(self):
        try:
            kind, _ = install_source(self.home)
            return kind, ''
        except UpdateError as exc:
            return None, exc.message
        except OSError:
            return None, msg('check_the_launcher_window')

    def cached_artifact(self, release):
        cache = self.path.parent / 'update-download.zip'
        with self.lock:
            digest = self.data.get('cached_digest')
            if self.data.get('cached_tag') != release['tag'] or not isinstance(digest, str) or not cache.is_file():
                return None
        return cache, digest.encode('ascii')

    def cached_git(self, release, remote=None):
        with self.lock:
            record = self.data.get('cached_git')
            if (isinstance(record, dict) and record.get('tag') == release['tag']
                    and (remote is None or record.get('remote') == remote)
                    and isinstance(record.get('commit'), str)
                    and re.fullmatch(r'(?:[0-9a-f]{40}|[0-9a-f]{64})', record['commit'])):
                return record['commit']
        return None

    def cache_git(self, release):
        source, remote = install_source(self.home)
        if source != 'git' or self.cached_git(release, remote):
            return
        _, target = git_candidate(self.home, release['tag'], remote)
        with self.lock:
            self.save(cached_git=dict(tag=release['tag'], remote=remote, commit=target))

    def cache_artifact(self, release):
        if self.cached_artifact(release):
            return
        cache = self.path.parent / 'update-download.zip'
        with tempfile.TemporaryDirectory(prefix='assethub-download-') as directory:
            temp = Path(directory)
            archive, checksum = download_release(self, release, temp)
            verify_archive(archive, checksum, release, temp / 'verified')
            copy_atomic(archive, cache)
        with self.lock:
            self.save(cached_tag=release['tag'], cached_digest=checksum.decode('ascii').strip())


class UpdateWorker:
    """Require a fresh clean acknowledgement from each browser before restarting."""
    def __init__(self, state, stop, *, clock=time.monotonic):
        self.state, self.stop, self.clock = state, stop, clock
        self.lock = Lock()
        self.recheck = Event()
        self.tabs = {}
        self.intent = None
        self.installing = False
        self.download_error = ''
        self.writes = 0
        self.started = clock()
        self.source, self.refusal = None, ''

    def status(self):
        with self.lock:
            return self._status()

    def _status(self):
        with self.state.lock:
            release = self.state.offer()
            error = update_issue(self.refusal or self.state.data.get('error')) or (
                release and self.download_error) or self.state.notice()
            return dict(version=self.state.current, update=release, eligible=self.source is not None, managed=True,
                        auto=self.source is not None and self.state.data.get('auto', True),
                        error=error, prepare=self.intent and self.intent[0], installing=self.installing)

    def automatic(self, value):
        if not isinstance(value, bool):
            raise UpdateError(msg('check_the_automatic_update_setting'))
        source, refusal = self.state.permit()
        with self.lock:
            self.source, self.refusal = source, refusal
            if self.installing:
                raise UpdateError(msg('an_update_is_already_in_progress'))
            if not self.source:
                raise UpdateError(self.refusal)
            with self.state.lock:
                self.state.save(auto=value)
            if not value and self.intent and not self.intent[2]:
                self.intent = None
            if value:
                self.recheck.set()
            return self._status()

    def heartbeat(self, body):
        tab, dirty, acknowledged = body.get('tab'), body.get('dirty'), body.get('ack')
        if (not isinstance(tab, str) or not re.fullmatch(r'[0-9a-f-]{36}', tab)
                or not isinstance(dirty, bool) or (acknowledged is not None and not isinstance(acknowledged, str))):
            raise UpdateError(msg('could_not_check_the_browser_state'))
        with self.lock:
            if body.get('close') is True:
                self.tabs.pop(tab, None)
            else:
                self.tabs[tab] = (self.clock(), dirty, acknowledged)
            return self._status()

    def request(self):
        source, refusal = self.state.permit()
        with self.lock:
            self.source, self.refusal = source, refusal
            status = self._status()
            if not self.source:
                raise UpdateError(self.refusal)
            if not status['update']:
                raise UpdateError(msg('there_is_no_new_version_to_install'))
            if not self.installing:
                self.intent = (secrets.token_hex(16), self.clock(), True)
            return self._status()

    @contextmanager
    def writing(self):
        with self.lock:
            if self.installing:
                raise UpdateError(msg('an_update_is_in_progress_save_after'))
            self.writes += 1
        try:
            yield
        finally:
            with self.lock:
                self.writes -= 1

    def step(self):
        now = self.clock()
        with self.lock:
            if self.installing:
                return
            status = self._status()
            with self.state.lock:
                failed = self.state.data.get('failed') == (status['update'] or {}).get('tag')
            # Keep a dirty lease until the tab reports clean or leaves. Hidden tabs can be throttled for minutes.
            self.tabs = {key: tab for key, tab in self.tabs.items() if tab[1] or now - tab[0] < 25}
            if not self.intent and status['auto'] and status['update'] and not failed and now - self.started > 8:
                if (not any(dirty for _, dirty, _ in self.tabs.values())
                        and (self.state.cached_git(status['update']) if self.source == 'git'
                             else self.state.cached_artifact(status['update']))):
                    self.intent = (secrets.token_hex(16), now, False)
            if not self.intent:
                return
            token, started, manual = self.intent
            if not status['update'] or (not manual and now - started > 45):
                self.intent = None
                return
            if self.writes or now - started < 2 or any(dirty or ack != token for _, dirty, ack in self.tabs.values()):
                return
            self.installing = True
            release = status['update']
        try:
            self.stop(release)
        except OSError as exc:
            with self.lock:
                self.intent, self.installing = None, False
            with self.state.lock:
                self.state.save(error=msg('could_not_save_the_update_request'), failed=release['tag'])
            print(f'GameAssetHub update request: {exc}', file=sys.stderr, flush=True)

    def run(self):
        def check_loop():
            retry_download = 0
            while True:
                self.recheck.clear()
                try:
                    source, refusal = self.state.permit()
                    with self.lock:
                        self.source, self.refusal = source, refusal
                    self.state.check()
                    with self.lock:
                        status = self._status()
                    candidate = status['update']
                    if candidate and source and status['auto'] and self.clock() >= retry_download:
                        retry_download = self.clock() + RETRY_INTERVAL
                        if source == 'git':
                            self.state.cache_git(candidate)
                        else:
                            self.state.cache_artifact(candidate)
                        self.download_error = ''
                except (OSError, ValueError, UpdateError, BadZipFile) as exc:
                    # A release that fails verification stays unusable; a network error is just retried.
                    if isinstance(exc, (UpdateError, BadZipFile)):
                        self.download_error = msg('could_not_update', p1=exc.message if isinstance(exc, UpdateError)
                                                  else msg('check_the_launcher_window'))
                    print(f'GameAssetHub update cache: {exc}', file=sys.stderr)
                self.recheck.wait(60)
        Thread(target=check_loop, daemon=True).start()
        while not self.installing:
            self.step()
            time.sleep(0.3)


def linked(path):
    return path.is_symlink() or (os.name == 'nt' and os.path.lexists(path)
                                 and path.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def update_paths(home, names, protected):
    for name in sorted(names, key=lambda name: (name == 'VERSION', name)):
        target = home / name
        if any(linked(path) for path in (target, *target.parents) if path != home and path.is_relative_to(home)):
            raise UpdateError(msg('the_installation_contains_linked_files_reinstall_in'))
        if any(target.is_relative_to(path) or path.is_relative_to(target) for path in protected):
            raise UpdateError(msg('the_program_cannot_be_updated_because_it'))
        if target.exists() and not target.is_file():
            raise UpdateError(msg('a_folder_with_the_same_name_exists'))
        yield name, target


def copy_atomic(source, target):
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as stream:
        temp = Path(stream.name)
        try:
            stream.close()
            shutil.copy2(source, temp)
            os.replace(temp, target)
        finally:
            temp.unlink(missing_ok=True)


@contextmanager
def zip_install(home, staged, names, backup, protected):
    paths = list(update_paths(home, names, protected))
    originals = {}
    changed = []
    for name, target in paths:
        if target.is_file():
            prior = backup / name
            prior.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(target, prior)
            originals[name] = prior
    try:
        for name, target in paths:
            copy_atomic(staged / name, target)
            changed.append((name, target))
        yield
    except BaseException:
        for name, target in reversed(changed):
            if name in originals:
                copy_atomic(originals[name], target)
            else:
                target.unlink()
        raise


def download_release(state, release, temp):
    tag = release['tag']
    archive = temp / ARCHIVE
    checksum, _ = state.reader(asset_url(tag, CHECKSUM), 256)
    state.reader(asset_url(tag, ARCHIVE), MAX_ARCHIVE, output=archive)
    return archive, checksum


def stage_release(state, release, temp):
    if not newer(release, state.current):
        raise UpdateError(msg('you_are_already_on_the_latest_version'))
    archive, checksum = state.cached_artifact(release) or download_release(state, release, temp)
    staged = temp / 'release'
    names = verify_archive(archive, checksum, release, staged)
    return staged, names


def import_probe(home):
    # Import fresh sources without writing caches or touching any project files.
    result = subprocess.run([sys.executable, '-B', '-c', 'import server, mcp_server; '
                             'assert all((server.HOME / "static" / name).is_file() for name in server.STATIC.values())'],
                            cwd=home, stdin=subprocess.DEVNULL, capture_output=True, timeout=12, check=False)
    if result.returncode:
        sys.stderr.buffer.write(result.stderr)
        raise UpdateError(msg('the_new_version_could_not_start_the'))


def git_program_snapshot(home, output, ref):
    archive = output.with_suffix('.zip')
    git(home, 'archive', '--format=zip', '--output=' + str(archive), ref)
    with ZipFile(archive) as package:
        for entry in package.infolist():
            if program_file(entry.filename):
                target = output / entry.filename
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(package.read(entry))
    return output


def git_fast_forward(home, tag, remote, workspace, protected, validate, verified=None):
    branch = git(home, 'symbolic-ref', 'HEAD').stdout.strip()
    old, target = git_candidate(home, tag, remote, verified)
    candidate = git_program_snapshot(home, workspace / 'candidate', target)
    validate(candidate)
    if (install_source(home) != ('git', remote) or git(home, 'rev-parse', 'HEAD').stdout.strip() != old
            or git(home, 'symbolic-ref', 'HEAD').stdout.strip() != branch):
        raise UpdateError(msg('the_git_state_changed_while_preparing_the'))
    prior = git_program_snapshot(home, workspace / 'previous', old)
    for name in git(home, 'diff', '--name-only', '-z', old, target).stdout.split('\0'):
        if not name:
            continue
        path = home / name
        if any(path.is_relative_to(root) or root.is_relative_to(path) for root in protected):
            raise UpdateError(msg('a_release_file_overlaps_with_project_settings'))
    git(home, 'merge', '--ff-only', '--no-overwrite-ignore', '--', target)
    return prior


@contextmanager
def update_install(state, release, workspace, protected, args):
    home = state.home
    source, remote = install_source(home)
    if source == 'git':
        def validate(program):
            ipc = workspace / 'probe'
            ipc.mkdir()
            worker, ready = start_worker(program, args, ipc, 0, False)
            finish_worker(worker)
            if ready['version'] != release['tag'][1:]:
                raise UpdateError(msg('the_git_release_did_not_start_with'))
        yield git_fast_forward(home, release['tag'], remote, workspace, protected, validate, state.cached_git(release, remote))
        return
    staged, names = stage_release(state, release, workspace)
    import_probe(staged)
    with zip_install(home, staged, names, workspace / 'backup', protected):
        yield None


@contextmanager
def install_lease(root):
    # Byte zero gates admission; each serving hub holds one more byte. Replace files only
    # while this supervisor owns the entire region, including while booting the successor.
    name = 'GameAssetHub-' + hashlib.sha256(os.path.normcase(str(root)).encode()).hexdigest() + '.lock'
    with (Path(tempfile.gettempdir()) / name).open('a+b') as stream:
        if os.name == 'nt':
            import msvcrt

            def change(offset, length, acquire):
                stream.seek(offset)
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK if acquire else msvcrt.LK_UNLCK, length)
        else:
            import fcntl

            def change(offset, length, acquire):
                mode = fcntl.LOCK_EX | fcntl.LOCK_NB if acquire else fcntl.LOCK_UN
                fcntl.lockf(stream, mode, length, offset)

        def claim(offset, length=1):
            try:
                change(offset, length, True)
                return True
            except OSError:
                return False

        if not claim(0):
            raise UpdateError(msg('the_hub_in_this_installation_folder_is'))
        try:
            slot = next((index for index in range(1, 65) if claim(index)), None)
            if slot is None:
                raise UpdateError(msg('too_many_hub_instances_are_open_from'))
        finally:
            change(0, 1, False)

        @contextmanager
        def replacing():
            message = msg('close_other_hubs_running_from_this_installation')
            if not claim(0):
                raise UpdateError(message)
            change(slot, 1, False)
            try:
                if not claim(1, 64):
                    raise UpdateError(message)
                try:
                    yield
                finally:
                    change(1, 64, False)
            finally:
                change(slot, 1, True)
                change(0, 1, False)

        yield replacing


def healthy(port, expected):
    client = HTTPConnection('127.0.0.1', port, timeout=0.5)
    try:
        client.request('GET', '/api/update')
        response = client.getresponse()
        return response.status == 200 and json.loads(response.read(64 * 1024)).get('version') == expected
    except (OSError, ValueError, HTTPException):
        return False
    finally:
        client.close()


def take_alone(listener):
    """The port this socket gets belongs to nobody else, so call it before the bind."""
    if os.name == 'nt':
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
    else:  # Elsewhere this only skips the wait for connections that have ended.
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)


def await_port(port):
    """Wait until the port of the worker that ended can be taken again.

    Windows may keep it while a connection of that worker is still open, such as a large download. A port that is still
    taken after PORT_LIMIT is left to the next worker, which stops and names it.
    """
    end = time.monotonic() + PORT_LIMIT
    while True:
        with socket.socket() as probe:
            take_alone(probe)
            try:
                probe.bind(('127.0.0.1', port))
                return
            except OSError:
                if time.monotonic() >= end:
                    return
        time.sleep(0.1)


def start_worker(program, args, ipc, port, updates_enabled):
    """Start a hub and wait until it answers. A port is given when it takes the place of a worker that ended."""
    if port is not None:
        await_port(port)
    (ipc / 'ready.json').unlink(missing_ok=True)
    (ipc / 'install.json').unlink(missing_ok=True)
    env = os.environ.copy()
    env['ASSETHUB_SUPERVISED'] = str(ipc)
    env['ASSETHUB_UPDATES_DISABLED'] = '0' if updates_enabled else '1'
    # Keep updated imports fresh even when two shipped files have identical timestamp and length.
    env['PYTHONPYCACHEPREFIX'] = str(ipc / 'pycache')
    command = [sys.executable, '-B', str(program / 'server.py'), *args]
    if port is not None:
        command += ['--port', str(port), '--no-browser']
    process = subprocess.Popen(command, env=env, stdin=subprocess.PIPE, stderr=sys.stderr, stdout=sys.stdout)
    end = time.monotonic() + 15
    try:
        while time.monotonic() < end:
            ready = read_object(ipc / 'ready.json')
            if ready and healthy(ready['port'], ready['version']):
                return process, ready
            if process.poll() is not None:
                raise UpdateError(msg('the_hub_did_not_start_check_the'))
            time.sleep(0.05)
        raise UpdateError(msg('the_hub_did_not_start_in_time'))
    except BaseException:
        finish_worker(process)
        raise


def wait_worker(process):
    # A Windows infinite process wait cannot dispatch Python's pending interrupt.
    while True:
        try:
            return process.wait(timeout=0.5)
        except subprocess.TimeoutExpired:
            continue


def finish_worker(process):
    process.stdin.close()
    try:
        process.wait(timeout=3)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()


def off_screen():
    """Whether this hub belongs to a test run, which sets ASSETHUB_NO_SCREEN for itself and all it starts.

    Such a hub opens nothing on the screen of the PC and never reaches the Tern that runs there.
    """
    return bool(os.environ.get('ASSETHUB_NO_SCREEN'))


def show_on_screen(opener, *args, **options):
    """The one way the hub opens a page, a folder or a program on the PC."""
    if off_screen():
        raise OSError('ASSETHUB_NO_SCREEN is set, so nothing opens on the screen')
    return opener(*args, **options)


def supervise(args, state_dir, protected, open_browser):
    """Stable launcher process; the serving worker can be replaced after it exits."""
    from contextlib import ExitStack, suppress
    import webbrowser
    state = UpdateState(state_dir)
    with install_lease(state.home) as replacing, tempfile.TemporaryDirectory(prefix='assethub-worker-') as directory, ExitStack() as retained:
        ipc = Path(directory)
        process = None
        port = None
        active = state.home

        def boot(program, with_updates=True):
            nonlocal process, port
            process, ready = start_worker(program, args, ipc, port, with_updates)
            port = ready['port']
            print(f'{ready["title"]}: http://127.0.0.1:{port}', flush=True)
            return ready

        def install(release):
            nonlocal active
            if not release or not newer(release, state.current):
                return
            prior = None
            with ExitStack() as scratch:
                area = Path(scratch.enter_context(tempfile.TemporaryDirectory(prefix='assethub-release-')))
                try:
                    with replacing(), update_install(state, release, area, protected, args) as prior:
                        state.save(error='', failed=None)
                        ready = boot(state.home)
                        if (not ready or ready['version'] != release['tag'][1:]):
                            finish_worker(process)
                            raise UpdateError(msg('the_new_version_did_not_start_correctly'))
                    state.current = ready['version']
                except (OSError, ValueError, RuntimeError, BadZipFile, subprocess.SubprocessError) as exc:
                    if prior is not None:
                        retained.enter_context(scratch.pop_all())
                        active = prior
                    detail = exc.message if isinstance(exc, UpdateError) else msg('check_the_launcher_window')
                    error = msg('could_not_update_with_previous_version', p1=detail) if prior is not None else msg('could_not_update', p1=detail)
                    state.save(error=error, failed=release['tag'])
                    print(f'GameAssetHub update: {exc}', file=sys.stderr, flush=True)
                    boot(active, with_updates=active == state.home)

        try:
            candidate = state.offer()
            if candidate and state.data.get('auto', True) and state.data.get('failed') != candidate['tag']:
                try:
                    source, remote = install_source(state.home)
                except (OSError, UpdateError):
                    source, remote = None, None
                if ((source == 'git' and state.cached_git(candidate, remote))
                        or (source == 'zip' and state.cached_artifact(candidate))):
                    install(candidate)
            if process is None:
                boot(active)
            if port is not None and open_browser:
                with suppress(OSError):
                    show_on_screen(webbrowser.open, f'http://127.0.0.1:{port}')
            while wait_worker(process) == UPDATE_EXIT:
                process.stdin.close()
                process = None
                state.data = read_object(state.path)
                install(read_object(ipc / 'install.json'))
                if process is None:
                    boot(active)
            return process.returncode
        except KeyboardInterrupt:
            return 0
        finally:
            if process is not None:
                finish_worker(process)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='Package a tagged GameAssetHub release')
    parser.add_argument('tag')
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    package_release(HOME, args.tag, args.output)
