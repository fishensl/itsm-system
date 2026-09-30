"""Append correction evidence without rewriting historical execution events."""
from alembic import op
import sqlalchemy as sa

revision = 'b3e9c5a76128'
down_revision = 'a2d8b4f65017'
branch_labels = None
depends_on = None


def upgrade():
    if 'legacy_timing_json' not in {c['name'] for c in sa.inspect(op.get_bind()).get_columns('execution_segments')}:
        op.add_column('execution_segments', sa.Column('legacy_timing_json', sa.Text(), nullable=False, server_default='{}'))
    columns = {c['name'] for c in sa.inspect(op.get_bind()).get_columns('execution_phase_events')}
    for column in (
        sa.Column('recorded_at', sa.DateTime(), nullable=True),
        sa.Column('previous_at', sa.DateTime(), nullable=True),
        sa.Column('source', sa.String(16), nullable=False, server_default='clock'),
        sa.Column('reason', sa.String(500), nullable=False, server_default=''),
    ):
        if column.name not in columns:
            op.add_column('execution_phase_events', column)


def downgrade():
    if 'legacy_timing_json' in {c['name'] for c in sa.inspect(op.get_bind()).get_columns('execution_segments')}:
        op.drop_column('execution_segments', 'legacy_timing_json')
    columns = {c['name'] for c in sa.inspect(op.get_bind()).get_columns('execution_phase_events')}
    for name in ('reason', 'source', 'previous_at', 'recorded_at'):
        if name in columns:
            op.drop_column('execution_phase_events', name)
