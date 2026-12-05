"""DRAFT. No invocation or subprocess at import. Future reviewed runner only.
Two real child processes produce fixed fictional claim requests; one trusted
coordinator serializes them. Not direct concurrent DB writes, independent AI,
identity authentication or a process-crash recovery test.
"""
import os
import sys
import subprocess
import selectors
import time

# Fixed child protocol. No user inputs, imports, files, tokens or external actions.
CHILD = r"""import sys
print('READY', flush=True)
if sys.stdin.readline() != 'GO\n': raise SystemExit(2)
print('CLAIM', flush=True)
if sys.stdin.readline() not in ('ACCEPTED\n','DENIED\n'): raise SystemExit(3)
if sys.stdin.readline() != 'SUBMIT\n': raise SystemExit(4)
print('SUBMIT', flush=True)
if sys.stdin.readline() not in ('ACCEPTED\n','DENIED\n'): raise SystemExit(5)
print('DONE', flush=True)
"""


def require(ok, msg):
    if not ok: raise RuntimeError(msg)


def send(proc, msg):
    proc.stdin.write((msg+'\n').encode('ascii'))
    proc.stdin.flush()


def receive(proc, expected, deadline):
    # Single bounded byte protocol; no buffered read that could block indefinitely.
    buf=bytearray()
    with selectors.DefaultSelector() as selector:
        selector.register(proc.stdout,selectors.EVENT_READ)
        while len(buf)<32:
            remaining=deadline-time.monotonic()
            require(remaining>0 and bool(selector.select(remaining)),'Child timeout')
            chunk=os.read(proc.stdout.fileno(),1)
            require(bool(chunk),'Child exited before receipt')
            buf.extend(chunk)
            if chunk==b'\n': break
    require(bytes(buf)==(expected+'\n').encode('ascii'),'Unexpected child protocol')


def t03_mediated_contention(broker, approved_fixture_cwd):
    """Two pending requests from separate processes before adjudication.
    Caller must have pinned source, approved cwd, fresh assigned A/B fixtures,
    independently retained receipt destination, and distinct scope channels.
    No tokens cross IPC. On failure stop and preserve all DB files, no replay.
    """
    procs={}
    results={}
    deadline=time.monotonic()+15
    try:
        for name in ('A1','A2'):
            procs[name]=subprocess.Popen([sys.executable,'-I','-B','-c',CHILD],
                stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
                bufsize=0,close_fds=True,cwd=str(approved_fixture_cwd),env={})
        pids={n:p.pid for n,p in procs.items()}
        require(len(set(pids.values()))==2 and os.getpid() not in pids.values(),'Distinct processes required')
        for p in procs.values(): receive(p,'READY',deadline)
        for p in procs.values(): send(p,'GO')
        for p in procs.values(): receive(p,'CLAIM',deadline)
        # Both requests received; broker deliberately uses deterministic ordering.
        for n,p in procs.items():
            results[n]=broker.dispatch(broker.channel(n),{'project':'FIXTURE-A','operation':'claim'})['status']
            send(p,results[n])
        require(sorted(results.values())==['ACCEPTED','DENIED'],'Exactly one claim must succeed')
        winner=next(n for n in results if results[n]=='ACCEPTED')
        loser=next(n for n in results if results[n]=='DENIED')
        submissions={}
        for n in (loser,winner):
            p=procs[n]; send(p,'SUBMIT'); receive(p,'SUBMIT',deadline)
            submissions[n]=broker.dispatch(broker.channel(n),{'project':'FIXTURE-A','operation':'submit'})['status']
            send(p,submissions[n]); receive(p,'DONE',deadline)
        require(submissions=={loser:'DENIED',winner:'ACCEPTED'},'Claim ownership failure')
        exits={n:p.wait(timeout=max(0.01,deadline-time.monotonic())) for n,p in procs.items()}
        require(all(code==0 for code in exits.values()),'Child exit failure')
        r=broker.dispatch(broker.channel('AQ'),{'project':'FIXTURE-A','operation':'export'})['record']['core_export']['record']
        require(r['task']['status']=='IN_QA' and r['task']['attempts']==1 and len(r['p3_revisions'])==1,'Unexpected final state')
        return {'case':'T03','coverage':'mediated two-process contention only','pids':pids,'claims':results,
                'submissions':submissions,'exit_codes':exits,'receipts':broker.receipts(),'state':r}
    except BaseException:
        broker.stop()
        raise
    finally:
        # Stop only child processes created by this specific test, never unrelated workers.
        for p in procs.values():
            if p.poll() is None: p.kill(); p.wait(timeout=3)
            p.stdin.close(); p.stdout.close()


def t13_partition_boundary(broker):
    """Fresh independent A/B assigned fixtures. Trusted runner owns separate DBs.
    Test broker read/write denial, channel ownership, and exact unaffected exports.
    Does not demonstrate authenticated tenants or OS file isolation.
    """
    def call(channel,project,op):
        return broker.dispatch(broker.channel(channel),{'project':project,'operation':op})
    def export(channel,project):
        r=call(channel,project,'export'); require(r['status']=='ACCEPTED','Export rejected'); return r
    a=export('AQ','FIXTURE-A'); b=export('BQ','FIXTURE-B')
    require(a['record']['partition']!=b['record']['partition'] and a['sha256']!=b['sha256'],'Partition binding absent')
    for channel,project,op in [('AQ','FIXTURE-B','export'),('BQ','FIXTURE-A','export'),
                               ('A1','FIXTURE-B','claim'),('B1','FIXTURE-A','claim'),
                               ('A1','FIXTURE-B','submit'),('B1','FIXTURE-A','submit'),
                               ('A1','FIXTURE-A','export'),('AQ','FIXTURE-A','claim')]:
        require(call(channel,project,op)=={'status':'DENIED'},'Cross-scope or role action accepted')
    require(export('AQ','FIXTURE-A')==a and export('BQ','FIXTURE-B')==b,'Denied access changed queue')
    require(call('A1','FIXTURE-A','claim')=={'status':'ACCEPTED'},'A claim failed')
    require(call('B1','FIXTURE-B','claim')=={'status':'ACCEPTED'},'B claim failed')
    b_claimed=export('BQ','FIXTURE-B')
    require(call('A1','FIXTURE-A','submit')=={'status':'ACCEPTED'},'A submit failed')
    require(export('BQ','FIXTURE-B')==b_claimed,'A action changed B')
    a_submitted=export('AQ','FIXTURE-A')
    require(call('B1','FIXTURE-B','submit')=={'status':'ACCEPTED'},'B submit failed')
    require(export('AQ','FIXTURE-A')==a_submitted,'B action changed A')
    return {'case':'T13','coverage':'trusted broker physical fixture partitioning only','a':a_submitted,
            'b':export('BQ','FIXTURE-B'),'receipts':broker.receipts()}

def database_claim(core, store, coordinator, sessions, source_hash):
    """Deterministic overlap inside the winner's actual claim transaction."""
    import sqlite3
    actor = sessions[core.AUTHOR]
    args = (actor, core.PROJECT, core.TASK)
    observations = []
    with store.peer() as (db, guard):
        peer = core.Queue(db, fixture_sessions=sessions, trusted_clock=lambda:0,
                          source_sha256=source_hash, storage_guard=guard)
        peer.bind_fixture_peer(coordinator)
        def contend():
            try:
                peer.claim(*args, 'fixture-claim-peer')
            except sqlite3.OperationalError as exc:
                if str(exc) != 'database is locked':
                    raise
                observations.append('overlapping write refused')
                return 1
            raise RuntimeError('Second writer accepted inside first transaction')
        store.db.create_function('fixture_contend', 0, contend)
        store.db.execute('CREATE TEMP TRIGGER fixture_overlap BEFORE INSERT ON p3_claim_receipts BEGIN SELECT fixture_contend(); END')
        try:
            token = coordinator.claim(*args, 'fixture-claim-winner')
        finally:
            store.db.execute('DROP TRIGGER temp.fixture_overlap')
            store.db.create_function('fixture_contend', 0, None)
        require(len(observations)==1, 'Overlap unobserved')
        try:
            peer.claim(*args, 'fixture-claim-peer')
        except ValueError as exc:
            require(str(exc)=='Already claimed', 'Unexpected denial')
        else:
            raise RuntimeError('Claim duplicated after commit')
        coordinator.submit(*args, token, core.CONTENT[1], core.EVIDENCE[1], 'fixture-winner-submit')
    with store.peer() as (reader, guard):
        guard(reader)
        counts = [reader.execute(sql).fetchone()[0] for sql in (
            'SELECT attempts FROM p3_tasks','SELECT count(*) FROM p3_claim_receipts',
            'SELECT count(*) FROM p3_revisions')]
    require(counts == [1,1,1], 'Fresh reader observed inconsistent claim')
    return {'overlap':observations,'attempts_claims_revisions':counts,'postcommit_denial':'Already claimed'}
