"""Cancel explicitly verified empty duplicate tasks; default is preview only.

Run during a backed-up maintenance window. Direct SQL is intentional: repairing
nonexistent work must not enqueue customer-facing cancellation notifications.
Every correction writes a same-transaction audit row, retaining all task rows.
"""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sqlalchemy import text
from app import create_app
from models import db
from utils.constants import TASK_PENDING, TASK_DONE, TASK_CANCELLED, REVIEW_APPROVED
from utils.json_fields import parse_json
from utils.customer_task_generator import _normalize_period_title

PAIRS = ((221, 86, 5, '2026-07-01'), (222, 86, 5, '2026-07-01'),
         (209, 20, 13, '2026-04-01'))
MARKER = '[20260920重复生成修复]'


def repair(apply=False):
    results = []
    for duplicate_id, original_id, customer_id, period in PAIRS:
        rows = db.session.execute(text(
            'SELECT * FROM inspection_tasks WHERE id IN (:duplicate,:original) ORDER BY id FOR UPDATE'),
            {'duplicate': duplicate_id, 'original': original_id}).mappings().all()
        by_id = {r['id']: dict(r) for r in rows}
        assert len(by_id) == 2, 'Missing expected task'
        original, duplicate = by_id[original_id], by_id[duplicate_id]
        assert original['customer_id'] == duplicate['customer_id'] == customer_id
        expected_customer = {5: '鹰潭市水利局', 13: '铅山县水利局'}[customer_id]
        assert db.session.execute(text('SELECT name FROM customers WHERE id=:id'),
                                  {'id': customer_id}).scalar_one() == expected_customer
        assert _normalize_period_title(original['title']) == _normalize_period_title(duplicate['title'])
        assert original['status'] == TASK_DONE, 'Original is no longer completed'
        assert duplicate['source'] == '客户频率自动' and duplicate['task_type'] == '计划'
        assert duplicate['contract_id'] is None
        assert str(duplicate['planned_start']) == period
        assert duplicate['assigned_to_user_id'] is None
        for name in ('scheduled_start', 'scheduled_end', 'actual_start', 'actual_end',
                     'departed_at', 'arrived_at', 'field_ended_at', 'returned_at'):
            assert duplicate[name] is None, f'Duplicate has activity: {name}'
        assert not duplicate['inspector_ids']
        assert not parse_json(duplicate['device_ids_json'], [])
        assert not parse_json(duplicate['completion_data_json'], {})
        for table in ('inspections', 'task_phase_events', 'task_material_drafts', 'execution_segments'):
            assert db.session.execute(text(f'SELECT count(*) FROM {table} WHERE task_id=:id'),
                                      {'id': duplicate_id}).scalar_one() == 0, f'{table} exists'
        if original_id == 86:
            assert db.session.execute(text('SELECT review_status FROM inspections WHERE id=8 AND task_id=86')).scalar_one() == REVIEW_APPROVED
        key = f'customer:{customer_id}:3:{period}'
        assert original['auto_generation_key'] in (None, key)
        reason = f'{MARKER}同客户同周期已有已完成任务#{original_id}；取消重复待执行记录，保留历史与审计。'
        already = duplicate['status'] == TASK_CANCELLED and reason in (duplicate['remark'] or '')
        assert duplicate['status'] == TASK_PENDING or already, 'Duplicate status changed'
        results.append({'task_id': duplicate_id, 'original_id': original_id,
                        'before': duplicate['status'], 'after': TASK_CANCELLED, 'already_repaired': already})
        if apply and not already:
            remark = ((duplicate['remark'] or '') + '\n' + reason).strip()
            db.session.execute(text('UPDATE inspection_tasks SET status=:status,remark=:remark WHERE id=:id'),
                               {'status': TASK_CANCELLED, 'remark': remark, 'id': duplicate_id})
            db.session.execute(text('UPDATE inspection_tasks SET auto_generation_key=:key WHERE id=:id'),
                               {'key': key, 'id': original_id})
            db.session.execute(text('INSERT INTO audit_logs (username,action,target_type,target_id,detail,ip,created_at) '
                                    'VALUES (:actor,:action,:kind,:id,:detail,:ip,CURRENT_TIMESTAMP)'),
                               {'actor': '生产维护(用户授权)', 'action': 'task:deduplicate', 'kind': 'inspection_task',
                                'id': duplicate_id, 'detail': reason, 'ip': 'local-maintenance'})
            after_original = dict(db.session.execute(text('SELECT * FROM inspection_tasks WHERE id=:id'),
                                                      {'id': original_id}).mappings().one())
            after_original.pop('auto_generation_key'); original.pop('auto_generation_key')
            assert after_original == original, 'Original business data changed'
    if apply:
        db.session.commit()
    else:
        db.session.rollback()
    return results


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    # A nonempty test_config suppresses background scheduler initialization.
    app = create_app({'SCHEDULER_MAINTENANCE': True})
    with app.app_context():
        try:
            result = repair(args.apply)
            print(json.dumps({'applied': args.apply, 'tasks': result}, ensure_ascii=False))
            if args.apply:
                app.logger.info('授权生产重复任务修复完成: %s', [r['task_id'] for r in result])
        except Exception:
            db.session.rollback()
            raise
