"""Index episode path lookups within their owning Sonarr instance.

Revision ID: n001e9b7a2c4
Revises: a7d3e9c1f428
"""
from alembic import op
import sqlalchemy as sa

revision = 'n001e9b7a2c4'
down_revision = 'a7d3e9c1f428'
branch_labels = None
depends_on = None

TABLE = 'table_episodes'
NAME = 'ix_table_episodes_instance_path'
COLUMNS = ['arr_instance_id', 'path']


def _existing(bind):
    inspector = sa.inspect(bind)
    if TABLE not in inspector.get_table_names():
        return False, None
    if not set(COLUMNS) <= {c['name'] for c in inspector.get_columns(TABLE)}:
        # Adopted schemas may still need startup column/index repair.
        return False, None
    index = next((i for i in inspector.get_indexes(TABLE) if i['name'] == NAME), None)
    if index is not None:
        options = index.get('dialect_options') or {}
        if (index.get('column_names') != COLUMNS or index.get('unique')
                or options.get('sqlite_where') is not None
                or options.get('postgresql_where') is not None
                or options.get('postgresql_using', 'btree') != 'btree'):
            raise RuntimeError(f'Unexpected definition of {NAME}; inspect before migrating')
    return True, index


def create_episode_path_index(bind):
    ready, existing = _existing(bind)
    if not ready or existing is not None:
        return False
    table = sa.Table(TABLE, sa.MetaData(), autoload_with=bind, resolve_fks=False)
    sa.Index(NAME, *(table.c[c] for c in COLUMNS)).create(bind)
    return True


def drop_episode_path_index(bind):
    ready, existing = _existing(bind)
    if not ready or existing is None:
        return False
    table = sa.Table(TABLE, sa.MetaData(), autoload_with=bind, resolve_fks=False)
    next(i for i in table.indexes if i.name == NAME).drop(bind)
    return True


def upgrade():
    create_episode_path_index(op.get_bind())


def downgrade():
    drop_episode_path_index(op.get_bind())
