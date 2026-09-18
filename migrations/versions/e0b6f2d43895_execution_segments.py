"""Personal execution segments, without synthesizing historical attendance."""
from alembic import op
import sqlalchemy as sa

revision = 'e0b6f2d43895'
down_revision = 'd9a5e1c32784'
branch_labels = None
depends_on = None


def upgrade():
    tables = sa.inspect(op.get_bind()).get_table_names()
    if 'execution_segments' not in tables:
        op.create_table('execution_segments',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('task_id', sa.Integer(), sa.ForeignKey('inspection_tasks.id')),
            sa.Column('ticket_id', sa.Integer(), sa.ForeignKey('tickets.id')),
            sa.Column('user_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=False),
            sa.Column('user_name', sa.String(128), nullable=False),
            sa.Column('visit_no', sa.Integer(), nullable=False),
            sa.Column('work_mode', sa.String(16), nullable=False),
            sa.Column('reason', sa.String(500), nullable=False),
            sa.Column('version', sa.Integer(), nullable=False),
            *[sa.Column(name, sa.DateTime()) for name in ('departed_at', 'arrived_at', 'started_at', 'ended_at', 'returned_at')],
            sa.Column('created_at', sa.DateTime(), nullable=False),
            sa.CheckConstraint('(task_id IS NOT NULL AND ticket_id IS NULL) OR (task_id IS NULL AND ticket_id IS NOT NULL)', name='ck_execution_one_entity'),
            sa.UniqueConstraint('task_id', 'user_id', 'visit_no', name='uq_execution_task_visit'),
            sa.UniqueConstraint('ticket_id', 'user_id', 'visit_no', name='uq_execution_ticket_visit'))
        op.create_index('ix_execution_user_started', 'execution_segments', ['user_id', 'started_at'])
    if 'execution_phase_events' not in tables:
        op.create_table('execution_phase_events',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('segment_id', sa.Integer(), sa.ForeignKey('execution_segments.id'), nullable=False),
            sa.Column('actor_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=False),
            sa.Column('phase', sa.String(24), nullable=False),
            sa.Column('occurred_at', sa.DateTime(), nullable=False),
            sa.Column('request_key', sa.String(64), nullable=False),
            sa.Column('version', sa.Integer(), nullable=False),
            sa.UniqueConstraint('segment_id', 'request_key', name='uq_execution_request'),
            sa.UniqueConstraint('segment_id', 'version', name='uq_execution_event_version'))


def downgrade():
    for table in ('execution_phase_events', 'execution_segments'):
        if table in sa.inspect(op.get_bind()).get_table_names():
            op.drop_table(table)
