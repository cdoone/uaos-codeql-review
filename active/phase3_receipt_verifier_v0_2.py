"""DRAFT read-only receipt verifier. Accepts supplied bytes; never executes candidate.
A separate reviewer must obtain the pinned source inventory and the session summary
hash independently. This verifies structure and bytes, not test semantics or identity.
"""
import hashlib
import json
import re

CASES=tuple('T%02d'%n for n in range(1,18))

def need(ok,msg):
    if not ok: raise ValueError(msg)

def sha(raw): return hashlib.sha256(raw).hexdigest()

def canonical(value):
    return json.dumps(value,sort_keys=True,separators=(',',':'),ensure_ascii=True,allow_nan=False).encode('ascii')

def pairs(items):
    result={}
    for k,v in items:
        need(k not in result,'Duplicate JSON key'); result[k]=v
    return result

def decode(raw, *, newline=True):
    need(type(raw) is bytes and 0<len(raw)<=4_000_000,'Invalid evidence size')
    value=json.loads(raw.decode('ascii'),object_pairs_hook=pairs)
    need(type(value) is dict and raw==canonical(value)+(b'\n' if newline else b''),'Noncanonical evidence')
    return value

def verify(*, files, summary_bytes, external_summary_hash, source_pins, expected_run_id):
    need(re.fullmatch(r'run_[0-9a-f]{32}',expected_run_id) is not None,'Invalid run ID')
    need(type(source_pins) is dict and len(source_pins)==11 and all(re.fullmatch('[0-9a-f]{64}',h) for h in source_pins.values()),'Independent source pins required')
    need(sha(summary_bytes)==external_summary_hash,'Unanchored or changed summary')
    summary=decode(summary_bytes,newline=True)
    need(summary.get('status')=='PARTIAL_SUBCASES_ONLY' and summary.get('acceptance_passed')==[],'Not a complete partial-only session')
    need(summary.get('partial_completed')==list(CASES) and summary.get('not_completed')==[],'Incomplete cases')
    need(summary.get('receipt_count')==34,'Receipt count differs')
    need(summary.get('run_id')==expected_run_id and summary.get('source_pins')==source_pins,'Summary binding differs')
    expected={'receipt_%06d.json'%i for i in range(1,35)}|{'artifact_'+case+'.json' for case in CASES}
    need(type(files) is dict and set(files)==expected,'Missing or extra evidence file')
    head=None
    for i,case in enumerate(CASES):
        for j,phase,outcome in ((1,'START','STARTED'),(2,'END','SUBCASE_COMPLETE')):
            seq=2*i+j; envelope=decode(files['receipt_%06d.json'%seq]); need(set(envelope)=={'record','sha256'},'Receipt envelope differs')
            rec=envelope['record']; need(type(rec) is dict,'Invalid receipt body')
            need(set(rec)=={'run_id','seq','prior_hash','case','phase','outcome','artifact_sha256','exit_code','source_pins','scope'},'Receipt fields differ')
            need(rec['run_id']==expected_run_id and type(rec['seq']) is int and rec['seq']==seq and rec['prior_hash']==head,'Broken receipt sequence')
            need(rec['case']==case and rec['phase']==phase and rec['outcome']==outcome,'Receipt transition differs')
            need(rec['source_pins']==source_pins and rec['scope']=='FICTIONAL_LOCAL_ONLY' and rec['exit_code'] is None,'Receipt binding differs')
            head=sha(canonical(rec)); need(head==envelope['sha256'],'Receipt digest differs')
            if j==1: need(rec['artifact_sha256'] is None,'Unexpected start artifact')
            else:
                raw=files['artifact_'+case+'.json']; need(sha(raw)==rec['artifact_sha256'],'Artifact digest differs')
                art=decode(raw)
                need(set(art)=={'case','status','remaining','scope','result','source_pins'},'Artifact fields differ')
                need(art['case']==case and art['status']=='PARTIAL_SUBCASES_ONLY' and art['scope']=='FICTIONAL_LOCAL_ONLY' and art['source_pins']==source_pins,'Artifact binding differs')
                need(type(art['remaining']) is str and bool(art['remaining'].strip()),'Missing scope limitation')
    need(head==summary.get('receipt_head'),'Final receipt head differs')
    return {'status':'STRUCTURE_AND_HASHES_MATCH_PARTIAL_ONLY','cases':17,'receipts':34,'artifacts':17,'acceptance_passed':[], 'semantic_review':'REQUIRED'}

# Stop/incomplete sessions require manual independent review, not a pass from this helper.
# External summary anchoring remains required; supervisor writes canonical summary with a trailing newline. This is not proof against same-user tampering or forged external pins.

def check_tamper_cases(files, **pins):
    """Immutable byte inputs. Positive control first, then one change per copy."""
    verify(files=files, **pins)
    start, end = 'receipt_000001.json', 'receipt_000002.json'
    missing = dict(files)
    del missing[start]
    reordered = dict(files)
    reordered[start], reordered[end] = files[end], files[start]
    altered = dict(files)
    altered['artifact_T01.json'] += b' '
    for sample in (missing, reordered, altered):
        try:
            verify(files=sample, **pins)
        except (ValueError, RuntimeError):
            continue
        raise ValueError('Damaged evidence accepted')
    return ('missing_refused','reordering_refused','artifact_change_refused')
