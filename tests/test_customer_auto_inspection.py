from datetime import date, timedelta

import pytest

from models import db, Customer, Contract, InspectionTask, InspectionTaskTemplate, User
from utils.customer_task_generator import generate_for_customer, generate_for_all_customers
from utils.auto_task_generator import generate_contract_tasks


@pytest.fixture()
def customer(app):
    with app.app_context():
        c = Customer(name='自动巡检控制客户', inspection_frequency='每季度')
        db.session.add(c)
        db.session.commit()
        yield c.id


def test_switch_preserves_tasks_frequency_and_other_fields(app, admin_client, customer):
    with app.app_context():
        assert generate_for_customer(customer) == 4
        ids = [t.id for t in InspectionTask.query.all()]
    response = admin_client.put(f'/api/customers/{customer}/auto-inspection', json={'enabled': False})
    assert response.status_code == 200
    with app.app_context():
        c = db.session.get(Customer, customer)
        assert c.auto_inspection_tasks is False
        assert c.inspection_frequency == '每季度'
        assert c.name == '自动巡检控制客户'
        assert generate_for_all_customers() == 0
        assert generate_for_customer(customer) == 0
        assert [t.id for t in InspectionTask.query.all()] == ids
    assert admin_client.put(f'/api/customers/{customer}/auto-inspection', json={'enabled': True}).status_code == 200
    with app.app_context():
        assert generate_for_customer(customer) == 0
    detail = admin_client.get(f'/api/customers/{customer}').get_json()['data']
    assert detail['auto_inspection_tasks'] is True


@pytest.mark.parametrize('payload', [{}, {'enabled': 'false'}, {'enabled': 0}, []])
def test_switch_rejects_non_boolean(admin_client, customer, payload):
    assert admin_client.put(f'/api/customers/{customer}/auto-inspection', json=payload).status_code == 400


def test_switch_requires_edit_permission(viewer_client, customer):
    assert viewer_client.put(f'/api/customers/{customer}/auto-inspection', json={'enabled': False}).status_code == 403


def test_switch_requires_customer_scope(app, op_client, customer):
    with app.app_context():
        op = User.query.filter_by(username='op').one()
        op.customers = []
        db.session.commit()
    assert op_client.put(f'/api/customers/{customer}/auto-inspection', json={'enabled': False}).status_code == 403


@pytest.mark.parametrize('gate', ['disabled', 'customer_expired', 'contract_expired'])
def test_contract_generator_obeys_customer_and_expiry(app, customer, gate):
    with app.app_context():
        today = date.today()
        c = db.session.get(Customer, customer)
        template = InspectionTaskTemplate(name='自动巡检测试模板')
        db.session.add(template)
        db.session.flush()
        contract = Contract(title='自动任务合同', customer_id=c.id, task_template_id=template.id,
                            auto_generate_tasks=True, inspection_frequency='每月',
                            start_date=today - timedelta(days=60), end_date=today + timedelta(days=30))
        if gate == 'disabled':
            c.auto_inspection_tasks = False
        elif gate == 'customer_expired':
            c.contract_end_date = today - timedelta(days=1)
        else:
            contract.end_date = today - timedelta(days=1)
        db.session.add(contract)
        db.session.commit()
        assert generate_contract_tasks(dry_run=True) == []
        assert generate_contract_tasks() == []
        assert InspectionTask.query.count() == 0
        c.auto_inspection_tasks = True
        c.contract_end_date = None
        contract.end_date = today + timedelta(days=30)
        db.session.commit()
        assert generate_contract_tasks()
        assert generate_contract_tasks() == []


def test_customer_generator_disabled_before_first_run(app, customer):
    with app.app_context():
        c = db.session.get(Customer, customer)
        c.auto_inspection_tasks = False
        db.session.commit()
        assert generate_for_customer(customer) == 0
        assert generate_for_all_customers() == 0
        assert InspectionTask.query.count() == 0


def test_customer_generator_reuses_completed_cross_source_period_after_dates_changed(app, customer):
    """A completed imported task remains the period identity after scheduling corrections."""
    with app.app_context():
        c = db.session.get(Customer, customer)
        c.inspection_frequency = '每季度'
        c.auto_inspection_tasks = True
        db.session.add(InspectionTask(
            title=f'{c.name}2026年第三季度巡检', task_type='计划', status='已完成',
            customer_id=c.id, planned_start=date(2026, 8, 24), planned_end=date(2026, 8, 28),
            source='Excel导入', template_category='巡检', created_at=date(2026, 6, 1),
        ))
        db.session.commit()
        assert generate_for_customer(customer, today=date(2026, 9, 20)) == 3
        quarter = InspectionTask.query.filter(InspectionTask.title.like('%第三季度巡检')).all()
        assert len(quarter) == 1


def test_customer_generator_repeated_run(app, customer):
    """Repeated generation reserves each period once."""
    with app.app_context():
        c = db.session.get(Customer, customer)
        c.inspection_frequency = '每季度'
        c.auto_inspection_tasks = True
        db.session.commit()
        assert generate_for_customer(customer, today=date(2026, 9, 20)) == 4
        assert generate_for_customer(customer, today=date(2026, 9, 20)) == 0


def test_switch_requires_csrf(app, admin_client, customer):
    previous = app.config['WTF_CSRF_ENABLED']
    app.config['WTF_CSRF_ENABLED'] = True
    try:
        assert admin_client.put(f'/api/customers/{customer}/auto-inspection',
                                json={'enabled': False}).status_code == 400
    finally:
        app.config['WTF_CSRF_ENABLED'] = previous


def test_migration_preserves_customers_and_is_repeatable(monkeypatch):
    import importlib
    import sqlalchemy as sa
    from alembic.migration import MigrationContext
    from alembic.operations import Operations

    migration = importlib.import_module('migrations.versions.f1c7a3e54906_customer_auto_inspection')
    with sa.create_engine('sqlite://').begin() as connection:
        connection.exec_driver_sql('CREATE TABLE customers (id INTEGER PRIMARY KEY, name TEXT)')
        connection.exec_driver_sql("INSERT INTO customers VALUES (1, 'existing')")
        monkeypatch.setattr(migration, 'op', Operations(MigrationContext.configure(connection)))
        migration.upgrade()
        migration.upgrade()
        assert connection.exec_driver_sql('SELECT name, auto_inspection_tasks FROM customers').one() == ('existing', 1)
        migration.downgrade()
        migration.downgrade()
        assert connection.exec_driver_sql('SELECT name FROM customers').scalar() == 'existing'


def test_customer_generator_real_pg_concurrency(app, customer):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    with app.app_context():
        assert db.engine.dialect.name == 'postgresql'
    barrier = Barrier(2)
    def run():
        with app.app_context():
            barrier.wait(timeout=10)
            return generate_for_customer(customer, today=date(2026, 9, 20))
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: run(), range(2)))
    assert sorted(results) == [0, 4]
    with app.app_context():
        assert InspectionTask.query.count() == 4
        assert len({t.auto_generation_key for t in InspectionTask.query.all()}) == 4


def test_generated_identity_survives_title_date_changes_and_cancel(app, customer):
    from utils.constants import TASK_CANCELLED
    with app.app_context():
        assert generate_for_customer(customer, today=date(2026, 9, 20)) == 4
        t = InspectionTask.query.filter_by(planned_start=date(2026, 7, 1)).one()
        t.title = '现场调整后的标题'
        t.planned_start = date(2026, 8, 24)
        t.status = TASK_CANCELLED
        db.session.commit()
        assert generate_for_customer(customer, today=date(2026, 9, 20)) == 0


@pytest.mark.parametrize('title_suffix,task_type,contract', [
    ('2026年第3季度巡检返场', '计划', False),
    ('2026年第3季度巡检', '突发', False),
    ('2026年第3季度巡检', '计划', True),
])
def test_customer_generator_keeps_separate_work(app, customer, title_suffix, task_type, contract):
    with app.app_context():
        c = db.session.get(Customer, customer)
        related = None
        if contract:
            related = Contract(title='独立专项服务', customer_id=customer)
            db.session.add(related)
            db.session.flush()
        db.session.add(InspectionTask(title=c.name + title_suffix, customer_id=customer,
            task_type=task_type, template_category='巡检', source='手动',
            contract_id=related.id if related else None, planned_start=date(2026, 7, 1)))
        db.session.commit()
        assert generate_for_customer(customer, today=date(2026, 9, 20)) == 4


def test_generation_key_migration_is_repeatable(monkeypatch):
    import importlib
    import sqlalchemy as sa
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    migration = importlib.import_module('migrations.versions.a2d8b4f65017_task_generation_identity')
    with sa.create_engine('sqlite://').begin() as conn:
        conn.exec_driver_sql('CREATE TABLE inspection_tasks (id INTEGER PRIMARY KEY, title TEXT)')
        conn.exec_driver_sql("INSERT INTO inspection_tasks VALUES (1, 'existing')")
        monkeypatch.setattr(migration, 'op', Operations(MigrationContext.configure(conn)))
        migration.upgrade(); migration.upgrade()
        assert conn.exec_driver_sql('SELECT title,auto_generation_key FROM inspection_tasks').one() == ('existing', None)
        migration.downgrade(); migration.downgrade()
        assert conn.exec_driver_sql('SELECT title FROM inspection_tasks').scalar() == 'existing'

def test_contract_generation_real_pg_concurrency(app, customer):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    with app.app_context():
        template = InspectionTaskTemplate(name='并发合同模板')
        db.session.add(template)
        db.session.flush()
        today = date.today()
        c = Contract(title='同合同并发', customer_id=customer, task_template_id=template.id,
                     auto_generate_tasks=True, inspection_frequency='每月',
                     start_date=today-timedelta(days=60), end_date=today+timedelta(days=30))
        db.session.add(c); db.session.commit()
        cid = c.id
    barrier = Barrier(2)
    def run():
        with app.app_context():
            barrier.wait(timeout=10)
            return len(generate_contract_tasks(contract_id=cid))
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: run(), range(2)))
    assert 0 in results and sum(results) > 0
    with app.app_context():
        assert InspectionTask.query.count() == sum(results)
        tasks = InspectionTask.query.all()
        assert len({t.auto_generation_key for t in tasks}) == len(tasks)


def test_generation_identity_has_database_uniqueness(app, customer):
    from sqlalchemy.exc import IntegrityError
    with app.app_context():
        generate_for_customer(customer, today=date(2026,9,20))
        key = InspectionTask.query.first().auto_generation_key
        db.session.add(InspectionTask(customer_id=customer,title='并发重复',auto_generation_key=key))
        with pytest.raises(IntegrityError):
            db.session.commit()
        db.session.rollback()
