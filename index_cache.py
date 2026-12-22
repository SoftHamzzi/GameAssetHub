"""Disposable, versioned SQLite rows. Project files remain the source of truth."""

from contextlib import closing, contextmanager
from hashlib import blake2b
import errno
import json
import os
import stat
from threading import Lock
import time

try:
    import sqlite3
except ImportError:  # Python can be built without SQLite.
    sqlite3 = None

CACHE_FILE = 'index-cache.sqlite3'
SCHEMA_VERSION = 2  # Bump for changes to the SQLite schema or persisted catalogue derivation.
MISS = object()


def encode(value):
    return json.dumps(value, ensure_ascii=True, separators=(',', ':')).encode('ascii')


class CacheBusy(Exception):
    pass


def ordinary(path, *, directory=False):
    info = path.lstat()
    if (not (stat.S_ISDIR if directory else stat.S_ISREG)(info.st_mode) or
            getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        raise OSError('Asset Hub cache requires an ordinary file or directory')
    return info


class IndexCache:
    def __init__(self, root, project):
        self.root = root
        self.path = root / CACHE_FILE
        self.lock_path = root / '.index-cache.lock'
        self.project = os.fsencode(project)
        self.lock = Lock()
        self.unavailable = False
        self.file_stamp = None

    def stamp(self):
        try:
            info = ordinary(self.path)
        except OSError:
            return None
        return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)

    @contextmanager
    def lease(self):
        # SQLite locks transactions, but not replacing a corrupt database. Every
        # connection closes before releasing this lock, including readers.
        with self.lock:
            if self.root.resolve() != self.root:
                raise OSError('Asset Hub cache directory may not be redirected')
            self.root.mkdir(parents=True, exist_ok=True)
            ordinary(self.root, directory=True)
            for path in (self.lock_path, self.path, self.path.with_suffix('.sqlite3-journal'),
                         self.path.with_suffix('.sqlite3-wal'), self.path.with_suffix('.sqlite3-shm')):
                try:
                    ordinary(path)
                except FileNotFoundError:
                    pass
            flags = os.O_RDWR | os.O_CREAT | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_BINARY', 0)
            with os.fdopen(os.open(self.lock_path, flags, 0o600), 'r+b') as latch:
                if not os.path.samestat(ordinary(self.lock_path), os.fstat(latch.fileno())):
                    raise OSError('Asset Hub cache lock changed during open')
                if os.name == 'nt':
                    import msvcrt

                    def acquire():
                        msvcrt.locking(latch.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl

                    def acquire():
                        fcntl.flock(latch.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                deadline = time.monotonic() + 1
                while True:
                    try:
                        acquire()
                        break
                    except OSError as exc:
                        if exc.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                            raise
                        if time.monotonic() >= deadline:
                            raise CacheBusy from exc
                        time.sleep(.025)
                yield

    def run(self, operation):
        if self.unavailable:
            return MISS
        if sqlite3 is None:
            self.unavailable = True
            return MISS
        try:
            with self.lease():
                for attempt in range(2):
                    try:
                        with closing(sqlite3.connect(self.path, timeout=.25)) as db, db:
                            current = db.execute('PRAGMA user_version').fetchone()[0]
                            if current != SCHEMA_VERSION:
                                # A new file has version zero and no schema. Any other
                                # format can be discarded; there is nothing to migrate.
                                if current or db.execute('SELECT 1 FROM sqlite_schema LIMIT 1').fetchone():
                                    raise ValueError('Different asset index schema')
                                db.execute('PRAGMA journal_mode=DELETE')
                                db.execute('BEGIN IMMEDIATE')
                                db.execute('CREATE TABLE derived (project BLOB, kind TEXT, name BLOB, '
                                           'version TEXT NOT NULL, payload BLOB NOT NULL, '
                                           'PRIMARY KEY (project, kind, name)) WITHOUT ROWID')
                                db.execute(f'PRAGMA user_version={SCHEMA_VERSION}')
                            result = operation(db)
                        self.file_stamp = self.stamp()
                        return result
                    except (sqlite3.DatabaseError, ValueError) as exc:
                        code = getattr(exc, 'sqlite_errorcode', 0) & 255
                        if code in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
                            return MISS
                        if attempt or not (isinstance(exc, ValueError) or code in (
                                sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB, sqlite3.SQLITE_ERROR)):
                            raise
                        for path in (self.path.with_suffix('.sqlite3-journal'), self.path.with_suffix('.sqlite3-wal'),
                                     self.path.with_suffix('.sqlite3-shm'), self.path):
                            path.unlink(missing_ok=True)
        except CacheBusy:
            return MISS
        except (OSError, sqlite3.Error, ValueError):
            self.unavailable = True
            return MISS

    def get(self, kind, name, version):
        def read(db):
            row = db.execute('SELECT payload FROM derived WHERE project=? AND kind=? AND name=? AND version=?',
                             (self.project, kind, name, version)).fetchone()
            return json.loads(row[0]) if row else MISS

        return self.run(read)

    def put(self, kind, name, version, value):
        if self.unavailable:
            return
        payload = encode(value)
        self.run(lambda db: db.execute('INSERT OR REPLACE INTO derived VALUES (?, ?, ?, ?, ?)',
                                       (self.project, kind, name, version, payload)))

    def has_layout(self, version):
        return self.run(lambda db: db.execute(
            "SELECT 1 FROM derived WHERE project=? AND kind='catalog' AND name=X'' AND version=?",
            (self.project, version)).fetchone() is not None)

    def load_catalog(self, version):
        def read(db):
            row = db.execute("SELECT payload FROM derived WHERE project=? AND kind='catalog' AND name=X'' AND version=?",
                             (self.project, version)).fetchone()
            if row is None:
                return MISS
            assets = db.execute("SELECT name, payload FROM derived WHERE project=? AND kind='asset-layout'",
                                (self.project,))
            return json.loads(row[0]), [(os.fsdecode(name), json.loads(payload)) for name, payload in assets]

        return self.run(read)

    def store_catalog(self, version, header, rows, *, repair=False):
        def save(db):
            if repair:
                db.execute("DELETE FROM derived WHERE project=? AND kind='asset-layout'", (self.project,))
            known = dict(db.execute("SELECT name, version FROM derived WHERE project=? AND kind='asset-layout'",
                                    (self.project,)))
            changes = []
            for asset_id, value in rows():
                name, payload = os.fsencode(asset_id), encode(value)
                stamp = blake2b(payload, digest_size=16).hexdigest()
                if known.pop(name, None) != stamp:
                    changes.append((self.project, name, stamp, payload))
            db.executemany("DELETE FROM derived WHERE project=? AND kind='asset-layout' AND name=?",
                           ((self.project, name) for name in known))
            db.executemany("INSERT OR REPLACE INTO derived VALUES (?, 'asset-layout', ?, ?, ?)", changes)
            db.execute("INSERT OR REPLACE INTO derived VALUES (?, 'catalog', X'', ?, ?)",
                       (self.project, version, encode(header)))

        self.run(save)

    def clear(self):
        self.run(lambda db: db.execute('DELETE FROM derived'))
