from datetime import date

import pytest

from models import Customer, InspectionTask, db
from utils.constants import TASK_PENDING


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
