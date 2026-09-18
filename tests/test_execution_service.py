from datetime import datetime
from uuid import uuid4
import pytest
from models import db, User, Customer, InspectionTask, Ticket, Inspector, UserPermission, ExecutionSegment, ExecutionPhaseEvent
from utils import constants as C


def seed(app):
    with app.app_context():
        owner = User.query.filter_by(username='op').one()
        member = User.query.filter_by(username='viewer').one()
        customer = Customer(name='个人执行测试客户')
        customer.engineer_users.extend([owner, member])
        db.session.add(customer)
        db.session.flush()
        inspector = Inspector(user_id=member.id)
        db.session.add(inspector)
        db.session.flush()
        task = InspectionTask(title='多人实施', customer_id=customer.id, assigned_to_user_id=owner.id,
            inspector_ids=str(inspector.id), status=C.TASK_SCHEDULED,
            scheduled_start=datetime(2026, 9, 18).date(), scheduled_end=datetime(2026, 9, 18).date())
        ticket = Ticket(number='EXEC-TEST', title='工单实施', assigned_to=owner.username,
                        customer_id=customer.id, status=C.TICKET_ASSIGNED)
        db.session.add_all([task, ticket, UserPermission(user_id=member.id, permission_code='task:phase:record', grant_type='grant')])
        db.session.commit()
        return task.id, ticket.id


def punch(client, kind, entity_id, phase, state=None, **extra):
    state = state or {'id': 0, 'version': 0}
    return client.post(f'/api/{"task-schedule" if kind == "task" else "tickets"}/{entity_id}/execution',
        json=dict(phase=phase, segment_id=state['id'], expected_version=state['version'], request_key=uuid4().hex, **extra))


def test_personal_phases_do_not_overwrite_other_people_and_block_submission(app, op_client, viewer_client, monkeypatch):
    task_id, _ = seed(app)
    monkeypatch.setattr('services.execution_service.utc_now', lambda: datetime(2026, 9, 18, 1))
    owner = punch(op_client, 'task', task_id, 'start', work_mode=C.TASK_WORK_REMOTE)
    assert owner.status_code == 200, owner.json
    member = punch(viewer_client, 'task', task_id, 'start', work_mode=C.TASK_WORK_REMOTE)
    assert member.status_code == 200, member.json
    assert owner.json['data']['id'] != member.json['data']['id']
    with app.app_context():
        from services.task_schedule_service import set_task_participants
        from services.base import ServiceError
        with pytest.raises(ServiceError, match='未结束'):
            set_task_participants(db.session.get(InspectionTask, task_id), [], User.query.filter_by(username='admin').one())
        db.session.rollback()
    # No impersonation by substituting a participant's execution id.
    assert punch(op_client, 'task', task_id, 'field_end', member.json['data']).status_code == 409
    monkeypatch.setattr('services.execution_service.utc_now', lambda: datetime(2026, 9, 18, 3))
    ended = punch(op_client, 'task', task_id, 'field_end', owner.json['data'])
    assert ended.status_code == 200
    assert ended.json['data']['person_days'] == .5
    with app.app_context():
        from services.inspection_service import upload_report_for_task
        from services.base import ServiceError
        owner_id = User.query.filter_by(username='op').one().id
        reviewer_id = User.query.filter_by(username='admin').one().id
        with pytest.raises(ServiceError, match='未结束'):
            upload_report_for_task(task_id, '', '结论', owner_id, 'op', reviewer_id=reviewer_id, report_skip_reason='纸质归档')
        assert ExecutionSegment.query.filter_by(ended_at=None).count() == 1
    assert punch(viewer_client, 'task', task_id, 'field_end', member.json['data']).status_code == 200
    with app.app_context():
        upload_report_for_task(task_id, '', '结论', owner_id, 'op', reviewer_id=reviewer_id, report_skip_reason='纸质归档')
        assert db.session.get(InspectionTask, task_id).status == C.TASK_REVIEWING
        assert ExecutionPhaseEvent.query.count() == 4


def test_ticket_five_phases_and_return_after_submission(app, op_client, monkeypatch):
    _, ticket_id = seed(app)
    state = None
    for hour, phase in [(0, 'depart'), (1, 'arrive'), (2, 'start'), (4, 'field_end')]:
        monkeypatch.setattr('services.execution_service.utc_now', lambda h=hour: datetime(2026, 9, 18, h))
        response = punch(op_client, 'ticket', ticket_id, phase, state)
        assert response.status_code == 200, response.json
        state = response.json['data']
    with app.app_context():
        from services.ticket_service import submit_ticket
        ticket = db.session.get(Ticket, ticket_id)
        assert ticket.status == C.TICKET_PROCESSING
        assert ticket.started_at == datetime(2026, 9, 18, 2)
        submit_ticket(ticket_id, 'op', diagnosis='诊断', solution='方案')
    monkeypatch.setattr('services.execution_service.utc_now', lambda: datetime(2026, 9, 18, 5))
    response = punch(op_client, 'ticket', ticket_id, 'return', state)
    assert response.status_code == 200, response.json
    assert response.json['data']['next_action'] is None
    assert punch(op_client, 'ticket', ticket_id, 'depart', response.json['data'], new_visit=True, reason='返场').status_code == 409


def test_retry_stale_version_return_visit_and_customer_revocation(app, op_client, monkeypatch):
    task_id, _ = seed(app)
    monkeypatch.setattr('services.execution_service.utc_now', lambda: datetime(2026, 9, 18, 1))
    url = f'/api/task-schedule/{task_id}/execution'
    body = dict(phase='start', segment_id=0, expected_version=0, request_key=uuid4().hex, work_mode=C.TASK_WORK_REMOTE)
    first = op_client.post(url, json=body)
    assert first.status_code == 200
    assert op_client.post(url, json=body).json['data']['version'] == 1
    assert punch(op_client, 'task', task_id, 'start', work_mode=C.TASK_WORK_REMOTE).status_code == 409
    state = first.json['data']
    monkeypatch.setattr('services.execution_service.utc_now', lambda: datetime(2026, 9, 18, 3))
    ended = punch(op_client, 'task', task_id, 'field_end', state).json['data']
    assert punch(op_client, 'task', task_id, 'start', ended, new_visit=True, work_mode=C.TASK_WORK_REMOTE).status_code == 400
    reopened = punch(op_client, 'task', task_id, 'start', ended, new_visit=True, work_mode=C.TASK_WORK_REMOTE, reason='更换备件后复核')
    assert reopened.status_code == 200, reopened.json
    assert reopened.json['data']['visit_no'] == 2
    history = op_client.get(url)
    assert history.status_code == 200
    assert [row['visit_no'] for row in history.json['data']] == [2, 1]
    assert history.json['data'][1]['phases'][2]['time'] == '2026-09-18 09:00'
    with app.app_context():
        task = db.session.get(InspectionTask, task_id)
        task.customer_rel.engineer_users.clear()
        db.session.commit()
        assert ExecutionSegment.query.count() == 2
    assert punch(op_client, 'task', task_id, 'field_end', reopened.json['data']).status_code == 403


def test_cross_day_is_pending_not_fabricated_effort_and_name_collision_rejected(app, op_client, monkeypatch):
    task_id, ticket_id = seed(app)
    with app.app_context():
        User.query.filter_by(username='viewer').one().realname = 'op'
        db.session.commit()
    assert punch(op_client, 'ticket', ticket_id, 'depart').status_code == 403
    monkeypatch.setattr('services.execution_service.utc_now', lambda: datetime(2026, 9, 18, 15))
    state = punch(op_client, 'task', task_id, 'start', work_mode=C.TASK_WORK_REMOTE).json['data']
    monkeypatch.setattr('services.execution_service.utc_now', lambda: datetime(2026, 9, 18, 17))
    result = punch(op_client, 'task', task_id, 'field_end', state).json['data']
    assert result['quality'] == 'pending_daily_confirmation'
    assert result['person_days'] is None


def test_execution_migration_idempotent_without_history_backfill(monkeypatch):
    import importlib
    import sqlalchemy as sa
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    migration = importlib.import_module('migrations.versions.e0b6f2d43895_execution_segments')
    engine = sa.create_engine('sqlite://')
    with engine.begin() as conn:
        for name in ('users', 'inspection_tasks', 'tickets'):
            conn.exec_driver_sql(f'CREATE TABLE {name} (id INTEGER PRIMARY KEY)')
        monkeypatch.setattr(migration, 'op', Operations(MigrationContext.configure(conn)))
        migration.upgrade()
        migration.upgrade()
        assert conn.exec_driver_sql('SELECT COUNT(*) FROM execution_segments').scalar() == 0
        migration.downgrade()
        migration.downgrade()
        assert 'inspection_tasks' in sa.inspect(conn).get_table_names()


def test_personal_union_differs_from_task_sum_and_pauses_only_remove_their_task(app):
    from services.execution_service import personal_effort
    from models import TicketSuspend
    task_id, ticket_id = seed(app)
    with app.app_context():
        user = User.query.filter_by(username='op').one()
        start = datetime(2026, 9, 18, 1)
        db.session.add_all([
            ExecutionSegment(task_id=task_id, user_id=user.id, user_name='op', visit_no=1, work_mode='remote',
                started_at=start, ended_at=datetime(2026, 9, 18, 3), created_at=start),
            ExecutionSegment(ticket_id=ticket_id, user_id=user.id, user_name='op', visit_no=1, work_mode='remote',
                started_at=datetime(2026, 9, 18, 2), ended_at=datetime(2026, 9, 18, 4), created_at=start),
        ])
        db.session.commit()
        result = personal_effort(user, datetime(2026, 9, 18, 6))
        assert result['task_person_days'] == 1
        assert result['person_days'] == .5
        assert result['effective_seconds'] == 3 * 3600
        assert result['overlap_seconds'] == 3600
        db.session.add(TicketSuspend(ticket_id=ticket_id, started_at=datetime(2026, 9, 18, 2), ended_at=datetime(2026, 9, 18, 3)))
        db.session.commit()
        result = personal_effort(user, datetime(2026, 9, 18, 6))
        assert result['effective_seconds'] == 3 * 3600  # Task A still worked during ticket B's pause.
        assert result['overlap_seconds'] == 0
        assert result['task_person_days'] == 1


@pytest.mark.parametrize('extra', [{'phase': []}, {'work_mode': []}, {'expected_version': True}, {'new_visit': '1'}])
def test_invalid_personal_parameters_do_not_create_records(app, op_client, extra):
    task_id, _ = seed(app)
    body = dict(phase='depart', segment_id=0, expected_version=0, request_key=uuid4().hex)
    body.update(extra)
    assert op_client.post(f'/api/task-schedule/{task_id}/execution', json=body).status_code == 400
    with app.app_context():
        assert ExecutionSegment.query.count() == 0


def test_postgres_parallel_personal_starts_create_one_segment(app):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    from services.execution_service import record_personal_phase
    from services.base import ServiceError
    with app.app_context():
        if db.engine.dialect.name != 'postgresql':
            pytest.skip('PostgreSQL row-lock test')
    task_id, _ = seed(app)
    with app.app_context():
        uid = User.query.filter_by(username='op').one().id
    barrier = Barrier(2)
    def run():
        with app.app_context():
            user = db.session.get(User, uid)
            barrier.wait(timeout=10)
            try:
                record_personal_phase('task', task_id, user, dict(phase='depart', segment_id=0,
                    expected_version=0, request_key=uuid4().hex))
                return 200
            except ServiceError as exc:
                return exc.code
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(run) for _ in range(2)]
        assert sorted(f.result(timeout=20) for f in futures) == [200, 409]
    with app.app_context():
        assert ExecutionSegment.query.count() == 1
        assert ExecutionPhaseEvent.query.count() == 1


def test_execution_history_blocks_all_task_delete_entrances_and_ticket_delete(app, op_client, admin_client):
    task_id, ticket_id = seed(app)
    assert punch(op_client, 'task', task_id, 'depart').status_code == 200
    assert punch(op_client, 'ticket', ticket_id, 'depart').status_code == 200
    assert admin_client.delete(f'/api/task-schedule/{task_id}').status_code == 409
    assert admin_client.post('/api/task-schedule/batch', json={'ids': [task_id], 'action': 'delete'}).status_code == 409
    assert admin_client.post(f'/task-schedule/{task_id}/delete').status_code == 409
    assert admin_client.delete(f'/api/tickets/{ticket_id}').status_code == 409
    with app.app_context():
        assert ExecutionSegment.query.count() == 2


def test_personal_clock_keeps_csrf_and_external_boundary(app, op_client, monkeypatch):
    from models import SystemSetting
    task_id, _ = seed(app)
    url = f'/api/task-schedule/{task_id}/execution'
    body = dict(phase='depart', segment_id=0, expected_version=0, request_key=uuid4().hex)
    monkeypatch.setitem(app.config, 'WTF_CSRF_ENABLED', True)
    assert op_client.post(url, json=body).status_code == 400
    monkeypatch.setitem(app.config, 'WTF_CSRF_ENABLED', False)
    with app.app_context():
        db.session.merge(SystemSetting(key='trusted_networks', value='10.0.0.0/8'))
        db.session.commit()
    assert op_client.post(url, json=body, environ_overrides={'REMOTE_ADDR': '8.8.8.8'}).status_code == 200
    with app.app_context():
        assert ExecutionPhaseEvent.query.count() == 1


def test_completed_objects_remain_until_personal_return_then_leave_workbench(app, op_client):
    task_id, ticket_id = seed(app)
    with app.app_context():
        uid = User.query.filter_by(username='op').one().id
        db.session.get(InspectionTask, task_id).status = C.TASK_DONE
        db.session.get(Ticket, ticket_id).status = C.TICKET_CLOSED
        for kind, entity_id in [('task', task_id), ('ticket', ticket_id)]:
            db.session.add(ExecutionSegment(**{kind + '_id': entity_id}, user_id=uid, user_name='op',
                visit_no=1, work_mode=C.TASK_WORK_ONSITE, started_at=datetime(2026, 9, 18, 1),
                ended_at=datetime(2026, 9, 18, 3)))
        db.session.commit()
    data = op_client.get('/api/dashboard/field-tasks').json['data']
    assert [row['id'] for row in data['items']] == [task_id]
    assert [row['id'] for row in data['ticket_items']] == [ticket_id]
    with app.app_context():
        for row in ExecutionSegment.query.all():
            row.returned_at = datetime(2026, 9, 18, 4)
        db.session.commit()
    data = op_client.get('/api/dashboard/field-tasks').json['data']
    assert data['items'] == []
    assert data['ticket_items'] == []
