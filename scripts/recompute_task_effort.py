# -*- coding: utf-8 -*-
"""按“自然日半天粒度”重算巡检任务实际人天。

默认仅输出评估报告，不写数据库。实际写入必须显式提供 ``--apply`` 和发布前
配对备份标识，所有写入在一个事务中提交：

    python scripts/recompute_task_effort.py --dry-run
    python scripts/recompute_task_effort.py --apply --backup-reference prod-pre-worktime-20260916

口径见 docs/巡检工时计时与工时分析实施方案_2026-09.md：
``start = departed_at or actual_start``；
``end = returned_at or field_ended_at or actual_end``；
每个自然日与跨度的重叠 ≤4h 记 0.5、>4h 记 1.0，跨日累加（周末/节假日照计）。
脚本幂等：重复执行第二次起 ``tasks_changed`` 为 0。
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
from models import db, InspectionTask
from services.task_schedule_service import task_field_bounds, task_field_effort

CHANGE_EPSILON = 1e-9
DIFF_TOP_LIMIT = 20


def _iso(value):
    return value.isoformat(timespec='minutes') if value else None


def _same_effort(old, new):
    if old is None or new is None:
        return old == new
    return abs(float(old) - float(new)) < CHANGE_EPSILON


def recompute_efforts(*, apply=False, limit=None):
    """重算有完整实施边界（actual_start & actual_end）的任务。

    返回评估报告；``apply=False`` 时数据库零写入。报告含差异 Top 与
    跨度大于 1 天清单，便于发布前人工确认。
    """
    query = (InspectionTask.query
             .filter(InspectionTask.actual_start.isnot(None),
                     InspectionTask.actual_end.isnot(None))
             .order_by(InspectionTask.id))
    if limit:
        query = query.limit(limit)
    tasks = query.all()

    rows = []
    changed = 0
    for task in tasks:
        old_value = task.actual_effort
        new_value = task_field_effort(task)
        if new_value is None:
            result = 'skipped_no_bounds'
        elif _same_effort(old_value, new_value):
            result = 'unchanged'
        else:
            result = 'changed'
            changed += 1
            if apply:
                task.actual_effort = new_value
        start, end = task_field_bounds(task)
        span_days = ((end.date() - start.date()).days + 1) if start and end else None
        rows.append({
            'task_id': task.id,
            'title': task.title,
            'status': task.status,
            'start': _iso(start),
            'end': _iso(end),
            'span_days': span_days,
            'old': old_value,
            'new': new_value,
            'delta': round(new_value - (old_value or 0), 2)
                     if new_value is not None else None,
            'result': result,
        })
    if apply:
        db.session.commit()

    diff_top = sorted(
        (row for row in rows if row['result'] == 'changed'),
        key=lambda row: abs(row['delta'] or 0), reverse=True)[:DIFF_TOP_LIMIT]
    long_span = [row for row in rows if (row['span_days'] or 0) > 1]
    return {
        'mode': 'apply' if apply else 'dry-run',
        'generated_at': datetime.utcnow().isoformat(timespec='seconds') + 'Z',
        'tasks_scanned': len(tasks),
        'tasks_changed': changed,
        'tasks_unchanged': sum(row['result'] == 'unchanged' for row in rows),
        'tasks_skipped': sum(row['result'] == 'skipped_no_bounds' for row in rows),
        'diff_top': diff_top,
        'long_span': long_span,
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
                f'task_effort_recompute_{stamp}.json')
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    return path


def main():
    parser = argparse.ArgumentParser(description='巡检任务实际人天重算（自然日半天粒度）')
    parser.add_argument('--apply', action='store_true', help='实际写入；默认仅预览')
    parser.add_argument('--dry-run', action='store_true', help='仅预览（默认行为，显式声明）')
    parser.add_argument('--backup-reference', default='', help='发布前配对备份标识')
    parser.add_argument('--output', help='报告输出路径')
    parser.add_argument('--limit', type=int, help='仅扫描前 N 条（演练用）')
    args = parser.parse_args()
    if args.apply and args.dry_run:
        parser.error('--apply 与 --dry-run 不能同时使用')
    if args.apply and not args.backup_reference.strip():
        parser.error('--apply 必须同时提供 --backup-reference，先完成配对备份')

    app = create_app()
    with app.app_context():
        try:
            report = recompute_efforts(apply=args.apply, limit=args.limit)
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
