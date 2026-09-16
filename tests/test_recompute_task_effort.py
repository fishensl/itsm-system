from datetime import datetime

import pytest

from models import Customer, InspectionTask, db
from scripts.recompute_task_effort import recompute_efforts
from utils.constants import TASK_DONE, TASK_RUNNING


def _task(**kwargs):
    customer = Customer.query.first()
    if not customer:
        customer = Customer(name='重算客户')
        db.session.add(customer)
        db.session.flush()
    task = InspectionTask(
        title=kwargs.pop('title', '重算任务'),
        customer_id=customer.id,
        status=kwargs.pop('status', TASK_DONE),
        **kwargs)
    db.session.add(task)
    db.session.flush()
    return task


def test_dry_run_reports_changes_without_writing(app):
    with app.app_context():
        task = _task(actual_start=datetime(2026, 8, 24, 8, 0),
                     actual_end=datetime(2026, 8, 24, 18, 0),
                     actual_effort=0.94)
        db.session.commit()

        report = recompute_efforts(apply=False)
        assert report['mode'] == 'dry-run'
        assert report['tasks_scanned'] == 1
        assert report['tasks_changed'] == 1
        row = report['rows'][0]
        assert row['task_id'] == task.id
        assert row['old'] == 0.94
        assert row['new'] == 1.0
        assert report['diff_top'][0]['task_id'] == task.id
        # dry-run 零写入
        assert InspectionTask.query.get(task.id).actual_effort == 0.94


def test_apply_writes_new_rule_and_is_idempotent(app):
    with app.app_context():
        task = _task(actual_start=datetime(2026, 8, 24, 8, 0),
                     actual_end=datetime(2026, 8, 24, 18, 0),
                     actual_effort=0.94)
        db.session.commit()

        first = recompute_efforts(apply=True)
        assert first['tasks_changed'] == 1
        assert InspectionTask.query.get(task.id).actual_effort == 1.0

        second = recompute_efforts(apply=True)
        assert second['tasks_changed'] == 0
        assert second['tasks_unchanged'] == 1
        assert second['mode'] == 'apply'


def test_long_span_tasks_are_listed_for_review(app):
    with app.app_context():
        task = _task(title='跨周末提交',
                     actual_start=datetime(2026, 8, 21, 16, 30),
                     actual_end=datetime(2026, 8, 24, 9, 30),
                     actual_effort=0.25)
        db.session.commit()

        report = recompute_efforts(apply=False)
        row = report['rows'][0]
        assert row['new'] == 4.0
        assert row['span_days'] == 4
        assert row['delta'] == 3.75
        assert report['long_span'][0]['task_id'] == task.id


def test_tasks_without_complete_bounds_are_not_scanned(app):
    with app.app_context():
        _task(title='进行中无结束', status=TASK_RUNNING,
              actual_start=datetime(2026, 8, 24, 8, 0), actual_effort=0.5)
        db.session.commit()

        report = recompute_efforts(apply=False)
        assert report['tasks_scanned'] == 0
        assert report['long_span'] == []


def test_apply_requires_backup_reference(monkeypatch):
    from scripts import recompute_task_effort

    monkeypatch.setattr('sys.argv', ['recompute_task_effort.py', '--apply'])
    with pytest.raises(SystemExit) as excinfo:
        recompute_task_effort.main()
    assert excinfo.value.code == 2


def test_apply_and_dry_run_are_mutually_exclusive(monkeypatch):
    from scripts import recompute_task_effort

    monkeypatch.setattr(
        'sys.argv', ['recompute_task_effort.py', '--apply', '--dry-run', '--backup-reference', 'r1'])
    with pytest.raises(SystemExit) as excinfo:
        recompute_task_effort.main()
    assert excinfo.value.code == 2
