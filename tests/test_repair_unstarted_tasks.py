import calendar
from datetime import date, datetime

import pytest
from sqlalchemy import text

from models import AuditLog, Customer, Inspection, InspectionTask, db
from scripts.repair_unstarted_tasks_20261008 import NULL_KEYS, TARGETS, expected_end, repair
from utils.constants import TASK_DONE, TASK_PENDING


@pytest.fixture()
def historical_tasks(app):
    with app.app_context():
        for cid in {row[1] for row in TARGETS}:
            db.session.add(Customer(id=cid, name=f'客户{cid}', auto_inspection_tasks=False))
        db.session.flush()
        for tid, cid, month, months in TARGETS:
            end_month = month + months - 1
            start = date(2026, month, 1)
            db.session.add(InspectionTask(
                id=tid, customer_id=cid, title=f'客户{cid}巡检', status=TASK_DONE,
                planned_start=start, planned_end=date(2026, end_month, calendar.monthrange(2026, end_month)[1]),
                actual_end=expected_end(tid), source='客户频率自动', created_by='系统-客户频率',
                created_at=datetime(2026, 6, 25, 8),
                auto_generation_key=None if tid in NULL_KEYS else f'customer:{cid}:{months}:{start}',
                remark='原始备注',
            ))
        db.session.commit()


def test_preview_apply_repeat_preserves_customer_policy_and_task_fields(app, historical_tasks):
    with app.app_context():
        before = [dict(r) for r in db.session.execute(text('SELECT * FROM inspection_tasks ORDER BY id')).mappings()]
        assert len(repair()) == 34
        assert db.session.execute(text('SELECT count(*) FROM inspection_tasks WHERE status=:s'),
                                  {'s': TASK_DONE}).scalar() == 34
        audit_count = AuditLog.query.count()
        assert len(repair(True)) == 34
        assert all(t.status == TASK_PENDING and t.actual_end is None for t in InspectionTask.query.all())
        assert AuditLog.query.count() == audit_count + 34
        assert all(r['already_repaired'] for r in repair(True))
        assert AuditLog.query.count() == audit_count + 34
        after = [dict(r) for r in db.session.execute(text('SELECT * FROM inspection_tasks ORDER BY id')).mappings()]
        for old, new in zip(before, after):
            for column in ('status', 'actual_end', 'remark'):
                old.pop(column)
                new.pop(column)
            assert old == new
        assert not any(c.auto_inspection_tasks for c in Customer.query.all())


@pytest.mark.parametrize('mutation', ['activity', 'inspection', 'missing', 'wrong_end', 'wrong_period'])
def test_drift_rejects_entire_batch_without_partial_writes(app, historical_tasks, mutation):
    with app.app_context():
        last = db.session.get(InspectionTask, 178)
        if mutation == 'activity':
            last.departed_at = datetime(2026, 10, 8, 8)
        elif mutation == 'inspection':
            db.session.add(Inspection(customer_id=last.customer_id, task_id=last.id, title='已实施'))
        elif mutation == 'missing':
            db.session.delete(last)
        elif mutation == 'wrong_end':
            last.actual_end = datetime(2026, 10, 8, 8)
        else:
            last.planned_end = date(2026, 12, 30)
        db.session.commit()
        before = AuditLog.query.count()
        with pytest.raises(ValueError):
            repair(True)
        assert db.session.get(InspectionTask, 5).status == TASK_DONE
        assert AuditLog.query.count() == before


def test_late_write_failure_rolls_back_changes_and_audits(app, historical_tasks):
    from sqlalchemy import event
    with app.app_context():
        before = AuditLog.query.count()
        def fail_last_write(conn, cursor, statement, parameters, context, executemany):
            if statement.startswith('UPDATE inspection_tasks SET status=') and parameters.get('id') == 178:
                raise RuntimeError('simulated database write failure')
        event.listen(db.engine, 'before_cursor_execute', fail_last_write)
        try:
            with pytest.raises(RuntimeError, match='simulated'):
                repair(True)
        finally:
            event.remove(db.engine, 'before_cursor_execute', fail_last_write)
        assert InspectionTask.query.filter_by(status=TASK_DONE).count() == 34
        assert AuditLog.query.count() == before

