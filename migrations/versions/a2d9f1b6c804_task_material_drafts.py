"""Encrypted task material drafts, independent of submission versions."""
from alembic import op
import sqlalchemy as sa

revision = 'a2d9f1b6c804'
down_revision = 'f4d8a2c6b901'
branch_labels = None
depends_on = None


def upgrade():
    if 'task_material_drafts' not in sa.inspect(op.get_bind()).get_table_names():
        op.create_table('task_material_drafts',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('task_id', sa.Integer(), sa.ForeignKey('inspection_tasks.id'), nullable=False),
            sa.Column('user_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=False),
            sa.Column('payload_encrypted', sa.Text(), nullable=False),
            sa.Column('version', sa.Integer(), nullable=False),
            sa.Column('updated_at', sa.DateTime(), nullable=False),
            sa.UniqueConstraint('task_id', 'user_id', name='uq_task_material_draft_owner'))


def downgrade():
    if 'task_material_drafts' in sa.inspect(op.get_bind()).get_table_names():
        op.drop_table('task_material_drafts')
