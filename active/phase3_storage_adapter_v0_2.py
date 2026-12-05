"""DRAFT only. Future trusted coordinator adapter for one fictional project.
No automatic startup. No legacy access. No live actions. No execution approval.
Committed-state reopen only; abandoned claims handled by separate core epoch recovery. Hot-journal recovery refused.
Same-user pathname races and direct SQLite access are outside the trust boundary.
"""
import os
import stat
import sqlite3
import fcntl
import hashlib
import json
import re
from pathlib import Path
from contextlib import contextmanager
from urllib.parse import quote


def need(ok, message):
    if not ok:
        raise RuntimeError(message)


def identity(st):
    return (st.st_dev, st.st_ino)


def regular(st):
    return stat.S_ISREG(st.st_mode) and st.st_uid == os.getuid() and st.st_nlink == 1 and stat.S_IMODE(st.st_mode) == 0o600


def open_dir(path):
    """Reject symlinks along the entire absolute path. Do not create ancestors."""
    need(path.is_absolute() and '..' not in path.parts, 'Invalid directory')
    fd = os.open('/', os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for part in path.parts[1:]:
            newfd = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = newfd
        return fd
    except BaseException:
        os.close(fd)
        raise


def schema_hash(db):
    rows = db.execute("SELECT type,name,tbl_name,sql FROM sqlite_master WHERE name NOT LIKE 'sqlite_%' ORDER BY type,name").fetchall()
    return hashlib.sha256(json.dumps([list(r) for r in rows], ensure_ascii=True, separators=(',', ':')).encode()).hexdigest()


class Storage:
    """Runner-only resource. The owner-approved path and pins are external inputs.
    Only a private newly created run directory beneath a pre-existing approved root.
    No existing file overwritten, removed or chmod'd by the adapter.
    A successful context exit is NOT proof of crash or hardware durability.
    """
    def __init__(self, approved_root, run_id, *, expected_schema, expected_identity=None, connection_type=sqlite3.Connection, root_fd=None):
        self.root_fd = root_fd
        self.connection_type = connection_type
        self.quarantined = False
        self.root = Path(approved_root)
        need(self.root == Path.home() / 'Universal_AI_OS_Phase3_RC18_3_Test', 'Unapproved root')
        need(type(run_id) is str and re.fullmatch(r'run_[0-9a-f]{32}', run_id), 'Invalid run ID')
        need(type(expected_schema) is str and re.fullmatch(r'[0-9a-f]{64}', expected_schema), 'Pinned schema required')
        self.path = self.root / run_id
        self.run_id = run_id
        self.expected_schema = expected_schema
        self.expected_identity = expected_identity
        self.dirfd = self.lockfd = self.dbfd = None
        self.db = None
        self.pins = None
        self.clean_restart = expected_identity is not None

    def _private_dir(self, fd):
        st = os.fstat(fd)
        need(stat.S_ISDIR(st.st_mode) and st.st_uid == os.getuid() and stat.S_IMODE(st.st_mode) == 0o700, 'Private directory required')

    def _file(self, name, create=False):
        flags = os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK
        if create:
            flags |= os.O_CREAT | os.O_EXCL
        fd = os.open(name, flags, 0o600, dir_fd=self.dirfd)
        try:
            need(regular(os.fstat(fd)), 'Unsafe fixture file')
            return fd
        except BaseException:
            os.close(fd)
            raise

    def _verify_path(self):
        check = open_dir(self.path)
        try:
            self._private_dir(check)
            need(identity(os.fstat(check)) == identity(os.fstat(self.dirfd)), 'Run directory changed')
        finally:
            os.close(check)
        for name, fd in [('queue.sqlite3', self.dbfd), ('coordinator.lock', self.lockfd)]:
            st = os.stat(name, dir_fd=self.dirfd, follow_symlinks=False)
            need(regular(st) and identity(st)==identity(os.fstat(fd)), 'Fixture path changed')
        for name in os.listdir(self.dirfd):
            need(name in ('queue.sqlite3','coordinator.lock','queue.sqlite3-journal'), 'Unexpected run file')
            if name == 'queue.sqlite3-journal':
                st = os.stat(name, dir_fd=self.dirfd, follow_symlinks=False)
                # SQLite sets journal permissions from the database. Reject any mismatch.
                need(regular(st), 'Unsafe SQLite journal')

    def quarantine(self):
        self.quarantined = True

    def guard(self, db):
        need(not self.quarantined, "Fixture quarantined")
        need(db is self.db and self.lockfd is not None, 'Unowned connection')
        self._verify_path()
        rows = db.execute('PRAGMA database_list').fetchall()
        need(all((n=='main' and Path(p)==self.path/'queue.sqlite3') or (n=='temp' and not p) for _,n,p in rows), 'Unexpected database attachment')

    @contextmanager
    def peer(self):
        """Second trusted connection under the existing coordinator lock."""
        self.verify_initialized()
        uri = 'file:' + quote(str(self.path/'queue.sqlite3'), safe='/') + '?mode=rw'
        db = sqlite3.connect(uri, uri=True, isolation_level=None, timeout=0)
        def guard(connection):
            need(not self.quarantined, "Fixture quarantined")
            need(connection is db and self.lockfd is not None, 'Peer ownership lost')
            self._verify_path()
            need(all((name == 'main' and Path(path) == self.path/'queue.sqlite3')
                     or (name == 'temp' and not path)
                     for _, name, path in db.execute('PRAGMA database_list')), 'Wrong peer database')
        try:
            guard(db)
            db.execute('PRAGMA synchronous=FULL')
            db.execute('PRAGMA foreign_keys=ON')
            yield db, guard
        finally:
            db.close()

    def __enter__(self):
        need(not self.clean_restart, "Historical originals sealed against workflow reopen; review a copy")
        rootfd = os.dup(self.root_fd) if self.root_fd is not None else open_dir(self.root)
        try:
            self._private_dir(rootfd)
            if not self.clean_restart:
                os.mkdir(self.run_id, 0o700, dir_fd=rootfd)  # existing directory refused
            self.dirfd = os.open(self.run_id, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=rootfd)
            self._private_dir(self.dirfd)
            self.lockfd = self._file('coordinator.lock', not self.clean_restart)
            fcntl.flock(self.lockfd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.dbfd = self._file('queue.sqlite3', not self.clean_restart)
            self.pins = {'dir': identity(os.fstat(self.dirfd)), 'lock':identity(os.fstat(self.lockfd)), 'db':identity(os.fstat(self.dbfd))}
            if self.clean_restart:
                need(self.expected_identity == self.pins, 'External identity pins differ')
            self._verify_path()
            # Do not allow automatic SQLite hot-journal recovery in this draft.
            need('queue.sqlite3-journal' not in os.listdir(self.dirfd), 'Journal present: stop for reviewed recovery')
            self.db = sqlite3.connect('file:' + quote(str(self.path/'queue.sqlite3'), safe='/') + '?mode=rw', uri=True, timeout=0.5, isolation_level=None, factory=self.connection_type)
            self.guard(self.db)
            need(self.db.execute('PRAGMA journal_mode=DELETE').fetchone()[0].lower()=='delete', 'Journal mode unavailable')
            self.db.execute('PRAGMA synchronous=FULL')
            self.db.execute('PRAGMA foreign_keys=ON')
            self.db.execute('PRAGMA temp_store=MEMORY')
            need(self.db.execute('PRAGMA synchronous').fetchone()[0]==2 and self.db.execute('PRAGMA foreign_keys').fetchone()[0]==1, 'Required SQLite settings unavailable')
            if self.clean_restart:
                self.verify_initialized()
                need(self.db.execute('SELECT COUNT(*) FROM p3_coordinator WHERE singleton=1 AND epoch>=1').fetchone()[0]==1, 'Missing coordinator generation')
            return self
        except BaseException:
            self.close()
            raise
        finally:
            os.close(rootfd)

    def verify_initialized(self):
        self.guard(self.db)
        need(self.db.execute('PRAGMA application_id').fetchone()[0]==0x55414f53 and self.db.execute('PRAGMA user_version').fetchone()[0]==4, 'Unexpected schema identity')
        need(schema_hash(self.db)==self.expected_schema, 'Schema fingerprint differs')
        need(self.db.execute('PRAGMA integrity_check').fetchall()==[('ok',)] or [tuple(r) for r in self.db.execute('PRAGMA integrity_check')]==[('ok',)], 'Integrity check failed')
        need(not self.db.execute('PRAGMA foreign_key_check').fetchall(), 'Foreign key check failed')

    def seal_new_schema(self):
        need(not self.clean_restart, 'No migration allowed')
        self.guard(self.db)
        need(schema_hash(self.db)==self.expected_schema, 'New schema differs from pin')
        self.db.execute('BEGIN IMMEDIATE')
        try:
            self.db.execute('PRAGMA application_id=' + str(0x55414f53))
            self.db.execute('PRAGMA user_version=4')
            self.db.commit()
        except BaseException:
            self.db.rollback()
            raise
        self.verify_initialized()

    def clock_floor(self):
        self.verify_initialized()
        return self.db.execute('SELECT COALESCE(MAX(tick),0) FROM p3_events').fetchone()[0]

    def close(self):
        try:
            if self.db is not None:
                self.db.close()
        finally:
            self.db = None
            for name in ('dbfd','lockfd','dirfd'):
                fd = getattr(self,name)
                if fd is not None:
                    os.close(fd)
                    setattr(self,name,None)

    def __exit__(self, exc_type, exc, tb):
        self.close()
        return False

# Limitations: no worker IPC, cross-project schema, hot-journal recovery, backup/restore,
# full fault injection or independent storage anchor. No entry point.


def bind_queue(storage, core, *, sessions, clock, source_hash, expected_epoch=None, reopen_key=None):
    """DRAFT: invoke only in future approved runner; no automatic start."""
    need(storage.db is not None, 'Open storage required')
    queue = core.Queue(storage.db, fixture_sessions=sessions, trusted_clock=clock,
                       source_sha256=source_hash, storage_guard=storage.guard, quarantine=storage.quarantine)
    if storage.clean_restart:
        need(type(expected_epoch) is int and isinstance(reopen_key,str), 'Pinned epoch and unique restart key required')
        storage.verify_initialized()
        queue.resume(expected_epoch,reopen_key)
    else:
        need(expected_epoch is None and reopen_key is None, 'New workspace cannot claim restart provenance')
        queue.initialize()
        storage.seal_new_schema()
    return queue
