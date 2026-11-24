""" Derived fields, default exclusions of large fields and the spectra digest
"""
import unittest
import numpy as np
from mongoengine import disconnect
from bgexplorer.models.asymmetric import AsymmetricUncertainty
from bgexplorer.models.common import units
from bgexplorer.models.component import Assembly, Component
from bgexplorer.models.hiteff import HitEfficiency
from bgexplorer.models.histogram import Histogram
from bgexplorer.models.importexport import import_documents
from bgexplorer.versioning import control as vc
from bgexplorer.versioning.history import VersionEvent
from bgexplorer.versioning.record import VersionRecord
from bgexplorer.versioning.verdoc import derived_fields, versioned_classes
from tests.dbutil import connect_test_db
from tests.test_app_components import AppTestCase


def make_hist(offset=0., unit='dru/mBq/keV', edges=10):
    """ A spectrum of `edges` bins that differ by `offset` """
    return Histogram(
        AsymmetricUncertainty(np.ones(edges) + offset, np.zeros(edges))
        * units(unit), np.arange(edges + 1) * units.keV)


def make_hiteff(**kwargs):
    kwargs.setdefault('source', 'K40')
    kwargs.setdefault('location', 'c1')
    kwargs.setdefault('spectra', dict(s1=make_hist()))
    return HitEfficiency(**kwargs).save()


def raw(doc):
    """ What is stored for `doc`, whatever the default fields """
    return type(doc)._get_collection().find_one({'_id': doc.id})


class DbTestCase(unittest.TestCase):
    """ A database with a version 'main' and nothing else """
    @classmethod
    def setUpClass(cls):
        connect_test_db()

    @classmethod
    def tearDownClass(cls):
        disconnect()

    def setUp(self):
        for cls in [VersionRecord, VersionEvent] + versioned_classes():
            cls.drop_collection()
        vc.create_version('main')


class TestDerivedFields(DbTestCase):
    def test_hitefficiency(self):
        self.assertEqual(sorted(derived_fields(HitEfficiency)),
                         ['rois', 'scalars_keys', 'spectra_keys'])

    def test_hierarchy_level(self):
        self.assertEqual(derived_fields(Component), ('hierarchy_level',))
        self.assertEqual(derived_fields(Assembly), ('hierarchy_level',))

    def test_not_derived(self):
        self.assertNotIn('spectra', derived_fields(HitEfficiency))
        self.assertNotIn('mass', derived_fields(Component))

    def test_rebuilt_on_save(self):
        h = make_hiteff(scalars=dict(v1='1 dru/mBq'))
        stored = raw(h)
        self.assertEqual(stored['scalars_keys'], ['v1'])
        self.assertEqual(stored['spectra_keys'], ['s1'])


class TestImportRebuildsDerived(DbTestCase):
    def test_import_documents(self):
        h = make_hiteff(scalars=dict(v1='1 dru/mBq'))
        son = raw(h)
        son.update(scalars_keys=['stale'], spectra_keys=['stale'],
                   rois={'stale': {'units': 'dru/mBq', 'str': '1 dru/mBq'}})
        vc.create_version('b', 'main')
        report = import_documents(HitEfficiency, [son], 'b')
        self.assertEqual(report.errors, [])
        self.assertEqual(len(report.created), 1)
        stored = raw(report.created[0])
        self.assertEqual(stored['scalars_keys'], ['v1'])
        self.assertEqual(stored['spectra_keys'], ['s1'])
        self.assertEqual(stored['rois'], {})


class TestImportRebuildsHierarchyLevel(DbTestCase):
    def test_a_stale_level_is_dropped(self):
        vc.create_version('b')
        for cls, name in ((Component, 'c'), (Assembly, 'a')):
            with self.subTest(cls=cls.__name__):
                son = raw(cls(name=name).save())
                son['hierarchy_level'] = 7
                report = import_documents(cls, [son], 'b')
                self.assertEqual(report.errors, [])
                self.assertEqual(
                    raw(report.created[0])['hierarchy_level'], 1)


class TestDerivedInTemplates(AppTestCase):
    def setUp(self):
        super().setUp()
        vc.create_version('main')
        self.h = make_hiteff(scalars=dict(v1='1 dru/mBq'))

    def test_view_hides_derived(self):
        url = self.url('hitefficiency.view', 'main', object=self.h)
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        html = self.html(response).lower()
        for name in derived_fields(HitEfficiency):
            with self.subTest(field=name):
                self.assertNotRegex(html, name.replace('_', '[ _]'))
        # the real content is still there
        self.assertIn('v1', html)
        self.assertIn('s1', html)
