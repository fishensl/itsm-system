# -*- coding: utf-8 -*-
"""提交路径修复脚本与下载兜底"""
import os
import shutil

from models import (
    Customer, Inspection, SubmissionAsset, SubmissionVersion, db,
)
from scripts.repair_submission_paths import fixed_path, repair_paths


def _write_upload(subdir, name):
    folder = os.path.join('static', 'uploads', subdir, 'abc123')
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, name)
    with open(path, 'wb') as fh:
        fh.write(b'docx-bytes')
    rel = os.path.relpath(path, 'static').replace(os.sep, '/')
    return rel, path


def _seed_broken(app, bad_path, title):
    with app.app_context():
        customer = Customer(name=f'{title}客户')
        db.session.add(customer)
        db.session.flush()
        inspection = Inspection(title=title, customer_id=customer.id)
        db.session.add(inspection)
        db.session.flush()
        version = SubmissionVersion(
            entity_type='inspection', entity_id=inspection.id,
            version_no=1, report_file=bad_path)
        db.session.add(version)
        db.session.flush()
        asset = SubmissionAsset(
            version_id=version.id, asset_type='report', file_path=bad_path)
        db.session.add(asset)
        db.session.commit()
        return inspection.id, version.id, asset.id


def test_repair_dry_run_apply_and_idempotent(app):
    rel, path = _write_upload('_test_repair1', '总结单.docx')
    bad = rel[len('uploads/'):]
    try:
        inspection_id, version_id, asset_id = _seed_broken(app, bad, '修复巡检')
        assert inspection_id

        assert fixed_path(bad) == rel
        assert fixed_path('inspection_reports/no-such-file/x.docx') is None
        assert fixed_path(rel) is None
        assert fixed_path('') is None

        with app.app_context():
            dry = repair_paths(apply=False)
            assert dry['changed'] == 2
            assert db.session.get(SubmissionVersion, version_id).report_file == bad

            applied = repair_paths(apply=True)
            assert applied['changed'] == 2
            assert db.session.get(SubmissionVersion, version_id).report_file == rel
            assert db.session.get(SubmissionAsset, asset_id).file_path == rel

            assert repair_paths(apply=True)['changed'] == 0
    finally:
        shutil.rmtree(os.path.dirname(path), ignore_errors=True)


def test_report_download_falls_back_to_uploads_prefix(admin_client, app):
    rel, path = _write_upload('_test_repair2', '历史报告.docx')
    bad = rel[len('uploads/'):]
    try:
        _inspection_id, version_id, _asset_id = _seed_broken(app, bad, '兜底巡检')
        response = admin_client.get(f'/api/inspections/report/{version_id}')
        assert response.status_code == 200, response.get_json()
        assert response.data == b'docx-bytes'
    finally:
        shutil.rmtree(os.path.dirname(path), ignore_errors=True)
