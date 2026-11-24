""" Derived fields, default exclusions of large fields and the spectra digest
"""
import unittest
from unittest import mock
import numpy as np
from mongoengine import disconnect
from bgexplorer.models.asymmetric import AsymmetricUncertainty
from bgexplorer.models.common import units
from bgexplorer.models.component import Assembly, Component
from bgexplorer.models.emissionspec import EmissionSpec, EmissionSource
from bgexplorer.models.hiteff import (HitEfficiency, _check_rois, store_rois,
                                      with_spectra)
from bgexplorer.models.histogram import Histogram
from bgexplorer.models.importexport import import_documents
from bgexplorer.models.settings import SpectrumROI, get_settings
from bgexplorer.models.sourceterm import (SourceTerm, check_version_units,
                                          load_hiteffs)
from bgexplorer.models.termcalc import TermCalculator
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


class TestReaders(DbTestCase):
    def setUp(self):
        super().setUp()
        spec = EmissionSpec(name='e', sources=[
            EmissionSource(name='K40', rate='1 mBq/kg')]).save()
        Component(name='c', mass='1 kg', location='c1', specs=[spec]).save()
        self.h = make_hiteff(scalars=dict(v1='1 dru/mBq'),
                             spectra=dict(s1=make_hist(), s2=make_hist(1)))
        self.term = SourceTerm.objects.get(source__name='K40')
        self.config = get_settings('main').hiteffdbconfig

    def test_load_hiteffs(self):
        for spectra, expected in ((True, ['s1', 's2']), ('s1', ['s1']),
                                  ('s2', ['s2']), ('nope', [])):
            with self.subTest(spectra=spectra):
                he = load_hiteffs([self.term], spectra)[self.h.original_id]
                # a named spectrum is a partial load of `spectra`
                self.assertEqual(he.is_loaded('spectra'), spectra is True)
                self.assertEqual(sorted(he.spectra), expected)
                # all the other fields are there in every case
                self.assertIn('v1', he.scalars)
                self.assertEqual(sorted(he.spectra_keys), ['s1', 's2'])
        he = load_hiteffs([self.term], False)[self.h.original_id]
        self.assertFalse(he.is_loaded('spectra'))

    def test_termcalc_spectra(self):
        hiteffs = load_hiteffs([self.term])
        spectra = TermCalculator(self.config, hiteffs).spectra(self.term)
        self.assertEqual(sorted(spectra), ['s1', 's2'])

    def test_termcalc_raises_on_partial(self):
        calc = TermCalculator(self.config,
                              load_hiteffs([self.term], spectra=False))
        with self.assertRaisesRegex(ValueError, 'not loaded'):
            calc.spectra(self.term)
        # scalars never need them
        self.assertIn('v1', calc.scalars(self.term))

    def test_hit_blocks_spectra_raises_on_partial(self):
        calc = TermCalculator(self.config,
                              load_hiteffs([self.term], spectra=False))
        calc.hit_blocks(self.term)
        with self.assertRaisesRegex(ValueError, 'not loaded'):
            calc.hit_blocks(self.term, spectra=True)

    def test_termcalc_named_spectrum(self):
        calc = TermCalculator(self.config,
                              load_hiteffs([self.term], spectra='s1'))
        _, blocks = calc.hit_blocks(self.term, spectra='s1')
        self.assertEqual([sorted(block.values) for block in blocks], [['s1']])

    def test_termcalc_named_spectrum_raises_on_partial(self):
        calc = TermCalculator(self.config,
                              load_hiteffs([self.term], spectra=False))
        with self.assertRaisesRegex(ValueError, 'not loaded'):
            calc.hit_blocks(self.term, spectra='s1')
        # a name no hit efficiency has is just empty, loaded or not
        _, blocks = calc.hit_blocks(self.term, spectra='nope')
        self.assertEqual([block.values for block in blocks], [{}])

    def test_check_version_units_loads_spectra(self):
        self.assertEqual(check_version_units('main'), [])
        bad = make_hiteff(scalars=dict(v1='1 dru/mBq'),
                          spectra=dict(s1=make_hist()))
        # validation rejects this, so go around it
        bad.spectra['s1'] = make_hist(unit='kg')
        bad.save(validate=False)
        problems = check_version_units('main')
        self.assertEqual(len(problems), 1)
        self.assertIn(str(bad.id), problems[0])


class TestWithSpectra(DbTestCase):
    def setUp(self):
        super().setUp()
        self.h = make_hiteff(scalars=dict(v1='1 dru/mBq'),
                             spectra={'s1': make_hist(), 's2': make_hist(1),
                                      'a b': make_hist(2)})

    def load(self, names):
        query = HitEfficiency.select_version('main')(
            original_id=self.h.original_id)
        return with_spectra(query, names).get()

    def test_loads_everything_but_the_other_spectra(self):
        for names, expected in ((None, ['a b', 's1', 's2']), (['s1'], ['s1']),
                                (['s2', 'a b'], ['a b', 's2']), ([], []),
                                (['nope'], []), ({'s1'}, ['s1'])):
            with self.subTest(names=names):
                he = self.load(names)
                self.assertEqual(sorted(he.spectra), expected)
                self.assertEqual(he.source, 'K40')
                self.assertIn('v1', he.scalars)
                self.assertEqual(sorted(he.spectra_keys),
                                 ['a b', 's1', 's2'])
                self.assertEqual(he.is_loaded('spectra'), names is None)

    def test_names_that_are_not_projection_paths_load_everything(self):
        # such a name is accepted and stored today; a projection on it would
        # silently load nothing
        for name in ('x__y', 'p.q'):
            he = HitEfficiency.select_version('main').all_fields().get(
                original_id=self.h.original_id)
            he.add_spectrum(name, make_hist(3))
        for name in ('x__y', 'p.q', '$d', ''):
            with self.subTest(name=name):
                he = self.load([name])
                self.assertIn('s1', he.spectra)  # all of them
                if name in ('x__y', 'p.q'):
                    self.assertIn(name, he.spectra)

    def test_a_partial_save_keeps_the_other_spectra(self):
        he = self.load(['s1'])
        he.location = 'c2'
        he.save()
        stored = raw(HitEfficiency.select_version('main').get(
            original_id=self.h.original_id))
        self.assertEqual(sorted(stored['spectra']), ['a b', 's1', 's2'])
        self.assertEqual(stored['location'], 'c2')


class TestRoiLoads(DbTestCase):
    """ ROI work reads only the spectra the ROIs link to """
    def setUp(self):
        super().setUp()
        self.h = make_hiteff(spectra={'s1': make_hist(), 's2': make_hist(1),
                                      's3': make_hist(2)})
        self.roi = SpectrumROI(spectrum='s2', start=0 * units.keV,
                               stop=5 * units.keV, mode='integrate')
        self.seen = []
        original = SpectrumROI.evaluate

        def spy(roi, hiteff, store=True):
            self.seen.append(sorted(hiteff.spectra))
            return original(roi, hiteff, store)
        patcher = mock.patch.object(SpectrumROI, 'evaluate', spy)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_store_rois_loads_only_the_linked_spectrum(self):
        self.assertEqual(store_rois('main', [self.roi]), 1)
        self.assertEqual(self.seen, [['s2']])
        stored = raw(HitEfficiency.select_version('main').get())
        self.assertEqual(list(stored['rois']), [self.roi.key])
        # the spectra are untouched
        self.assertEqual(sorted(stored['spectra']), ['s1', 's2', 's3'])

    def test_check_rois_loads_only_the_linked_spectrum(self):
        _check_rois('main', [self.roi])
        self.assertEqual(self.seen, [['s2']])
