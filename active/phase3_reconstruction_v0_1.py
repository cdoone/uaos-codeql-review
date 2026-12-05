"""Draft reviewer-side reconstruction helper. No application import or entry point.
Pins must be retained separately by an independent reviewer before use.
Does not authenticate the runner, prove completeness of real findings, or verify hardware.
"""
import hashlib
import json


def hash_record(obj):
    return hashlib.sha256(json.dumps(obj,sort_keys=True,separators=(',',':'),ensure_ascii=True).encode()).hexdigest()


def need(ok, msg):
    if not ok: raise ValueError(msg)


def reconstruct(packet, *, expected_source, expected_export, expected_event_head):
    r=packet['record']
    need(packet['sha256']==expected_export==hash_record(r),'Export pin differs')
    need(r['runner_source_sha256']==expected_source,'Source pin differs')
    need(r['scope']=='fictional only' and r['version']=='v0.4','Wrong scope or version')
    prev=None; tick=0; state='NO_TASK'; epoch=1; revision=0
    by_seq={}; submitted={}; reviews={}; owner={}; delivery={}
    for i,event in enumerate(r['p3_events'],1):
        payload=dict(event); event_hash=payload.pop('event_hash')
        need(event['seq']==i and event['prior_hash']==prev and event_hash==hash_record(payload),'Event sequence or hash differs')
        need(type(event['tick']) is int and event['tick']>=tick and event['project_id']=='P3-FICTIONAL','Event clock or project differs')
        kind=event['action']; detail=json.loads(event['detail'])
        if kind=='ENQUEUED':
            need(state=='NO_TASK' and event['before_state'] is None and event['after_state']=='QUEUED' and event['actor']=='CEO','Unexpected enqueue')
        else:
            need(event['before_state']==state,'Non-contiguous state history')
        if kind=='ROUTED':
            need(event['actor']=='SYSTEM_ROUTER' and detail.get('initiating_fixture')=='CEO','Routing provenance differs')
        elif kind=='COORDINATOR_REOPENED':
            need(event['actor']=='SYSTEM_RESTART_RECOVERY' and detail['previous_epoch']==epoch and detail['epoch']==epoch+1 and event['after_state']==state,'Invalid coordinator generation')
            epoch+=1
        elif kind=='RESTART_CLAIM_RECOVERED':
            need(event['actor']=='SYSTEM_RESTART_RECOVERY' and detail['epoch']==epoch and detail['previous_epoch']==epoch-1,'Invalid recovery provenance')
        elif kind=='SUBMITTED':
            revision+=1; need(event['actor']=='Business Research Manager' and event['revision']==revision,'Invalid submission')
            submitted[revision]=detail['revision_hash']
        elif kind=='QA_DECISION':
            need(event['actor']=='Independent QA' and revision in submitted and revision not in reviews and detail['revision_hash']==submitted[revision],'Invalid review event')
            reviews[revision]=(detail['verdict'],detail['revision_hash'])
        elif kind=='OWNER_DECISION':
            need(event['actor']=='CEO' and state=='AWAITING_OWNER' and reviews.get(revision)==('APPROVED',detail['revision_hash']) and revision not in owner,'Invalid owner event')
            owner[revision]=(event['after_state'],detail['revision_hash'],detail['approval_id'])
        elif kind in ('DENIED','MOCK_DELIVERY_ACK'):
            need(event['after_state']==state,'Non-transition event changed state')
            if kind=='MOCK_DELIVERY_ACK':
                seq=detail['offer_seq']; need(type(seq) is int and seq in by_seq and seq not in delivery,'Invalid delivery event')
                delivery[seq]=(event['actor'],epoch,event['tick'],detail['receipt_hash'])
        elif kind not in ('ENQUEUED','CLAIMED','EXPIRED_CLAIM_RECOVERED'):
            raise ValueError('Unknown event action')
        need(event['revision']==revision,'Event revision inconsistent')
        state=event['after_state']; tick=event['tick']; prev=event_hash; by_seq[i]=event
    need(prev==r['event_head']==expected_event_head and epoch==r['epoch'],'Final event or epoch pin differs')
    task=r['task']
    need((task is None and state=='NO_TASK') or (task is not None and task['status']==state and task['revision']==revision),'Final task differs')
    prior=None
    for v, row in enumerate(r['p3_revisions'],1):
        expected=hash_record(['P3-FICTIONAL','P3-001',v,row['author'],row['content'],row['evidence'],prior])
        need(row['version']==v and row['prior_hash']==prior and row['content_hash']==expected==submitted.get(v),'Revision record differs')
        prior=expected
    need(len(r['p3_revisions'])==len(submitted)==revision,'Revision inventory differs')
    need(len(r['p3_reviews'])==len(reviews),'Review inventory differs')
    for row in r['p3_reviews']:
        need((row['verdict'],row['revision_hash'])==reviews.get(row['version']) and row['reviewer']=='Independent QA','Review row differs')
    need(len(r['p3_owner_decisions'])==len(owner),'Owner inventory differs')
    for row in r['p3_owner_decisions']:
        need((row['decision'],row['revision_hash'],row['approval_id'])==owner.get(row['version']) and row['owner']=='CEO','Owner row differs')
    offers={o['event_seq']:o for o in r['p3_outbox']}
    need(len(offers)==len(r['p3_outbox']),'Duplicate offer')
    for seq, o in offers.items():
        ev=by_seq[seq]
        need(o['state']==ev['after_state'] and o['revision']==ev['revision'] and o['project_id']=='P3-FICTIONAL','Offer event differs')
    need(len(r['p3_delivery_receipts'])==len(delivery),'Delivery receipt inventory differs')
    for row in r['p3_delivery_receipts']:
        seq=row['event_seq']; offer=offers[seq]
        expected=hash_record(['mock-delivery','P3-FICTIONAL','P3-001',seq,row['recipient'],row['epoch'],row['tick']])
        need(row['receipt_hash']==expected and offer['recipient']==row['recipient'] and offer['epoch']==row['epoch'] and delivery.get(seq)==(row['recipient'],row['epoch'],row['tick'],expected),'Receipt differs')
    return {'scope':'partial reconstruction only','event_count':len(by_seq),'revision_count':revision,'state':state,'epoch':epoch}

# Remaining T17 subcases: complete state-edge and finding-rule verification,
# all offer/receipt expected inventories, negative tamper cases, test receipt and environment
# verification, independently retained source/runner/schema/receipt pins.

def compare_decision_history(packet, expected_history, **pins):
    """Expected tuples must come from separately retained reviewer observations."""
    result = reconstruct(packet, **pins)
    events = packet['record']['p3_events']
    observed = [(e['task_id'], e['project_id'], e['actor'], e['action'],
                 e['before_state'], e['after_state'], e['revision'], e['event_hash'])
                for e in events]
    need(observed == [tuple(item) for item in expected_history], 'Independent history differs')
    revisions = {row['version']:row for row in packet['record']['p3_revisions']}
    for row in packet['record']['p3_reviews']:
        revision = revisions[row['version']]
        need(row['reviewer'] != revision['author'] and row['revision_hash'] == revision['content_hash'],
             'Independent review binding differs')
        if row['verdict'] == 'APPROVED':
            gates = json.loads(row['gates'])
            need(type(row['score']) is int and row['score'] >= 95 and gates and
                 all(value is True for value in gates.values()), 'Approval gates inconsistent')
    return result
