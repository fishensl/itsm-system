"""inspection task phase timestamps

巡检工时阶段打点：
- inspection_tasks.departed_at / arrived_at / field_ended_at / returned_at：
  出发、到达现场、现场实施结束、返程结束（北京本地 naive，与 actual_* 同口径）。
- 可选索引 ix_inspection_tasks_departed_at：按实际开始归属季度统计。

无数据回填；幂等（先查后加），downgrade 与 upgrade 对称。

Revision ID: e1f2a3b4c5d6
Revises: a7c1e9d3b5f2
Create Date: 2026-09-16 00:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'e1f2a3b4c5d6'
down_revision = 'a7c1e9d3b5f2'
branch_labels = None
depends_on = None

_PHASE_COLUMNS = ('departed_at', 'arrived_at', 'field_ended_at', 'returned_at')
_PHASE_INDEX = 'ix_inspection_tasks_departed_at'


def _existing_columns(bind, table):
    return {c['name'] for c in sa.inspect(bind).get_columns(table)}


def _existing_indexes(bind, table):
    return {ix['name'] for ix in sa.inspect(bind).get_indexes(table)}


def upgrade():
    bind = op.get_bind()
    existing = _existing_columns(bind, 'inspection_tasks')
    if any(name not in existing for name in _PHASE_COLUMNS):
        with op.batch_alter_table('inspection_tasks', schema=None) as batch_op:
            for name in _PHASE_COLUMNS:
                if name not in existing:
                    batch_op.add_column(sa.Column(name, sa.DateTime(), nullable=True))
    if _PHASE_INDEX not in _existing_indexes(bind, 'inspection_tasks'):
        op.create_index(_PHASE_INDEX, 'inspection_tasks', ['departed_at'])


def downgrade():
    bind = op.get_bind()
    if _PHASE_INDEX in _existing_indexes(bind, 'inspection_tasks'):
        op.drop_index(_PHASE_INDEX, table_name='inspection_tasks')
    existing = _existing_columns(bind, 'inspection_tasks')
    if any(name in existing for name in _PHASE_COLUMNS):
        with op.batch_alter_table('inspection_tasks', schema=None) as batch_op:
            for name in reversed(_PHASE_COLUMNS):
                if name in existing:
                    batch_op.drop_column(name)
