"""RC3 attended, local-only test entry. Reviewed operator supplies the manifest pin."""
import argparse
import csv
import hashlib
import json
import multiprocessing
import os
import secrets
import sqlite3
import sys
import time
import types
from contextlib import ExitStack, closing
from pathlib import Path

BASE=Path(__file__).resolve().parent
ROOT=Path.home()/'Universal_AI_OS_Phase3_RC18_3_Test'
EVIDENCE=Path.home()/'Universal_AI_OS_Phase3_RC18_3_Evidence'
SCHEMA='0a5255715fc14549cce0b587ed4f948f5178a7084c0fdb58ff735d596c268d68'


def check(ok,reason):
    if not ok:
        raise RuntimeError(reason)


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def load_inputs(pin):
    raw=(BASE/'SHA256_MANIFEST.txt').read_bytes()
    check(digest(raw)==pin,'Unapproved source manifest')
    files={}
    for line in raw.decode().splitlines():
        expected,name=line.split('  ',1)
        b=(BASE/name).read_bytes()
        check(digest(b)==expected,'Input pin differs')
        files[name]=b
    def module(name):
        m=types.ModuleType(name)
        sys.modules[name]=m
        exec(compile(files[name],name,'exec'),m.__dict__)
        return m
    modules={k:module(next(n for n in files if n.startswith('active/phase3_'+k+'_v'))) for k in
             ('handoff_core','test_runner','storage_adapter','contention_subcases','interruption','storage_subcases','receipt_verifier','reconstruction')}
    modules.update({k:module(k+'.py') for k in ('custody','worker_fixture')})
    return modules,files


def retain(evidence_fd,path,obj):
    fd=os.open(path.name,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600,dir_fd=evidence_fd)
    with os.fdopen(fd,'wb') as f:
        f.write(json.dumps(obj,sort_keys=True).encode()+b'\n')
        f.flush()
        os.fsync(f.fileno())
    os.fsync(evidence_fd)


def denial(call):
    try: call()
    except ValueError: return
    raise RuntimeError('Expected refusal')


def worker(m,packet):
    from dataclasses import replace
    principal=object()
    a=m.Assignment('P3-FICTIONAL','BRM-FIC-001',1,digest(packet),'RC2-FICTIONAL-ONE')
    issue=lambda:m.DraftReturn(a,principal,packet,time.monotonic()+15)
    denial(lambda:m.DraftReturn(replace(a,revision=2),principal,packet,time.monotonic()+15))
    w=issue()
    for field,value in [('project','foreign'),('task','other'),('revision',2),('request_id','duplicate'),('packet_sha256','wrong')]:
        denial(lambda:w.submit(principal,replace(a,**{field:value}),'draft'))
    denial(lambda:w.submit(object(),a,'draft'))
    denial(lambda:m.DraftReturn(a,principal,packet,time.monotonic()-1).submit(principal,a,'draft'))
    revoked=issue()
    revoked.revoke()
    denial(lambda:revoked.submit(principal,a,'draft'))
    check(w.submit(principal,a,'fictional draft')['status']=='AWAITING_INDEPENDENT_REVIEW','Draft routing')
    denial(lambda:w.submit(principal,a,'second draft'))
    return 'assignment, principal, expiry, revocation and replay checked'


def setup(m,store,h):
    c=m['handoff_core']
    ids={r:object() for r in c.ROLES}
    q=m['storage_adapter'].bind_queue(store,c,sessions=ids,clock=lambda:0,source_hash=h)
    q.enqueue(ids[c.CEO],c.PROJECT,c.TASK,c.SCOPE,c.AUTH,'fixture-enqueue')
    return q,ids


def branch(m,name,mode,pipe,h,root_fd):
    c=m['handoff_core']
    s=m['storage_adapter']
    factory=m['storage_subcases'].commit_boundary_connection_type()
    with s.Storage(ROOT,name,expected_schema=SCHEMA,connection_type=factory,root_fd=root_fd) as store:
        q,ids=setup(m,store,h)
        pipe.send(store.pins)
        check(pipe.poll(12) and pipe.recv()=='ACK','Baseline not retained')
        if mode=='precommit':
            m['interruption'].precommit_claim_child(store,q,c,ids,'fixture-rc2-claim',lambda:True)
        else:
            with store.peer() as (db,guard):
                peer=c.Queue(db,fixture_sessions=ids,trusted_clock=lambda:0,source_sha256=h,storage_guard=guard)
                peer.bind_fixture_peer(q)
                store.db.fault=mode
                try: q.claim(ids[c.AUTHOR],c.PROJECT,c.TASK,'fixture-rc2-claim')
                except sqlite3.OperationalError as exc:
                    check(str(exc) in ('Fixture failure before commit','Fixture acknowledgment lost'),'Incorrect fault')
                else: raise RuntimeError('Missing commit fault')
                for client in (q,peer):
                    try: client.claim(ids[c.AUTHOR],c.PROJECT,c.TASK,'fixture-replay')
                    except ValueError as exc:
                        check('uncertain' in str(exc).lower() or 'quarantined' in str(exc).lower() or 'outcome unknown' in str(exc).lower(),'Unexpected refusal')
                    except RuntimeError as exc:
                        check('quarantined' in str(exc).lower(),'Unexpected storage refusal')
                    else: raise RuntimeError('Write admitted during quarantine')
            pipe.send('FENCED')


def recovery(m,mode,h,root_fd,evidence_fd,held):
    name='run_'+secrets.token_hex(16)
    ctx=multiprocessing.get_context('fork')
    parent,child=ctx.Pipe()
    proc=ctx.Process(target=branch,args=(m,name,mode,child,h,root_fd))
    proc.start()
    child.close()
    try:
        check(parent.poll(12),'Baseline handshake timed out')
        pins=parent.recv()
        before,detail,verify=m['custody'].baseline(m['storage_adapter'],held,root_fd,name,pins)
        retain(evidence_fd,EVIDENCE/(mode+'.baseline.json'),dict(before=before,detail=detail,pins=pins,fixture=name))
        verify()
        parent.send('ACK')
        if mode!='precommit':
            check(parent.poll(12) and parent.recv()=='FENCED','Quarantine unverified')
        proc.join(12)
        check(proc.exitcode==(75 if mode=='precommit' else 0),'Child exit differs')
    finally:
        parent.close()
        if proc.is_alive():
            proc.kill()
            proc.join(5)
    verify()
    after,claim_rows,recovered=m['custody'].copy_snapshot(m['storage_adapter'],ROOT,root_fd,name,pins,SCHEMA)
    if mode=='after_commit_before_ack':
        key=m['handoff_core'].digest(['fixture-key','fixture-rc2-claim'])
        check(claim_rows==[(key,'CLAIMED','IN_PROGRESS')],'Committed operation identity differs')
        core=m['handoff_core']
        check(len(detail['tasks'])==len(recovered['tasks'])==1 and not detail['claims'],'Unexpected baseline')
        old=detail['tasks'][0]
        check(old['status']=='ASSIGNED' and old['revision']==old['attempts']==0,'Unexpected pre-claim task')
        check(len(recovered['claims'])==1,'Wrong claim count')
        token_hash=recovered['claims'][0]['token_hash']
        import re
        check(re.fullmatch('[0-9a-f]{64}',token_hash) and recovered['claims'][0]['task_id']==core.TASK,'Invalid claim receipt')
        expected=dict(old,status='IN_PROGRESS',attempts=old['attempts']+1,claim_actor=core.AUTHOR,
                      claim_token_hash=token_hash,lease_until=core.LEASE,claim_return='ASSIGNED',next_action='submit',updated_tick=0)
        check(recovered['tasks']==[expected],'Recovered task fields differ')
        prior=detail['events'][-1]
        event=dict(seq=prior['seq']+1,event_key=key,task_id=core.TASK,project_id=core.PROJECT,
                   actor=core.AUTHOR,action='CLAIMED',before_state='ASSIGNED',after_state='IN_PROGRESS',
                   revision=old['revision'],tick=0,detail='{}',prior_hash=prior['event_hash'])
        event['event_hash']=core.digest(event)
        check(recovered['events']==detail['events']+[event],'Historical event mutation or incorrect append')
        changes={k for k in before if before[k]!=after[k]}
        check(changes=={'p3_tasks','p3_events','p3_claim_receipts'},'Unexpected changed tables')
        for k in ('p3_events','p3_claim_receipts'):
            check(after[k][0]==before[k][0]+1,'Duplicate or missing claim')
    else:
        check(after==before,'Uncommitted mutation survived')
    return dict(before=before,after=after,recovered=recovered,fixture=name,exit=proc.exitcode)


def group_c(m,history,oracle,oracle_pin):
    # Static data only. A separate reviewer supplies these pins and expected timeline.
    raw=oracle.read_bytes()
    check(digest(raw)==oracle_pin=='cd2153869037653e5ceec04e331651c11fe1c7d63fb20371c5925010864836b6','Independent observation pin differs')
    expected=json.loads(raw)
    rid='run_215ae4184b484328a74dfe365bf581e2'
    summary=(history/(rid+'.summary.json')).read_bytes()
    summary_pin='e4629bf2fad20a1c2dade37afe5a0f61787369b47fad7658f1b198124f382feb'
    check(digest(summary)==summary_pin,'Historical summary differs')
    names=['receipt_%06d.json'%i for i in range(1,35)]+['artifact_T%02d.json'%i for i in range(1,18)]
    data={n:(history/n).read_bytes() for n in names}
    pins=json.loads(summary)['source_pins']
    refusals=m['receipt_verifier'].check_tamper_cases(data,summary_bytes=summary,external_summary_hash=summary_pin,source_pins=pins,expected_run_id=rid)
    packet=json.loads(data['artifact_T17.json'])['result']['packet']
    result=m['reconstruction'].compare_decision_history(packet,expected['history'],expected_source=pins['phase3_handoff_core_v0_4.py.txt'],expected_export=expected['export_sha256'],expected_event_head=expected['event_head'])
    return dict(mutations=refusals,history=result,oracle=oracle_pin)


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('mode',choices=['AB','C'])
    parser.add_argument('manifest_pin')
    parser.add_argument('--history',type=Path)
    parser.add_argument('--oracle',type=Path)
    parser.add_argument('--oracle-pin')
    args=parser.parse_args()
    m,files=load_inputs(args.manifest_pin)
    if args.mode=='C':
        check(args.history and args.oracle and args.oracle_pin,'Independent evidence required')
        print(json.dumps(group_c(m,args.history,args.oracle,args.oracle_pin)))
        return
    import platform
    check(platform.system()=='Darwin' and platform.python_version()=='3.9.6' and
          sqlite3.sqlite_version=='3.39.5' and sys.flags.isolated and sys.flags.dont_write_bytecode,'Wrong environment')
    s=m['storage_adapter']
    with ExitStack() as held:
        roots=[]
        for path in (ROOT,EVIDENCE):
            fd=s.open_dir(path)
            held.callback(os.close,fd)
            st=os.fstat(fd)
            check(st.st_uid==os.getuid() and st.st_mode & 0o777==0o700 and not os.listdir(fd),'Private empty directory required')
            roots.append(fd)
        check(s.identity(os.fstat(roots[0]))!=s.identity(os.fstat(roots[1])),'Aliased roots')
        execute_ab(args,m,files,s,*roots,held)


def execute_ab(args,m,files,s,root_fd,evidence_fd,held):
    os.umask(0o077)
    retain(evidence_fd,EVIDENCE/'intent.json',dict(manifest=args.manifest_pin,retry=False))
    h=digest(files['active/phase3_handoff_core_v0_4.py.txt'])
    stage='A'
    try:
        for case in ('T01','T04','T06','T07','T08','T09','T10'):
            stage=case
            f=m['test_runner'].Fixture(m['handoff_core'],h)
            try:
                if case=='T09':
                    def record_boundary(ref,data):
                        retain(evidence_fd,EVIDENCE/(ref+'.json'),dict(assertion=ref,export=data))
                    m['test_runner'].t09(f,record_boundary)
                else:
                    m['test_runner'].CASES[case](f)
                    retain(evidence_fd,EVIDENCE/(case+'.json'),f.export())
            finally: f.db.close()
        stage='A-worker'
        retain(evidence_fd,EVIDENCE/'worker.json',worker(m['worker_fixture'],files['BRM-FIC-001.txt']))
        stage='B-contention'
        with s.Storage(ROOT,'run_'+secrets.token_hex(16),expected_schema=SCHEMA,root_fd=root_fd) as store:
            q,ids=setup(m,store,h)
            retain(evidence_fd,EVIDENCE/'contention.json',m['contention_subcases'].database_claim(m['handoff_core'],store,q,ids,h))
        for stage in ('precommit','before_commit','after_commit_before_ack'):
            retain(evidence_fd,EVIDENCE/(stage+'.json'),recovery(m,stage,h,root_fd,evidence_fd,held))
        retain(evidence_fd,EVIDENCE/'terminal.json',dict(status='REVIEW_REQUIRED',acceptance_passed=[]))
    except BaseException as exc:
        retain(evidence_fd,EVIDENCE/'stop.json',dict(stage=stage,error=type(exc).__name__,retry=False))
        raise


if __name__=='__main__':
    main()
