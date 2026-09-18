# -*- coding: utf-8 -*-
"""提交附件/版本/上传文件删除与引用一致性"""
import os
import shutil

import pytest

from models import Customer, Inspection, SubmissionAsset, SubmissionVersion, db
from services.base import ServiceError
from services.submission_version_service import (
    delete_asset, delete_upload_file, delete_version,
)
from utils.constants import REVIEW_APPROVED, REVIEW_PENDING


def _write_file(subdir, name):
    folder = os.path.join('static', 'uploads', subdir, 'f' * 32)
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, name)
    with open(path, 'wb') as fh:
        fh.write(b'docx-bytes')
    return os.path.relpath(path, 'static').replace(os.sep, '/'), path


def _seed(app, *, review_status, files, version_no=1):
    with app.app_context():
        customer = Customer(name=f'删除测试客户-{os.urandom(4).hex()}')
        db.session.add(customer)
        db.session.flush()
        inspection = Inspection(title='删除测试巡检', customer_id=customer.id,
                                review_status=review_status)
        db.session.add(inspection)
        db.session.flush()
        version = SubmissionVersion(
            entity_type='inspection', entity_id=inspection.id,
            version_no=version_no, review_status=review_status,
            report_file=files[0] if files else '')
        db.session.add(version)
        db.session.flush()
        asset_ids = []
        for rel in files:
            asset = SubmissionAsset(
                version_id=version.id, asset_type='report',
                file_path=rel, file_name=os.path.basename(rel))
            db.session.add(asset)
            db.session.flush()
            asset_ids.append(asset.id)
        if files:
            inspection.submitted_report = files[0]
        db.session.commit()
        return inspection.id, version.id, asset_ids


def test_approved_version_only_admin_deletes_primary(app):
    rel_a, path_a = _write_file('_test_del1', '主报告.docx')
    rel_b, path_b = _write_file('_test_del1', '重复报告.docx')
    try:
        inspection_id, _version_id, asset_ids = _seed(
            app, review_status=REVIEW_APPROVED, files=[rel_a, rel_b])

        with app.app_context():
            with pytest.raises(ServiceError):
                delete_asset(asset_ids[0], is_admin=False)
            # 非管理员可删非主引用的重复件
            result = delete_asset(asset_ids[1], is_admin=False)
            assert result['file_removed'] is True
            assert db.session.get(SubmissionAsset, asset_ids[1]) is None
        assert not os.path.exists(path_b)

        with app.app_context():
            result = delete_asset(asset_ids[0], is_admin=True)
            assert result['file_removed'] is True
            inspection = db.session.get(Inspection, inspection_id)
            version = db.session.get(SubmissionVersion, _version_id)
            assert inspection.submitted_report == ''
            assert version.report_file == ''
        assert not os.path.exists(path_a)
    finally:
        shutil.rmtree(os.path.dirname(path_a), ignore_errors=True)


def test_pending_version_operator_can_delete_primary(app):
    rel, path = _write_file('_test_del2', '待审核报告.docx')
    try:
        _inspection_id, version_id, asset_ids = _seed(
            app, review_status=REVIEW_PENDING, files=[rel])
        with app.app_context():
            result = delete_asset(asset_ids[0], is_admin=False)
            assert result['file_removed'] is True
            assert db.session.get(SubmissionVersion, version_id).report_file == ''
        assert not os.path.exists(path)
    finally:
        shutil.rmtree(os.path.dirname(path), ignore_errors=True)


def test_version_delete_rules_and_reference_cleanup(app):
    rel_a, path_a = _write_file('_test_del3', '通过报告.docx')
    rel_b, path_b = _write_file('_test_del3', '待审报告.docx')
    try:
        approved_ins, approved_ver, _ = _seed(
            app, review_status=REVIEW_APPROVED, files=[rel_a])
        pending_ins, pending_ver, _ = _seed(
            app, review_status=REVIEW_PENDING, files=[rel_b])

        with app.app_context():
            with pytest.raises(ServiceError):
                delete_version(approved_ver, is_admin=False)
            result = delete_version(pending_ver, is_admin=False)
            assert result['files_removed'] == 1
            inspection = db.session.get(Inspection, pending_ins)
            assert inspection.submitted_report == ''
            assert inspection.review_status == ''
            assert db.session.get(SubmissionVersion, pending_ver) is None
        assert not os.path.exists(path_b)

        with app.app_context():
            result = delete_version(approved_ver, is_admin=True)
            assert result['files_removed'] == 1
            assert db.session.get(Inspection, approved_ins).review_status == ''
        assert not os.path.exists(path_a)
    finally:
        shutil.rmtree(os.path.dirname(path_a), ignore_errors=True)


def test_delete_upload_file_cleans_hosts_and_guards_primary(app):
    rel_a, path_a = _write_file('_test_del4', '引用报告.docx')
    rel_b, path_b = _write_file('_test_del4', '孤儿报告.docx')
    try:
        _inspection_id, version_id, _asset_ids = _seed(
            app, review_status=REVIEW_APPROVED, files=[rel_a])

        with app.app_context():
            with pytest.raises(ServiceError):
                delete_upload_file(rel_a, is_admin=False)
            result = delete_upload_file(rel_a, is_admin=True)
            assert result['file_removed'] is True
            assert result['assets_removed'] == 1
            assert db.session.get(SubmissionVersion, version_id).report_file == ''

            # 无任何引用的孤儿文件：非管理员也可清理
            result = delete_upload_file(rel_b, is_admin=False)
            assert result['file_removed'] is True
            assert result['assets_removed'] == 0
        assert not os.path.exists(path_a)
        assert not os.path.exists(path_b)
    finally:
        shutil.rmtree(os.path.dirname(path_a), ignore_errors=True)


def test_http_permission_and_admin_delete(admin_client, viewer_client, app):
    rel, path = _write_file('_test_del5', '接口报告.docx')
    try:
        _inspection_id, _version_id, asset_ids = _seed(
            app, review_status=REVIEW_PENDING, files=[rel])
        assert viewer_client.delete(
            f'/api/submissions/assets/{asset_ids[0]}').status_code == 403
        response = admin_client.delete(f'/api/submissions/assets/{asset_ids[0]}')
        assert response.status_code == 200, response.get_json()
        assert response.get_json()['data']['file_removed'] is True
    finally:
        shutil.rmtree(os.path.dirname(path), ignore_errors=True)

def test_deleting_shared_version_preserves_other_version_file(app, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    rel, path = _write_file('shared', 'report.docx')
    _, first, _ = _seed(app, review_status=REVIEW_PENDING, files=[rel])
    _, second, _ = _seed(app, review_status=REVIEW_PENDING, files=[rel])
    with app.app_context():
        assert delete_version(first, is_admin=True)['files_removed'] == 0
        assert os.path.isfile(path)
        assert db.session.get(SubmissionVersion, second).report_file == rel
        assert delete_version(second, is_admin=True)['files_removed'] == 1


def test_deleting_version_preserves_adopted_draft_and_corrupt_draft_blocks_cleanup(app, tmp_path, monkeypatch):
    from models import InspectionTask, TaskMaterialDraft, User
    from utils.crypto import encrypt_password
    from utils.json_fields import dumps_json
    monkeypatch.chdir(tmp_path)
    rel, path = _write_file('draft-reference', 'report.docx')
    inspection_id, version_id, _ = _seed(app, review_status=REVIEW_PENDING, files=[rel])
    with app.app_context():
        inspection = db.session.get(Inspection, inspection_id)
        task = InspectionTask(title='保留草稿', customer_id=inspection.customer_id)
        db.session.add(task)
        db.session.flush()
        draft = TaskMaterialDraft(task_id=task.id, user_id=User.query.first().id,
            payload_encrypted=encrypt_password(dumps_json({'config_texts': [], 'report_path': rel})))
        db.session.add(draft)
        db.session.commit()
        assert delete_version(version_id, is_admin=True)['files_removed'] == 0
        assert os.path.isfile(path)
        draft.payload_encrypted = 'broken'
        db.session.commit()
        with pytest.raises(ServiceError):
            delete_upload_file(rel, is_admin=True)
        assert os.path.isfile(path)
