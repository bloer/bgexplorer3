import unittest
from mongoengine import disconnect
from bgexplorer.application.documents import (DOCUMENT_CLASSES, load_document,
                                              subclass_named)
from bgexplorer.models.component import Assembly, Component
from bgexplorer.models.fields import InlineAttachment
from bgexplorer.versioning.control import create_version
from tests.dbutil import connect_test_db, reset_versioned


class TestLoadDocument(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        connect_test_db()

    @classmethod
    def tearDownClass(cls):
        disconnect()

    def setUp(self):
        reset_versioned()
        create_version('main')
        self.doc = Component(name='c1', attachments=[
            InlineAttachment(filename='a.txt', data=b'hello')]).save()
        self.objid = str(self.doc.original_id)

    def test_default_query_leaves_out_attachment_data(self):
        doc = load_document(Component, 'main', self.objid)
        self.assertEqual(doc.name, 'c1')
        self.assertEqual(doc.attachments[0].filename, 'a.txt')
        self.assertFalse(doc.attachments[0].data)

    def test_whole_loads_attachment_data(self):
        doc = load_document(Component, 'main', self.objid, whole=True)
        self.assertEqual(doc.attachments[0].data, b'hello')

    def test_subclass_gets_the_same_default_query(self):
        assembly = Assembly(name='a1', attachments=[
            InlineAttachment(filename='b.txt', data=b'bye')]).save()
        objid = str(assembly.original_id)
        self.assertFalse(
            load_document(Assembly, 'main', objid).attachments[0].data)
        self.assertEqual(
            load_document(Assembly, 'main', objid,
                          whole=True).attachments[0].data, b'bye')

    def test_unknown_or_malformed_id_raises_lookup_error(self):
        for objid in ('0' * 24, 'not-an-id'):
            with self.subTest(objid=objid):
                with self.assertRaisesRegex(LookupError, "in 'main'"):
                    load_document(Component, 'main', objid)

    def test_unknown_version_raises_lookup_error(self):
        with self.assertRaises(LookupError):
            load_document(Component, 'nope', self.objid)

    def test_registry(self):
        self.assertEqual(set(DOCUMENT_CLASSES),
                         {'Component', 'EmissionSpec', 'HitEfficiency',
                          'ActivatedMaterial'})
        self.assertIs(subclass_named(Component, 'assembly'), Assembly)
        with self.assertRaises(ValueError):
            subclass_named(Component, 'nonsense')


if __name__ == '__main__':
    unittest.main()
