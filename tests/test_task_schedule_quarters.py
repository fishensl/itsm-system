from datetime import date, timedelta

import pytest

from models import Customer, InspectionTask, Inspector, User, db
from utils.constants import TASK_PENDING, TASK_SCHEDULED


@pytest.fixture()
def quarter_tasks(app, monkeypatch):
    monkeypatch.setattr('blueprints.task_schedule._period_today', lambda: date(2026, 10, 8))
    with app.app_context():
        customers = [Customer(name='季度客户A'), Customer(name='季度客户B')]
        db.session.add_all(customers)
        db.session.flush()
        for customer in customers:
            for year, month, day in [(2025, 10, 1), (2026, 1, 1), (2026, 3, 31), (2026, 4, 1),
                                     (2026, 6, 30), (2026, 7, 1), (2026, 9, 30), (2026, 10, 1),
                                     (2026, 12, 31), (2027, 1, 1)]:
                db.session.add(InspectionTask(customer_id=customer.id, title=f'巡检 {year}-{month}-{day}',
                                             status=TASK_PENDING, planned_start=date(year, month, day)))
        db.session.commit()
        return customers[0].id


@pytest.mark.parametrize('quarter,months', [(1, (1, 3)), (2, (4, 6)), (3, (7, 9)), (4, (10, 12))])
def test_explicit_quarter_keeps_customer_search_and_view(admin_client, quarter_tasks, quarter, months):
    data = admin_client.get('/api/task-schedule', query_string={
        'period': f'quarter_{quarter}', 'view': 'engineer', 'customer_id': quarter_tasks, 'q': '巡检 2026',
    }).get_json()['data']
    assert data['kpi']['total'] == 2
    assert {int(t['planned_start'][5:7]) for t in data['tasks']} == set(months)
    assert len(data['engineer_groups']['__unassigned__']) == 2


def test_default_quarter_and_explicit_all_are_distinct(admin_client, quarter_tasks):
    default = admin_client.get('/api/task-schedule').get_json()['data']
    assert default['kpi']['total'] == 4
    assert {t['planned_start'] for t in default['tasks']} == {'2026-10-01', '2026-12-31'}
    all_data = admin_client.get('/api/task-schedule?period=').get_json()['data']
    assert all_data['kpi']['total'] == 20


def test_manual_dates_override_quarter(admin_client, quarter_tasks):
    data = admin_client.get('/api/task-schedule', query_string={
        'period': 'quarter_4', 'start_from': '2026-03-31', 'start_to': '2026-04-01',
    }).get_json()['data']
    assert {t['planned_start'] for t in data['tasks']} == {'2026-03-31', '2026-04-01'}


@pytest.mark.parametrize('start,end', [('2025-01-01', '2025-12-31'),
                                     ('2024-02-01', '2024-02-29'),
                                     ('2025-07-01', '2025-09-30')])
def test_selected_year_month_quarter_reuse_explicit_bounds(admin_client, app, start, end):
    lower, upper = date.fromisoformat(start), date.fromisoformat(end)
    with app.app_context():
        customer = Customer(name='年月季度选择客户')
        db.session.add(customer)
        db.session.flush()
        customer_id = customer.id
        for day in (lower - timedelta(days=1), lower, upper, upper + timedelta(days=1)):
            db.session.add(InspectionTask(customer_id=customer_id, title='范围巡检',
                                         status=TASK_PENDING, planned_start=day))
        db.session.add(InspectionTask(customer_id=customer_id, title='其他任务',
                                     status=TASK_PENDING, planned_start=lower))
        db.session.commit()
    result = admin_client.get('/api/task-schedule', query_string={
        'period': '', 'start_from': start, 'start_to': end, 'customer_id': customer_id,
        'q': '范围巡检', 'status': TASK_PENDING, 'view': 'engineer',
    }).get_json()['data']
    assert result['kpi']['total'] == result['kpi']['pending'] == 2
    assert {t['planned_start'] for t in result['tasks']} == {start, end}


@pytest.mark.parametrize('view', ['engineer', 'status'])
@pytest.mark.parametrize('period_args', [
    {}, {'period': 'this_month'}, {'period': 'quarter_4'}, {'period': 'this_year'},
    {'period': '', 'start_from': '2026-10-01', 'start_to': '2026-12-31'}, {'period': ''},
])
def test_scheduled_tasks_without_contract_dates_keep_customer_and_period(
        admin_client, app, monkeypatch, view, period_args):
    monkeypatch.setattr('blueprints.task_schedule._period_today', lambda: date(2026, 10, 8))
    with app.app_context():
        customer = Customer(name='验收客户')
        engineer = User.query.filter_by(username='op').one()
        db.session.add(customer)
        db.session.add(Inspector(user_id=engineer.id, is_active=True))
        db.session.flush()
        customer_id, engineer_id = customer.id, engineer.id
        for title in ['防火墙升级重启', '2026年第三季度漏扫']:
            db.session.add(InspectionTask(
                title=title, customer_id=customer_id, assigned_to_user_id=engineer_id,
                status=TASK_SCHEDULED, scheduled_start=date(2026, 10, 8),
                scheduled_end=date(2026, 10, 10)))
        db.session.commit()
    data = admin_client.get('/api/task-schedule', query_string={
        **period_args, 'view': view, 'customer_id': customer_id,
    }).get_json()['data']
    assert data['kpi']['total'] == data['kpi']['scheduled'] == 2
    for task in data['tasks']:
        assert task['customer_id'] == customer_id
        assert task['customer_name'] == '验收客户'
        assert task['planned_start'] == task['planned_end'] == ''
    groups = data['engineer_groups'] if view == 'engineer' else data['status_groups']
    assert len(groups[str(engineer_id) if view == 'engineer' else TASK_SCHEDULED]) == 2


@pytest.mark.parametrize('start,end,expected', [
    ('2026-10-01', '2026-12-31', {'任务期限优先', '跨季度', '合同回退', '仅期限结束', '跨年', '仅合同结束'}),
    ('2026-09-15', '2026-09-15', {'期限在九月'}),
    ('2027-01-01', '2027-03-31', {'跨年'}),
])
def test_period_overlap_uses_one_date_family_and_excludes_unknown_dates(
        admin_client, app, start, end, expected):
    with app.app_context():
        customer = Customer(name='期间边界客户')
        db.session.add(customer)
        db.session.flush()
        rows = [
            ('任务期限优先', '2026-07-01', '2026-09-30', '2026-10-08', '2026-10-10'),
            ('期限在九月', '2026-10-01', '2026-12-31', '2026-09-01', '2026-09-30'),
            ('跨季度', None, None, '2026-09-30', '2026-10-02'),
            ('合同回退', '2026-09-30', '2026-12-31', None, None),
            ('仅期限结束', '2026-01-01', '2026-12-31', None, '2026-10-10'),
            ('跨年', None, None, '2026-12-31', '2027-01-02'),
            ('仅合同结束', None, '2026-10-31', None, None),
            ('日期全空', None, None, None, None),
        ]
        for title, *dates in rows:
            fields = dict(zip(('planned_start', 'planned_end', 'scheduled_start', 'scheduled_end'),
                              (date.fromisoformat(d) if d else None for d in dates)))
            db.session.add(InspectionTask(title=title, customer_id=customer.id,
                                         status=TASK_PENDING, **fields))
        db.session.commit()
    data = admin_client.get('/api/task-schedule', query_string={
        'period': '', 'start_from': start, 'start_to': end,
    }).get_json()['data']
    assert {task['title'] for task in data['tasks']} == expected
    assert data['kpi']['total'] == len(expected)
    all_data = admin_client.get('/api/task-schedule?period=').get_json()['data']
    assert all_data['kpi']['total'] == len(rows)
