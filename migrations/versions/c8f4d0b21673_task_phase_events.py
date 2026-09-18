"""Append-only task phase event history, no fabricated historical records."""
from alembic import op
import sqlalchemy as sa

revision = 'c8f4d0b21673'
down_revision = 'b7e3c9a10562'
branch_labels = None
depends_on = None


def upgrade():
    if 'task_phase_events' in sa.inspect(op.get_bind()).get_table_names():
        return
    op.create_table('task_phase_events',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('task_id', sa.Integer(), sa.ForeignKey('inspection_tasks.id'), nullable=False),
        sa.Column('phase', sa.String(24), nullable=False),
        sa.Column('phase_version', sa.Integer(), nullable=False),
        sa.Column('occurred_at', sa.DateTime()),
        sa.Column('previous_at', sa.DateTime()),
        sa.Column('recorded_at', sa.DateTime(), nullable=False),
        sa.Column('actor_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('actor_name', sa.String(64), nullable=False),
        sa.Column('source', sa.String(24), nullable=False),
        sa.Column('reason', sa.String(500), nullable=False),
        sa.Column('supersedes_id', sa.Integer(), sa.ForeignKey('task_phase_events.id')),
        sa.UniqueConstraint('task_id', 'phase_version', name='uq_task_phase_event_version'))
    op.create_index('ix_task_phase_event_task_time', 'task_phase_events', ['task_id', 'recorded_at'])


def downgrade():
    if 'task_phase_events' in sa.inspect(op.get_bind()).get_table_names():
        op.drop_table('task_phase_events')
