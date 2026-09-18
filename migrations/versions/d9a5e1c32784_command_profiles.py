"""Versioned device command sheets."""
from alembic import op
import sqlalchemy as sa

revision = 'd9a5e1c32784'
down_revision = 'c8f4d0b21673'
branch_labels = None
depends_on = None


def upgrade():
    if 'device_command_profiles' in sa.inspect(op.get_bind()).get_table_names():
        return
    op.create_table('device_command_profiles',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('parent_id', sa.Integer(), sa.ForeignKey('device_command_profiles.id')),
        sa.Column('name', sa.String(128), nullable=False),
        sa.Column('vendor', sa.String(64), nullable=False),
        sa.Column('model', sa.String(128), nullable=False),
        sa.Column('firmware', sa.String(128), nullable=False),
        sa.Column('manual_source', sa.String(500), nullable=False),
        sa.Column('validation_note', sa.String(1000), nullable=False),
        sa.Column('baud_rate', sa.Integer(), nullable=False),
        sa.Column('encoding', sa.String(16), nullable=False),
        sa.Column('commands_json', sa.Text(), nullable=False),
        sa.Column('author_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('published_by', sa.Integer(), sa.ForeignKey('users.id')),
        sa.Column('published_at', sa.DateTime()),
        sa.Column('disabled_at', sa.DateTime()),
        sa.Column('created_at', sa.DateTime(), nullable=False))
    op.create_index('ix_device_command_profiles_model', 'device_command_profiles', ['model'])
    op.create_index('ix_device_command_profiles_published_at', 'device_command_profiles', ['published_at'])


def downgrade():
    if 'device_command_profiles' in sa.inspect(op.get_bind()).get_table_names():
        op.drop_table('device_command_profiles')
