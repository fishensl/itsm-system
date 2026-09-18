from copy import deepcopy
from models import DeviceCommandProfile, AuditLog


BASE = dict(name='测试命令单', vendor='测试厂商', model='TEST-MODEL', firmware='TEST-FW',
            manual_source='测试手册第1章', validation_note='仅用于单元测试，非真实设备认证',
            baud_rate=9600, encoding='utf-8', commands=[dict(category='config',
                label='运行配置', command='show running-config', subtype='running')])
URL = '/api/inspections/command-profiles'


def test_profile_publication_and_immutable_revision(app, admin_client, op_client):
    response = admin_client.post(URL, json=BASE)
    assert response.status_code == 200, response.json
    original = response.json['data']['id']
    assert op_client.get(URL).json['data']['items'] == []
    assert admin_client.post(f'{URL}/{original}/publish').status_code == 200
    assert op_client.get(URL).json['data']['items'][0]['commands'] == BASE['commands']
    changed = dict(BASE, parent_id=original, firmware='TEST-FW2')
    successor = admin_client.post(URL, json=changed).json['data']['id']
    assert successor != original
    assert admin_client.post(f'{URL}/{original}/disable').status_code == 200
    assert admin_client.post(f'{URL}/{original}/publish').status_code == 409
    assert op_client.get(URL).json['data']['items'] == []
    with app.app_context():
        assert DeviceCommandProfile.query.get(original).firmware == 'TEST-FW'
        assert DeviceCommandProfile.query.get(successor).parent_id == original
        assert AuditLog.query.filter_by(action='command-profile:publish').count() == 1


def test_profile_permission_and_command_validation(app, admin_client, op_client):
    assert op_client.post(URL, json=BASE).status_code == 403
    for command in ['configure terminal', 'show tech-support', 'display version; reboot',
                    'show version\nreload', 'show run | redirect flash:test']:
        data = deepcopy(BASE)
        data['commands'][0]['command'] = command
        assert admin_client.post(URL, json=data).status_code == 400
    data = deepcopy(BASE)
    data['commands'][0]['subtype'] = ''
    assert admin_client.post(URL, json=data).status_code == 400
    assert admin_client.post(URL, json=dict(BASE, validation_note='')).status_code == 400
    with app.app_context():
        assert DeviceCommandProfile.query.count() == 0


def test_command_profile_migration_idempotent(monkeypatch):
    import importlib
    import sqlalchemy as sa
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    migration = importlib.import_module('migrations.versions.d9a5e1c32784_command_profiles')
    with sa.create_engine('sqlite://').begin() as connection:
        connection.exec_driver_sql('CREATE TABLE users (id INTEGER PRIMARY KEY)')
        monkeypatch.setattr(migration, 'op', Operations(MigrationContext.configure(connection)))
        migration.upgrade()
        migration.upgrade()
        assert 'device_command_profiles' in sa.inspect(connection).get_table_names()
        migration.downgrade()
        migration.downgrade()
