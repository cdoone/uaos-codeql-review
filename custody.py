"""Trusted single-user fixture. Copy only after obtaining the original coordinator lock."""
import fcntl
import json
import os
import sqlite3
import stat
from contextlib import ExitStack, closing
from hashlib import sha256
from pathlib import Path

TABLES = ('p3_coordinator','p3_tasks','p3_events','p3_outbox','p3_claim_receipts',
          'p3_delivery_receipts','p3_revisions','p3_reviews','p3_owner_decisions')


def snapshot(db):
    result = {}
    for table in TABLES:
        rows = sorted(tuple(r) for r in db.execute('SELECT * FROM '+table))
        result[table] = [len(rows), sha256(json.dumps(rows).encode()).hexdigest()]
    return result


def copy_snapshot(adapter, root, root_fd, name, pins, schema):
    if root != Path.home()/'Universal_AI_OS_Phase3_RC18_3_Test' or Path(name).name != name or not name.startswith('run_'):
        raise ValueError('Wrong recovery fixture')
    with ExitStack() as stack:
        def keep(fd):
            stack.callback(os.close,fd)
            return fd
        parent = keep(os.dup(root_fd))
        def identity(fd):
            st = os.fstat(fd)
            if st.st_uid != os.getuid() or stat.S_IMODE(st.st_mode) != (0o700 if stat.S_ISDIR(st.st_mode) else 0o600):
                raise ValueError('Private fixture required')
            return st.st_dev,st.st_ino
        identity(parent)
        flags=os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW
        src=keep(os.open(name,flags,dir_fd=parent))
        def source(n):
            fd=keep(os.open(n,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=src))
            if not adapter.regular(os.fstat(fd)):
                raise ValueError('Unsafe source')
            return fd
        lock=source('coordinator.lock')
        if identity(src)!=tuple(pins['dir']) or identity(lock)!=tuple(pins['lock']):
            raise ValueError('Fixture identity mismatch')
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        inventory=set(os.listdir(src))
        if inventory-{'queue.sqlite3','queue.sqlite3-journal','coordinator.lock'}:
            raise ValueError('Unexpected files')
        dbfd=source('queue.sqlite3')
        if identity(dbfd)!=tuple(pins['db']):
            raise ValueError('Database identity mismatch')
        target=name+'_recovery'
        os.mkdir(target,0o700,dir_fd=parent)
        dest=keep(os.open(target,flags,dir_fd=parent))
        identity(dest)
        for filename in sorted(inventory-{'coordinator.lock'}):
            fd=dbfd if filename=='queue.sqlite3' else source(filename)
            before=os.fstat(fd)
            with os.fdopen(os.open(filename,os.O_CREAT|os.O_EXCL|os.O_WRONLY|os.O_NOFOLLOW,0o600,dir_fd=dest),'wb') as out:
                for chunk in iter(lambda:os.read(fd,65536),b''):
                    out.write(chunk)
                out.flush()
                os.fsync(out.fileno())
            after=os.fstat(fd)
            if (before.st_size,before.st_ctime_ns)!=(after.st_size,after.st_ctime_ns):
                raise ValueError('Copy changed')
        os.fsync(dest)
        # Single-threaded reviewer process; cwd held by inode throughout SQLite recovery.
        cwd=keep(os.open('.',flags))
        os.fchdir(dest)
        try:
            with closing(sqlite3.connect('file:queue.sqlite3?mode=rw',uri=True)) as db:
                if adapter.schema_hash(db)!=schema or db.execute('PRAGMA integrity_check').fetchall()!=[('ok',)] or db.execute('PRAGMA foreign_key_check').fetchall():
                    raise ValueError('Recovered integrity differs')
                state=snapshot(db)
                claim_rows=db.execute("SELECT event_key,action,after_state FROM p3_events WHERE action='CLAIMED'").fetchall()
                return state,claim_rows,projection(db)
        finally:
            os.fchdir(cwd)

def projection(db):
    db.row_factory=sqlite3.Row
    def rows(table,order):
        return [dict(r) for r in db.execute('SELECT * FROM '+table+' ORDER BY '+order)]
    tasks=rows('p3_tasks','task_id')
    claims=rows('p3_claim_receipts','token_hash')
    # Compare the opaque receipt digest without retaining reusable claim tokens.
    return dict(tasks=tasks,claims=claims,events=rows('p3_events','seq'))


def baseline(adapter,stack,parent,name,pins):
    flags=os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK
    def hold(n,fl,fd):
        opened=os.open(n,fl,dir_fd=fd)
        stack.callback(os.close,opened)
        return opened
    src=hold(name,flags|os.O_DIRECTORY,parent)
    lock=hold('coordinator.lock',flags,src)
    database=hold('queue.sqlite3',flags,src)
    def verify():
        for key,n,fd,d in [('dir',name,src,parent),('lock','coordinator.lock',lock,src),
                           ('db','queue.sqlite3',database,src)]:
            st=os.fstat(fd)
            if key=='dir':
                safe=stat.S_ISDIR(st.st_mode) and st.st_uid==os.getuid() and stat.S_IMODE(st.st_mode)==0o700
            else:
                safe=adapter.regular(st)
            observed=adapter.identity(st)
            if not safe or observed!=tuple(pins[key]) or adapter.identity(os.stat(n,dir_fd=d,follow_symlinks=False))!=observed:
                raise ValueError('Pre-ACK identity mismatch')
    verify()
    cwd=os.open('.',os.O_DIRECTORY|os.O_RDONLY)
    try:
        os.fchdir(src)
        with closing(sqlite3.connect('file:queue.sqlite3?mode=ro',uri=True)) as db:
            db.execute('BEGIN')
            state=snapshot(db)
            detail=projection(db)
            verify()
    finally:
        os.fchdir(cwd)
        os.close(cwd)
    return state,detail,verify
