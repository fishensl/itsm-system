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


def test_workbench_first_punch_starts_task_but_not_implementation_and_notifies_once(app, op_client, viewer_client, monkeypatch):
    from models import NotificationEvent
    from services.task_schedule_service import task_timing_payload
    task_id, _ = seed(app)
    monkeypatch.setattr('services.execution_service.utc_now', lambda: datetime(2026, 9, 18, 0))
    first_page = op_client.get('/api/dashboard/field-tasks').json['data']
    initial = next(row for row in first_page['entries'] if row['kind'] == 'task')['execution']
    assert initial['next_action'] == 'depart' and initial['id'] == 0
    state = punch(op_client, 'task', task_id, 'depart', initial).json['data']
    assert state['next_action'] == 'arrive' and state['can_upload']
    with app.app_context():
        task = db.session.get(InspectionTask, task_id)
        assert task.status == C.TASK_RUNNING and task.actual_start is None
        assert task_timing_payload(task)['actual_effort'] is None
        assert NotificationEvent.query.filter_by(event_type='inspection_started').count() == 0
    assert op_client.post(f'/api/task-schedule/{task_id}/phase', json={'phase': 'arrive'}).status_code == 409
    for hour, phase in [(1, 'arrive'), (2, 'start')]:
        monkeypatch.setattr('services.execution_service.utc_now', lambda h=hour: datetime(2026, 9, 18, h))
        response = punch(op_client, 'task', task_id, phase, state)
        assert response.status_code == 200, response.json
        state = response.json['data']
    assert punch(viewer_client, 'task', task_id, 'start', work_mode='remote').status_code == 200
    with app.app_context():
        assert db.session.get(InspectionTask, task_id).actual_start == datetime(2026, 9, 18, 10)
        assert NotificationEvent.query.filter_by(event_type='inspection_started').count() == 1
    monkeypatch.setattr('services.execution_service.utc_now', lambda: datetime(2026, 9, 18, 4))
    ended = punch(op_client, 'task', task_id, 'field_end', state).json['data']
    assert ended['next_action'] == 'return' and ended['can_upload'] and ended['can_submit']
    member_state = viewer_client.get(f'/api/task-schedule/{task_id}/execution').json['data'][0]
    assert punch(viewer_client, 'task', task_id, 'field_end', member_state).status_code == 200
    with app.app_context():
        task = db.session.get(InspectionTask, task_id)
        before = task_timing_payload(task, datetime(2026, 9, 19, 17))
        assert before['actual_duration_hours'] == 4  # Two people, two hours each.
        assert before['actual_effort'] == 1
        assert before['implementation_ended_at'] == '2026-09-18 12:00'
        assert task.actual_end is None  # Not a submission.
    assert punch(op_client, 'task', task_id, 'return', ended).status_code == 200
    row = op_client.get('/api/dashboard/field-tasks').json['data']['items'][0]
    assert row['group'] == 'materials' and row['execution']['can_upload']


def test_legacy_task_continues_without_fabricating_personal_hours(app, op_client, monkeypatch):
    task_id, _ = seed(app)
    with app.app_context():
        task = db.session.get(InspectionTask, task_id)
        task.status, task.actual_start = C.TASK_RUNNING, datetime(2026, 9, 18, 9)
        task.departed_at = datetime(2026, 9, 18, 8)
        db.session.commit()
    row = op_client.get('/api/dashboard/field-tasks').json['data']['items'][0]
    state = row['execution']
    assert state['source'] == 'legacy' and state['next_action'] == 'field_end'
    monkeypatch.setattr('services.task_field_service.local_now', lambda: datetime(2026, 9, 18, 12))
    ended = punch(op_client, 'task', task_id, 'field_end', state, source='legacy')
    assert ended.status_code == 200, ended.json
    assert ended.json['data']['next_action'] == 'return'
    with app.app_context():
        from services.task_schedule_service import task_timing_payload
        assert ExecutionSegment.query.count() == 0
        assert task_timing_payload(db.session.get(InspectionTask, task_id), datetime(2026, 9, 19, 18))['actual_duration_hours'] == 3


def test_running_without_facts_is_attention_and_manager_can_correct_with_reason(app, op_client, admin_client):
    task_id, _ = seed(app)
    with app.app_context():
        db.session.get(InspectionTask, task_id).status = C.TASK_RUNNING
        db.session.commit()
    row = op_client.get('/api/dashboard/field-tasks').json['data']['items'][0]
    assert row['execution']['source'] == 'attention' and row['execution']['next_action'] is None
    assert row['execution']['can_upload']
    assert punch(op_client, 'task', task_id, 'depart').status_code == 409
    url = f'/api/task-schedule/{task_id}/phase'
    body = {'phase': 'start', 'occurred_at': '2026-09-18T09:00', 'expected_version': 0, 'reason': '核对现场签到记录'}
    assert op_client.post(url, json=body).status_code == 403
    assert admin_client.post(url, json=body).status_code == 200
    assert op_client.get('/api/dashboard/field-tasks').json['data']['items'][0]['execution']['next_action'] == 'field_end'


def test_state_edits_reassignment_and_cancellation_preserve_execution(app, admin_client, op_client):
    task_id, _ = seed(app)
    assert admin_client.put(f'/api/task-schedule/{task_id}', json={'status': C.TASK_RUNNING}).status_code == 400
    state = punch(op_client, 'task', task_id, 'depart').json['data']
    assert admin_client.put(f'/api/task-schedule/{task_id}', json={'status': C.TASK_PENDING}).status_code == 400
    for url, body in [(f'/api/task-schedule/{task_id}', {'assignee_id': 1}),
                      ('/api/task-schedule/batch', {'ids': [task_id], 'action': 'assign', 'value': 1})]:
        method = admin_client.post if 'batch' in url else admin_client.put
        assert method(url, json=body).status_code == 409
    assert admin_client.post(f'/task-schedule/{task_id}/assign', json={'assignee_id': 1}).status_code == 409
    assert admin_client.put(f'/api/task-schedule/{task_id}', json={'status': C.TASK_CANCELLED}).status_code == 200
    row = op_client.get('/api/dashboard/field-tasks').json['data']['items'][0]
    assert row['execution']['requires_reason'] and row['execution']['next_action'] == 'return'
    assert punch(op_client, 'task', task_id, 'return', state).status_code == 400
    assert punch(op_client, 'task', task_id, 'return', state, reason='到场前取消，已返回').status_code == 200
    with app.app_context():
        segment = ExecutionSegment.query.one()
        assert segment.started_at is None and segment.ended_at is None and segment.returned_at
        assert db.session.get(InspectionTask, task_id).status == C.TASK_CANCELLED


def test_personal_correction_append_only_and_frozen_after_submission(app, op_client, admin_client, monkeypatch):
    task_id, _ = seed(app)
    monkeypatch.setattr('services.execution_service.utc_now', lambda: datetime(2026, 9, 18, 4))
    state = punch(op_client, 'task', task_id, 'start', work_mode='remote').json['data']
    url = f'/api/task-schedule/{task_id}/execution/correction'
    body = dict(segment_id=state['id'], expected_version=1, phase='start', value='2026-09-18 10:00:00', reason='依据现场原始记录修正误点')
    assert op_client.post(url, json=body).status_code == 403
    assert admin_client.post(url, json={**body, 'reason': ''}).status_code == 400
    assert admin_client.post(url, json=body).status_code == 200
    assert admin_client.post(url, json=body).status_code == 409
    with app.app_context():
        events = ExecutionPhaseEvent.query.order_by(ExecutionPhaseEvent.id).all()
        assert len(events) == 2 and events[0].occurred_at == datetime(2026, 9, 18, 4)
        assert events[1].previous_at == events[0].occurred_at and events[1].source == 'correction'
        task = db.session.get(InspectionTask, task_id)
        task.status, task.actual_end = C.TASK_REVIEWING, datetime(2026, 9, 18, 12)
        db.session.commit()
    assert admin_client.post(url, json={**body, 'expected_version': 2}).status_code == 409


def test_mixed_workbench_counts_and_pages_before_render(app, op_client):
    task_id, _ = seed(app)
    with app.app_context():
        owner = User.query.filter_by(username='op').one()
        cid = db.session.get(InspectionTask, task_id).customer_id
        for n in range(17):
            db.session.add(InspectionTask(title=f'未来任务{n}', assigned_to_user_id=owner.id, customer_id=cid,
                status=C.TASK_SCHEDULED, scheduled_start=datetime(2099, 1, 1).date(), scheduled_end=datetime(2099, 1, 2).date()))
        db.session.add(InspectionTask(title='无事实的历史已完成', assigned_to_user_id=owner.id, customer_id=cid, status=C.TASK_DONE))
        db.session.commit()
    data = op_client.get('/api/dashboard/field-tasks').json['data']
    assert data['total'] == 2 and data['all_total'] == 19 and data['counts']['future'] == 17
    first = op_client.get('/api/dashboard/field-tasks?view=all').json['data']
    second = op_client.get('/api/dashboard/field-tasks?view=all&page=2').json['data']
    assert first['total'] == second['total'] == 19
    assert len(first['entries']) == 12 and len(second['entries']) == 7
    keys = [(r['kind'], r['id']) for r in first['entries'] + second['entries']]
    assert len(set(keys)) == 19


def test_legacy_return_visit_preserves_task_baseline_without_personal_backfill(app, op_client, monkeypatch):
    from services.execution_service import personal_effort
    from services.task_schedule_service import task_timing_payload
    task_id, _ = seed(app)
    with app.app_context():
        task = db.session.get(InspectionTask, task_id)
        task.status, task.work_mode = C.TASK_RETURNED, C.TASK_WORK_REMOTE
        task.actual_start = datetime(2026, 9, 17, 9)
        task.actual_end = task.field_ended_at = datetime(2026, 9, 17, 11)
        task.actual_effort = .5
        db.session.commit()
    state = op_client.get('/api/dashboard/field-tasks').json['data']['items'][0]['execution']
    assert state['source'] == 'legacy' and state['can_new_visit']
    monkeypatch.setattr('services.execution_service.utc_now', lambda: datetime(2026, 9, 18, 1))
    started = punch(op_client, 'task', task_id, 'start', state, source='legacy',
                    new_visit=True, work_mode='remote', reason='退回后补查设备状态')
    assert started.status_code == 200, started.json
    with app.app_context():
        timing = task_timing_payload(db.session.get(InspectionTask, task_id), datetime(2026, 9, 18, 10))
        assert timing['actual_duration_hours'] == 3  # Baseline two hours plus actual return visit.
    monkeypatch.setattr('services.execution_service.utc_now', lambda: datetime(2026, 9, 18, 3))
    assert punch(op_client, 'task', task_id, 'field_end', started.json['data']).status_code == 200
    with app.app_context():
        task = db.session.get(InspectionTask, task_id)
        timing = task_timing_payload(task, datetime(2026, 9, 18, 18))
        assert timing['actual_duration_hours'] == 4
        assert timing['actual_effort'] == 1
        assert timing['timing_quality'] == 'legacy_plus_personal'
        assert task.actual_end == datetime(2026, 9, 17, 11)
        effort = personal_effort(User.query.filter_by(username='op').one(), datetime(2026, 9, 18, 4))
        assert effort['person_days'] == .5 and effort['effective_seconds'] == 7200
        assert ExecutionSegment.query.count() == 1


def test_unassigned_task_cannot_begin_and_cancelled_legacy_can_close(app, op_client, admin_client, monkeypatch):
    task_id, _ = seed(app)
    with app.app_context():
        task = db.session.get(InspectionTask, task_id)
        task.status, task.actual_start = C.TASK_RUNNING, datetime(2026, 9, 18, 9)
        task.work_mode = C.TASK_WORK_REMOTE
        db.session.commit()
    assert admin_client.put(f'/api/task-schedule/{task_id}', json={'assignee_id': 1}).status_code == 409
    assert admin_client.put(f'/api/task-schedule/{task_id}', json={'status': C.TASK_CANCELLED}).status_code == 200
    state = op_client.get('/api/dashboard/field-tasks').json['data']['items'][0]['execution']
    assert state['next_action'] == 'field_end' and state['requires_reason']
    monkeypatch.setattr('services.task_field_service.local_now', lambda: datetime(2026, 9, 18, 12))
    assert punch(op_client, 'task', task_id, 'field_end', state, source='legacy', reason='取消后完成现场收尾').status_code == 200
    assert op_client.get('/api/dashboard/field-tasks').json['data']['items'] == []
    with app.app_context():
        from services.execution_service import can_begin
        task = db.session.get(InspectionTask, task_id)
        task.status, task.assigned_to_user_id = C.TASK_SCHEDULED, None
        assert not can_begin('task', task)
        db.session.rollback()


def test_postgres_two_participants_start_with_one_customer_notification(app, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    from services.execution_service import record_personal_phase
    from models import NotificationEvent
    task_id, _ = seed(app)
    with app.app_context():
        if db.engine.dialect.name != 'postgresql':
            pytest.skip('PostgreSQL row-lock test')
        ids = [u.id for u in User.query.filter(User.username.in_(['op', 'viewer'])).all()]
    monkeypatch.setattr('services.execution_service.utc_now', lambda: datetime(2026, 9, 18, 1))
    barrier = Barrier(2)
    def run(uid):
        with app.app_context():
            user = db.session.get(User, uid)
            barrier.wait(timeout=10)
            return record_personal_phase('task', task_id, user, dict(phase='start', segment_id=0,
                expected_version=0, work_mode='remote', request_key=uuid4().hex))
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(run, uid) for uid in ids]
        assert all(f.result(timeout=20)['next_action'] == 'field_end' for f in futures)
    with app.app_context():
        assert ExecutionSegment.query.count() == 2
        assert ExecutionPhaseEvent.query.count() == 2
        assert NotificationEvent.query.filter_by(event_type='inspection_started').count() == 1


def test_correction_migration_idempotent_preserves_existing_facts(monkeypatch):
    import importlib
    import sqlalchemy as sa
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    migration = importlib.import_module('migrations.versions.b3e9c5a76128_execution_corrections')
    engine = sa.create_engine('sqlite://')
    with engine.begin() as conn:
        conn.exec_driver_sql('CREATE TABLE execution_segments (id INTEGER PRIMARY KEY)')
        conn.exec_driver_sql('CREATE TABLE execution_phase_events (id INTEGER PRIMARY KEY, occurred_at DATETIME)')
        conn.exec_driver_sql("INSERT INTO execution_segments VALUES (1)")
        conn.exec_driver_sql("INSERT INTO execution_phase_events VALUES (1, '2026-09-18 01:00:00')")
        monkeypatch.setattr(migration, 'op', Operations(MigrationContext.configure(conn)))
        migration.upgrade()
        migration.upgrade()
        event = conn.exec_driver_sql('SELECT occurred_at, recorded_at, previous_at, source, reason FROM execution_phase_events').one()
        assert tuple(event) == ('2026-09-18 01:00:00', None, None, 'clock', '')
        assert conn.exec_driver_sql('SELECT legacy_timing_json FROM execution_segments').scalar() == '{}'
        migration.downgrade()
        migration.downgrade()
        assert conn.exec_driver_sql('SELECT occurred_at FROM execution_phase_events').scalar() == '2026-09-18 01:00:00'


def test_ticket_reopened_cycle_only_counts_new_visits(app, op_client, monkeypatch):
    from services.ticket_timing_service import ticket_timing_payload, begin_new_cycle, freeze_ticket_timing
    _, ticket_id = seed(app)
    monkeypatch.setattr('services.execution_service.utc_now', lambda: datetime(2026, 9, 18, 1))
    state = punch(op_client, 'ticket', ticket_id, 'start', work_mode='remote').json['data']
    monkeypatch.setattr('services.execution_service.utc_now', lambda: datetime(2026, 9, 18, 3))
    assert punch(op_client, 'ticket', ticket_id, 'field_end', state).status_code == 200
    with app.app_context():
        ticket = db.session.get(Ticket, ticket_id)
        old = freeze_ticket_timing(ticket, 'close', now=datetime(2026, 9, 18, 4))
        begin_new_cycle(ticket, 'op', datetime(2026, 9, 19, 0), C.TICKET_CLOSED, C.TICKET_PROCESSING)
        db.session.commit()
        assert old.handling_seconds == 7200
        assert ticket_timing_payload(ticket, datetime(2026, 9, 19, 1))['handling_person_days'] is None
    state = op_client.get(f'/api/tickets/{ticket_id}/execution').json['data'][0]
    monkeypatch.setattr('services.execution_service.utc_now', lambda: datetime(2026, 9, 19, 1))
    started = punch(op_client, 'ticket', ticket_id, 'start', state, work_mode='remote', new_visit=True, reason='重开后再次排查')
    assert started.status_code == 200, started.json
    monkeypatch.setattr('services.execution_service.utc_now', lambda: datetime(2026, 9, 19, 2))
    assert punch(op_client, 'ticket', ticket_id, 'field_end', started.json['data']).status_code == 200
    with app.app_context():
        timing = ticket_timing_payload(db.session.get(Ticket, ticket_id), datetime(2026, 9, 19, 3))
        assert timing['handling_seconds'] == 3600 and timing['handling_person_days'] == .5


def test_excel_import_does_not_replace_execution_or_invent_history(app, op_client, admin_client):
    import io
    from openpyxl import Workbook
    task_id, _ = seed(app)
    state = punch(op_client, 'task', task_id, 'depart').json['data']
    wb = Workbook()
    wb.active.append(['客户名称', '任务描述', '完成状态', '负责人'])
    wb.active.append(['个人执行测试客户', '多人实施', '待执行', 'op'])
    wb.active.append(['个人执行测试客户', '历史执行但缺时间', '执行中', 'op'])
    stream = io.BytesIO()
    wb.save(stream)
    stream.seek(0)
    response = admin_client.post('/api/task-schedule/import', data={'importFile': (stream, 'task.xlsx')}, content_type='multipart/form-data')
    assert response.status_code == 200 and response.json['code'] == 0, response.json
    assert '已有实施事实' in response.json['data']['message']
    with app.app_context():
        assert db.session.get(InspectionTask, task_id).status == C.TASK_RUNNING
        assert db.session.get(ExecutionSegment, state['id']).version == 1
        imported = InspectionTask.query.filter_by(title='历史执行但缺时间').one()
        assert imported.status == C.TASK_RUNNING and imported.actual_start is None


def test_aborted_participant_can_be_removed_after_actual_return(app, viewer_client, admin_client):
    from services.task_schedule_service import set_task_participants
    task_id, _ = seed(app)
    state = punch(viewer_client, 'task', task_id, 'depart').json['data']
    assert admin_client.put(f'/api/task-schedule/{task_id}', json={'status': C.TASK_CANCELLED}).status_code == 200
    assert punch(viewer_client, 'task', task_id, 'return', state, reason='任务取消，已返回驻地').status_code == 200
    with app.app_context():
        task = db.session.get(InspectionTask, task_id)
        set_task_participants(task, [], User.query.filter_by(username='admin').one())
        db.session.commit()
        assert not task.inspector_ids
        assert ExecutionSegment.query.one().returned_at is not None
        from services.execution_service import personal_effort
        assert personal_effort(User.query.filter_by(username='viewer').one())['open_segments'] == 0
