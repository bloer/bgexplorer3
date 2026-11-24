""" Tests of the schema version, migrations and index synchronisation """
import unittest

import mongoengine
from mongoengine import Document, StringField

from bgexplorer.models import schema
from bgexplorer.models.schema import (
    SchemaError, declared_indexes, ensure_schema, owned_classes)
from tests.dbutil import check_test_db, connect_test_db


class _ScratchDoc(Document):
    """ Not part of bgexplorer, so its collection must be left alone """
    name = StringField()
    meta = {'collection': 'scratch_doc', 'indexes': ['name']}


class SchemaTestCase(unittest.TestCase):
    """ An empty database, connected to mongoengine, with `self.db` for
    changing it behind the models' backs
    """
    @classmethod
    def setUpClass(cls):
        check_test_db()

    def setUp(self):
        connect_test_db()
        self.addCleanup(mongoengine.disconnect)
        self.db = mongoengine.get_db()
        self.db.client.drop_database(self.db.name)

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

    def test_assembly_index_is_kept_and_id_index_and_foreign_collections_untouched(self):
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
