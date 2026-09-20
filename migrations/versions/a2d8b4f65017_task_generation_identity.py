"""Reserve automatic task periods independently of editable scheduling fields."""
from alembic import op
import sqlalchemy as sa

revision = 'a2d8b4f65017'
down_revision = 'f1c7a3e54906'
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    if 'auto_generation_key' not in {c['name'] for c in sa.inspect(bind).get_columns('inspection_tasks')}:
        op.add_column('inspection_tasks', sa.Column('auto_generation_key', sa.String(128), nullable=True))
    if 'uq_inspection_tasks_generation_key' not in {i['name'] for i in sa.inspect(bind).get_indexes('inspection_tasks')}:
        op.create_index('uq_inspection_tasks_generation_key', 'inspection_tasks', ['auto_generation_key'], unique=True)


def downgrade():
    bind = op.get_bind()
    if 'uq_inspection_tasks_generation_key' in {i['name'] for i in sa.inspect(bind).get_indexes('inspection_tasks')}:
        op.drop_index('uq_inspection_tasks_generation_key', table_name='inspection_tasks')
    if 'auto_generation_key' in {c['name'] for c in sa.inspect(bind).get_columns('inspection_tasks')}:
        op.drop_column('inspection_tasks', 'auto_generation_key')
