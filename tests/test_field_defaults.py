""" Derived fields, default exclusions of large fields and the spectra digest
"""
import unittest
from unittest import mock
import numpy as np
import mongoengine
from mongoengine import disconnect, queryset_manager
from bgexplorer.models.asymmetric import AsymmetricUncertainty
from bgexplorer.models.common import units
from bgexplorer.models.component import Assembly, Component
from bgexplorer.models.cosmogenic import ActivatedMaterial
from bgexplorer.models.emissionspec import EmissionSpec, EmissionSource
from bgexplorer.models.fields import HasAttachments, InlineAttachment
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
from bgexplorer.versioning.verdoc import (VersionedDocument, derived_fields,
                                          versioned_classes)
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


def scalar(value):
    return AsymmetricUncertainty(value, 0.) * units('dru/mBq')


def attachment(data=b'hello'):
    result = InlineAttachment(data=data, filename='hello.txt',
                              mimetype='text/plain', description='test')
    result.clean()
    return result


def all_versioned():
    """ Every versioned class, including the subclasses """
    found = {}
    todo = list(versioned_classes())
    while todo:
        cls = todo.pop()
        if cls.__name__ not in found:
            found[cls.__name__] = cls
            todo.extend(cls.__subclasses__())
    return found


class TestDefaultExclusions(DbTestCase):
    # `_loaded_fields` of each class's default queryset
    EXPECTED = {
        'Component': {'attachments.data': 0},
        'Assembly': {'attachments.data': 0},
        'EmissionSpec': {'attachments.data': 0},
        'RadonExposure': {'attachments.data': 0},
        'Assay': {'attachments.data': 0},
        'CosmogenicActivation': {'attachments.data': 0},
        'ActivatedMaterial': {'attachments.data': 0},
        'HitEfficiency': {'spectra': 0},
        'VersionSettings': {},
        'SourceTerm': {},
    }

    def test_every_versioned_class(self):
        found = {name: cls.objects._loaded_fields.as_dict()
                 for name, cls in all_versioned().items()}
        self.assertEqual(found, self.EXPECTED)

    def test_hitefficiency_leaves_spectra_out(self):
        make_hiteff(spectra=dict(s1=make_hist(), s2=make_hist(1)))
        he = HitEfficiency.select_version('main').get(source='K40')
        self.assertFalse(he.is_loaded('spectra'))
        self.assertEqual(he.spectra_keys, ['s1', 's2'])

    def test_mixin_before_versioned_document(self):
        for cls in (Component, EmissionSpec, ActivatedMaterial):
            mro = cls.__mro__
            self.assertLess(mro.index(HasAttachments),
                            mro.index(VersionedDocument))

    def test_all_fields_loads_everything(self):
        he = make_hiteff()
        self.assertEqual(
            HitEfficiency.objects.all_fields()._loaded_fields.as_dict(), {})
        self.assertTrue(HitEfficiency.objects.all_fields().get(
            id=he.id).is_loaded('spectra'))
        self.assertEqual(he.reload().is_loaded('spectra'), True)

    def test_managers_do_not_chain(self):
        """ Why HasAttachments' docstring warns: a class's own manager
        replaces the inherited one instead of adding to it
        """
        class ChainBase(mongoengine.Document):
            meta = {'allow_inheritance': True,
                    'collection': 'bgx_p2_chain'}
            a = mongoengine.StringField()
            b = mongoengine.StringField()

            @queryset_manager
            def objects(cls, qs):
                return qs.exclude('a')

        class ChainChild(ChainBase):
            @queryset_manager
            def objects(cls, qs):
                return qs.exclude('b')

        try:
            self.assertEqual(ChainBase.objects._loaded_fields.as_dict(),
                             {'a': 0})
            self.assertEqual(ChainChild.objects._loaded_fields.as_dict(),
                             {'b': 0})
        finally:
            ChainBase.drop_collection()

    def test_only_does_not_load_excluded_fields(self):
        """ `.only()` on top of a default exclude silently skips the field
        """
        he = make_hiteff()
        partial = HitEfficiency.objects.only('source', 'spectra').get(
            id=he.id)
        self.assertFalse(partial.is_loaded('spectra'))
        full = HitEfficiency.objects.all_fields().only(
            'source', 'spectra').get(id=he.id)
        self.assertEqual(list(full.spectra), ['s1'])

    def test_exclude_one_spectrum(self):
        he = make_hiteff(spectra=dict(s1=make_hist(), s2=make_hist(1)))
        part = HitEfficiency.objects.all_fields().exclude('spectra.s2').get(
            id=he.id)
        self.assertEqual(list(part.spectra), ['s1'])

    def test_partial_save_keeps_excluded_data(self):
        he = make_hiteff(scalars=dict(v1='1 dru/mBq'))
        before = raw(he)
        part = HitEfficiency.objects.get(id=he.id)
        part.scalars['v2'] = scalar(2.)
        part.save()
        after = raw(he)
        self.assertEqual(after['scalars_keys'], ['v1', 'v2'])
        self.assertEqual(after['spectra'], before['spectra'])
        self.assertEqual(after['spectra_keys'], ['s1'])

    def test_partial_save_keeps_attachment_data(self):
        c = Component(name='c', mass='1 kg',
                      attachments=[attachment()]).save()
        part = Component.objects.get(id=c.id)
        self.assertFalse(part.is_loaded('attachments'))
        self.assertEqual(part.attachments[0].filename, 'hello.txt')
        part.mass = '2 kg'
        part.save()
        stored = raw(c)
        self.assertEqual(stored['attachments'][0]['data'], b'hello')
        self.assertEqual(stored['attachments'][0]['size'], 5)

    def test_as_pymongo(self):
        c = Component(name='c', attachments=[attachment()]).save()
        stored = Component.objects(id=c.id).as_pymongo().get()
        self.assertNotIn('data', stored['attachments'][0])
        self.assertIn('etag', stored['attachments'][0])
        stored = Component.objects(id=c.id).all_fields().as_pymongo().get()
        self.assertEqual(stored['attachments'][0]['data'], b'hello')

    def test_subclasses_inherit(self):
        c = Assembly(name='a', attachments=[attachment()]).save()
        self.assertFalse(Assembly.objects.get(id=c.id).is_loaded(
            'attachments'))
        self.assertFalse(Component.objects.get(id=c.id).is_loaded(
            'attachments'))


class TestOwnedSpecClone(DbTestCase):
    """ Specs reached through a reference are partial, so the copies of
    their attachments must load them first
    """
    def stored_specs(self, name):
        return list(EmissionSpec._get_collection().find({'name': name}))

    def test_clone_copies_attachment_data(self):
        c = Component(name='c', mass='1 kg', location='c1').save()
        spec = c.add_owned_spec(EmissionSpec(name='own', sources=dict(
            K40='1 mBq/kg')))
        spec.modify(push__attachments=attachment())
        partial = Component.select_version('main').get(name='c')
        with self.assertRaisesRegex(ValueError, 'partly loaded'):
            partial.clone()
        fresh = Component.select_version('main').all_fields().get(name='c')
        copy = fresh.clone(name='c2')
        copy.save()
        stored = self.stored_specs('own')
        self.assertEqual(len(stored), 2)
        for doc in stored:
            self.assertEqual(doc['attachments'][0]['data'], b'hello')

    def test_make_specific_copies_attachment_data(self):
        shared = EmissionSpec(name='shared', sources=dict(
            K40='1 mBq/kg')).save()
        shared.modify(push__attachments=attachment())
        Component(name='c', mass='1 kg', specs=[shared]).save()
        fresh = Component.select_version('main').get(name='c')
        copy = fresh.make_specific(fresh.specs[0])
        self.assertEqual(copy.name, 'shared (c)')
        stored = self.stored_specs('shared (c)')
        self.assertEqual(len(stored), 1)
        self.assertEqual(stored[0]['attachments'][0]['data'], b'hello')


class TestBulkClonePage(AppTestCase):
    def test_bulk_clone_keeps_attachment_data(self):
        vc.create_version('main')
        c = Component(name='c', mass='1 kg',
                      attachments=[attachment()]).save()
        url = self.url('component.bulk_clone', 'main')
        response = self.client.post(url, json={'ids': [str(c.original_id)]})
        self.assertEqual(response.status_code, 200)
        copies = list(Component._get_collection().find({'name': 'c (copy)'}))
        self.assertEqual(len(copies), 1)
        self.assertEqual(copies[0]['attachments'][0]['data'], b'hello')
