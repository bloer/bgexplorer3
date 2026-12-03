""" Tests of the schema version, migrations and index synchronisation """
import datetime
import threading
import unittest
from unittest import mock

import mongoengine
from mongoengine import Document, StringField

from bgexplorer.models import schema
from bgexplorer.models.schema import (
    BASELINE_VERSION, MigrationPendingError, SchemaError,
    SchemaTooNewError, check_schema, declared_indexes, ensure_schema,
    owned_classes, require_current_schema, upgrade_schema)
from tests.dbutil import check_test_db, connect_test_db


class _ScratchDoc(Document):
    """ Not part of bgexplorer, so its collection must be left alone """
    name = StringField()
    meta = {'collection': 'scratch_doc', 'indexes': ['name']}


def _info(db):
    return db['version_info'].find_one({'_id': 'schema'})


class SchemaTestCase(unittest.TestCase):
    """ An empty database, connected to mongoengine, with `self.db` for
    changing it behind the models' backs.

    The schema is the one before any migration, with none registered, so that
    the tests of the machinery don't depend on what the real migrations do.
    `TestRealMigrations` sets `isolate_registry` to False.
    """
    isolate_registry = True

    @classmethod
    def setUpClass(cls):
        check_test_db()

    def setUp(self):
        connect_test_db()
        self.addCleanup(mongoengine.disconnect)
        self.db = mongoengine.get_db()
        self.db.client.drop_database(self.db.name)
        self.calls = []
        if self.isolate_registry:
            for patch in (
                    mock.patch.dict(schema._migrations, {}, clear=True),
                    mock.patch.object(schema, 'SCHEMA_VERSION',
                                      BASELINE_VERSION)):
                patch.start()
                self.addCleanup(patch.stop)

    def make_old_database(self):
        """ What a database from before `version_info` looks like: data, and
        indexes that no model declares. Returns the stale index names.
        """
        self.db['user'].insert_one({'name': 'someone'})
        self.db['source_term'].insert_one({'version_tags': ['v'], 'x': 1})
        self.db['source_term'].create_index('placement_ids')
        self.db['source_term'].create_index('source.id')
        self.db['source_term'].create_index('assemblyPath')
        return ['placement_ids_1', 'source.id_1', 'assemblyPath_1']

    def index_names(self, collection):
        return set(self.db[collection].index_information())

    def all_indexes(self):
        return {name: self.index_names(name)
                for name in self.db.list_collection_names()}

    def at_version(self, version, **extra):
        self.db['version_info'].replace_one(
            {'_id': 'schema'},
            {'_id': 'schema', 'version': version, 'lock': None, **extra},
            upsert=True)

    def with_migrations(self, *from_versions):
        """ Make the schema as many versions newer as there are migrations,
        each one recording in `self.calls` that it ran and inserting a
        document into the collection `migrated`
        """
        def make(v):
            def run(db):
                self.calls.append(v)
                db['migrated'].insert_one({'from': v})
            return run
        for patch in (
                mock.patch.dict(schema._migrations,
                                {v: make(v) for v in from_versions}),
                mock.patch.object(schema, 'SCHEMA_VERSION',
                                  max(from_versions) + 1)):
            patch.start()
            self.addCleanup(patch.stop)


class TestDeclaredIndexes(SchemaTestCase):
    def test_owned_classes_are_grouped_by_collection(self):
        owned = owned_classes()
        for name in ('component', 'emission_spec', 'hit_efficiency', 'jobs',
                     'source_term', 'user', 'version_event', 'version_record',
                     'version_settings', 'calc_token'):
            self.assertIn(name, owned)
        names = {cls.__name__ for cls in owned['component']}
        self.assertIn('Assembly', names)
        self.assertIn('Component', names)

    def test_classes_outside_bgexplorer_are_not_owned(self):
        self.assertNotIn('scratch_doc', owned_classes())
        self.assertNotIn('version_info', owned_classes())

    def test_assembly_children_index_is_declared(self):
        # the review note called this index stale; Assembly.meta declares it
        declared = declared_indexes(owned_classes()['component'])
        self.assertIn((('_cls', 1), ('children.component', 1)), declared)

    def test_declared_indexes_are_what_mongoengine_creates(self):
        for name, classes in owned_classes().items():
            for cls in classes:
                cls.ensure_indexes()
            existing = {key: options for key, (_, options)
                        in schema._existing_indexes(self.db[name]).items()}
            self.assertEqual(existing, declared_indexes(classes), name)

    def test_options_are_compared(self):
        jobs = declared_indexes(owned_classes()['jobs'])
        self.assertEqual(jobs[(('slot', 1),)], (True, True, None))
        self.assertEqual(jobs[(('expires_at', 1),)], (False, False, 0))
        records = declared_indexes(owned_classes()['version_record'])
        self.assertEqual(records[(('version_tag', 1),)], (True, False, None))


class TestEnsureSchema(SchemaTestCase):
    def test_stale_indexes_are_dropped_and_declared_ones_created(self):
        stale = self.make_old_database()
        report = ensure_schema()
        self.assertCountEqual(
            report.dropped, [f'source_term.{name}' for name in stale])
        names = self.index_names('source_term')
        for name in stale:
            self.assertNotIn(name, names)
        self.assertIn('assemblyRoot_1', names)
        self.assertIn('version_tags_1_original_id_1', names)
        self.assertIn('version_record.version_tag_1', report.created)
        self.assertTrue(self.db['version_record'].index_information()
                        ['version_tag_1']['unique'])
        self.assertEqual(self.db['source_term'].count_documents({}), 1)

    def test_second_run_changes_nothing(self):
        self.make_old_database()
        ensure_schema()
        indexes = self.all_indexes()
        report = ensure_schema()
        self.assertFalse(report.changed)
        self.assertEqual(len(report.lines()), 1)
        self.assertEqual(self.all_indexes(), indexes)

    def test_assembly_index_is_kept_and_id_index_and_foreign_collections_untouched(self):  # noqa: E501
        self.make_old_database()
        self.db['component'].create_index(
            [('_cls', 1), ('children.component', 1)])
        self.db['scratch_doc'].insert_one({'name': 'a'})
        self.db['scratch_doc'].create_index('name')
        self.db['scratch_doc'].create_index('other')
        ensure_schema()
        self.assertIn('_cls_1_children.component_1',
                      self.index_names('component'))
        self.assertEqual(self.index_names('scratch_doc'),
                         {'_id_', 'name_1', 'other_1'})
        for name in self.db.list_collection_names():
            self.assertIn('_id_', self.index_names(name))

    def test_stale_indexes_can_be_kept(self):
        stale = self.make_old_database()
        report = ensure_schema(drop_stale_indexes=False)
        self.assertEqual(report.dropped, [])
        self.assertCountEqual(report.kept,
                              [f'source_term.{name}' for name in stale])
        self.assertLessEqual(set(stale), self.index_names('source_term'))
        self.assertIn('assemblyRoot_1', self.index_names('source_term'))

    def test_index_with_other_options_is_replaced(self):
        self.db['version_record'].insert_one({'version_tag': 'a'})
        self.db['version_record'].create_index('version_tag')
        report = ensure_schema()
        self.assertEqual(report.replaced, ['version_record.version_tag_1'])
        self.assertTrue(self.db['version_record'].index_information()
                        ['version_tag_1']['unique'])

    def test_index_that_cannot_be_built_is_reported_and_retried(self):
        self.db['version_record'].insert_many(
            [{'version_tag': 'same'}, {'version_tag': 'same'}])
        with self.assertRaisesRegex(SchemaError, 'version_record'):
            ensure_schema()
        self.db['version_record'].delete_one({'version_tag': 'same'})
        report = ensure_schema()
        self.assertIn('version_record.version_tag_1', report.created)
        self.assertTrue(self.db['version_record'].index_information()
                        ['version_tag_1']['unique'])


class TestSchemaVersion(SchemaTestCase):
    def test_new_database_is_marked_current(self):
        report = ensure_schema()
        self.assertTrue(report.fresh)
        self.assertIsNone(report.found)
        self.assertEqual(report.version, schema.SCHEMA_VERSION)
        self.assertEqual(report.migrations, [])
        self.assertEqual(_info(self.db)['version'], schema.SCHEMA_VERSION)
        self.assertIsNone(_info(self.db)['lock'])

    def test_database_with_data_and_no_version_is_taken_as_the_baseline(self):
        stale = self.make_old_database()
        report = ensure_schema()
        self.assertFalse(report.fresh)
        self.assertIsNone(report.found)
        self.assertTrue(report.changed)
        self.assertTrue(any('baseline' in line for line in report.lines()))
        self.assertEqual(_info(self.db)['version'], BASELINE_VERSION)
        self.assertFalse(set(stale) & self.index_names('source_term'))

    def test_second_run_changes_nothing(self):
        self.make_old_database()
        ensure_schema()
        before = _info(self.db)
        report = ensure_schema()
        self.assertFalse(report.changed)
        self.assertEqual(report.found, schema.SCHEMA_VERSION)
        self.assertEqual(report.lines(), [
            f"Database schema version: {schema.SCHEMA_VERSION}; "
            f"this bgexplorer: {schema.SCHEMA_VERSION}"])
        self.assertEqual(_info(self.db), before)

    def test_servers_starting_together_on_an_old_database(self):
        stale = self.make_old_database()
        errors = []

        def run():
            try:
                ensure_schema()
            except Exception as e:  # reported by the assertion below
                errors.append(e)
        threads = [threading.Thread(target=run) for _ in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(errors, [])
        self.assertEqual(_info(self.db)['version'], BASELINE_VERSION)
        self.assertFalse(set(stale) & self.index_names('source_term'))
        self.assertIn('assemblyRoot_1', self.index_names('source_term'))


class TestNewerDatabase(SchemaTestCase):
    def setUp(self):
        super().setUp()
        self.make_old_database()
        self.newer = {'_id': 'schema', 'version': schema.SCHEMA_VERSION + 1,
                      'lock': None}
        self.db['version_info'].insert_one(dict(self.newer))

    def test_is_refused_and_not_changed(self):
        before = self.all_indexes()
        with self.assertRaises(SchemaTooNewError) as caught:
            ensure_schema()
        message = str(caught.exception)
        self.assertIn(str(schema.SCHEMA_VERSION + 1), message)
        self.assertIn(str(schema.SCHEMA_VERSION), message)
        self.assertEqual(caught.exception.found, schema.SCHEMA_VERSION + 1)
        self.assertEqual(_info(self.db), self.newer)
        self.assertEqual(self.all_indexes(), before)


class TestPendingMigration(SchemaTestCase):
    """ The server never migrates; it refuses and says what to run """
    def assert_refused_and_unchanged(self):
        before = self.all_indexes()
        info = _info(self.db)
        with self.assertRaises(MigrationPendingError) as caught:
            ensure_schema()
        self.assertEqual(caught.exception.found, 1)
        self.assertEqual(caught.exception.expected, 2)
        self.assertIn('bgexplorer-schema upgrade', str(caught.exception))
        self.assertIn('version 1', str(caught.exception))
        self.assertEqual(self.calls, [])
        self.assertEqual(_info(self.db), info)
        self.assertEqual(self.all_indexes(), before)
        self.assertNotIn('migrated', self.db.list_collection_names())

    def test_database_with_a_recorded_version_is_refused(self):
        self.make_old_database()
        self.at_version(1)
        self.with_migrations(1)
        self.assert_refused_and_unchanged()

    def test_database_with_no_version_is_refused_and_not_stamped(self):
        self.make_old_database()
        self.with_migrations(1)
        self.assert_refused_and_unchanged()
        self.assertIsNone(_info(self.db))

    def test_says_when_a_migration_is_running(self):
        self.at_version(1, lock={'owner': 'other', 'at': schema._now()})
        self.with_migrations(1)
        with self.assertRaises(MigrationPendingError) as caught:
            ensure_schema()
        self.assertTrue(caught.exception.running)
        self.assertIn('in progress', str(caught.exception))

    def test_an_expired_lock_is_not_a_running_migration(self):
        long_ago = schema._now() - datetime.timedelta(
            seconds=schema.LOCK_TIMEOUT + 60)
        self.at_version(1, lock={'owner': 'dead', 'at': long_ago})
        self.with_migrations(1)
        with self.assertRaises(MigrationPendingError) as caught:
            ensure_schema()
        self.assertFalse(caught.exception.running)

    def test_a_version_without_a_migration_is_a_registry_error(self):
        with mock.patch.object(schema, 'SCHEMA_VERSION', 2):
            with self.assertRaisesRegex(SchemaError, r'No migration.*\[1\]'):
                ensure_schema()

    def test_migration_cannot_be_registered_twice(self):
        with mock.patch.dict(schema._migrations, {}, clear=True):
            schema.migration(1)(lambda db: None)
            with self.assertRaises(ValueError):
                schema.migration(1)(lambda db: None)


class TestRequireCurrentSchema(SchemaTestCase):
    """ What the command-line tools check: the same refusals as
    `ensure_schema`, and never a change """
    def snapshot(self):
        return self.db.list_collection_names(), self.all_indexes()

    def assert_unchanged(self, before):
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.calls, [])

    def test_new_database_passes_and_is_left_alone(self):
        before = self.snapshot()
        require_current_schema()
        self.assert_unchanged(before)
        self.assertIsNone(_info(self.db))

    def test_current_database_passes(self):
        ensure_schema()
        before = self.snapshot()
        require_current_schema()
        self.assert_unchanged(before)

    def test_unversioned_data_passes_while_no_migration_is_needed(self):
        self.make_old_database()
        before = self.snapshot()
        with mock.patch.object(schema, 'SCHEMA_VERSION', BASELINE_VERSION):
            require_current_schema()
        self.assert_unchanged(before)
        self.assertIsNone(_info(self.db))

    def test_pending_migration_is_refused_and_nothing_runs(self):
        self.make_old_database()
        self.at_version(1)
        self.with_migrations(1)
        before = self.snapshot()
        with self.assertRaisesRegex(MigrationPendingError,
                                    'bgexplorer-schema upgrade'):
            require_current_schema()
        self.assert_unchanged(before)

    def test_newer_database_is_refused(self):
        self.at_version(schema.SCHEMA_VERSION + 1)
        before = self.snapshot()
        with self.assertRaises(SchemaTooNewError):
            require_current_schema()
        self.assert_unchanged(before)


class TestMigrations(SchemaTestCase):
    def setUp(self):
        super().setUp()
        self.at_version(1)

    def test_pending_migrations_run_in_order_once(self):
        self.with_migrations(1, 2)
        report = upgrade_schema()
        self.assertEqual(self.calls, [1, 2])
        self.assertEqual(report.found, 1)
        self.assertEqual(report.migrations, [1, 2])
        self.assertEqual(_info(self.db)['version'], 3)
        self.assertIsNone(_info(self.db)['lock'])
        report = upgrade_schema()
        self.assertEqual(self.calls, [1, 2])
        self.assertEqual(report.migrations, [])
        self.assertFalse(report.changed)

    def test_upgrade_makes_the_server_start(self):
        self.with_migrations(1)
        with self.assertRaises(MigrationPendingError):
            ensure_schema()
        upgrade_schema()
        report = ensure_schema()
        self.assertFalse(report.changed)

    def test_database_with_no_version_migrates_from_the_baseline(self):
        self.db['version_info'].drop()
        stale = self.make_old_database()
        self.with_migrations(BASELINE_VERSION)
        report = upgrade_schema()
        self.assertIsNone(report.found)
        self.assertEqual(report.migrations, [BASELINE_VERSION])
        self.assertEqual(self.calls, [BASELINE_VERSION])
        self.assertEqual(_info(self.db)['version'], BASELINE_VERSION + 1)
        self.assertFalse(set(stale) & self.index_names('source_term'))

    def test_new_database_runs_no_migration(self):
        self.db['version_info'].drop()
        self.with_migrations(1)
        report = upgrade_schema()
        self.assertTrue(report.fresh)
        self.assertEqual(self.calls, [])
        self.assertEqual(_info(self.db)['version'], 2)

    def test_failed_migration_keeps_version_and_releases_lock(self):
        self.with_migrations(1)
        failing = mock.Mock(side_effect=ValueError('boom'))
        with mock.patch.dict(schema._migrations, {1: failing}):
            with self.assertRaisesRegex(SchemaError, 'version 1.*boom'):
                upgrade_schema()
        info = _info(self.db)
        self.assertEqual(info['version'], 1)
        self.assertIsNone(info['lock'])
        upgrade_schema()
        self.assertEqual(_info(self.db)['version'], 2)

    def test_refuses_while_another_process_migrates(self):
        self.with_migrations(1)
        started = schema._now()
        self.at_version(1, lock={'owner': 'other', 'at': started})
        with self.assertRaisesRegex(SchemaError, 'Another process'):
            upgrade_schema()
        self.assertEqual(self.calls, [])
        info = _info(self.db)
        self.assertEqual((info['version'], info['lock']['owner']),
                         (1, 'other'))

    def test_takes_over_an_expired_lock(self):
        self.with_migrations(1)
        long_ago = schema._now() - datetime.timedelta(
            seconds=schema.LOCK_TIMEOUT + 60)
        self.at_version(1, lock={'owner': 'dead', 'at': long_ago})
        report = upgrade_schema()
        self.assertEqual(self.calls, [1])
        self.assertEqual(report.migrations, [1])
        self.assertIsNone(_info(self.db)['lock'])

    def test_a_version_without_a_migration_is_a_registry_error(self):
        with mock.patch.object(schema, 'SCHEMA_VERSION', 2):
            with self.assertRaisesRegex(SchemaError, 'No migration'):
                check_schema()
            with self.assertRaisesRegex(SchemaError, 'No migration'):
                upgrade_schema()
        self.assertEqual(_info(self.db)['version'], 1)

    def test_concurrent_upgrades_migrate_once(self):
        self.with_migrations(1)
        original = schema._migrations[1]

        def migrate(db):
            threading.Event().wait(0.3)
            original(db)
        errors, reports = [], []

        def run():
            try:
                reports.append(upgrade_schema())
            except Exception as e:  # checked by the assertions below
                errors.append(e)
        with mock.patch.dict(schema._migrations, {1: migrate}):
            threads = [threading.Thread(target=run) for _ in range(3)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
        self.assertEqual(self.calls, [1])
        self.assertEqual(sum(bool(r.migrations) for r in reports), 1)
        for error in errors:
            self.assertRegex(str(error), 'Another process')
        self.assertEqual(len(errors) + len(reports), 3)
        self.assertEqual(_info(self.db)['version'], 2)


class TestCheckSchema(SchemaTestCase):
    def test_reports_without_changing_anything(self):
        stale = self.make_old_database()
        before = self.all_indexes()
        report = check_schema()
        self.assertFalse(report.applied)
        self.assertEqual(report.migrations, [])
        self.assertCountEqual(
            report.dropped, [f'source_term.{name}' for name in stale])
        self.assertTrue(any('Would drop' in line for line in report.lines()))
        self.assertIsNone(_info(self.db))
        self.assertEqual(self.all_indexes(), before)

    def test_reports_the_migrations_that_upgrade_would_run(self):
        self.make_old_database()
        self.with_migrations(1, 2)
        report = check_schema()
        self.assertEqual(report.migrations, [1, 2])
        self.assertIn('Would run migration 1 -> 2', report.lines())
        self.assertIn('Would run migration 2 -> 3', report.lines())
        self.assertEqual(self.calls, [])
        self.assertIsNone(_info(self.db))

    def test_new_database_needs_no_migration(self):
        self.with_migrations(1)
        report = check_schema()
        self.assertTrue(report.fresh)
        self.assertEqual(report.migrations, [])
        self.assertEqual(self.db.list_collection_names(), [])

    def test_newer_database_is_refused(self):
        self.db['version_info'].insert_one(
            {'_id': 'schema', 'version': schema.SCHEMA_VERSION + 1, 'lock': None})
        with self.assertRaises(SchemaTooNewError):
            check_schema()


class TestRealMigrations(SchemaTestCase):
    """ The migrations the application registers """
    isolate_registry = False

    def test_every_version_has_a_migration(self):
        schema._check_registry()
        self.assertEqual(sorted(schema._migrations),
                         list(range(BASELINE_VERSION, schema.SCHEMA_VERSION)))

    def test_upgrade_from_the_baseline_runs_them_all(self):
        self.at_version(BASELINE_VERSION)
        report = upgrade_schema()
        self.assertEqual(
            report.migrations,
            list(range(BASELINE_VERSION, schema.SCHEMA_VERSION)))
        self.assertEqual(_info(self.db)['version'], schema.SCHEMA_VERSION)
        self.assertIsNone(_info(self.db)['lock'])
        require_current_schema()
