""" The server syncs the indexes when it starts, and refuses to start if the
data needs a migration or is newer than the code. It never migrates.
"""
import ast
import contextlib
import os
import pathlib
import unittest
from unittest import mock

import mongoengine
import pymongo

from bgexplorer.application.app import create_app
from bgexplorer.models import schema
from bgexplorer.models.schema import MigrationPendingError, SchemaTooNewError
from tests.dbutil import TEST_MONGODB_URI, check_test_db
from tests.test_app import reset_database


class TestSchemaAtStart(unittest.TestCase):
    """ The schema is the one before any migration, with none registered
    (`self.isolation.close()` restores the real ones), so that these tests
    don't depend on what the real migrations do
    """
    config = {'MONGODB_URI': TEST_MONGODB_URI, 'TESTING': True,
              'LOGIN_DISABLED': True, 'WTF_CSRF_ENABLED': False}

    @classmethod
    def setUpClass(cls):
        check_test_db()

    def setUp(self):
        reset_database(drop=True)
        self.addCleanup(mongoengine.disconnect)
        client = pymongo.MongoClient(TEST_MONGODB_URI)
        self.addCleanup(client.close)
        self.db = client.get_default_database()
        self.isolation = contextlib.ExitStack()
        self.addCleanup(self.isolation.close)
        self.isolation.enter_context(
            mock.patch.dict(schema._migrations, {}, clear=True))
        self.isolation.enter_context(
            mock.patch.object(schema, 'SCHEMA_VERSION',
                              schema.BASELINE_VERSION))

    def make_old_database(self):
        self.db['user'].insert_one({'name': 'someone'})
        self.db['source_term'].insert_one({'version_tags': ['v']})
        self.db['source_term'].create_index('placement_ids')

    def collections_and_indexes(self):
        return {name: set(self.db[name].index_information())
                for name in self.db.list_collection_names()}

    def test_new_database_is_marked_current_with_indexes(self):
        create_app(config=self.config)
        self.assertEqual(self.db['version_info'].find_one()['version'],
                         schema.SCHEMA_VERSION)
        self.assertIn('slot_1', self.db['jobs'].index_information())

    def test_old_database_is_taken_as_the_baseline_and_loses_stale_indexes(
            self):
        self.make_old_database()
        create_app(config=self.config)
        names = self.db['source_term'].index_information()
        self.assertNotIn('placement_ids_1', names)
        self.assertIn('assemblyRoot_1', names)
        self.assertEqual(self.db['version_info'].find_one()['version'],
                         schema.BASELINE_VERSION)

    def test_stale_indexes_are_kept_if_configured(self):
        self.make_old_database()
        create_app(config={**self.config, 'SCHEMA_DROP_STALE_INDEXES': False})
        names = self.db['source_term'].index_information()
        self.assertIn('placement_ids_1', names)
        self.assertIn('assemblyRoot_1', names)

    def test_environment_can_keep_stale_indexes(self):
        self.make_old_database()
        with mock.patch.dict(
                os.environ, {'FLASK_SCHEMA_DROP_STALE_INDEXES': 'false'}):
            create_app(config=self.config)
        self.assertIn('placement_ids_1',
                      self.db['source_term'].index_information())

    def test_refuses_to_start_on_a_newer_database(self):
        self.make_old_database()
        self.db['version_info'].insert_one(
            {'_id': 'schema', 'version': schema.SCHEMA_VERSION + 1, 'lock': None})
        before = self.collections_and_indexes()
        with self.assertRaisesRegex(SchemaTooNewError,
                                    f'version {schema.SCHEMA_VERSION + 1}'):
            create_app(config=self.config)
        self.assertEqual(self.collections_and_indexes(), before)

    def test_refuses_to_start_while_a_migration_is_pending(self):
        """ and changes nothing: the old database stays unversioned, with
        its stale indexes, so that `bgexplorer-schema upgrade` finds it
        exactly as it was
        """
        self.make_old_database()
        before = self.collections_and_indexes()
        ran = []
        with mock.patch.dict(schema._migrations, {1: ran.append}), \
                mock.patch.object(schema, 'SCHEMA_VERSION', 2):
            with self.assertRaisesRegex(MigrationPendingError,
                                        'bgexplorer-schema upgrade'):
                create_app(config=self.config)
        self.assertEqual(ran, [])
        self.assertEqual(self.collections_and_indexes(), before)
        self.assertNotIn('version_info', self.db.list_collection_names())

    def test_the_real_migrations_are_pending_on_an_unversioned_database(self):
        self.make_old_database()
        self.isolation.close()
        before = self.collections_and_indexes()
        with self.assertRaisesRegex(MigrationPendingError,
                                    'bgexplorer-schema upgrade'):
            create_app(config=self.config)
        self.assertEqual(self.collections_and_indexes(), before)

    def test_starts_after_the_migration_was_run(self):
        self.make_old_database()
        mongoengine.connect(host=TEST_MONGODB_URI)
        with mock.patch.dict(schema._migrations, {1: lambda db: None}), \
                mock.patch.object(schema, 'SCHEMA_VERSION', 2):
            schema.upgrade_schema()
            create_app(config=self.config)
        self.assertEqual(self.db['version_info'].find_one()['version'], 2)


class TestOnlyTheCommandMigrates(unittest.TestCase):
    """ Nothing that runs when a server starts, or while it serves, may
    migrate data. Besides `schema.py` itself, only the module of the
    `bgexplorer-schema` command may use the functions that do.
    """
    MIGRATING = {'upgrade_schema', '_migrate'}
    ALLOWED = {'models/schema.py', 'cli.py'}

    def test_no_other_module_can_migrate(self):
        root = pathlib.Path(schema.__file__).parents[1]
        found = {}
        for path in root.rglob('*.py'):
            relative = path.relative_to(root).as_posix()
            for node in ast.walk(ast.parse(path.read_text())):
                if isinstance(node, ast.Name):
                    name = node.id
                elif isinstance(node, ast.Attribute):
                    name = node.attr
                elif isinstance(node, ast.alias):
                    name = node.name.split('.')[-1]
                else:
                    continue
                if name in self.MIGRATING:
                    found.setdefault(relative, set()).add(name)
        self.assertEqual(set(found) - self.ALLOWED, set(), found)
        # the command does use it, so the test is not vacuous
        self.assertIn('upgrade_schema', found.get('cli.py', ()))
