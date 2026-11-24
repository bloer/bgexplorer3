""" The command line tools for user accounts and versions """
import unittest
import mongoengine
from click.testing import CliRunner
from unittest import mock
from bgexplorer.cli import cli, jobs_cli, schema_cli, versions_cli
from bgexplorer.models import schema
from bgexplorer.models.schema import SCHEMA_VERSION
from bgexplorer.models.users import User, Role
from bgexplorer.versioning import control as vc
from bgexplorer.versioning.verdoc import versioned_classes
from bgexplorer.models.settings import VersionSettings, get_settings
from bgexplorer.versioning.record import VersionRecord, get_record
from bgexplorer.versioning.history import VersionEvent
from bgexplorer.versioning.diff import diff_versions
from tests.test_versionfile import make_model
from tests.dbutil import TEST_MONGODB_URI, check_test_db

PASSWORD = 'correct horse'


class TestCli(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        check_test_db()

    def setUp(self):
        # the same connection settings as the commands use
        mongoengine.connect(host=TEST_MONGODB_URI)
        self.addCleanup(mongoengine.disconnect)
        User.drop_collection()

    def invoke(self, *args, input=None):
        # no app or configuration, so no SECRET_KEY
        env = {'FLASK_SECRET_KEY': None, 'BGEXPLORER_CONFIG': None}
        return CliRunner().invoke(cli, ['--uri', TEST_MONGODB_URI, *args],
                                  input=input, env=env)

    def test_create(self):
        result = self.invoke('create', 'root', '--role', 'site_admin',
                             input=f'{PASSWORD}\n{PASSWORD}\n')
        self.assertEqual(result.exit_code, 0, result.output)
        user = User.objects.get(name='root')
        self.assertIs(user.role, Role.site_admin)
        self.assertTrue(user.check_password(PASSWORD))
        self.assertNotIn(PASSWORD, result.output)
        result = self.invoke('create', 'root', '--password', PASSWORD)
        self.assertNotEqual(result.exit_code, 0)
        self.assertIn('already a user', result.output)
        result = self.invoke('create', 'u2', '--password', 'short')
        self.assertNotEqual(result.exit_code, 0)
        self.assertIn('at least 8', result.output)
        result = self.invoke('create', 'u3', '--role', 'boss',
                             '--password', PASSWORD)
        self.assertNotEqual(result.exit_code, 0)
        self.assertEqual(User.objects.count(), 1)
        result = self.invoke('create', 'u4', '--password', PASSWORD)
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertIs(User.objects.get(name='u4').role, Role.viewer)

    def test_set_password(self):
        user = User(name='u1')
        user.set_password(PASSWORD)
        user.save()
        result = self.invoke('set-password', 'u1',
                             input='battery staple\nbattery staple\n')
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertTrue(User.objects.get().check_password('battery staple'))
        result = self.invoke('set-password', 'nobody', '--password', PASSWORD)
        self.assertNotEqual(result.exit_code, 0)
        self.assertIn('No user', result.output)

    def test_uri_env(self):
        result = CliRunner().invoke(
            cli, ['create', 'u1', '--password', PASSWORD],
            env={'FLASK_MONGODB_URI': TEST_MONGODB_URI})
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertEqual(User.objects.get().name, 'u1')


if __name__ == '__main__':
    unittest.main()


class TestVersionsCli(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        check_test_db()

    def setUp(self):
        mongoengine.connect(host=TEST_MONGODB_URI)
        self.addCleanup(mongoengine.disconnect)
        for cls in [VersionRecord, VersionEvent] + versioned_classes():
            cls.drop_collection()
        make_model('src')

    def invoke(self, *args, input=None):
        env = {'FLASK_SECRET_KEY': None, 'BGEXPLORER_CONFIG': None}
        return CliRunner().invoke(versions_cli,
                                  ['--uri', TEST_MONGODB_URI, *args],
                                  input=input, env=env)

    def test_export_import(self):
        with CliRunner().isolated_filesystem():
            result = self.invoke('export', 'src')
            self.assertEqual(result.exit_code, 0, result.output)
            self.assertIn('3 Component', result.output)
            with open('src.bgx.tar.gz', 'rb') as f:
                self.assertEqual(f.read(2), b'\x1f\x8b')
            result = self.invoke('import', 'src.bgx.tar.gz', '--name', 'copy',
                                 '--tag', '--description', 'from the cli')
            self.assertEqual(result.exit_code, 0, result.output)
            record = get_record('copy')
            self.assertFalse(record.editable)
            self.assertEqual(record.description, 'from the cli')
            self.assertFalse(diff_versions('src', 'copy').changed)
            result = self.invoke('list')
            self.assertIn('copy\ttag\tfrom the cli', result.output)
            # refusals
            result = self.invoke('import', 'src.bgx.tar.gz', '--name', 'copy')
            self.assertNotEqual(result.exit_code, 0)
            self.assertIn('already a version', result.output)
            with open('bad.tar.gz', 'wb') as f:
                f.write(b'junk')
            result = self.invoke('import', 'bad.tar.gz', '--name', 'new')
            self.assertNotEqual(result.exit_code, 0)
            self.assertIn('Not a version file', result.output)
            result = self.invoke('export', 'nosuch')
            self.assertNotEqual(result.exit_code, 0)
            self.assertIn("No version named 'nosuch'", result.output)

    def test_stdout(self):
        result = CliRunner().invoke(
            versions_cli, ['--uri', TEST_MONGODB_URI, 'export', 'src',
                           '-o', '-'],
            env={'FLASK_SECRET_KEY': None, 'BGEXPLORER_CONFIG': None})
        self.assertEqual(result.exit_code, 0, result.stderr)
        self.assertEqual(result.stdout_bytes[:2], b'\x1f\x8b')
        result = self.invoke('import', '-', '--name', 'piped',
                             input=result.stdout_bytes)
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertTrue(vc.version_exists('piped'))


class TestSchemaCli(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        check_test_db()

    def setUp(self):
        # the same connection settings as the commands use
        mongoengine.connect(host=TEST_MONGODB_URI)
        self.addCleanup(mongoengine.disconnect)
        self.db = mongoengine.get_db()
        self.db.client.drop_database(self.db.name)
        self.db['user'].insert_one({'name': 'someone'})
        self.db['source_term'].insert_one({'version_tags': ['v']})
        self.db['source_term'].create_index('placement_ids')

    def invoke(self, *args):
        return CliRunner().invoke(schema_cli,
                                  ['--uri', TEST_MONGODB_URI, *args])

    def with_migration(self):
        """ Pretend that this bgexplorer is one version newer and needs a data
        migration, which adds a document to the collection `migrated`
        """
        def migrate(db):
            db['migrated'].insert_one({'ran': True})
        for patch in (mock.patch.dict(schema._migrations, {1: migrate}),
                      mock.patch.object(schema, 'SCHEMA_VERSION', 2)):
            patch.start()
            self.addCleanup(patch.stop)

    def test_status_changes_nothing(self):
        result = self.invoke('status')
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertIn('taken to be at the baseline', result.output)
        self.assertIn('Would drop index source_term.placement_ids_1',
                      result.output)
        self.assertIsNone(self.db['version_info'].find_one())
        self.assertIn('placement_ids_1',
                      self.db['source_term'].index_information())

    def test_status_says_a_migration_is_pending(self):
        self.with_migration()
        result = self.invoke('status')
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertIn('Would run migration 1 -> 2', result.output)
        self.assertIn("refuse to start until you run "
                      "'bgexplorer-schema upgrade'", result.output)
        self.assertNotIn('migrated', self.db.list_collection_names())
        self.assertIsNone(self.db['version_info'].find_one())

    def test_upgrade_then_up_to_date(self):
        result = self.invoke('upgrade')
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertIn('Dropped index source_term.placement_ids_1',
                      result.output)
        self.assertNotIn('placement_ids_1',
                         self.db['source_term'].index_information())
        result = self.invoke('upgrade')
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertIn('Already up to date', result.output)
        result = self.invoke('status')
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertIn('Up to date', result.output)

    def test_upgrade_runs_pending_migrations(self):
        self.with_migration()
        result = self.invoke('upgrade')
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertIn('Ran migration 1 -> 2', result.output)
        self.assertEqual(self.db['migrated'].count_documents({}), 1)
        self.assertEqual(self.db['version_info'].find_one()['version'], 2)
        self.assertIn('Already up to date', self.invoke('upgrade').output)
        self.assertEqual(self.db['migrated'].count_documents({}), 1)

    def test_upgrade_can_keep_stale_indexes(self):
        result = self.invoke('upgrade', '--keep-stale-indexes')
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertIn('Kept index source_term.placement_ids_1', result.output)
        self.assertIn('placement_ids_1',
                      self.db['source_term'].index_information())

    def test_newer_database_is_an_error_not_a_traceback(self):
        self.db['version_info'].insert_one(
            {'_id': 'schema', 'version': SCHEMA_VERSION + 1, 'lock': None})
        for command in ('status', 'upgrade'):
            result = self.invoke(command)
            self.assertNotEqual(result.exit_code, 0)
            self.assertIn(f'schema version {SCHEMA_VERSION + 1}',
                          result.output)
            self.assertNotIn('Traceback', result.output)


class TestOtherCommandsCheckTheSchema(unittest.TestCase):
    """ The commands that open the database without starting the server
    (users, versions, jobs) must not write into one that needs a migration or
    is newer than this bgexplorer, and must say what to do """
    COMMANDS = (
        (cli, ['create', 'someone', '--password', 'correct-horse-battery']),
        (versions_cli, ['list']),
        (jobs_cli, ['list']))

    @classmethod
    def setUpClass(cls):
        check_test_db()

    def setUp(self):
        mongoengine.connect(host=TEST_MONGODB_URI)
        self.addCleanup(mongoengine.disconnect)
        self.db = mongoengine.get_db()
        self.db.client.drop_database(self.db.name)
        self.db['source_term'].insert_one({'version_tags': ['v']})

    def run_commands(self):
        for group, args in self.COMMANDS:
            result = CliRunner().invoke(group, ['--uri', TEST_MONGODB_URI,
                                                *args])
            yield group.name, result

    def test_a_pending_migration_is_refused(self):
        with mock.patch.dict(schema._migrations, {1: lambda db: None}), \
                mock.patch.object(schema, 'SCHEMA_VERSION', 2):
            for name, result in self.run_commands():
                with self.subTest(command=name):
                    self.assertNotEqual(result.exit_code, 0, result.output)
                    self.assertIn('bgexplorer-schema upgrade', result.output)
                    self.assertNotIn('Traceback', result.output)
        self.assertEqual(self.db['user'].count_documents({}), 0)
        self.assertIsNone(self.db['version_info'].find_one())

    def test_a_newer_database_is_refused(self):
        self.db['version_info'].insert_one(
            {'_id': 'schema', 'version': SCHEMA_VERSION + 1, 'lock': None})
        for name, result in self.run_commands():
            with self.subTest(command=name):
                self.assertNotEqual(result.exit_code, 0, result.output)
                self.assertIn(f'schema version {SCHEMA_VERSION + 1}',
                              result.output)
        self.assertEqual(self.db['user'].count_documents({}), 0)

    def test_a_current_database_works(self):
        # recorded as current, so that this holds after SCHEMA_VERSION rises
        self.db['version_info'].insert_one(
            {'_id': 'schema', 'version': SCHEMA_VERSION, 'lock': None})
        for name, result in self.run_commands():
            with self.subTest(command=name):
                self.assertEqual(result.exit_code, 0, result.output)
        self.assertEqual(self.db['user'].count_documents({}), 1)
