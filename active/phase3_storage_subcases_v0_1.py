"""Draft test subcases for T12 and ST-10. No automatic invocation.
Only future independently approved runner supplies fixture objects and pins.
All code below is unexecuted; actual receipts are not supplied.
"""
import sqlite3


def require(ok, msg):
    if not ok:
        raise RuntimeError(msg)


def t12_event_write_rollback(fixture):
    """Inject a deterministic SQLite statement fault in an isolated committed queue.
    This is not disk failure or ambiguous commit. No retry after fault.
    Runner must retain a receipt outside the affected database.
    """
    f=fixture
    f.enqueue()
    before=f.export()
    f.db.execute("CREATE TEMP TRIGGER fixture_fault_event BEFORE INSERT ON main.p3_events BEGIN SELECT RAISE(ABORT,'fixture-event-failure'); END")
    try:
        try:
            f.claim(f.c.AUTHOR)
        except sqlite3.IntegrityError as exc:
            require(str(exc)=='fixture-event-failure','Wrong injected failure')
        else:
            raise RuntimeError('Fault did not stop claim')
        require(not f.db.in_transaction,'Transaction not rolled back')
        after=f.export()
        require(after==before,'Protected state or audit chain changed')
    finally:
        # Remove only this test's TEMP trigger, not any stored fixture or project file.
        f.db.execute('DROP TRIGGER temp.fixture_fault_event')
    return {'case':'T12','subcase':'event statement abort','status':'SUBCASE_COMPLETE',
            'before':before,'after':after,'expected_error_class':'IntegrityError',
            'scope':'statement rollback only; no disk or commit fault evidence'}


def st10_committed_backup_restore(source, backup, restore, copier, digest_fn, expected_pin):
    """Three distinct fixtures supplied by the future runner. Preserve all three.
    Original means this fictional source, not any Phase 2 or historical database.
    """
    require(len({source.path,backup.path,restore.path})==3,'Three distinct paths required')
    before=digest_fn(source)
    require(before==expected_pin,'External source pin required')
    first=copier(source,backup,expected_digest=expected_pin,purpose='FICTIONAL_BACKUP')
    second=copier(backup,restore,expected_digest=expected_pin,purpose='DISPOSABLE_RESTORE')
    require(digest_fn(source)==digest_fn(backup)==digest_fn(restore)==before,'Round trip differs')
    return {'requirement':'ST-10','status':'SUBCASE_COMPLETE','backup':first,'restore':second,
            'scope':'logical committed copy, no restart or interruption evidence'}

# The trusted runner must stop on unexpected errors and independently preserve invalid targets.
# Missing tests: corrupted source/target, wrong pin, occupied target, active claim, copy interruption,
# after-close reopen, process crash, filesystem fault, and before/after commit ambiguity.

def commit_boundary_connection_type():
    """Synthetic transaction boundary faults only. Never a physical disk result."""
    import sqlite3
    class BoundaryConnection(sqlite3.Connection):
        fault = None

        def commit(self):
            fault, self.fault = self.fault, None
            if fault == 'before_commit':
                raise sqlite3.OperationalError('Fixture failure before commit')
            super().commit()
            if fault == 'after_commit_before_ack':
                raise sqlite3.OperationalError('Fixture acknowledgment lost')
    return BoundaryConnection
