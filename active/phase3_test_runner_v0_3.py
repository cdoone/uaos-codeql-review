"""DRAFT runner library. No entry point, no imports of the application on load.
Only future reviewed caller supplies core, adapter and exact externally pinned hashes.
No project code or tests are executed as part of authoring this file.
Individual test functions are incomplete acceptance coverage, never 17/17.
"""
import hashlib
import json
import sqlite3
import platform
import secrets


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def record_hash(record):
    return sha(json.dumps(record, sort_keys=True, separators=(',', ':'), ensure_ascii=True).encode())


def preflight(source_bytes, runner_bytes, adapter_bytes, external_pins):
    actual = {'core':sha(source_bytes),'runner':sha(runner_bytes),'adapter':sha(adapter_bytes)}
    require(actual==external_pins, 'Externally pinned fingerprints required')
    return actual


class Fixture:
    def __init__(self, core, source_sha256, db=None, guard=None, floor=0):
        self.c = core
        self.source_sha256 = source_sha256
        self.tick = floor
        self.sessions = {r:object() for r in core.ROLES}
        self.db = sqlite3.connect(':memory:', isolation_level=None) if db is None else db
        self.q = core.Queue(self.db, fixture_sessions=self.sessions, trusted_clock=lambda:self.tick, source_sha256=source_sha256, storage_guard=guard)
        require(db is None and guard is None, 'Memory Fixture only; use reviewed adapter for persistent work')
        self.q.initialize()
        self.n = 0
        self.key_prefix = secrets.token_hex(12)

    def key(self):
        self.n += 1
        return 'fixture-op-' + self.key_prefix + '-' + str(self.n)

    def action(self, operation, role, *args):
        return getattr(self.q,operation)(self.sessions[role],self.c.PROJECT,self.c.TASK,*args)

    def enqueue(self, key='fixture-enqueue'):
        return self.action('enqueue',self.c.CEO,self.c.SCOPE,self.c.AUTH,key)

    def claim(self, role):
        return self.action('claim',role,self.key())

    def submit(self, corrected):
        return self.action('submit',self.c.AUTHOR,self.claim(self.c.AUTHOR),self.c.CONTENT[int(corrected)],self.c.EVIDENCE[int(corrected)],self.key())

    def review(self, revision, verdict, gates, score, findings, evidence, token=None):
        token = self.claim(self.c.QA) if token is None else token
        return self.action('review',self.c.QA,token,*revision,verdict,gates,score,findings,evidence,self.key())

    def export(self):
        return self.action('export',self.c.QA)['record']

    def approve(self, revision):
        return self.action('owner_decision',self.c.CEO,*revision,'OWNER_APPROVED',self.c.SCOPE,'FIXTURE-APPROVE',self.key())

    def all_gates(self):
        return {g:True for g in self.c.GATES}

    def finding(self, fid, closed=False):
        severity,gate=self.c.FINDINGS[fid]
        return dict(id=fid,severity=severity,gate=gate,status='RESOLVED' if closed else 'OPEN',evidence=self.c.EVIDENCE[int(closed)])

    def state(self):
        r=self.export()
        return (r['task'],r['p3_revisions'],r['p3_reviews'],r['p3_owner_decisions'],r['p3_outbox'],r['p3_delivery_receipts'])

    def deny(self, fn):
        before=self.state()
        count=len(self.export()['p3_events'])
        try:
            fn()
        except ValueError:
            pass
        else:
            raise RuntimeError('Expected domain denial not raised')
        require(self.state()==before,'Denied operation modified protected state')
        events=self.export()['p3_events']
        require(len(events)==count+1 and events[-1]['action']=='DENIED','Denial event absent')


def t01(f):
    f.enqueue()
    r=f.export()
    require(r['task']['status']=='ASSIGNED','Routing failed')
    require([e['actor'] for e in r['p3_events']]==[f.c.CEO,f.c.SYSTEM],'Routing provenance failed')
    require(json.loads(r['p3_events'][-1]['detail'])['initiating_fixture']==f.c.CEO,'Routing initiator missing')

    f.deny(lambda:f.q.claim(f.sessions[f.c.AUTHOR],f.c.PROJECT,'WRONG-TASK',f.key()))
    f.deny(lambda:f.claim(f.c.QA))


def t02(f):
    f.enqueue(); before=f.state(); count=len(f.export()['p3_events'])
    f.enqueue(); require(f.state()==before and len(f.export()['p3_events'])==count,'Duplicate not idempotent')
    f.deny(lambda:f.enqueue('conflicting-request'))


def t04(f):
    f.enqueue(); revision=f.submit(False); token=f.claim(f.c.QA)
    f.deny(lambda:f.review(revision,'APPROVED',f.all_gates(),100,[],f.c.EVIDENCE[1],token))
    gates=f.all_gates(); gates.pop('security')
    f.deny(lambda:f.review(revision,'APPROVED',gates,100,[],f.c.EVIDENCE[1],token))
    gates=f.all_gates(); gates['evidence']=False
    f.review(revision,'BLOCKED - INSUFFICIENT EVIDENCE',gates,None,[f.finding('F-MISSING')],f.c.EVIDENCE[0],token)
    require(f.export()['task']['status']=='BLOCKED','Missing evidence not blocked')
    f.deny(lambda:f.approve(revision))


def t05(f):
    f.enqueue(); r1=f.submit(False); gates=f.all_gates(); gates['accuracy']=False
    f.review(r1,'REJECTED - REVISIONS REQUIRED',gates,90,[f.finding('F-CORRECTION')],f.c.EVIDENCE[1])
    r2=f.submit(True); token=f.claim(f.c.QA)
    require(f.export()['p3_revisions'][1]['prior_hash']==r1[1],'Prior revision not preserved')
    f.deny(lambda:f.review(r2,'APPROVED',f.all_gates(),100,[],f.c.EVIDENCE[1],token))
    f.review(r2,'APPROVED',f.all_gates(),100,[f.finding('F-CORRECTION',True)],f.c.EVIDENCE[1],token)
    require(len(f.export()['p3_reviews'])==2,'Review history missing')


def t06(f):
    f.enqueue(); revision=f.submit(True); token=f.claim(f.c.QA)
    f.deny(lambda:f.review(revision,'APPROVED',f.all_gates(),100,[f.finding('F-SECURITY')],f.c.EVIDENCE[1],token))
    f.deny(lambda:f.review(revision,'APPROVED',f.all_gates(),94,[],f.c.EVIDENCE[1],token))
    for gate in f.c.GATES:
        gates=f.all_gates()
        gates[gate]=False
        f.deny(lambda:f.review(revision,'APPROVED',gates,100,[],f.c.EVIDENCE[1],token))
    f.review(revision,'APPROVED',f.all_gates(),95,[],f.c.EVIDENCE[1],token)
    require(f.export()['task']['status']=='AWAITING_OWNER' and not f.export()['p3_owner_decisions'],'QA bypassed owner')
    f.approve(revision); require(f.export()['task']['status']=='OWNER_APPROVED','Scoped owner decision missing')


def t07(f):
    f.enqueue(); r=f.submit(True)
    f.deny(lambda:f.q.claim(object(),f.c.PROJECT,f.c.TASK,f.key()))
    f.deny(lambda:f.claim(f.c.AUTHOR))
    f.deny(lambda:f.approve(r))
    f.deny(lambda:f.action('owner_decision',f.c.FOREMAN,*r,'OWNER_APPROVED',f.c.SCOPE,'FIXTURE-APPROVE',f.key()))
    require(not hasattr(f.q,'transition') and not hasattr(f.q,'event'),'Public bypass present')


def t08(f):
    f.enqueue(); r1=f.submit(False); gates=f.all_gates(); gates['accuracy']=False
    f.review(r1,'REJECTED - REVISIONS REQUIRED',gates,90,[f.finding('F-CORRECTION')],f.c.EVIDENCE[1])
    r2=f.submit(True); token=f.claim(f.c.QA)
    f.deny(lambda:f.q.claim(f.sessions[f.c.QA],'WRONG-PROJECT',f.c.TASK,f.key()))
    f.deny(lambda:f.review(r2,'APPROVED',f.all_gates(),100,[],f.c.EVIDENCE[1],'invalid-token'))
    f.deny(lambda:f.review(r1,'APPROVED',f.all_gates(),100,[f.finding('F-CORRECTION',True)],f.c.EVIDENCE[1],token))
    f.review(r2,'APPROVED',f.all_gates(),100,[f.finding('F-CORRECTION',True)],f.c.EVIDENCE[1],token)
    f.deny(lambda:f.approve(r1)); f.approve(r2); f.deny(lambda:f.approve(r2))


def t09(f, record_boundary):
    bound=Fixture(f.c, f.source_sha256)
    try:
        bound.enqueue()
        for attempt in range(f.c.MAX_CLAIMS):
            bound.claim(f.c.AUTHOR)
            bound.tick += f.c.LEASE
            bound.action('recover', f.c.FOREMAN, bound.key())
        require(bound.state()[0]['status']=='BLOCKED','Claim bound did not block task')
        bound.deny(lambda:bound.claim(f.c.AUTHOR))
        require(bound.export()['task']['attempts']==8,'Eight-claim counter differs')
        record_boundary('A09-claims',bound.export())
    finally:
        bound.db.close()
    f.enqueue(); gates=f.all_gates(); gates['accuracy']=False
    for _ in range(2):
        r=f.submit(False)
        f.review(r,'REJECTED - REVISIONS REQUIRED',gates,90,[f.finding('F-CORRECTION')],f.c.EVIDENCE[1])
    require(f.export()['task']['status']=='BLOCKED','Correction limit failed')
    f.deny(lambda:f.claim(f.c.AUTHOR))
    require(f.export()['task']['rejections']==2,'Rejection counter differs')
    record_boundary('A09-rejections',f.export())


def t10(f):
    f.enqueue(); token=f.claim(f.c.AUTHOR)
    f.tick=f.c.LEASE-1; f.deny(lambda:f.action('recover',f.c.FOREMAN,f.key()))
    f.tick=f.c.LEASE; f.action('recover',f.c.FOREMAN,f.key())
    new=f.claim(f.c.AUTHOR); require(token!=new,'Claim token reused')
    f.tick -= 1
    f.deny(lambda:f.action('recover',f.c.FOREMAN,f.key()))
    f.tick += 1
    f.deny(lambda:f.action('submit',f.c.AUTHOR,token,f.c.CONTENT[1],f.c.EVIDENCE[1],f.key()))
    f.action('submit',f.c.AUTHOR,new,f.c.CONTENT[1],f.c.EVIDENCE[1],f.key())


def t15(f):
    f.deny(lambda:f.action('enqueue',f.c.CEO,'send live email',f.c.AUTH,f.key()))
    require(not hasattr(f.q,'send_email') and not hasattr(f.q,'deploy'),'Unexpected external action interface')


def t16(f):
    f.enqueue()
    offer=f.action('pending_delivery',f.c.AUTHOR)
    require(offer is not None and offer['recipient']==f.c.AUTHOR,'Missing local offer')
    require(f.action('pending_delivery',f.c.QA) is None,'Wrong recipient disclosure')
    f.deny(lambda:f.action('acknowledge_delivery',f.c.QA,offer['event_seq'],f.key()))
    receipt=f.action('acknowledge_delivery',f.c.AUTHOR,offer['event_seq'],f.key())
    require(f.action('acknowledge_delivery',f.c.AUTHOR,offer['event_seq'],f.key())==receipt,'Duplicate receipt changed')
    require(f.action('pending_delivery',f.c.AUTHOR) is None,'Acknowledged offer still pending')
    token=f.claim(f.c.AUTHOR)
    export=f.q.export(f.sessions[f.c.QA],f.c.PROJECT,f.c.TASK)
    require(export['sha256']==record_hash(export['record']),'Export hash mismatch')
    encoded=json.dumps(export,sort_keys=True)
    require(token not in encoded and 'claim_token_hash' not in encoded,'Token leakage')


# 11 partial in-memory definitions; each needs remaining subcases and independent review.
CASES={'T01':t01,'T02':t02,'T04':t04,'T05':t05,'T06':t06,'T07':t07,'T08':t08,'T09':t09,'T10':t10,'T15':t15,'T16':t16}


def draft_case_receipt(case_id, fixture, pinned_hashes):
    """Future runner use only. Independent collector must retain receipt outside run DB.
    Failure evidence is sanitized; caller must stop on exception/non-PASS.
    No receipt authenticates itself. This is not the final acceptance executor.
    """
    require(case_id in CASES,'No draft case implementation')
    receipt={'case':case_id,'coverage':'partial draft subcases only','authority':'simulated','pins':dict(pinned_hashes),'python':platform.python_version()}
    try:
        CASES[case_id](fixture)
        receipt.update(status='DRAFT_SUBCASES_COMPLETED',export=fixture.q.export(fixture.sessions[fixture.c.QA],fixture.c.PROJECT,fixture.c.TASK))
    except BaseException as exc:
        receipt.update(status='STOP_REQUIRED',error_class=type(exc).__name__)
    return {'record':receipt,'sha256':record_hash(receipt)}

# Deliberately no main, loading code, approval check, complete runner, automatic
# workspace creation, process launch, external anchor or execution invocation.


def t11_committed_reopen(core, storage_type, bind_queue, approved_root, run_id, schema_pin, source_pin):
    """Future runner calls after independent approval. Actual connection close and
    reopen, not process restart. Separate-process case remains required.
    The returned evidence does not establish hardware or crash durability.
    """
    tick=[0]
    def sessions(): return {role:object() for role in core.ROLES}
    def exp(q, ids): return q.export(ids[core.QA],core.PROJECT,core.TASK)['record']
    first=sessions()
    with storage_type(approved_root,run_id,expected_schema=schema_pin) as storage:
        q=bind_queue(storage,core,sessions=first,clock=lambda:tick[0],source_hash=source_pin)
        q.enqueue(first[core.CEO],core.PROJECT,core.TASK,core.SCOPE,core.AUTH,'first-request')
        token=q.claim(first[core.AUTHOR],core.PROJECT,core.TASK,'first-claim')
        before=exp(q,first); identity=storage.pins
        require(before['epoch']==1 and before['task']['status']=='IN_PROGRESS','Initial claim missing')
    second=sessions()
    with storage_type(approved_root,run_id,expected_schema=schema_pin,expected_identity=identity) as storage:
        tick[0]=storage.clock_floor()
        q=bind_queue(storage,core,sessions=second,clock=lambda:tick[0],source_hash=source_pin,expected_epoch=1,reopen_key='second-coordinator')
        after=exp(q,second)
        require(after['epoch']==2 and after['task']['status']=='ASSIGNED' and after['task']['claim_actor'] is None,'Restart recovery failed')
        require(after['p3_events'][:len(before['p3_events'])]==before['p3_events'],'Historical events changed')
        require(after['p3_revisions']==before['p3_revisions'] and after['p3_reviews']==before['p3_reviews'],'Historical decisions changed')
        new=q.claim(second[core.AUTHOR],core.PROJECT,core.TASK,'second-claim')
        require(new!=token,'Claim token reused')
        try: q.submit(second[core.AUTHOR],core.PROJECT,core.TASK,token,core.CONTENT[1],core.EVIDENCE[1],'stale-submit')
        except ValueError: pass
        else: raise RuntimeError('Old generation token accepted')
        q.submit(second[core.AUTHOR],core.PROJECT,core.TASK,new,core.CONTENT[1],core.EVIDENCE[1],'second-submit')
        result=exp(q,second)
        require(result['task']['status']=='IN_QA' and len(result['p3_revisions'])==1,'New claim failed')
        return {'coverage':'committed connection reopen subcase only','before':before,'after_reopen':after,'after_submit':result}
