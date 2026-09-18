"""Task field mode and optimistic phase version; no historical time recalculation."""
from alembic import op
import sqlalchemy as sa

revision = 'f4d8a2c6b901'
down_revision = 'e1f2a3b4c5d6'
branch_labels = None
depends_on = None


def upgrade():
    existing = {c['name'] for c in sa.inspect(op.get_bind()).get_columns('inspection_tasks')}
    columns = [
        sa.Column('work_mode', sa.String(16), nullable=False, server_default='onsite'),
        sa.Column('work_mode_reason', sa.String(500), nullable=False, server_default=''),
        sa.Column('phase_version', sa.Integer(), nullable=False, server_default='0'),
    ]
    with op.batch_alter_table('inspection_tasks') as batch:
        for column in columns:
            if column.name not in existing:
                batch.add_column(column)


def downgrade():
    existing = {c['name'] for c in sa.inspect(op.get_bind()).get_columns('inspection_tasks')}
    with op.batch_alter_table('inspection_tasks') as batch:
        for name in ('phase_version', 'work_mode_reason', 'work_mode'):
            if name in existing:
                batch.drop_column(name)
