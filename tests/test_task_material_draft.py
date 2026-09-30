import io
from datetime import datetime
from models import db, Customer, User, InspectionTask, TaskMaterialDraft, SubmissionVersion, Inspection
from utils.constants import TASK_RUNNING, TASK_REVIEWING


def seed(app):
    with app.app_context():
        user = User.query.filter_by(username='op').one()
        customer = Customer(name='草稿客户')
        customer.engineer_users.append(user)
        db.session.add(customer)
        db.session.flush()
        task = InspectionTask(title='草稿巡检', customer_id=customer.id, assigned_to_user_id=user.id,
                              status=TASK_RUNNING, actual_start=datetime(2026, 9, 10, 9))
        db.session.add(task)
        db.session.commit()
        return task.id, User.query.filter_by(username='admin').one().id


def docx():
    from docx import Document
    stream = io.BytesIO()
    Document().save(stream)
    stream.seek(0)
    return stream, '现场报告.docx'


def test_nested_config_zip_draft_keeps_original_archive(app, op_client, tmp_path, monkeypatch):
    import zipfile
    task_id, _ = seed(app)
    monkeypatch.chdir(tmp_path)
    inner = io.BytesIO()
    with zipfile.ZipFile(inner, 'w') as z:
        z.writestr('交换机.cfg', 'hostname core')
    outer = io.BytesIO()
    with zipfile.ZipFile(outer, 'w') as z:
        z.writestr('设备配置.zip', inner.getvalue())
    data = outer.getvalue()
    response = op_client.post(f'/api/inspections/task/{task_id}/report', data={
        'mode': 'draft', 'config_zip': (io.BytesIO(data), '客户配置.zip')})
    assert response.status_code == 200, response.json
    saved = list((tmp_path / 'static' / 'uploads').rglob('客户配置.zip'))
    assert len(saved) == 1 and saved[0].read_bytes() == data
    assert not list(tmp_path.rglob('交换机.cfg'))


def test_opaque_config_archive_survives_draft_submission_and_supplement(app, op_client, tmp_path, monkeypatch):
    from pathlib import Path
    from models import SubmissionAsset, SystemSetting
    from tests.test_stored_config_archive import packed

    task_id, reviewer_id = seed(app)
    monkeypatch.chdir(tmp_path)
    url = f'/api/inspections/task/{task_id}/report'
    data = packed([('原厂备份.bin', b'\x00\xff'), ('说明.xls', b'vendor document'),
                   ('重复日志.log', b'A' * (2 * 1024 * 1024))])
    for _ in range(5):
        data = packed([('内层配置.zip', data)])
    created = op_client.post(url, data={'mode': 'draft', 'config_zip': (io.BytesIO(data), '现场配置.zip')})
    assert created.status_code == 200, created.json
    version = created.json['data']['draft']['version']
    submitted = op_client.post(url, data={'mode': 'submit', 'use_draft': '1', 'draft_version': str(version),
        'report_skip_reason': '现场纸质签字留档', 'reviewer_id': str(reviewer_id)})
    assert submitted.status_code == 200, submitted.json
    supplement = packed([('全量配置.bak', b'\x00 vendor backup')])
    response = op_client.post(url, data={'mode': 'supplement', 'config_zip': (io.BytesIO(supplement), '补充配置.zip')})
    assert response.status_code == 200, response.json
    with app.app_context():
        assets = SubmissionAsset.query.filter_by(asset_type='config_zip').order_by(SubmissionAsset.id).all()
        assert len(assets) == 2
        for asset, original in zip(assets, (data, supplement)):
            assert Path('static', asset.file_path).read_bytes() == original
        download_url = f'/api/inspections/assets/{assets[0].id}/download'
        direct_url = '/static/' + assets[0].file_path
        assert db.session.get(InspectionTask, task_id).status == TASK_REVIEWING
        db.session.merge(SystemSetting(key='trusted_networks', value='10.0.0.0/8'))
        db.session.commit()
    # Original archive remains a controlled attachment, never a static web file.
    assert op_client.get(direct_url).status_code == 404
    external = op_client.get(download_url, headers={'X-Real-IP': '8.8.8.8'})
    assert external.status_code == 403 and 'MFA' in external.json['message']
    assert not list(tmp_path.rglob('原厂备份.bin'))
    assert not list(tmp_path.rglob('全量配置.bak'))


def test_configuration_policy_cannot_be_enabled_by_report_form_field(app, op_client, tmp_path, monkeypatch):
    from tests.test_stored_config_archive import packed
    task_id, _ = seed(app)
    monkeypatch.chdir(tmp_path)
    response = op_client.post(f'/api/inspections/task/{task_id}/report', data={
        'mode': 'draft', 'storage_only_zip': '1',
        'report_file': (io.BytesIO(packed([('device.bin', b'\x00 binary')])), 'report.zip')})
    assert response.status_code == 400 and '巡检报告' in response.json['message']
    assert not list(tmp_path.rglob('report.zip'))


def test_contributor_adoption_is_versioned_scoped_and_does_not_submit(app, op_client, viewer_client, tmp_path, monkeypatch):
    from models import Inspector, UserPermission, AuditLog
    task_id, _ = seed(app)
    monkeypatch.chdir(tmp_path)
    with app.app_context():
        contributor = User.query.filter_by(username='viewer').one()
        contributor_id = contributor.id
        db.session.add(UserPermission(user_id=contributor.id, permission_code='inspection:edit', grant_type='grant'))
        inspector = Inspector(user_id=contributor.id)
        db.session.add(inspector)
        db.session.flush()
        task = db.session.get(InspectionTask, task_id)
        task.inspector_ids = str(inspector.id)
        task.customer_rel.engineer_users.append(contributor)
        db.session.commit()
    url = f'/api/inspections/task/{task_id}'
    created = viewer_client.post(url + '/report', data={'mode': 'draft',
        'config_text_name_0': '成员配置', 'config_text_content_0': 'hostname confidential'})
    assert created.status_code == 200, created.json
    assert viewer_client.post(url + '/report', data={'mode': 'submit'}).status_code == 403
    assert viewer_client.post(url + '/report', data={'mode': 'supplement'}).status_code == 403
    assert viewer_client.get(url + '/material-contributions').status_code == 403
    listing = op_client.get(url + '/material-contributions')
    assert listing.status_code == 200, listing.json
    assert 'confidential' not in listing.get_data(as_text=True)
    source = listing.json['data'][0]
    args = dict(source_user_id=contributor_id, source_version=source['version'],
                file_id=source['files'][0]['id'], expected_version=0)
    assert op_client.post(url + '/material-contributions', json={**args, 'source_version': 0}).status_code == 409
    adopted = op_client.post(url + '/material-contributions', json=args)
    assert adopted.status_code == 200, adopted.json
    assert adopted.json['data']['files'][0]['name'] == '成员配置'
    assert op_client.post(url + '/material-contributions', json=args).status_code == 409
    assert op_client.post(url + '/material-contributions', json={**args, 'expected_version': 1}).status_code == 409
    removed = viewer_client.delete(url + '/material-draft/files/' + args['file_id'], json={'expected_version': 1})
    assert removed.status_code == 200
    assert len(op_client.get(url + '/material-draft').json['data']['files']) == 1
    with app.app_context():
        assert SubmissionVersion.query.count() == 0
        assert AuditLog.query.filter_by(action='task:material-adopt').count() == 1
        assert db.session.get(InspectionTask, task_id).actual_end is None
        db.session.get(InspectionTask, task_id).inspector_ids = ''
        db.session.commit()
    assert viewer_client.get(url + '/material-draft').status_code == 403
    assert op_client.get(url + '/material-contributions').json['data'] == []
    # Adoption is an independent frozen reference, and failed submission keeps it.
    failed = op_client.post(url + '/report', data={'mode': 'submit', 'use_draft': '1',
        'draft_version': '1', 'report_skip_reason': '纸质归档', 'reviewer_id': '999999'})
    assert failed.status_code == 400
    assert op_client.get(url + '/material-draft').json['data']['version'] == 1
    with app.app_context():
        reviewer_id = User.query.filter_by(username='admin').one().id
    submitted = op_client.post(url + '/report', data={'mode': 'submit', 'use_draft': '1',
        'draft_version': '1', 'report_skip_reason': '纸质归档', 'reviewer_id': str(reviewer_id)})
    assert submitted.status_code == 200, submitted.json
    with app.app_context():
        from utils.json_fields import parse_json
        snapshot = parse_json(SubmissionVersion.query.one().content_json, {})
        assert snapshot['material_sources'][0]['user_id'] == contributor_id
        assert snapshot['material_sources'][0]['name'] == '成员配置'


def test_remove_file_only_unlinks_versioned_draft_reference(app, op_client, viewer_client, tmp_path, monkeypatch):
    from pathlib import Path
    from services.task_material_service import _payload
    task_id, _ = seed(app)
    monkeypatch.chdir(tmp_path)
    url = f'/api/inspections/task/{task_id}'
    response = op_client.post(url + '/report', data={'mode': 'draft', 'report_file': docx(),
        'conclusion': '保留结论', 'config_text_name_0': '配置甲', 'config_text_content_0': 'hostname A',
        'config_text_name_1': '配置乙', 'config_text_content_1': 'hostname B'})
    assert response.status_code == 200, response.json
    draft = response.json['data']['draft']
    assert len({file['id'] for file in draft['files']}) == 3
    with app.app_context():
        path = _payload(TaskMaterialDraft.query.one())['report_path']
        stored = Path('static') / path
        assert stored.is_file()
        # An existing immutable submission may reference the same physical file.
        db.session.add(SubmissionVersion(entity_type='inspection', entity_id=task_id,
                                         version_no=1, report_file=path))
        db.session.commit()
    report_id = next(f['id'] for f in draft['files'] if f['category'] == '巡检报告')
    endpoint = url + '/material-draft/files/' + report_id
    assert viewer_client.delete(endpoint, json={'expected_version': 1}).status_code == 403
    removed = op_client.delete(endpoint, json={'expected_version': 1})
    assert removed.status_code == 200, removed.json
    assert removed.json['data']['has_report'] is False
    assert removed.json['data']['conclusion'] == '保留结论'
    assert op_client.delete(endpoint, json={'expected_version': 1}).status_code == 409
    assert op_client.delete(endpoint, json={'expected_version': 2}).status_code == 404
    texts = removed.json['data']['files']
    second = op_client.delete(url + '/material-draft/files/' + texts[0]['id'], json={'expected_version': 2})
    assert [f['name'] for f in second.json['data']['files']] == ['配置乙']
    with app.app_context():
        assert db.session.get(InspectionTask, task_id).actual_end is None
        assert SubmissionVersion.query.one().report_file == path
        assert stored.is_file()
        assert 'hostname B' not in TaskMaterialDraft.query.one().payload_encrypted


def test_draft_remove_external_scope_parameters_and_state(app, op_client, monkeypatch, tmp_path):
    from models import SystemSetting
    task_id, _ = seed(app)
    monkeypatch.chdir(tmp_path)
    url = f'/api/inspections/task/{task_id}'
    response = op_client.post(url + '/report', data={'mode': 'draft',
        'config_text_name_0': '测试配置', 'config_text_content_0': 'hostname test'})
    draft = response.json['data']['draft']
    endpoint = url + '/material-draft/files/' + draft['files'][0]['id']
    with app.app_context():
        db.session.merge(SystemSetting(key='trusted_networks', value='10.0.0.0/8'))
        db.session.commit()
    external = {'REMOTE_ADDR': '8.8.8.8'}
    for body in ({}, {'expected_version': True}, {'expected_version': '1'}):
        assert op_client.delete(endpoint, json=body, environ_overrides=external).status_code == 400
    with app.app_context():
        task = db.session.get(InspectionTask, task_id)
        task.status = TASK_REVIEWING
        db.session.commit()
    assert op_client.delete(endpoint, json={'expected_version': 1}, environ_overrides=external).status_code == 400
    with app.app_context():
        task = db.session.get(InspectionTask, task_id)
        task.status = TASK_RUNNING
        task.customer_rel.engineer_users.clear()
        db.session.commit()
    assert op_client.delete(endpoint, json={'expected_version': 1}, environ_overrides=external).status_code == 403
    with app.app_context():
        task = db.session.get(InspectionTask, task_id)
        task.customer_rel.engineer_users.append(User.query.filter_by(username='op').one())
        assert TaskMaterialDraft.query.one().version == 1
        db.session.commit()
    # Removal returns metadata only and follows the existing external operations boundary.
    removed = op_client.delete(endpoint, json={'expected_version': 1}, environ_overrides=external)
    assert removed.status_code == 200, removed.json
    assert removed.json['data']['files'] == []
    assert 'hostname' not in removed.get_data(as_text=True)


def test_draft_remove_is_not_csrf_exempt(app, op_client, monkeypatch, tmp_path):
    task_id, _ = seed(app)
    monkeypatch.chdir(tmp_path)
    url = f'/api/inspections/task/{task_id}'
    response = op_client.post(url + '/report', data={'mode': 'draft',
        'config_text_name_0': '测试配置', 'config_text_content_0': 'hostname test'})
    file_id = response.json['data']['draft']['files'][0]['id']
    monkeypatch.setitem(app.config, 'WTF_CSRF_ENABLED', True)
    assert op_client.delete(url + '/material-draft/files/' + file_id,
                            json={'expected_version': 1}).status_code == 400
    with app.app_context():
        assert TaskMaterialDraft.query.one().version == 1


def test_draft_saves_without_submission_then_is_consumed_atomically(app, op_client, tmp_path, monkeypatch):
    task_id, reviewer = seed(app)
    monkeypatch.chdir(tmp_path)
    url = f'/api/inspections/task/{task_id}/report'
    saved = op_client.post(url, data={'mode': 'draft', 'draft_version': '0', 'report_file': docx(),
        'reviewer_id': str(reviewer), 'config_text_name_0': '核心配置', 'config_text_content_0': 'hostname secret-core'})
    assert saved.status_code == 200, saved.json
    assert saved.json['data']['draft_saved']
    with app.app_context():
        task = db.session.get(InspectionTask, task_id)
        assert task.status == TASK_RUNNING and task.actual_end is None
        assert SubmissionVersion.query.count() == 0
        assert Inspection.query.count() == 0
        assert 'secret-core' not in TaskMaterialDraft.query.one().payload_encrypted
    read = op_client.get(f'/api/inspections/task/{task_id}/material-draft')
    assert read.status_code == 200
    assert read.json['data']['has_report']
    assert 'secret-core' not in read.get_data(as_text=True)
    assert 'uploads/' not in read.get_data(as_text=True)
    submitted = op_client.post(url, data={'mode': 'submit', 'use_draft': '1', 'draft_version': '1'})
    assert submitted.status_code == 200, submitted.json
    with app.app_context():
        task = db.session.get(InspectionTask, task_id)
        assert task.status == TASK_REVIEWING and task.actual_end is not None
        assert TaskMaterialDraft.query.count() == 0
        assert SubmissionVersion.query.count() == 1


def test_failed_submit_preserves_draft_and_stale_save_is_rejected(app, op_client, tmp_path, monkeypatch):
    task_id, _ = seed(app)
    monkeypatch.chdir(tmp_path)
    url = f'/api/inspections/task/{task_id}/report'
    assert op_client.post(url, data={'mode': 'draft', 'draft_version': '0', 'conclusion': '尚未齐全'}).status_code == 200
    assert op_client.post(url, data={'mode': 'draft', 'draft_version': '0', 'conclusion': '过期覆盖'}).status_code == 409
    assert op_client.post(url, data={'mode': 'submit', 'use_draft': '1', 'draft_version': '1'}).status_code == 400
    read = op_client.get(f'/api/inspections/task/{task_id}/material-draft').json['data']
    assert read['version'] == 1 and read['conclusion'] == '尚未齐全'


def test_explicit_empty_text_clears_but_omitted_fields_keep_draft(app, op_client, monkeypatch, tmp_path):
    task_id, reviewer = seed(app)
    monkeypatch.chdir(tmp_path)
    url = f'/api/inspections/task/{task_id}'
    assert op_client.post(url + '/report', data={'mode': 'draft', 'conclusion': '旧结论',
        'remark': '保留备注', 'reviewer_id': str(reviewer), 'report_file': docx()}).status_code == 200
    cleared = op_client.post(url + '/report', data={'mode': 'draft', 'draft_version': '1', 'conclusion': ''})
    assert cleared.status_code == 200, cleared.json
    draft = cleared.json['data']['draft']
    assert draft['conclusion'] == '' and draft['remark'] == '保留备注'
    assert draft['has_report'] is True
    # Submit through the same merge path: explicit empty remark must not resurrect old text.
    submitted = op_client.post(url + '/report', data={'mode': 'submit', 'use_draft': '1',
                               'draft_version': '2', 'remark': ''})
    assert submitted.status_code == 200, submitted.json
    with app.app_context():
        assert TaskMaterialDraft.query.count() == 0
        assert Inspection.query.one().conclusion == ''
        assert '保留备注' not in SubmissionVersion.query.one().content_json


def test_draft_upload_checks_content_and_read_scope(app, op_client, viewer_client, tmp_path, monkeypatch):
    task_id, _ = seed(app)
    monkeypatch.chdir(tmp_path)
    url = f'/api/inspections/task/{task_id}/report'
    result = op_client.post(url, data={'mode': 'draft', 'config_text_file_0': (io.BytesIO(b'<script>alert(1)</script>'), 'config.cfg')})
    assert result.status_code == 400
    assert viewer_client.get(f'/api/inspections/task/{task_id}/material-draft').status_code == 403
    with app.app_context():
        assert TaskMaterialDraft.query.count() == 0


def test_corrupt_draft_fails_closed_and_nonparticipant_cannot_read(app, op_client, tmp_path, monkeypatch):
    task_id, admin_id = seed(app)
    monkeypatch.chdir(tmp_path)
    url = f'/api/inspections/task/{task_id}/report'
    assert op_client.post(url, data={'mode': 'draft', 'conclusion': '草稿'}).status_code == 200
    with app.app_context():
        TaskMaterialDraft.query.one().payload_encrypted = 'corrupt'
        db.session.commit()
    assert op_client.get(f'/api/inspections/task/{task_id}/material-draft').status_code == 409
    assert op_client.post(url, data={'mode': 'draft', 'draft_version': '1'}).status_code == 409
    with app.app_context():
        task = db.session.get(InspectionTask, task_id)
        task.assigned_to_user_id = admin_id
        db.session.commit()
    assert op_client.get(f'/api/inspections/task/{task_id}/material-draft').status_code == 403


def test_draft_does_not_import_asset_rows_until_submission(app, op_client, tmp_path, monkeypatch):
    from openpyxl import Workbook
    from models import Device
    task_id, reviewer = seed(app)
    monkeypatch.chdir(tmp_path)
    workbook = Workbook()
    workbook.active.append(['设备名称', '设备类型', 'IP地址'])
    workbook.active.append(['草稿交换机', '交换机', '192.0.2.10'])
    data = io.BytesIO()
    workbook.save(data)
    data.seek(0)
    url = f'/api/inspections/task/{task_id}/report'
    saved = op_client.post(url, data={'mode': 'draft', 'asset_list': (data, '资产.xlsx'),
                                    'reviewer_id': str(reviewer), 'report_skip_reason': '纸质报告待扫描'})
    assert saved.status_code == 200, saved.json
    with app.app_context():
        assert Device.query.count() == 0
    submitted = op_client.post(url, data={'mode': 'submit', 'use_draft': '1', 'draft_version': '1'})
    assert submitted.status_code == 200, submitted.json
    with app.app_context():
        assert Device.query.filter_by(device_name='草稿交换机').count() == 1


def test_draft_migration_is_idempotent(monkeypatch):
    import importlib
    import sqlalchemy as sa
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    migration = importlib.import_module('migrations.versions.a2d9f1b6c804_task_material_drafts')
    engine = sa.create_engine('sqlite://')
    with engine.begin() as connection:
        connection.exec_driver_sql('CREATE TABLE users (id INTEGER PRIMARY KEY)')
        connection.exec_driver_sql('CREATE TABLE inspection_tasks (id INTEGER PRIMARY KEY)')
        monkeypatch.setattr(migration, 'op', Operations(MigrationContext.configure(connection)))
        migration.upgrade()
        migration.upgrade()
        assert 'task_material_drafts' in sa.inspect(connection).get_table_names()
        migration.downgrade()
        migration.downgrade()
        assert 'inspection_tasks' in sa.inspect(connection).get_table_names()

def test_postgresql_concurrent_draft_writers_keep_one_revision(app):
    import pytest
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    from services.task_material_service import save_draft, _payload
    from services.base import ServiceError
    with app.app_context():
        if db.engine.dialect.name != 'postgresql':
            pytest.skip('requires PostgreSQL row locks')
    task_id, _ = seed(app)
    with app.app_context():
        user_id = User.query.filter_by(username='op').one().id
    start = Barrier(2)

    def write(label):
        with app.app_context():
            user = db.session.get(User, user_id)
            start.wait(timeout=10)
            try:
                result = save_draft(task_id, user, {'config_texts': [], 'remark': label}, 0)
                return 200, result['version']
            except ServiceError as exc:
                return exc.code, None
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(write, label) for label in ('A', 'B')]
        results = [future.result(timeout=20) for future in futures]
    assert sorted(code for code, _ in results) == [200, 409]
    with app.app_context():
        draft = TaskMaterialDraft.query.one()
        assert draft.version == 1
        assert _payload(draft)['remark'] in ('A', 'B')
