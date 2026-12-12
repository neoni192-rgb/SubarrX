"""Persist the native Sonarr episode-file release group.

Revision ID: m003e9b7a2c5
Revises: n001e9b7a2c4
"""
from alembic import op
import sqlalchemy as sa

revision = 'm003e9b7a2c5'
down_revision = 'n001e9b7a2c4'
branch_labels = None
depends_on = None

TABLE = 'table_episodes'
COLUMN = 'release_group'


def _has_column():
    inspector = sa.inspect(op.get_bind())
    if TABLE not in inspector.get_table_names():
        return None
    return COLUMN in {column['name'] for column in inspector.get_columns(TABLE)}


def upgrade():
    if _has_column() is False:
        op.add_column(TABLE, sa.Column(COLUMN, sa.Text(), nullable=True))


def downgrade():
    if _has_column() is True:
        with op.batch_alter_table(TABLE) as batch:
            batch.drop_column(COLUMN)
