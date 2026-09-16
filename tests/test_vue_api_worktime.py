# -*- coding: utf-8 -*-
"""Vue API：巡检工时分析（/api/reports/worktime）"""
from datetime import datetime

from models import Customer, InspectionTask, User, db
from utils.constants import TASK_DONE, TASK_RUNNING

PERIOD = {'date_from': '2026-08-01', 'date_to': '2026-09-30'}


def _seed_worktime(app):
    """4 个任务：阶段完整 / 缺返程 / 进行中 / 历史无阶段。"""
    with app.app_context():
        customer = Customer(name='工时客户A')
        db.session.add(customer)
        db.session.flush()
        engineer = User.create_with_password(
            username='wt_eng', password='x', role='operator', realname='王工')
        db.session.add(engineer)
        db.session.flush()

        full = InspectionTask(
            title='阶段完整任务', customer_id=customer.id, status=TASK_DONE,
            assigned_to_user_id=engineer.id,
            departed_at=datetime(2026, 8, 24, 7, 30),
            arrived_at=datetime(2026, 8, 24, 8, 30),
            actual_start=datetime(2026, 8, 24, 9, 0),
            field_ended_at=datetime(2026, 8, 24, 16, 30),
            returned_at=datetime(2026, 8, 24, 17, 30),
            actual_effort=1.0)
        partial = InspectionTask(
            title='缺少返程任务', customer_id=customer.id, status=TASK_DONE,
            assigned_to_user_id=engineer.id,
            departed_at=datetime(2026, 9, 1, 8, 0),
            arrived_at=datetime(2026, 9, 1, 8, 15),
            actual_start=datetime(2026, 9, 1, 8, 30),
            field_ended_at=datetime(2026, 9, 1, 11, 30),
            actual_effort=0.5)
        running = InspectionTask(
            title='进行中任务', customer_id=customer.id, status=TASK_RUNNING,
            assigned_to_user_id=engineer.id,
            actual_start=datetime(2026, 8, 31, 9, 0))
        history = InspectionTask(
            title='历史无阶段任务', customer_id=customer.id, status=TASK_DONE,
            assigned_to_user_id=engineer.id,
            actual_start=datetime(2026, 8, 26, 9, 0),
            actual_end=datetime(2026, 8, 26, 18, 0),
            actual_effort=1.0)
        db.session.add_all([full, partial, running, history])
        db.session.commit()
        return {
            'customer_id': customer.id,
            'engineer_id': engineer.id,
            'full': full.id,
            'partial': partial.id,
            'running': running.id,
            'history': history.id,
        }


def _worktime(client, **params):
    query = dict(PERIOD)
    query.update(params)
    response = client.get('/api/reports/worktime', query_string=query)
    assert response.status_code == 200, response.get_json()
    return response.get_json()['data']


def test_worktime_aggregates_segments_flags_and_totals(admin_client, app, monkeypatch):
    ids = _seed_worktime(app)
    monkeypatch.setattr(
        'services.task_schedule_service.local_now',
        lambda: datetime(2026, 8, 31, 12, 0))

    data = _worktime(admin_client)
    assert data['range'] == PERIOD
    assert data['totals']['task_count'] == 4
    assert data['totals']['person_days'] == 3.0
    assert data['totals']['total_text'] == '25小时30分钟'
    assert data['totals']['missing_phase_count'] == 3
    assert data['totals']['running_count'] == 1
    assert data['truncated'] is False

    by_id = {row['id']: row for row in data['tasks']}
    full = by_id[ids['full']]
    assert full['total_text'] == '10小时'
    assert full['travel_out_seconds'] == 3600
    assert full['wait_seconds'] == 1800
    assert full['work_seconds'] == 27000
    assert full['travel_back_seconds'] == 3600
    assert full['person_days'] == 1.0
    assert full['missing_phases'] == []
    assert full['historical_estimate'] is False
    assert full['engineer_name'] == '王工'
    assert full['customer_name'] == '工时客户A'

    running = by_id[ids['running']]
    assert running['is_running'] is True
    assert running['total_seconds'] == 3 * 3600
    assert running['missing_phases'] == ['出发', '到达现场', '现场结束', '返程结束']

    history = by_id[ids['history']]
    assert history['historical_estimate'] is True
    assert history['total_text'] == '9小时'

    # 客户汇总 + 按实际开始归属的月度分布
    assert len(data['by_customer']) == 1
    assert data['by_customer'][0]['customer_id'] == ids['customer_id']
    assert data['by_customer'][0]['task_count'] == 4
    assert data['by_customer'][0]['person_days'] == 3.0
    months = {row['month']: row for row in data['by_month']}
    assert set(months) == {'2026-08', '2026-09'}
    assert months['2026-08']['task_count'] == 3
    assert months['2026-09']['task_count'] == 1


def test_worktime_filters_and_running_toggle(admin_client, app, monkeypatch):
    ids = _seed_worktime(app)
    monkeypatch.setattr(
        'services.task_schedule_service.local_now',
        lambda: datetime(2026, 8, 31, 12, 0))

    without_running = _worktime(admin_client, include_running='0')
    assert without_running['totals']['task_count'] == 3
    assert without_running['totals']['person_days'] == 2.5
    assert without_running['totals']['running_count'] == 0

    by_engineer = _worktime(admin_client, engineer_id=ids['engineer_id'])
    assert by_engineer['totals']['task_count'] == 4

    done_only = _worktime(admin_client, status=TASK_DONE)
    assert done_only['totals']['task_count'] == 3
    assert all(row['status'] == TASK_DONE for row in done_only['tasks'])

    other_customer = _worktime(admin_client, customer_id=ids['customer_id'] + 999)
    assert other_customer['totals']['task_count'] == 0


def test_worktime_attribution_uses_actual_start(admin_client, app, monkeypatch):
    """区间按“出发/实施开始”归属：出发早于区间起点时不纳入本期。"""
    ids = _seed_worktime(app)
    monkeypatch.setattr(
        'services.task_schedule_service.local_now',
        lambda: datetime(2026, 8, 31, 12, 0))

    data = _worktime(admin_client, date_from='2026-08-25', date_to='2026-09-30')
    ids_in_range = {row['id'] for row in data['tasks']}
    assert ids['full'] not in ids_in_range  # 8/24 出发，早于区间
    assert ids['history'] in ids_in_range   # 8/26 实施开始
    assert data['by_month'][0]['month'] == '2026-08'


def test_worktime_export_has_two_sheets_and_audit(admin_client, app, monkeypatch):
    import base64
    import io

    from openpyxl import load_workbook

    from models import AuditLog

    _seed_worktime(app)
    monkeypatch.setattr(
        'services.task_schedule_service.local_now',
        lambda: datetime(2026, 8, 31, 12, 0))

    response = admin_client.post('/api/reports/worktime/export', json=PERIOD)
    assert response.status_code == 200, response.get_json()
    data = response.get_json()['data']
    assert data['filename'].startswith('巡检工时分析_2026-08-01_2026-09-30')
    assert data['count'] == 4
    assert data['truncated'] is False

    workbook = load_workbook(io.BytesIO(base64.b64decode(data['content'])))
    assert workbook.sheetnames == ['客户汇总', '任务明细']

    summary = list(workbook['客户汇总'].iter_rows(values_only=True))
    assert summary[0] == (
        '客户', '任务数', '去程耗时', '等待耗时', '现场耗时', '返程耗时', '总跨度', '人天')
    assert summary[1][:2] == ('工时客户A', 4)
    assert summary[1][6] == '25小时30分钟'
    assert summary[1][7] == 3.0

    detail = list(workbook['任务明细'].iter_rows(values_only=True))
    assert detail[0][:4] == ('任务', '客户', '工程师', '状态')
    full_row = next(row for row in detail[1:] if row[0] == '阶段完整任务')
    assert full_row[5] == '2026-08-24 07:30'
    assert full_row[10] == '1小时'
    assert full_row[15] == 1.0
    history_row = next(row for row in detail[1:] if row[0] == '历史无阶段任务')
    assert history_row[18] == '是'

    with app.app_context():
        audit = AuditLog.query.filter_by(action='worktime:export').one()
        assert '客户汇总' in audit.detail
        assert '2026-08-01' in audit.detail

    invalid = admin_client.post(
        '/api/reports/worktime/export', json={'date_from': '2026-09-30', 'date_to': '2026-08-01'})
    assert invalid.status_code == 400
    assert '不能晚于' in invalid.get_json()['message']


def test_sidebar_exposes_worktime_for_report_permission(admin_client, viewer_client):
    for client in (admin_client, viewer_client):
        groups = client.get('/api/auth/sidebar-groups').get_json()['data']
        urls = [child['url'] for group in groups for child in group.get('children', [])]
        assert '/worktime' in urls


def test_worktime_validation_and_scope(admin_client, viewer_client, client, app):
    _seed_worktime(app)

    invalid = admin_client.get(
        '/api/reports/worktime', query_string={'date_from': 'not-a-date'})
    assert invalid.status_code == 400
    assert '格式' in invalid.get_json()['message']

    reversed_range = admin_client.get('/api/reports/worktime', query_string={
        'date_from': '2026-09-30', 'date_to': '2026-08-01'})
    assert reversed_range.status_code == 400
    assert '不能晚于' in reversed_range.get_json()['message']

    # 未登录 401；受限角色沿用任务/客户范围（viewer 无本人任务 → 空集）。
    assert client.get('/api/reports/worktime').status_code == 401
    viewer = _worktime(viewer_client)
    assert viewer['totals']['task_count'] == 0
    assert viewer['by_customer'] == []
    assert viewer['by_month'][0]['task_count'] == 0
