from datetime import datetime

from models import db, User, InspectionTask, Customer, AuditLog
from utils.constants import TASK_SCHEDULED, TASK_RUNNING


def seed(app, assigned=True):
    with app.app_context():
        user = User.query.filter_by(username='op').one()
        customer = Customer(name='现场工作台客户' if assigned else '其他客户')
        if assigned:
            customer.engineer_users.append(user)
        db.session.add(customer)
        db.session.flush()
        task = InspectionTask(title='工作台巡检', customer_id=customer.id,
                              status=TASK_SCHEDULED, scheduled_start=datetime(2026, 9, 18).date(), scheduled_end=datetime(2026, 9, 18).date(),
                              assigned_to_user_id=user.id if assigned else None)
        db.session.add(task)
        db.session.commit()
        return task.id


def punch(client, task_id, phase, **kwargs):
    return client.post(f'/api/task-schedule/{task_id}/phase', json=dict(phase=phase, **kwargs))


def test_participant_uses_inspector_identity_not_colliding_user_id(app, op_client):
    from models import Inspector
    task_id = seed(app)
    with app.app_context():
        task = db.session.get(InspectionTask, task_id)
        user = User.query.filter_by(username='op').one()
        other = User.query.filter_by(username='viewer').one()
        db.session.add(Inspector(id=user.id, user_id=other.id, is_active=True))
        db.session.add(Inspector(id=10012, user_id=user.id, is_active=True))
        task.assigned_to_user_id = None
        task.inspector_ids = str(user.id)
        db.session.commit()
    assert op_client.get('/api/dashboard/field-tasks').json['data']['items'] == []
    assert punch(op_client, task_id, 'depart').status_code == 403
    with app.app_context():
        db.session.get(InspectionTask, task_id).inspector_ids = '10012'
        db.session.commit()
    assert len(op_client.get('/api/dashboard/field-tasks').json['data']['items']) == 1
    assert op_client.get('/api/dashboard/field-tasks').json['data']['items'][0]['next_action'] is None
    assert punch(op_client, task_id, 'depart').status_code == 403
    with app.app_context():
        db.session.get(Inspector, 10012).is_active = False
        db.session.commit()
    assert punch(op_client, task_id, 'depart').status_code == 403


def test_nonparticipant_cannot_punch_or_find_task(app, op_client):
    task_id = seed(app, assigned=False)
    assert punch(op_client, task_id, 'depart').status_code == 403
    assert op_client.get('/api/dashboard/field-tasks').json['data']['items'] == []


def test_assigned_repeat_and_stale_phase_do_not_advance(app, op_client, monkeypatch):
    task_id = seed(app)
    with app.app_context():
        task = db.session.get(InspectionTask, task_id)
        task.status, task.actual_start = TASK_RUNNING, datetime(2026, 9, 18, 9)
        db.session.commit()
    monkeypatch.setattr('services.task_field_service.local_now', lambda: datetime(2026, 9, 18, 12))
    first = punch(op_client, task_id, 'field_end')
    assert first.status_code == 200
    assert punch(op_client, task_id, 'field_end').json['data']['field_ended_at'] == '2026-09-18 12:00'
    assert punch(op_client, task_id, 'depart').status_code == 409
    with app.app_context():
        assert db.session.get(InspectionTask, task_id).departed_at is None
        assert AuditLog.query.filter_by(action='task:phase').count() == 1


def test_assigned_cannot_rewrite_history(app, op_client):
    task_id = seed(app)
    assert punch(op_client, task_id, 'depart', occurred_at='2026-09-10T08:00').status_code == 403


def test_phase_events_are_atomic_append_only_and_scoped(app, op_client, admin_client, monkeypatch):
    from models import TaskPhaseEvent
    task_id = seed(app)
    with app.app_context():
        task = db.session.get(InspectionTask, task_id)
        task.status, task.actual_start = TASK_RUNNING, datetime(2026, 9, 18, 9)
        db.session.commit()
    monkeypatch.setattr('services.task_field_service.local_now', lambda: datetime(2026, 9, 18, 12))
    assert punch(op_client, task_id, 'field_end').status_code == 200
    assert punch(op_client, task_id, 'field_end').status_code == 200
    assert punch(admin_client, task_id, 'field_end', occurred_at='2026-09-18T11:30', expected_version=1, reason='依据现场记录更正结束时间').status_code == 200
    assert punch(admin_client, task_id, 'field_end', occurred_at='2026-09-19T07:30', expected_version=2, reason='未来时间').status_code == 400
    data = op_client.get(f'/api/task-schedule/{task_id}/phase-history').json['data']
    assert data['total'] == 2 and data['items'][0]['previous_at'] == '2026-09-18T12:00:00'
    assert data['items'][0]['supersedes_id'] == data['items'][1]['id']
    with app.app_context():
        assert TaskPhaseEvent.query.count() == 2
    other = seed(app, assigned=False)
    assert op_client.get(f'/api/task-schedule/{other}/phase-history').status_code == 403


def test_field_permission_does_not_require_scheduler_access(app, op_client):
    from models import UserPermission
    task_id = seed(app)
    with app.app_context():
        user = User.query.filter_by(username='op').one()
        db.session.add(UserPermission(user_id=user.id, permission_code='task:schedule', grant_type='deny'))
        db.session.commit()
    assert op_client.get('/api/task-schedule').status_code == 403
    assert op_client.get('/api/dashboard/field-tasks').status_code == 200
    assert op_client.post(f'/api/task-schedule/{task_id}/execution', json=dict(phase='depart', segment_id=0, expected_version=0, request_key='permission-test')).status_code == 200


def test_future_correction_rolls_back_and_has_no_audit(app, admin_client):
    task_id = seed(app)
    with app.app_context():
        db.session.get(InspectionTask, task_id).status = TASK_RUNNING
        db.session.commit()
    assert punch(admin_client, task_id, 'depart', occurred_at='2099-01-01T08:00', reason='按原始记录补录').status_code == 400
    with app.app_context():
        assert db.session.get(InspectionTask, task_id).departed_at is None
        assert AuditLog.query.filter_by(action='task:phase').count() == 0


def test_customer_boundary_applies_even_to_assigned_user(app, op_client):
    task_id = seed(app)
    with app.app_context():
        task = db.session.get(InspectionTask, task_id)
        customer = task.customer_rel
        customer.engineer_users.clear()
        db.session.commit()
    before = app.config.get('CUSTOMER_SCOPE_ENFORCE')
    app.config['CUSTOMER_SCOPE_ENFORCE'] = True
    try:
        assert punch(op_client, task_id, 'depart').status_code == 403
        assert op_client.get('/api/dashboard/field-tasks').json['data']['items'] == []
    finally:
        app.config['CUSTOMER_SCOPE_ENFORCE'] = before


def test_old_running_task_never_fabricates_departure(app, op_client):
    task_id = seed(app)
    with app.app_context():
        task = db.session.get(InspectionTask, task_id)
        task.status = TASK_RUNNING
        task.actual_start = datetime(2026, 9, 10, 9)
        db.session.commit()
    result = op_client.get('/api/dashboard/field-tasks').json['data']['items'][0]
    assert result['next_action'] == 'field_end'
    assert result['departed_at'] == ''
    assert punch(op_client, task_id, 'depart').status_code == 409


def test_five_phases_in_workbench(app, op_client, monkeypatch):
    from models import ExecutionSegment, ExecutionPhaseEvent
    task_id = seed(app)
    for hour, phase in [(0, 'depart'), (1, 'arrive'), (2, 'start'), (8, 'field_end'), (9, 'return')]:
        monkeypatch.setattr('services.execution_service.utc_now', lambda h=hour: datetime(2026, 9, 18, h))
        row = op_client.get('/api/dashboard/field-tasks').json['data']['items'][0]
        state = row['execution']
        assert state['next_action'] == phase
        response = op_client.post(f'/api/task-schedule/{task_id}/execution', json=dict(phase=phase, segment_id=state['id'], expected_version=state['version'], request_key='full-chain-'+phase))
        assert response.status_code == 200, response.json
    with app.app_context():
        task = db.session.get(InspectionTask, task_id)
        assert task.actual_start == datetime(2026, 9, 18, 10)
        assert task.actual_end is None
        assert ExecutionSegment.query.one().returned_at == datetime(2026, 9, 18, 9)
        assert ExecutionPhaseEvent.query.count() == 5


def test_remote_mode_skips_travel_without_inventing_times(app, op_client):
    task_id = seed(app)
    response = op_client.put(f'/api/task-schedule/{task_id}/work-mode', json={
        'work_mode': 'remote', 'reason': '远程处理设备告警，无出差', 'expected_version': 0})
    assert response.status_code == 200, response.json
    payload = response.json['data']
    assert payload['next_action'] == 'start'
    assert payload['not_applicable_phases'] == ['depart', 'arrive', 'return']
    assert payload['departed_at'] == payload['arrived_at'] == payload['returned_at'] == ''
    assert payload['phase_version'] == 1
    assert '出发' not in payload['missing_phases']
    assert punch(op_client, task_id, 'depart').status_code == 409


def test_stale_version_cannot_advance_current_phase(app, op_client):
    task_id = seed(app)
    url = f'/api/task-schedule/{task_id}/execution'
    body = dict(phase='depart', segment_id=0, expected_version=0, request_key='first-departure')
    first = op_client.post(url, json=body)
    assert first.status_code == 200
    state = first.json['data']
    next_body = dict(phase='arrive', segment_id=state['id'], expected_version=0, request_key='arrival-version')
    assert op_client.post(url, json=next_body).status_code == 409
    assert op_client.post(url, json={**next_body, 'expected_version': 1}).status_code == 200
    assert op_client.post(url, json=body).json['data']['version'] == 2


def test_work_mode_cannot_hide_existing_travel(app, op_client):
    task_id = seed(app)
    with app.app_context():
        db.session.get(InspectionTask, task_id).departed_at = datetime(2026, 9, 18, 8)
        db.session.get(InspectionTask, task_id).phase_version = 1
        db.session.commit()
    response = op_client.put(f'/api/task-schedule/{task_id}/work-mode', json={
        'work_mode': 'resident', 'reason': '驻场', 'expected_version': 1})
    assert response.status_code == 400


def test_mode_migration_idempotent_preserves_historical_effort(monkeypatch):
    import importlib
    import sqlalchemy as sa
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    migration = importlib.import_module('migrations.versions.f4d8a2c6b901_task_work_mode')
    engine = sa.create_engine('sqlite://')
    with engine.begin() as connection:
        connection.exec_driver_sql('CREATE TABLE inspection_tasks (id INTEGER PRIMARY KEY, actual_effort FLOAT)')
        connection.exec_driver_sql('INSERT INTO inspection_tasks VALUES (1, 0.94)')
        monkeypatch.setattr(migration, 'op', Operations(MigrationContext.configure(connection)))
        migration.upgrade()
        migration.upgrade()
        row = connection.exec_driver_sql('SELECT actual_effort, work_mode, phase_version FROM inspection_tasks').one()
        assert tuple(row) == (0.94, 'onsite', 0)
        migration.downgrade()
        assert connection.exec_driver_sql('SELECT actual_effort FROM inspection_tasks').scalar() == 0.94

def test_manage_participants_reuses_inspectors_and_revokes_access(app, admin_client, op_client):
    from models import Inspector
    task_id = seed(app)
    with app.app_context():
        user = User.query.filter_by(username='op').one()
        uid = user.id
        task = db.session.get(InspectionTask, task_id)
        task.assigned_to_user_id = User.query.filter_by(username='admin').one().id
        task.scheduled_start = datetime(2026, 9, 18).date()
        task.scheduled_end = datetime(2026, 9, 18).date()
        db.session.commit()
    url = f'/api/task-schedule/{task_id}'
    assert admin_client.put(url, json={'participant_user_ids': [True]}).status_code == 400
    assert admin_client.put(url, json={'participant_user_ids': [99999]}).status_code == 400
    response = admin_client.put(url, json={'participant_user_ids': [uid, uid]})
    assert response.status_code == 200, response.json
    assert len(op_client.get('/api/dashboard/field-tasks').json['data']['items']) == 1
    with app.app_context():
        inspector = Inspector.query.filter_by(user_id=uid).one()
        assert db.session.get(InspectionTask, task_id).inspector_ids == str(inspector.id)
    assert admin_client.put(url, json={'participant_user_ids': []}).status_code == 200
    assert op_client.get('/api/dashboard/field-tasks').json['data']['items'] == []
