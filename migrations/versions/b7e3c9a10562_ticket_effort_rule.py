"""Versioned ticket effort; historical snapshots are not recalculated."""
from alembic import op
import sqlalchemy as sa

revision = 'b7e3c9a10562'
down_revision = 'a2d9f1b6c804'
branch_labels = None
depends_on = None


def upgrade():
    columns = {c['name'] for c in sa.inspect(op.get_bind()).get_columns('ticket_timing_snapshots')}
    if 'handling_person_days' not in columns:
        op.add_column('ticket_timing_snapshots', sa.Column('handling_person_days', sa.Float()))
    if 'effort_rule' not in columns:
        op.add_column('ticket_timing_snapshots', sa.Column(
            'effort_rule', sa.String(32), nullable=False, server_default='legacy_hours_v1'))


def downgrade():
    columns = {c['name'] for c in sa.inspect(op.get_bind()).get_columns('ticket_timing_snapshots')}
    with op.batch_alter_table('ticket_timing_snapshots') as batch:
        for name in ('handling_person_days', 'effort_rule'):
            if name in columns:
                batch.drop_column(name)
