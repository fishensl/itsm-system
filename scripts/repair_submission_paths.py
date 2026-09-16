# -*- coding: utf-8 -*-
"""修复提交版本/附件的历史路径（缺 ``uploads/`` 前缀）。

背景：早期数据把 ``static/uploads`` 下的相对路径存成了
``inspection_reports/...``（缺少 ``uploads/`` 前缀），下载按 ``static/<路径>``
解析时找不到文件（报告显示"文件不存在"）。本脚本仅在目标文件真实存在时补前缀，
不猜测、不移动文件。

默认 dry-run；``--apply`` 需配对备份标识：

    python scripts/repair_submission_paths.py
    python scripts/repair_submission_paths.py --apply --backup-reference prod-pre-reportfix-20260916
"""
import argparse
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import create_app
from models import db, SubmissionAsset, SubmissionVersion

STATIC_DIR = Path(__file__).resolve().parents[1] / 'static'
_ROOT_PREFIXES = ('uploads/', 'static/', 'reports/')


def fixed_path(path):
    """返回修正后的相对路径；无需修正或目标文件不存在时返回 ``None``。"""
    value = str(path or '').strip().replace('\\', '/')
    if not value or value.startswith(_ROOT_PREFIXES):
        return None
    if not (STATIC_DIR / 'uploads' / value).is_file():
        return None
    return 'uploads/' + value


def repair_paths(*, apply=False):
    """扫描并修复版本报告与附件路径；``apply=False`` 时零写入。"""
    rows = []
    for version in SubmissionVersion.query.order_by(SubmissionVersion.id).all():
        new_value = fixed_path(version.report_file)
        if new_value:
            rows.append({'kind': 'version', 'id': version.id,
                         'old': version.report_file, 'new': new_value})
            if apply:
                version.report_file = new_value
    for asset in SubmissionAsset.query.order_by(SubmissionAsset.id).all():
        new_value = fixed_path(asset.file_path)
        if new_value:
            rows.append({'kind': 'asset', 'id': asset.id,
                         'old': asset.file_path, 'new': new_value})
            if apply:
                asset.file_path = new_value
    if apply:
        db.session.commit()
    return {
        'mode': 'apply' if apply else 'dry-run',
        'generated_at': datetime.utcnow().isoformat(timespec='seconds') + 'Z',
        'changed': len(rows),
        'rows': rows,
    }


def write_report(report, output=None, backup_reference=''):
    report['backup_reference'] = backup_reference or None
    canonical = json.dumps(
        report, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode('utf-8')
    report['sha256'] = hashlib.sha256(canonical).hexdigest()
    if output:
        path = Path(output).resolve()
    else:
        stamp = datetime.utcnow().strftime('%Y%m%d_%H%M%S')
        path = (Path(__file__).resolve().parents[1] / 'reports' /
                f'submission_path_repair_{stamp}.json')
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    return path


def main():
    parser = argparse.ArgumentParser(description='修复提交版本/附件历史路径（补 uploads/ 前缀）')
    parser.add_argument('--apply', action='store_true', help='实际写入；默认仅预览')
    parser.add_argument('--dry-run', action='store_true', help='仅预览（默认行为，显式声明）')
    parser.add_argument('--backup-reference', default='', help='发布前配对备份标识')
    parser.add_argument('--output', help='报告输出路径')
    args = parser.parse_args()
    if args.apply and args.dry_run:
        parser.error('--apply 与 --dry-run 不能同时使用')
    if args.apply and not args.backup_reference.strip():
        parser.error('--apply 必须同时提供 --backup-reference，先完成配对备份')

    app = create_app()
    with app.app_context():
        try:
            report = repair_paths(apply=args.apply)
        except Exception:
            db.session.rollback()
            raise
        path = write_report(report, args.output, args.backup_reference.strip())
        print(json.dumps(
            {key: value for key, value in report.items() if key != 'rows'},
            ensure_ascii=False, indent=2))
        print(f'报告: {path}')
        if not args.apply:
            print('当前为 dry-run，数据库未写入。确认报告并完成配对备份后再使用 --apply。')


if __name__ == '__main__':
    main()
