"""Regression tests for BZP-PERF-001 (no production configuration)."""
import importlib.util
import os
import pathlib
import tempfile
import unittest

import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations

ROOT = pathlib.Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location(
    'episode_path_index_migration',
    ROOT / 'migrations/versions/n001e9b7a2c4_episode_path_index.py')
M = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(M)


class IndexTests:
    def setUp(self):
        self.engine = sa.create_engine(self.url)
        self.addCleanup(self.engine.dispose)
        self.conn = self.engine.connect()
        self.addCleanup(self.conn.close)
        self.tx = self.conn.begin()
        self.addCleanup(self.tx.rollback)
        # The PostgreSQL lane must be a dedicated empty test database.
        self.assertFalse(sa.inspect(self.conn).has_table(M.TABLE))
        self.conn.exec_driver_sql(
            'CREATE TABLE table_episodes (id INTEGER PRIMARY KEY, '
            'arr_instance_id INTEGER, path TEXT NOT NULL, subtitles TEXT)')
        self.conn.exec_driver_sql(
            'CREATE INDEX ix_fixture_owner ON table_episodes (arr_instance_id)')

    def indexes(self):
        return {i['name']: i for i in sa.inspect(self.conn).get_indexes(M.TABLE)}

    def test_upgrade_downgrade_and_manual_index(self):
        with Operations.context(MigrationContext.configure(self.conn)):
            M.upgrade()
            M.upgrade()
            i = self.indexes()[M.NAME]
            self.assertEqual(i['column_names'], M.COLUMNS)
            self.assertFalse(i['unique'])
            M.downgrade()
            M.downgrade()
            self.assertNotIn(M.NAME, self.indexes())
            self.conn.exec_driver_sql(
                'CREATE INDEX ix_table_episodes_instance_path '
                'ON table_episodes (arr_instance_id, path)')
            M.upgrade()
            self.assertFalse(M.create_episode_path_index(self.conn))
            self.assertIn(M.NAME, self.indexes())

    def test_wrong_existing_definition_fails_without_replacing(self):
        self.conn.exec_driver_sql(
            'CREATE INDEX ix_table_episodes_instance_path ON table_episodes (path)')
        with self.assertRaises(RuntimeError):
            M.create_episode_path_index(self.conn)
        self.assertEqual(self.indexes()[M.NAME]['column_names'], ['path'])

    def test_partial_existing_definition_fails(self):
        self.conn.exec_driver_sql(
            'CREATE INDEX ix_table_episodes_instance_path '
            'ON table_episodes (arr_instance_id, path) WHERE arr_instance_id = 1')
        with self.assertRaises(RuntimeError):
            M.create_episode_path_index(self.conn)

    def test_missing_columns_defer_to_startup_repair(self):
        self.conn.exec_driver_sql('DROP TABLE table_episodes')
        self.assertFalse(M.create_episode_path_index(self.conn))
        self.conn.exec_driver_sql('CREATE TABLE table_episodes (id INTEGER PRIMARY KEY)')
        self.assertFalse(M.create_episode_path_index(self.conn))

    def test_query_plan_and_duplicate_paths(self):
        self.conn.execute(sa.text(
            'INSERT INTO table_episodes (id, arr_instance_id, path, subtitles) '
            'VALUES (:id, :owner, :path, :sub)'), [
                dict(id=i, owner=1, path=f'/synthetic/episode-{i}.mkv', sub='[]')
                for i in range(1, 12001)])
        path = '/synthetic/episode-6000.mkv'
        self.conn.execute(sa.text(
            'INSERT INTO table_episodes (id, arr_instance_id, path, subtitles) '
            'VALUES (:id, :owner, :path, :sub)'), [
                dict(id=12001, owner=1, path=path, sub='[]'),
                dict(id=12002, owner=2, path=path, sub='[]')])
        self.assertTrue(M.create_episode_path_index(self.conn))
        self.conn.exec_driver_sql('ANALYZE table_episodes')
        query = 'SELECT id FROM table_episodes WHERE arr_instance_id = :owner AND path = :path'
        args = {'owner': 1, 'path': path}
        self.assertEqual(sorted(self.conn.execute(sa.text(query), args).scalars()), [6000, 12001])
        self.assertEqual(list(self.conn.execute(sa.text(query), dict(args, owner=2)).scalars()), [12002])
        explain = 'EXPLAIN QUERY PLAN ' if self.conn.dialect.name == 'sqlite' else 'EXPLAIN '
        plan = str(self.conn.execute(sa.text(explain + query), args).fetchall())
        self.assertIn(M.NAME, plan)
        self.assertTrue('path=?' in plan if self.conn.dialect.name == 'sqlite' else 'path' in plan, plan)


class TestSQLite(IndexTests, unittest.TestCase):
    url = 'sqlite:///:memory:'


@unittest.skipUnless(os.environ.get('BZP_TEST_POSTGRES_URL'), 'dedicated PostgreSQL lane not configured')
class TestPostgreSQL(IndexTests, unittest.TestCase):
    url = os.environ.get('BZP_TEST_POSTGRES_URL')

    def setUp(self):
        self.assertEqual(sa.engine.make_url(self.url).database, 'bazarr_perf_test')
        super().setUp()


class TestFreshMetadata(unittest.TestCase):
    def test_actual_model_creates_index(self):
        import subprocess
        import sys
        # A child process keeps app imports and config paths from leaking into
        # the rest of the upstream pytest suite.
        with tempfile.TemporaryDirectory(prefix='bzp-index-test-') as root:
            for name in ('db', 'config', 'log', 'cache', 'backup', 'restore'):
                pathlib.Path(root, name).mkdir()
            env = dict(os.environ, BAZARR_CONFIG_DIR=root, NO_CLI='true',
                       SZ_USER_AGENT='test', BAZARR_VERSION='test',
                       PYTHONPATH=os.pathsep.join([str(ROOT / 'bazarr'),
                                                  str(ROOT / 'custom_libs')]))
            code = (
                'from app.database import Base; import sqlalchemy as sa; '
                'engine = sa.create_engine("sqlite:///:memory:"); '
                'Base.metadata.create_all(engine); '
                'indexes = {i["name"]: i for i in sa.inspect(engine).get_indexes("table_episodes")}; '
                'index = indexes["ix_table_episodes_instance_path"]; '
                'assert index["column_names"] == ["arr_instance_id", "path"]; '
                'assert not index["unique"]; engine.dispose()'
            )
            subprocess.run([sys.executable, '-c', code], cwd=ROOT, env=env,
                           check=True, timeout=120)


if __name__ == '__main__':
    unittest.main(verbosity=2)
