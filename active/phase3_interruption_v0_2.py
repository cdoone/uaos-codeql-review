"""DRAFT: committed interruption reconciliation, no entry point.
Only a future approved parent/child runner supplies storage handles and independent pins.
Never opens an unknown database, replays a command, removes a journal or resumes a queue.
"""
import re
import hashlib
import json


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def pin(value):
    return type(value) is str and re.fullmatch(r'[0-9a-f]{64}', value) is not None


def observe(storage, snapshot_digest, operation_key):
    """Read committed state BEFORE queue.resume changes the epoch and event chain.
    Trusted coordinator lock and reviewed storage adapter must already be held.
    No token values, SQL text or customer data returned.
    """
    require(type(operation_key) is str and re.fullmatch(r'fixture-interrupt-[0-9a-f]{32}', operation_key), 'Fixed fixture operation key required')
    storage.verify_initialized()
    db=storage.db
    require(not db.in_transaction, 'Unexpected transaction')
    task=db.execute('SELECT status,revision,attempts,claim_actor FROM p3_tasks').fetchall()
    require(len(task)==1, 'Exactly one fixture task required')
    epoch=db.execute('SELECT epoch FROM p3_coordinator WHERE singleton=1').fetchone()[0]
    event=db.execute('SELECT seq,event_hash,action,before_state,after_state FROM p3_events WHERE event_key=?',(hashlib.sha256(json.dumps(['fixture-key',operation_key],ensure_ascii=True,sort_keys=True,separators=(',',':')).encode()).hexdigest(),)).fetchall()
    require(len(event)<=1, 'Duplicate operation event')
    head=db.execute('SELECT seq,event_hash FROM p3_events ORDER BY seq DESC LIMIT 1').fetchone()
    require(head is not None and pin(head[1]), 'Missing event head')
    return {'run_id':storage.run_id,'epoch':epoch,'digest':snapshot_digest(storage),'status':task[0][0],
            'revision':task[0][1],'attempts':task[0][2],'claim_actor':task[0][3],
            'event':None if not event else list(event[0]),'head':list(head)}


def reconcile(before, after, expected_event, expected_status):
    """Classification ONLY, never authority to retry. Parent independently retains before.
    A matching single event is evidence of a committed operation, not complete proof
    of all state invariants. The caller must reconstruct the full export separately.
    """
    require(before['run_id']==after['run_id'] and before['epoch']==after['epoch'], 'Identity or epoch changed')
    require(pin(before['digest']) and pin(after['digest']) and before['event'] is None,'Invalid observation pins')
    event=after['event']
    if event is None and before==after:
        result='UNCHANGED_COMMITTED_STATE'
    elif (event is not None and event[0]==before['head'][0]+1 and event[1]==after['head'][1]
          and after['head'][0]==event[0] and event[2]==expected_event
          and event[3]==before['status'] and event[4]==expected_status
          and after['status']==expected_status and after['digest']!=before['digest']):
        result='MATCHING_COMMIT_EVENT_REQUIRES_RECONSTRUCTION'
    else:
        result='INDETERMINATE_STOP'
    return {'classification':result,'retry_authorized':False,'before':before,'after':after}


def committed_claim_reopen(storage, core, snapshot_digest, before, operation_key):
    """Parent side of future T11 committed child interruption case.
    Child must have exited after claiming and before closing its connection.
    Parent verifies exact path/inode pins, process exit receipt and no journal FIRST.
    This function does not prove child exit or operate a live queue.
    """
    after=observe(storage,snapshot_digest,operation_key)
    result=reconcile(before,after,'CLAIMED','IN_PROGRESS')
    require(result['classification']=='MATCHING_COMMIT_EVENT_REQUIRES_RECONSTRUCTION','Committed claim not reconciled')
    require(after['attempts']==before['attempts']+1 and after['revision']==before['revision']
            and after['claim_actor']==core.AUTHOR,'Claim state differs')
    return result

# Hot journal, missing pins, unsafe path, corrupted DB, ambiguous observations:
# stop, retain bytes, no queue binding, no journal removal, no replay.
# Controlled child launcher, barrier, termination and exact process receipt still needed.

def precommit_claim_child(store, queue, core, sessions, operation, retain_before):
    """Future disposable child only. Observer must persist the baseline before ACK."""
    import os
    if retain_before() is not True:
        raise RuntimeError('Independent baseline acknowledgment required')
    def interrupt():
        os._exit(75)
    store.db.create_function('fixture_interrupt', 0, interrupt)
    store.db.execute('CREATE TEMP TRIGGER fixture_interrupt AFTER INSERT ON p3_claim_receipts BEGIN SELECT fixture_interrupt(); END')
    queue.claim(sessions[core.AUTHOR], core.PROJECT, core.TASK, operation)
    raise RuntimeError('Precommit interruption point missed')
