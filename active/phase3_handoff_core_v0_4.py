# Universal AI OS Phase 3A/B v0.4 DRAFT. Not authorized for execution.
# New fictional workflow core. No import of legacy scripts, no file access,
# network, scheduling, subprocesses, external actions, or automatic startup.
# Derived from the task/revision/event structure in handoff_demo_verified.py.
# SQLite connection is supplied by a future separately reviewed test runner.
# In-memory default; optional trusted persistent adapter guard. No production boundary.
# Opaque fixture session objects are allocated by a trusted runner, not authenticated identities.
# The raw connection, runner and Python process remain trusted. No production security boundary.
import hashlib
import json
import sqlite3
import secrets
from contextlib import contextmanager

PROJECT = 'P3-FICTIONAL'
TASK = 'P3-001'
AUTH = 'P3-MOCK-SCOPE-ONLY'  # fixture label, not actual CEO authorization
SCOPE = 'Prepare fictional business research fixture'
CEO, FOREMAN, AUTHOR, QA = 'CEO', 'Master General Foreman', 'Business Research Manager', 'Independent QA'
CONTENT = ('FICTIONAL: incomplete research fixture', 'FICTIONAL: corrected research fixture')
EVIDENCE = ('fixture:source-missing', 'fixture:source-reviewed')
GATES = ('accuracy', 'evidence', 'scope', 'privacy', 'security', 'file_protection', 'reliability', 'independence', 'compliance', 'traceability')
SYSTEM = 'SYSTEM_ROUTER'
# Fixed synthetic finding inventory; production finding completeness is not proved.
FINDINGS = {'F-MISSING': ('MAJOR', 'evidence'), 'F-CORRECTION': ('MAJOR', 'accuracy'), 'F-SECURITY': ('CRITICAL', 'security'), 'F-MINOR': ('MINOR', 'traceability')}

def validate_findings(findings):
    need(type(findings) is list, 'Structured findings list required')
    seen = set()
    for f in findings:
        need(type(f) is dict and set(f) == {'id','severity','gate','status','evidence'}, 'Invalid finding fields')
        need(type(f['id']) is str and f['id'] in FINDINGS and f['id'] not in seen, 'Unknown or duplicate finding')
        need((f['severity'], f['gate']) == FINDINGS[f['id']], 'Finding severity/gate mismatch')
        need(type(f['status']) is str and f['status'] in ('OPEN','RESOLVED'), 'Invalid disposition')
        need(f['evidence'] == (EVIDENCE[1] if f['status']=='RESOLVED' else EVIDENCE[0]), 'Finding evidence mismatch')
        seen.add(f['id'])
    return [f for f in findings if f['status']=='OPEN']

def validate_decision(verdict, gates, score, findings, evidence, revision):
    need(type(gates) is dict and set(gates)==set(GATES) and all(type(v) is bool for v in gates.values()), 'Complete mandatory gates required')
    need(score is None or type(score) is int and 0 <= score <= 100, 'Invalid score')
    opened = validate_findings(findings)
    blockers = [f for f in opened if f['severity'] in ('CRITICAL','MAJOR')]
    need(all(not gates[f['gate']] for f in blockers), 'Open blocking finding contradicts passing gate')
    if verdict=='APPROVED':
        need(not blockers and all(gates.values()) and type(score) is int and score>=95 and evidence==EVIDENCE[1] and revision['content']==CONTENT[1] and revision['evidence']==EVIDENCE[1], 'Approval gate failed')
    elif verdict=='REJECTED - REVISIONS REQUIRED':
        need(bool(blockers) or not all(gates.values()) or score is None or score<95, 'Contradictory rejection')
    elif verdict=='BLOCKED - INSUFFICIENT EVIDENCE':
        need(not gates['evidence'] and evidence==EVIDENCE[0] and any(f['id']=='F-MISSING' for f in blockers), 'Contradictory blocked verdict')
    else:
        raise ValueError('Unknown verdict')
MAX_REJECTIONS = 2  # proposed; subject to owner/QA acceptance
LEASE = 60
MAX_CLAIMS = 8  # proposed bound for fictional recovery
VERSION = 'v0.4'
RECOVERY = 'SYSTEM_RESTART_RECOVERY'
ROLES = (CEO, FOREMAN, AUTHOR, QA)
# Each edge is bound to one operation and one fixture role. No public generic transition.
EDGES = {
    ('ROUTED', 'QUEUED', 'ASSIGNED'): SYSTEM,
    ('CLAIMED', 'ASSIGNED', 'IN_PROGRESS'): AUTHOR,
    ('CLAIMED', 'NEEDS_CORRECTION', 'IN_PROGRESS'): AUTHOR,
    ('CLAIMED', 'IN_QA', 'IN_QA'): QA,
    ('SUBMITTED', 'IN_PROGRESS', 'IN_QA'): AUTHOR,
    ('SUBMITTED', 'IN_PROGRESS', 'BLOCKED'): AUTHOR,
    ('QA_DECISION', 'IN_QA', 'AWAITING_OWNER'): QA,
    ('QA_DECISION', 'IN_QA', 'NEEDS_CORRECTION'): QA,
    ('QA_DECISION', 'IN_QA', 'BLOCKED'): QA,
    ('OWNER_DECISION', 'AWAITING_OWNER', 'OWNER_APPROVED'): CEO,
    ('OWNER_DECISION', 'AWAITING_OWNER', 'OWNER_REJECTED'): CEO,
    ('EXPIRED_CLAIM_RECOVERED', 'IN_PROGRESS', 'ASSIGNED'): FOREMAN,
    ('EXPIRED_CLAIM_RECOVERED', 'IN_PROGRESS', 'NEEDS_CORRECTION'): FOREMAN,
    ('EXPIRED_CLAIM_RECOVERED', 'IN_PROGRESS', 'BLOCKED'): FOREMAN,
    ('EXPIRED_CLAIM_RECOVERED', 'IN_QA', 'IN_QA'): FOREMAN,
    ('EXPIRED_CLAIM_RECOVERED', 'IN_QA', 'BLOCKED'): FOREMAN,
    ('RESTART_CLAIM_RECOVERED', 'IN_PROGRESS', 'ASSIGNED'): RECOVERY,
    ('RESTART_CLAIM_RECOVERED', 'IN_PROGRESS', 'NEEDS_CORRECTION'): RECOVERY,
    ('RESTART_CLAIM_RECOVERED', 'IN_PROGRESS', 'BLOCKED'): RECOVERY,
    ('RESTART_CLAIM_RECOVERED', 'IN_QA', 'IN_QA'): RECOVERY,
    ('RESTART_CLAIM_RECOVERED', 'IN_QA', 'BLOCKED'): RECOVERY,
}


def controlled(method):
    # Only domain denials (ValueError) are recorded here after rollback.
    # Unexpected storage/clock/adapter failures MUST stop the runner and be
    # captured independently by it. Never silently retry a failed audit write.
    def wrapper(self, session, *args, **kwargs):
        # A stale/uninitialized coordinator is not allowed to append denial events.
        self._require_epoch()
        try:
            actor = self._fixture_actor(session)
            return method(self, actor, *args, **kwargs)
        except ValueError:
            self._Queue__record_denial(session, method.__name__)
            raise
    return wrapper


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=True)


def digest(value):
    return hashlib.sha256(canonical(value).encode('utf-8')).hexdigest()


def need(condition, message):
    if not condition:
        raise ValueError(message)


SCHEMA = (
    """CREATE TABLE p3_coordinator (singleton INTEGER PRIMARY KEY CHECK(singleton=1),
        epoch INTEGER NOT NULL CHECK(epoch>=1))""",
    """CREATE TABLE p3_tasks (
        task_id TEXT PRIMARY KEY, project_id TEXT NOT NULL, scope TEXT NOT NULL,
        authorization TEXT NOT NULL, assignee TEXT NOT NULL, reviewer TEXT NOT NULL,
        status TEXT NOT NULL CHECK(status IN ('QUEUED','ASSIGNED','IN_PROGRESS','IN_QA','NEEDS_CORRECTION','BLOCKED','AWAITING_OWNER','OWNER_APPROVED','OWNER_REJECTED')),
        revision INTEGER NOT NULL DEFAULT 0, rejections INTEGER NOT NULL DEFAULT 0,
        attempts INTEGER NOT NULL DEFAULT 0, next_action TEXT NOT NULL,
        created_tick INTEGER NOT NULL, updated_tick INTEGER NOT NULL,
        claim_actor TEXT, claim_token_hash TEXT, lease_until INTEGER,
        claim_return TEXT, request_key TEXT UNIQUE NOT NULL,
        CHECK(assignee <> reviewer), CHECK(project_id='P3-FICTIONAL'), CHECK(task_id='P3-001'),
        CHECK(revision>=0 AND rejections>=0 AND attempts>=0),
        CHECK((claim_actor IS NULL AND claim_token_hash IS NULL AND lease_until IS NULL AND claim_return IS NULL)
           OR (claim_actor IS NOT NULL AND claim_token_hash IS NOT NULL AND lease_until IS NOT NULL AND claim_return IS NOT NULL)),
        CHECK(status!='IN_PROGRESS' OR claim_actor=assignee AND claim_actor IS NOT NULL),
        CHECK(status IN ('IN_PROGRESS','IN_QA') OR claim_actor IS NULL))""",
    """CREATE TABLE p3_revisions (
        task_id TEXT NOT NULL REFERENCES p3_tasks(task_id), version INTEGER NOT NULL,
        author TEXT NOT NULL, content TEXT NOT NULL, evidence TEXT NOT NULL,
        content_hash TEXT NOT NULL, prior_hash TEXT, tick INTEGER NOT NULL,
        PRIMARY KEY(task_id, version), CHECK(version>=1),
        CHECK((version=1 AND prior_hash IS NULL) OR (version>1 AND prior_hash IS NOT NULL)))""",
    """CREATE TABLE p3_reviews (
        task_id TEXT NOT NULL, version INTEGER NOT NULL, revision_hash TEXT NOT NULL,
        reviewer TEXT NOT NULL, verdict TEXT NOT NULL, gates TEXT NOT NULL,
        score INTEGER, findings TEXT NOT NULL, evidence TEXT NOT NULL, tick INTEGER NOT NULL,
        PRIMARY KEY(task_id, version), FOREIGN KEY(task_id,version) REFERENCES p3_revisions(task_id,version))""",
    """CREATE TABLE p3_owner_decisions (
        task_id TEXT NOT NULL, version INTEGER NOT NULL, revision_hash TEXT NOT NULL,
        owner TEXT NOT NULL, decision TEXT NOT NULL, scope TEXT NOT NULL,
        approval_id TEXT UNIQUE NOT NULL, tick INTEGER NOT NULL,
        PRIMARY KEY(task_id,version), FOREIGN KEY(task_id,version) REFERENCES p3_reviews(task_id,version))""",
    """CREATE TABLE p3_claim_receipts (
        token_hash TEXT PRIMARY KEY, task_id TEXT NOT NULL REFERENCES p3_tasks(task_id))""",
    """CREATE TABLE p3_events (
        seq INTEGER PRIMARY KEY, event_key TEXT UNIQUE NOT NULL,
        task_id TEXT REFERENCES p3_tasks(task_id), project_id TEXT NOT NULL,
        actor TEXT NOT NULL, action TEXT NOT NULL, before_state TEXT, after_state TEXT NOT NULL,
        revision INTEGER NOT NULL, tick INTEGER NOT NULL, detail TEXT NOT NULL,
        prior_hash TEXT, event_hash TEXT NOT NULL UNIQUE)""",
    """CREATE TABLE p3_outbox (
        event_seq INTEGER PRIMARY KEY REFERENCES p3_events(seq), task_id TEXT NOT NULL REFERENCES p3_tasks(task_id),
        project_id TEXT NOT NULL CHECK(project_id='P3-FICTIONAL'), recipient TEXT NOT NULL,
        state TEXT NOT NULL, revision INTEGER NOT NULL, epoch INTEGER NOT NULL)""",
    """CREATE TABLE p3_delivery_receipts (
        event_seq INTEGER PRIMARY KEY REFERENCES p3_outbox(event_seq), recipient TEXT NOT NULL,
        epoch INTEGER NOT NULL, tick INTEGER NOT NULL, receipt_hash TEXT NOT NULL UNIQUE)""",
    """CREATE TRIGGER p3_outbox_no_update BEFORE UPDATE ON p3_outbox BEGIN SELECT RAISE(ABORT,'immutable outbox'); END""",
    """CREATE TRIGGER p3_outbox_no_delete BEFORE DELETE ON p3_outbox BEGIN SELECT RAISE(ABORT,'immutable outbox'); END""",
    """CREATE TRIGGER p3_receipt_no_update BEFORE UPDATE ON p3_delivery_receipts BEGIN SELECT RAISE(ABORT,'immutable receipt'); END""",
    """CREATE TRIGGER p3_receipt_no_delete BEFORE DELETE ON p3_delivery_receipts BEGIN SELECT RAISE(ABORT,'immutable receipt'); END""",
    """CREATE TRIGGER p3_revisions_no_update BEFORE UPDATE ON p3_revisions
       BEGIN SELECT RAISE(ABORT,'immutable revision'); END""",
    """CREATE TRIGGER p3_revisions_no_delete BEFORE DELETE ON p3_revisions
       BEGIN SELECT RAISE(ABORT,'immutable revision'); END""",
    """CREATE TRIGGER p3_reviews_no_update BEFORE UPDATE ON p3_reviews
       BEGIN SELECT RAISE(ABORT,'immutable review'); END""",
    """CREATE TRIGGER p3_reviews_no_delete BEFORE DELETE ON p3_reviews
       BEGIN SELECT RAISE(ABORT,'immutable review'); END""",
    """CREATE TRIGGER p3_owner_no_update BEFORE UPDATE ON p3_owner_decisions
       BEGIN SELECT RAISE(ABORT,'immutable owner decision'); END""",
    """CREATE TRIGGER p3_owner_no_delete BEFORE DELETE ON p3_owner_decisions
       BEGIN SELECT RAISE(ABORT,'immutable owner decision'); END""",
    """CREATE TRIGGER p3_events_no_update BEFORE UPDATE ON p3_events
       BEGIN SELECT RAISE(ABORT,'append-only events'); END""",
    """CREATE TRIGGER p3_events_no_delete BEFORE DELETE ON p3_events
       BEGIN SELECT RAISE(ABORT,'append-only events'); END""",
)


class Queue:
    def __init__(self, db, *, fixture_sessions, trusted_clock, source_sha256, storage_guard=None, quarantine=None):
        # File-backed connections require the trusted adapter. No OS sandbox or real identities.
        need(type(fixture_sessions) is dict and set(fixture_sessions) == set(ROLES), 'Exact fixture roles required')
        need(all(type(v) is object for v in fixture_sessions.values()) and
             len({id(v) for v in fixture_sessions.values()}) == len(ROLES), 'Distinct opaque fixture sessions required')
        need(callable(trusted_clock), 'Trusted runner clock required')
        need(type(source_sha256) is str and len(source_sha256) == 64 and
             all(c in '0123456789abcdef' for c in source_sha256), 'Runner source fingerprint required')
        self.__sessions = dict(fixture_sessions)
        self.__clock = trusted_clock
        self.__last_tick = -1
        self.__epoch = None  # public actions refused until initialize or reviewed reopen
        self.__source_sha256 = source_sha256  # supplied by trusted runner; not independent attestation
        self.__quarantine = quarantine
        self.__commit_uncertain = False
        self.__db = db
        self.__storage_guard = storage_guard  # trusted adapter only, never a worker argument
        self.__check_connection()
        need(not db.in_transaction, 'Caller transaction must be closed')
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA foreign_keys=ON')
        need(db.execute('PRAGMA foreign_keys').fetchone()[0] == 1, 'Foreign keys unavailable')
        db.execute('PRAGMA temp_store=MEMORY')

    def __check_connection(self):
        need(not self.__commit_uncertain, "Commit outcome unknown; independent reconciliation required")
        need(isinstance(self.__db, sqlite3.Connection), 'SQLite connection required')
        if self.__storage_guard is None:
            need(all(name in ('main', 'temp') and not path for _, name, path in self.__db.execute('PRAGMA database_list')), 'Only in-memory fixture database permitted')
        else:
            self.__storage_guard(self.__db)

    @contextmanager
    def __transaction(self):
        self.__check_connection()
        need(not self.__db.in_transaction, 'Unexpected active transaction')
        self.__db.execute('BEGIN IMMEDIATE')
        try:
            yield
        except BaseException:
            try:
                self.__db.rollback()
            except BaseException:
                self.__mark_uncertain()
                raise
            raise
        try:
            self.__db.commit()
        except BaseException:
            self.__mark_uncertain()
            raise

    def __mark_uncertain(self):
        self.__commit_uncertain = True
        if self.__quarantine is not None:
            self.__quarantine()

    def bind_fixture_peer(self, coordinator):
        """Trusted co-resident harness only. The coordinator retains the file lock."""
        need(self.__storage_guard is not None and self.__epoch is None, 'Fresh persistent peer required')
        coordinator._require_epoch()
        need(self.__db is not coordinator.__db and self.__sessions == coordinator.__sessions,
             'Independent connection and same fixture authority required')
        def main_path(db):
            return next(path for _, name, path in db.execute('PRAGMA database_list') if name == 'main')
        need(main_path(self.__db) == main_path(coordinator.__db), 'Wrong fixture')
        self.__quarantine = coordinator.__quarantine
        self.__epoch = coordinator.__epoch
        self._require_epoch()

    def _require_epoch(self):
        self.__check_connection()
        need(self.__epoch is not None, 'Coordinator not initialized')
        row = self.__db.execute('SELECT epoch FROM p3_coordinator WHERE singleton=1').fetchone()
        need(row is not None and row[0] == self.__epoch, 'Stale coordinator epoch')

    def initialize(self):
        need(self.__epoch is None, 'Already initialized')
        with self.__transaction():
            need(not self.__db.execute("SELECT name FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'").fetchall(), 'Nonempty database refused')
            for statement in SCHEMA:
                self.__db.execute(statement)
            self.__db.execute('INSERT INTO p3_coordinator VALUES(1,1)')
        self.__epoch = 1

    def resume(self, expected_epoch, key):
        """Trusted coordinator only, under the adapter's exclusive lock.
        Not a worker API. Clean committed reopen only; hot journals are refused.
        Advancing the generation fences previous claims without inventing wall time.
        """
        need(self.__storage_guard is not None and self.__epoch is None, 'Persistent bootstrap only')
        need(type(expected_epoch) is int and expected_epoch >= 1, 'Pinned previous epoch required')
        key = self.__key(key)
        tick = self.__tick()
        with self.__transaction():
            row = self.__db.execute('SELECT epoch FROM p3_coordinator WHERE singleton=1').fetchone()
            need(row is not None and row[0] == expected_epoch, 'Previous epoch differs')
            self.__verify_events()
            floor = self.__db.execute('SELECT COALESCE(MAX(tick),0) FROM p3_events').fetchone()[0]
            need(tick >= floor, 'Restart clock precedes persisted floor')
            t = self.__db.execute('SELECT * FROM p3_tasks WHERE task_id=?',(TASK,)).fetchone()
            if t is not None:
                self.__chain(t)
                if t['status'] in ('AWAITING_OWNER','OWNER_APPROVED','OWNER_REJECTED'):
                    self.__approved_review(t)
                if t['status'].startswith('OWNER_'):
                    decision = self.__db.execute('SELECT * FROM p3_owner_decisions WHERE task_id=? AND version=?',(TASK,t['revision'])).fetchone()
                    need(decision is not None and decision['owner']==CEO and decision['decision']==t['status'] and decision['scope']==SCOPE and decision['revision_hash']==self.__chain(t), 'Persisted owner decision invalid')
            changed = self.__db.execute('UPDATE p3_coordinator SET epoch=? WHERE singleton=1 AND epoch=?',(expected_epoch+1,expected_epoch))
            need(changed.rowcount==1, 'Epoch compare-and-update failed')
            state = t['status'] if t is not None else 'NO_TASK'
            self.__event(t,key+':epoch',RECOVERY,'COORDINATOR_REOPENED',state,state,tick,{'previous_epoch':expected_epoch,'epoch':expected_epoch+1,'authority':'trusted mock coordinator'})
            if t is not None and t['claim_actor'] is not None:
                target = t['claim_return']
                need(target in ('ASSIGNED','NEEDS_CORRECTION','IN_QA'), 'Invalid abandoned claim return state')
                if t['attempts'] >= MAX_CLAIMS:
                    target = 'BLOCKED'
                self.__transition(t,RECOVERY,key+':claim','RESTART_CLAIM_RECOVERED',target,tick,{'previous_epoch':expected_epoch,'epoch':expected_epoch+1,'abandoned_actor':t['claim_actor']},next_action='ceo_escalation' if target=='BLOCKED' else ('qa_claim' if target=='IN_QA' else 'author_claim'),**self.__clear_claim())
            elif t is not None:
                # A new generation needs its own pending mock delivery, even if a prior delivery was acknowledged.
                self.__offer(t, self.__db.execute('SELECT MAX(seq) FROM p3_events').fetchone()[0], expected_epoch+1)
        self.__epoch = expected_epoch+1


    def __task(self, project, task_id):
        self.__check_connection()
        need(type(project) is str and type(task_id) is str, 'Invalid task identifiers')
        need((project, task_id) == (PROJECT, TASK), 'Cross-project or unknown task refused')
        row = self.__db.execute('SELECT * FROM p3_tasks WHERE project_id=? AND task_id=?', (project, task_id)).fetchone()
        need(row is not None, 'Task absent')
        return row

    def _fixture_actor(self, session):
        for role, identity in self.__sessions.items():
            if session is identity:
                return role
        raise ValueError('Unknown fixture session')

    def __tick(self):
        tick = self.__clock()  # trusted runner owns time; operations never accept caller ticks
        need(type(tick) is int and tick >= 0 and tick >= self.__last_tick, 'Invalid or regressing runner clock')
        self.__last_tick = tick
        return tick

    @staticmethod
    def __public_task(row):
        return {k: row[k] for k in row.keys() if k != 'claim_token_hash'}

    @staticmethod
    def __key(key):
        need(type(key) is str and 0 < len(key) <= 80 and all(c.isascii() and (c.isalnum() or c in '-_:') for c in key), 'Invalid request or event key')
        return digest(['fixture-key', key])  # do not expose caller-provided keys in exports

    def __verify_events(self):
        prior, expected = None, 1
        for row in self.__db.execute('SELECT * FROM p3_events ORDER BY seq'):
            record = dict(row)
            stored = record.pop('event_hash')
            need(record['seq'] == expected and record['prior_hash'] == prior and digest(record) == stored,
                 'Audit event chain invalid')
            action = record['action']
            edge = (action,record['before_state'],record['after_state'])
            if action=='ENQUEUED':
                need(record['actor']==CEO and record['before_state'] is None and record['after_state']=='QUEUED', 'Invalid enqueue provenance')
            elif action in ('DENIED','MOCK_DELIVERY_ACK'):
                need(record['before_state']==record['after_state'], 'Non-transition event changed state')
            elif action=='COORDINATOR_REOPENED':
                d=json.loads(record['detail'])
                need(record['actor']==RECOVERY and record['before_state']==record['after_state'] and type(d.get('previous_epoch')) is int and d.get('epoch')==d['previous_epoch']+1, 'Invalid restart event')
            else:
                need(EDGES.get(edge)==record['actor'], 'Invalid event transition provenance')
            if action=='ROUTED':
                need(json.loads(record['detail']).get('initiating_fixture')==CEO, 'Missing routing initiator')
            prior, expected = stored, expected + 1
        return prior, expected

    def __event(self, task, key, actor, action, before, after, tick, detail):
        need(self.__db.in_transaction, 'Event requires transaction')
        prior, seq = self.__verify_events()
        need(self.__db.execute('SELECT 1 FROM p3_events WHERE event_key=?',(key,)).fetchone() is None, 'Duplicate event key')
        record = dict(seq=seq, event_key=key, task_id=task['task_id'] if task is not None else None,
                      project_id=PROJECT, actor=actor, action=action, before_state=before,
                      after_state=after, revision=task['revision'] if task is not None else 0,
                      tick=tick, detail=canonical(detail), prior_hash=prior)
        last = self.__db.execute('SELECT COALESCE(MAX(tick),0) FROM p3_events').fetchone()[0]
        need(tick >= last and (task is None or tick >= task['updated_tick']), 'Stale event tick')
        record['event_hash'] = digest(record)
        self.__db.execute('INSERT INTO p3_events VALUES(' + ','.join('?' for _ in record) + ')', tuple(record.values()))
        return seq

    def __record_denial(self, session, operation):
        # Do not store inputs, exception text, session objects, or tokens.
        try:
            actor = self._fixture_actor(session)
        except ValueError:
            actor = 'UNKNOWN_FIXTURE'
        with self.__transaction():
            task = self.__db.execute('SELECT * FROM p3_tasks WHERE task_id=?',(TASK,)).fetchone()
            state = task['status'] if task is not None else 'NO_TASK'
            floor=self.__db.execute('SELECT COALESCE(MAX(tick),0) FROM p3_events').fetchone()[0]
            tick = max(self.__last_tick, task['updated_tick'] if task is not None else 0, floor, 0)
            self.__event(task, 'denied:' + secrets.token_hex(32), actor, 'DENIED', state, state, tick,
                         {'operation':operation, 'reason':'domain validation failed', 'clock':'last accepted tick'})

    def __chain(self, t):
        rows = self.__db.execute('SELECT * FROM p3_revisions WHERE task_id=? ORDER BY version',(TASK,)).fetchall()
        need(len(rows) == t['revision'], 'Revision inventory mismatch')
        prior = None
        for version, r in enumerate(rows, 1):
            need(r['version']==version and r['prior_hash']==prior and r['author']==t['assignee'], 'Broken revision chain')
            value = digest([PROJECT,TASK,version,r['author'],r['content'],r['evidence'],prior])
            need(r['content_hash']==value, 'Revision hash mismatch')
            prior = value
        return prior

    def __approved_review(self, t):
        current_hash = self.__chain(t)
        q = self.__db.execute('SELECT * FROM p3_reviews WHERE task_id=? AND version=?',(TASK,t['revision'])).fetchone()
        r = self.__db.execute('SELECT * FROM p3_revisions WHERE task_id=? AND version=?',(TASK,t['revision'])).fetchone()
        need(r is not None and q is not None and q['revision_hash']==current_hash and
             q['reviewer']==t['reviewer'] and q['reviewer']!=r['author'] and q['verdict']=='APPROVED' and
             canonical(json.loads(q['gates']))==canonical({g:True for g in GATES}) and type(q['score']) is int and 95<=q['score']<=100 and
             q['evidence']==EVIDENCE[1] and
             r['content']==CONTENT[1] and r['evidence']==EVIDENCE[1], 'No valid current QA approval')
        validate_decision(q['verdict'], json.loads(q['gates']), q['score'], json.loads(q['findings']), q['evidence'], r)
        return current_hash

    def __transition(self, task, actor, key, action, state, tick, detail, **changes):
        need(self.__db.in_transaction, 'Transition requires transaction')
        need(EDGES.get((action,task['status'],state)) == actor, 'Forbidden transition')
        allowed = {'revision','rejections','attempts','claim_actor','claim_token_hash','lease_until','claim_return','next_action'}
        need(set(changes) <= allowed, 'Unknown state fields')
        need(type(tick) is int and tick >= task['updated_tick'], 'Invalid or stale runner tick')
        if state in ('AWAITING_OWNER','OWNER_APPROVED','OWNER_REJECTED'):
            current_hash = self.__approved_review(task)
            if state.startswith('OWNER_'):
                owner = self.__db.execute('SELECT * FROM p3_owner_decisions WHERE task_id=? AND version=?',(TASK,task['revision'])).fetchone()
                need(owner is not None and owner['owner']==CEO and owner['decision']==state and
                     owner['revision_hash']==current_hash and owner['scope']==SCOPE and task['claim_actor'] is None,
                     'Missing current scoped owner decision')
        changes.update(status=state, updated_tick=tick)
        result = self.__db.execute('UPDATE p3_tasks SET ' + ','.join(k+'=?' for k in changes) +
                                   ' WHERE task_id=? AND project_id=? AND status=? AND revision=?',
                                   tuple(changes.values()) + (TASK,PROJECT,task['status'],task['revision']))
        need(result.rowcount==1, 'Stale task update')
        current = self.__task(PROJECT,TASK)
        seq = self.__event(current,key,actor,action,task['status'],state,tick,detail)
        if action != 'CLAIMED':
            self.__offer(current,seq,self.__db.execute('SELECT epoch FROM p3_coordinator WHERE singleton=1').fetchone()[0])

    def __offer(self, t, seq, epoch):
        # Atomic outbox entry, no external transmission. Only actionable states.
        recipients = {'ASSIGNED':AUTHOR,'NEEDS_CORRECTION':AUTHOR,'IN_QA':QA,'AWAITING_OWNER':CEO,'BLOCKED':CEO}
        recipient = recipients.get(t['status'])
        if recipient is not None and t['claim_actor'] is None:
            self.__db.execute('INSERT INTO p3_outbox VALUES(?,?,?,?,?,?,?)',(seq,TASK,PROJECT,recipient,t['status'],t['revision'],epoch))

    def __current_offer(self, t):
        if t['claim_actor'] is not None:
            return None
        return self.__db.execute('SELECT * FROM p3_outbox WHERE task_id=? AND project_id=? AND epoch=? AND state=? AND revision=? AND event_seq=(SELECT MAX(event_seq) FROM p3_outbox WHERE task_id=? AND epoch=?)',(TASK,PROJECT,self.__epoch,t['status'],t['revision'],TASK,self.__epoch)).fetchone()

    @controlled
    def pending_delivery(self, actor, project, task_id):
        with self.__transaction():
            t=self.__task(project,task_id)
            offer=self.__current_offer(t)
            if offer is None or offer['recipient']!=actor:
                return None
            if self.__db.execute('SELECT 1 FROM p3_delivery_receipts WHERE event_seq=?',(offer['event_seq'],)).fetchone():
                return None
            return dict(offer)

    @controlled
    def acknowledge_delivery(self, actor, project, task_id, event_seq, key):
        key=self.__key(key)
        tick=self.__tick()
        with self.__transaction():
            t=self.__task(project,task_id)
            need(type(event_seq) is int and event_seq>0, 'Invalid delivery identifier')
            offer=self.__db.execute('SELECT * FROM p3_outbox WHERE event_seq=?',(event_seq,)).fetchone()
            need(offer is not None and offer['recipient']==actor and offer['task_id']==TASK and offer['project_id']==PROJECT, 'Wrong mock delivery recipient')
            existing=self.__db.execute('SELECT * FROM p3_delivery_receipts WHERE event_seq=?',(event_seq,)).fetchone()
            if existing is not None:
                need(existing['recipient']==actor, 'Receipt recipient mismatch')
                return existing['receipt_hash']  # repeat acknowledgment, not reprocessing
            current=self.__current_offer(t)
            need(current is not None and current['event_seq']==event_seq and current['epoch']==self.__epoch, 'Stale or superseded delivery')
            receipt=digest(['mock-delivery',PROJECT,TASK,event_seq,actor,self.__epoch,tick])
            self.__db.execute('INSERT INTO p3_delivery_receipts VALUES(?,?,?,?,?)',(event_seq,actor,self.__epoch,tick,receipt))
            self.__event(t,key,actor,'MOCK_DELIVERY_ACK',t['status'],t['status'],tick,{'offer_seq':event_seq,'receipt_hash':receipt,'scope':'local mock receipt only'})
            return receipt

    @controlled
    def enqueue(self, actor, project, task_id, scope, authorization, key):
        need(all(type(v) is str for v in (project, task_id, scope, authorization)), 'Invalid request fields')
        need((actor, project, task_id, scope, authorization) == (CEO, PROJECT, TASK, SCOPE, AUTH), 'Only exact fictional request permitted')
        key = self.__key(key)
        tick = self.__tick()
        with self.__transaction():
            existing = self.__db.execute('SELECT * FROM p3_tasks WHERE task_id=?', (TASK,)).fetchone()
            if existing:
                need(existing['request_key'] == key, 'Conflicting duplicate request')
                return self.__public_task(existing)
            self.__db.execute('INSERT INTO p3_tasks(task_id,project_id,scope,authorization,assignee,reviewer,status,next_action,created_tick,updated_tick,request_key) VALUES(?,?,?,?,?,?,?,?,?,?,?)',
                            (TASK, PROJECT, SCOPE, AUTH, AUTHOR, QA, 'QUEUED','route',tick,tick,key))
            task = self.__task(project, task_id)
            self.__event(task, key + ':queue', CEO, 'ENQUEUED', None, 'QUEUED', tick, {'scope':scope, 'authorization':authorization})
            # Deterministic routing rule, no external worker dispatch.
            self.__transition(task, SYSTEM, key + ':route', 'ROUTED', 'ASSIGNED', tick, {'assignee':AUTHOR,'reviewer':QA,'initiating_fixture':CEO,'provenance':'deterministic system rule, not Foreman action'}, next_action='author_claim')
            return self.__public_task(self.__task(project, task_id))

    @controlled
    def claim(self, actor, project, task_id, key):
        key = self.__key(key)
        tick = self.__tick()
        with self.__transaction():
            t = self.__task(project, task_id)
            need(t['claim_token_hash'] is None, 'Already claimed')
            need(t['attempts'] < MAX_CLAIMS, 'Claim attempt limit reached')
            author_work = actor == t['assignee'] and t['status'] in ('ASSIGNED','NEEDS_CORRECTION')
            qa_work = actor == t['reviewer'] and t['status'] == 'IN_QA'
            need(author_work or qa_work, 'Wrong actor or task state')
            token = secrets.token_hex(32)
            token_hash = digest(['fixture-claim',self.__epoch,token])
            self.__db.execute('INSERT INTO p3_claim_receipts VALUES(?,?)',(token_hash,TASK))
            self.__transition(t, actor, key, 'CLAIMED', 'IN_PROGRESS' if author_work else 'IN_QA', tick, {},
                            claim_actor=actor, claim_token_hash=token_hash, lease_until=tick+LEASE, claim_return=t['status'], attempts=t['attempts']+1,
                            next_action='submit' if author_work else 'review')
            return token  # only the claiming fixture receives the secret

    def __active_claim(self, t, actor, token, tick, state):
        need(type(token) is str and len(token)==64, 'Invalid claim token')
        need(t['status'] == state and t['claim_actor'] == actor and t['claim_token_hash'] is not None
             and secrets.compare_digest(t['claim_token_hash'],digest(['fixture-claim',self.__epoch,token]))
             and type(tick) is int and t['updated_tick'] <= tick < t['lease_until'], 'Absent, expired or stale claim')

    @staticmethod
    def __clear_claim():
        return dict(claim_actor=None, claim_token_hash=None, lease_until=None, claim_return=None)

    @controlled
    def recover(self, actor, project, task_id, key):
        key = self.__key(key)
        tick = self.__tick()
        need(actor == FOREMAN, 'Only Foreman fixture may recover claims')
        with self.__transaction():
            t = self.__task(project, task_id)
            need(t['claim_token_hash'] is not None and type(tick) is int and tick >= t['lease_until'], 'No expired claim')
            state = t['claim_return']
            need(state in ('ASSIGNED','NEEDS_CORRECTION','IN_QA'), 'Invalid recovery state')
            if t['attempts'] >= MAX_CLAIMS:
                state = 'BLOCKED'
            self.__transition(t, actor, key, 'EXPIRED_CLAIM_RECOVERED', state, tick, {'expired_actor':t['claim_actor']},
                            next_action='ceo_escalation' if state=='BLOCKED' else ('qa_claim' if state=='IN_QA' else 'author_claim'), **self.__clear_claim())

    @controlled
    def submit(self, actor, project, task_id, token, content, evidence, key):
        key = self.__key(key)
        tick = self.__tick()
        need(actor == AUTHOR and type(content) is str and type(evidence) is str and content in CONTENT and evidence in EVIDENCE, 'Only fictional author fixtures allowed')
        with self.__transaction():
            t = self.__task(project, task_id)
            self.__active_claim(t, actor, token, tick, 'IN_PROGRESS')
            version = t['revision'] + 1
            prior = self.__chain(t)
            need(version == 1 or prior is not None, 'Missing prior revision')
            value = digest([PROJECT,TASK,version,actor,content,evidence,prior])
            self.__db.execute('INSERT INTO p3_revisions VALUES(?,?,?,?,?,?,?,?)', (TASK,version,actor,content,evidence,value,prior,tick))
            state = 'BLOCKED' if t['attempts'] >= MAX_CLAIMS else 'IN_QA'
            self.__transition(t, actor, key, 'SUBMITTED', state, tick, {'revision_hash':value}, revision=version,next_action='ceo_escalation' if state=='BLOCKED' else 'qa_claim', **self.__clear_claim())
            return version, value

    @controlled
    def review(self, actor, project, task_id, token, version, revision_hash, verdict, gates, score, findings, evidence, key):
        key = self.__key(key)
        tick = self.__tick()
        need(actor == QA, 'Only separate QA fixture can review')
        need(type(verdict) is str and verdict in ('APPROVED','REJECTED - REVISIONS REQUIRED','BLOCKED - INSUFFICIENT EVIDENCE'), 'Unknown QA verdict')
        need(type(gates) is dict and set(gates)==set(GATES) and all(type(v) is bool for v in gates.values()), 'Mandatory gates missing')
        need(score is None or type(score) is int and 0 <= score <= 100, 'Invalid fixture score')
        need(type(evidence) is str and evidence in EVIDENCE, 'Only fictional review evidence allowed')
        validate_findings(findings)
        with self.__transaction():
            t = self.__task(project, task_id)
            self.__active_claim(t, actor, token, tick, 'IN_QA')
            need(type(version) is int and type(revision_hash) is str and self.__chain(t)==revision_hash, 'Invalid current revision chain')
            r = self.__db.execute('SELECT * FROM p3_revisions WHERE task_id=? AND version=?', (TASK,version)).fetchone()
            need(r is not None and version == t['revision'] and revision_hash == r['content_hash'] and actor != r['author'], 'Stale or self-review refused')
            validate_decision(verdict,gates,score,findings,evidence,r)
            # Previously reported open findings must appear in the next decision,
            # either still open or explicitly resolved with reviewed fixture evidence.
            previous = self.__db.execute('SELECT findings FROM p3_reviews WHERE task_id=? AND version=?',(TASK,version-1)).fetchone()
            if previous is not None:
                prior_open = {f['id'] for f in validate_findings(json.loads(previous['findings']))}
                need(prior_open <= {f['id'] for f in findings}, 'Prior open finding omitted')
            n = t['rejections']
            if verdict == 'APPROVED':
                state, action = 'AWAITING_OWNER', 'owner_decision'
            elif verdict == 'REJECTED - REVISIONS REQUIRED':
                n += 1
                state, action = ('BLOCKED','ceo_escalation') if n >= MAX_REJECTIONS or t['attempts'] >= MAX_CLAIMS else ('NEEDS_CORRECTION','author_claim')
            else:
                state, action = 'BLOCKED','ceo_escalation'
            self.__db.execute('INSERT INTO p3_reviews VALUES(?,?,?,?,?,?,?,?,?,?)', (TASK,version,revision_hash,actor,verdict,canonical(gates),score,canonical(findings),evidence,tick))
            self.__transition(t,actor,key,'QA_DECISION',state,tick,{'verdict':verdict,'revision_hash':revision_hash}, rejections=n,next_action=action, **self.__clear_claim())

    @controlled
    def owner_decision(self, actor, project, task_id, version, revision_hash, decision, scope, approval_id, key):
        key = self.__key(key)
        tick = self.__tick()
        need(actor==CEO and type(scope) is str and type(decision) is str and scope==SCOPE and decision in ('OWNER_APPROVED','OWNER_REJECTED'), 'Out-of-scope decision refused')
        need(type(approval_id) is str and approval_id in ('FIXTURE-APPROVE','FIXTURE-REJECT'), 'Only fixed fictional approval IDs permitted')
        with self.__transaction():
            t = self.__task(project, task_id)
            need(t['status']=='AWAITING_OWNER' and version==t['revision'], 'Not awaiting this owner decision')
            need(type(version) is int and type(revision_hash) is str and self.__approved_review(t)==revision_hash and t['claim_actor'] is None, 'Stale or missing QA approval')
            need(approval_id==('FIXTURE-APPROVE' if decision=='OWNER_APPROVED' else 'FIXTURE-REJECT'), 'Contradictory owner decision')
            self.__db.execute('INSERT INTO p3_owner_decisions VALUES(?,?,?,?,?,?,?,?)',(TASK,version,revision_hash,actor,decision,scope,approval_id,tick))
            self.__transition(t,actor,key,'OWNER_DECISION',decision,tick,{'revision_hash':revision_hash,'approval_id':approval_id},next_action='none')

    @controlled
    def export(self, actor, project, task_id):
        need(actor in (CEO, QA), 'Only QA or CEO fixture may read full evidence')
        with self.__transaction():
            need(type(project) is str and type(task_id) is str and (project,task_id)==(PROJECT,TASK), 'Wrong export scope')
            t = self.__db.execute('SELECT * FROM p3_tasks WHERE project_id=? AND task_id=?',(PROJECT,TASK)).fetchone()
            if t is not None:
                self.__chain(t)
            anchor, _ = self.__verify_events()
            task = self.__public_task(t) if t is not None else None
            result = {'scope':'fictional only','version':VERSION,'runner_source_sha256':self.__source_sha256,
                      'event_head':anchor,'task':task,'epoch':self.__epoch,'authority':'simulated fixture sessions only'}
            for table, order in (('p3_revisions','version'),('p3_reviews','version'),('p3_owner_decisions','version'),('p3_events','seq')):
                result[table] = [dict(r) for r in self.__db.execute('SELECT * FROM '+table+' WHERE task_id=? ORDER BY '+order,(TASK,))] if table!='p3_events' else [dict(r) for r in self.__db.execute('SELECT * FROM p3_events ORDER BY seq')]
            for table in ('p3_outbox','p3_delivery_receipts'):
                result[table]=[dict(r) for r in self.__db.execute('SELECT * FROM '+table+' ORDER BY event_seq')]
            return {'record':result,'sha256':digest(result)}

# No main, no runner, no actual worker. No operations performed on import.
