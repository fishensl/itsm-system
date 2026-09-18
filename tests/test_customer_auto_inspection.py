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
