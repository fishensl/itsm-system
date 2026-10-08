"""Repair the 34 verified June batch completions; preview unless --apply.

Run only after a full, restore-verified backup with application writers stopped.
All rows are validated before writing, corrections and audits share a transaction.
Customer settings, generation identities and related business records are retained.
No service notifications are emitted for correction of work that never occurred.
"""
import argparse
import calendar
from datetime import date, datetime
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sqlalchemy import text  # noqa: E402
from models import db  # noqa: E402
from utils.constants import TASK_DONE, TASK_PENDING  # noqa: E402
from utils.json_fields import parse_json  # noqa: E402

# task id, customer id, start month, period length; fixed verified production set.
TARGETS = (
    (5, 3, 10, 3), (9, 2, 10, 3),
    (53, 35, 10, 1), (54, 35, 11, 1), (55, 35, 12, 1),
    (59, 27, 10, 3), (63, 26, 10, 3), (67, 16, 10, 3), (71, 7, 10, 3),
    (75, 34, 10, 3), (79, 17, 10, 3), (83, 33, 10, 3), (87, 5, 10, 3),
    (92, 32, 10, 3), (97, 31, 10, 3), (102, 15, 10, 3), (107, 30, 10, 3),
    (111, 29, 10, 3), (116, 28, 10, 3), (120, 14, 10, 3), (126, 20, 10, 3),
    (130, 13, 10, 3), (134, 19, 10, 3), (138, 6, 10, 3),
    (148, 12, 10, 1), (149, 12, 11, 1), (150, 12, 12, 1),
    (154, 11, 10, 3), (158, 4, 10, 3), (162, 8, 10, 3),
    (172, 18, 10, 1), (173, 18, 11, 1), (174, 18, 12, 1), (178, 36, 10, 3),
)
LATER_BATCH = {5, 9, 55, 59, 63, 67, 71, 75, 79, 83, 87, 92, 97, 102}
NULL_KEYS = {75, 83, 126, 130, 134, 148, 149, 150, 154, 172, 173, 174}
MARKER = '[20261008未实施任务状态修复]'
REASON = MARKER + '历史误标完成；未指派、未实施任务恢复待安排，清除错误实施结束时间。'


def expected_end(task_id):
    return datetime.fromisoformat('2026-06-26T08:31:44.108273' if task_id in LATER_BATCH
                                  else '2026-06-26T08:31:36.997931')


def require(condition, message):
    if not condition:
        raise ValueError(message)


def repair(apply=False):
    """Preview is read-only. Failure rolls back the whole batch, including audits."""
    try:
        rows = []
        for task_id, customer_id, month, months in TARGETS:
            lock = ' FOR UPDATE' if apply else ''
            row = db.session.execute(text('SELECT * FROM inspection_tasks WHERE id=:id' + lock),
                                     {'id': task_id}).mappings().one_or_none()
            require(row is not None, f'Missing task #{task_id}')
            row = dict(row)
            prefix = f'Task #{task_id}: '
            start, end_month = date(2026, month, 1), month + months - 1
            end = date(2026, end_month, calendar.monthrange(2026, end_month)[1])
            require(row['customer_id'] == customer_id and row['planned_start'] == start
                    and row['planned_end'] == end, prefix + 'identity/period changed')
            require(row['source'] == '客户频率自动' and row['created_by'] == '系统-客户频率'
                    and row['task_type'] == '计划' and row['template_category'] == '巡检',
                    prefix + 'source changed')
            require(datetime(2026, 6, 25) <= row['created_at'] < datetime(2026, 6, 27),
                    prefix + 'creation time changed')
            key = None if task_id in NULL_KEYS else f'customer:{customer_id}:{months}:{start}'
            require(row['auto_generation_key'] == key, prefix + 'generation key changed')
            for field in ('assigned_to_user_id', 'dispatched_by', 'dispatched_at', 'contract_id',
                          'scheduled_start', 'scheduled_end', 'visit_at', 'actual_start',
                          'departed_at', 'arrived_at', 'field_ended_at', 'returned_at', 'actual_effort'):
                require(row[field] is None, prefix + 'activity: ' + field)
            require(row['phase_version'] == 0 and not row['inspector_ids']
                    and not row['contract_exception_status'], prefix + 'phase/assignment/approval changed')
            for field, default in (('device_ids_json', []), ('completion_data_json', {})):
                require(not parse_json(row[field], default), prefix + 'activity: ' + field)
            for table in ('inspections', 'task_phase_events', 'task_material_drafts', 'execution_segments'):
                count = db.session.execute(text(f'SELECT count(*) FROM {table} WHERE task_id=:id'),
                                           {'id': task_id}).scalar_one()
                require(count == 0, prefix + 'related activity: ' + table)
            duplicate = db.session.execute(text(
                'SELECT count(*) FROM inspection_tasks WHERE id<>:id AND customer_id=:cid '
                'AND planned_start=:start AND planned_end=:end AND source=:source'),
                {'id': task_id, 'cid': customer_id, 'start': start, 'end': end,
                 'source': row['source']}).scalar_one()
            require(duplicate == 0, prefix + 'another task occupies the period')
            already = row['status'] == TASK_PENDING and row['actual_end'] is None and REASON in (row['remark'] or '')
            if already:
                audit = db.session.execute(text(
                    'SELECT count(*) FROM audit_logs WHERE action=:action AND target_id=:id '
                    'AND target_type=:kind AND detail LIKE :marker'),
                    {'action': 'task:correct_status', 'id': task_id, 'kind': 'inspection_task',
                     'marker': MARKER + '%'}).scalar_one()
                require(audit == 1, prefix + 'repair audit missing or duplicated')
            else:
                require(row['status'] == TASK_DONE and row['actual_end'] == expected_end(task_id),
                        prefix + 'status/end time changed')
                require(MARKER not in (row['remark'] or ''), prefix + 'inconsistent repair marker')
            rows.append((row, already))
        results = []
        for row, already in rows:
            task_id = row['id']
            if apply and not already:
                remark = ((row['remark'] or '') + '\n' + REASON).strip()
                db.session.execute(text(
                    'UPDATE inspection_tasks SET status=:status,actual_end=NULL,remark=:remark WHERE id=:id'),
                    {'status': TASK_PENDING, 'remark': remark, 'id': task_id})
                db.session.execute(text(
                    'INSERT INTO audit_logs (username,action,target_type,target_id,detail,ip,created_at) '
                    'VALUES (:actor,:action,:kind,:id,:detail,:ip,CURRENT_TIMESTAMP)'),
                    {'actor': '生产维护(用户授权)', 'action': 'task:correct_status', 'kind': 'inspection_task',
                     'id': task_id, 'detail': REASON + f' 原状态：{TASK_DONE}；原结束：{row["actual_end"]}。',
                     'ip': 'local-maintenance'})
                after = dict(db.session.execute(text('SELECT * FROM inspection_tasks WHERE id=:id'),
                                                {'id': task_id}).mappings().one())
                require(after == {**row, 'status': TASK_PENDING, 'actual_end': None, 'remark': remark},
                        f'Task #{task_id}: unexpected column change')
            results.append({'task_id': task_id, 'before': row['status'], 'after': TASK_PENDING,
                            'already_repaired': already})
        db.session.commit() if apply else db.session.rollback()
        return results
    except Exception:
        db.session.rollback()
        raise


if __name__ == '__main__':
    from app import create_app
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    app = create_app({'SCHEDULER_MAINTENANCE': True})
    with app.app_context():
        print(json.dumps({'applied': args.apply, 'tasks': repair(args.apply)}, ensure_ascii=False))
