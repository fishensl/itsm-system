"""Customer switch gates both automatic inspection generators."""
from alembic import op
import sqlalchemy as sa

revision = 'f1c7a3e54906'
down_revision = 'e0b6f2d43895'
branch_labels = None
depends_on = None


def upgrade():
    columns = {c['name'] for c in sa.inspect(op.get_bind()).get_columns('customers')}
    if 'auto_inspection_tasks' not in columns:
        op.add_column('customers', sa.Column('auto_inspection_tasks', sa.Boolean(),
                                          nullable=False, server_default=sa.true()))


def downgrade():
    columns = {c['name'] for c in sa.inspect(op.get_bind()).get_columns('customers')}
    if 'auto_inspection_tasks' in columns:
        op.drop_column('customers', 'auto_inspection_tasks')
