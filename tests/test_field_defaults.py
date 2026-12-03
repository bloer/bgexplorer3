""" Derived fields, default exclusions of large fields and the spectra digest
"""
import unittest
from unittest import mock
import numpy as np
import mongoengine
from bson import Binary
from mongoengine import disconnect
from bgexplorer.models.asymmetric import AsymmetricUncertainty
from bgexplorer.models.common import units
from bgexplorer.models.component import Assembly, Component
from bgexplorer.models.cosmogenic import ActivatedMaterial
from bgexplorer.models.emissionspec import EmissionSpec, EmissionSource
from bgexplorer.models.fields import HasAttachments, InlineAttachment
from bgexplorer.models.hiteff import (HitEfficiency, _check_rois,
                                      spectrum_digest, store_rois,
                                      with_spectra)
from bgexplorer.models.histogram import Histogram
from bgexplorer.models.importexport import import_documents
from bgexplorer.models.schema import add_spectra_digest, add_spectra_keys
from bgexplorer.models.settings import SpectrumROI, get_settings
from bgexplorer.models.signals import after_import, rebuild_spectra_digests
from bgexplorer.models.sourceterm import (SourceTerm, check_version_units,
                                          load_hiteffs)
from bgexplorer.models.spectrafield import SpectrumNotLoaded
from bgexplorer.models.termcalc import TermCalculator
from bgexplorer.versioning import control as vc
from bgexplorer.versioning.diff import compare_document
from bgexplorer.versioning.history import VersionEvent
from bgexplorer.versioning.record import VersionRecord
from bgexplorer.versioning.verdoc import (VersionedDocument, derived_fields,
                                          versioned_classes)
from tests.dbutil import connect_test_db, reset_collections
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
        reset_collections(VersionRecord, VersionEvent, *versioned_classes())
        vc.create_version('main')


class TestDerivedFields(DbTestCase):
    def test_hitefficiency(self):
        self.assertEqual(sorted(derived_fields(HitEfficiency)),
                         ['rois', 'scalars_keys', 'spectra_digest',
                          'spectra_keys'])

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
                self.assertEqual(he.spectra.is_complete(), spectra is True)
                self.assertEqual(sorted(he.spectra.loaded()), expected)
                # all the other fields are there in every case
                self.assertIn('v1', he.scalars)
                self.assertEqual(sorted(he.spectra_keys), ['s1', 's2'])
        he = load_hiteffs([self.term], False)[self.h.original_id]
        self.assertFalse(he.spectra.is_complete())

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
        bad.spectra.set('s1', make_hist(unit='kg'))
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
                self.assertEqual(sorted(he.spectra.loaded()), expected)
                self.assertEqual(he.source, 'K40')
                self.assertIn('v1', he.scalars)
                self.assertEqual(sorted(he.spectra_keys),
                                 ['a b', 's1', 's2'])
                self.assertEqual(he.spectra.is_complete(), names is None)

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
            self.seen.append(sorted(hiteff.spectra.loaded()))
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
        self.assertFalse(he.spectra.is_complete())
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
            id=he.id).spectra.is_complete())
        # reload() ignores the default exclude, so it completes a partial one
        partial = HitEfficiency.objects.get(id=he.id)
        self.assertFalse(partial.spectra.is_complete())
        partial.reload()
        self.assertTrue(partial.spectra.is_complete())
        self.assertEqual(list(partial.spectra), ['s1'])

    def test_only_does_not_load_excluded_fields(self):
        """ `.only()` on top of a default exclude silently skips the field
        """
        he = make_hiteff()
        partial = HitEfficiency.objects.only('source', 'spectra').get(
            id=he.id)
        self.assertFalse(partial.spectra.is_complete())
        full = HitEfficiency.objects.all_fields().only(
            'source', 'spectra').get(id=he.id)
        self.assertEqual(full.spectra.loaded(), ['s1'])

    def test_exclude_one_spectrum(self):
        he = make_hiteff(spectra=dict(s1=make_hist(), s2=make_hist(1)))
        part = HitEfficiency.objects.all_fields().exclude('spectra.s2').get(
            id=he.id)
        self.assertEqual(part.spectra.loaded(), ['s1'])
        self.assertEqual(part.spectra.names(), ['s1', 's2'])

    def test_partial_save_keeps_excluded_data(self):
        he = make_hiteff(scalars=dict(v1='1 dru/mBq'))
        before = raw(he)
        part = HitEfficiency.objects.get(id=he.id)
        part.scalars['v2'] = scalar(2.)
        part.save()
        after = raw(he)
        self.assertEqual(after['scalars_keys'], ['v1', 'v2'])
        self.assertEqual(after['spectra'], before['spectra'])
        self.assertEqual(after['spectra_digest'], before['spectra_digest'])
        self.assertEqual(after['spectra_keys'], ['s1'])

    def test_partial_save_keeps_attachment_data(self):
        c = Component(name='c', mass='1 kg',
                      attachments=[attachment()]).save()
        part = Component.objects.get(id=c.id)
        self.assertFalse(part.attachments_loaded())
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
        self.assertFalse(Assembly.objects.get(id=c.id).attachments_loaded())
        self.assertFalse(Component.objects.get(id=c.id).attachments_loaded())


class TestAttachmentsLoaded(DbTestCase):
    """ Whether attachment data is there is read from the data, not from how
    the document was loaded, so it holds after a reload() too
    """
    def stored(self):
        return Component(name='c', mass='1 kg',
                         attachments=[attachment()]).save()

    def test_the_default_query_has_not_loaded_the_data(self):
        part = Component.objects.get(id=self.stored().id)
        self.assertFalse(part.attachments_loaded())
        self.assertEqual(part.attachments[0].filename, 'hello.txt')

    def test_whole_new_and_attachmentless_documents_are_loaded(self):
        c = self.stored()
        for doc in (Component.objects.all_fields().get(id=c.id), c,
                    Component(name='n'), Component(name='n', attachments=[]),
                    Component.objects.get(id=Component(name='m').save().id)):
            self.assertTrue(doc.attachments_loaded())

    def test_a_reloaded_document_is_loaded(self):
        part = Component.objects.get(id=self.stored().id)
        part.reload()
        self.assertTrue(part.attachments_loaded())
        self.assertEqual(part.attachments[0].data, b'hello')

    def test_load_attachments_loads_only_when_needed(self):
        part = Component.objects.get(id=self.stored().id)
        part.load_attachments()
        self.assertEqual(part.attachments[0].data, b'hello')
        with mock.patch.object(Component, 'reload') as reload:
            part.load_attachments()
        reload.assert_not_called()

    def test_clone_of_a_document_without_the_data_raises(self):
        part = Component.objects.get(id=self.stored().id)
        with self.assertRaisesRegex(ValueError, 'Attachment data was not'):
            part.clone()

    def test_clone_copies_the_data_once_loaded(self):
        c = self.stored()
        for load in (lambda: Component.objects.all_fields().get(id=c.id),
                     lambda: Component.objects.get(id=c.id)):
            doc = load()
            doc.load_attachments()
            copy = doc.clone(name='copy')
            self.assertEqual(bytes(copy.attachments[0].data), b'hello')

    def test_clone_of_a_partly_loaded_document_needs_no_flag(self):
        c = self.stored()
        part = Component.objects.all_fields().only('name', 'attachments'
                                                   ).get(id=c.id)
        self.assertEqual(
            bytes(part.clone(name='copy').attachments[0].data), b'hello')


class TestScalarsKeysOnPartialSave(DbTestCase):
    def test_a_save_that_loaded_only_the_source_keeps_the_keys(self):
        he = make_hiteff(scalars=dict(v1='1 dru/mBq', v2='2 dru/mBq'))
        part = HitEfficiency.objects.only('source', 'location').get(id=he.id)
        part.source = 'U238'
        part.save()
        stored = raw(he)
        self.assertEqual(stored['source'], 'U238')
        self.assertEqual(sorted(stored['scalars_keys']), ['v1', 'v2'])
        self.assertEqual(sorted(stored['scalars']), ['v1', 'v2'])

    def test_a_save_that_changed_the_scalars_updates_the_keys(self):
        he = make_hiteff(scalars=dict(v1='1 dru/mBq'))
        whole = HitEfficiency.objects.get(id=he.id)
        whole.scalars['v2'] = scalar(2.)
        del whole.scalars['v1']
        whole.save()
        self.assertEqual(raw(he)['scalars_keys'], ['v2'])


class TestOwnedSpecClone(DbTestCase):
    """ Specs reached through a reference are loaded without attachment
    data, so cloning them must load it first
    """
    def stored_specs(self, name):
        return list(EmissionSpec._get_collection().find({'name': name}))

    def test_clone_copies_attachment_data(self):
        c = Component(name='c', mass='1 kg', location='c1').save()
        spec = c.add_owned_spec(EmissionSpec(name='own', sources=dict(
            K40='1 mBq/kg')))
        spec.modify(push__attachments=attachment())
        # the component has no attachments of its own, so it clones from the
        # default query, and the copy of its spec loads the spec's data
        partial = Component.select_version('main').get(name='c')
        copy = partial.clone(name='c2')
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


class TestBulkCloneApi(AppTestCase):
    def test_bulk_clone_keeps_attachment_data(self):
        vc.create_version('main')
        c = Component(name='c', mass='1 kg',
                      attachments=[attachment()]).save()
        url = '/api/v1/versions/main/component/bulk/clone'
        response = self.client.post(url, json={'ids': [str(c.original_id)]})
        self.assertEqual(response.status_code, 200)
        copies = list(Component._get_collection().find({'name': 'c (copy)'}))
        self.assertEqual(len(copies), 1)
        self.assertEqual(copies[0]['attachments'][0]['data'], b'hello')


class TestDigestIsDerived(DbTestCase):
    def test_written_on_save(self):
        h = make_hiteff()
        self.assertEqual(raw(h)['spectra_digest'],
                         {'s1': spectrum_digest(make_hist())})

    def test_no_spectra_stores_an_empty_digest(self):
        """ An empty map is stored as `{}`, so it equals what is recomputed
        """
        h = make_hiteff(spectra={})
        self.assertEqual(raw(h)['spectra_digest'], {})
        self.assertEqual(rebuild_spectra_digests('main'), 0)

    def test_import_documents_recomputes(self):
        h = make_hiteff()
        son = raw(h)
        son['spectra_digest'] = {'stale': 'x'}
        vc.create_version('b', 'main')
        report = import_documents(HitEfficiency, [son], 'b')
        self.assertEqual(report.errors, [])
        self.assertEqual(raw(report.created[0])['spectra_digest'],
                         {'s1': spectrum_digest(make_hist())})

    def test_archive_import_rebuilds_digests(self):
        """ The archive import inserts raw documents, so clean() has not run
        """
        h = make_hiteff()
        HitEfficiency._get_collection().update_one(
            {'_id': h.id}, {'$unset': {'spectra_digest': ''}})
        self.assertNotIn('spectra_digest', raw(h))
        after_import('main')
        self.assertEqual(raw(h)['spectra_digest'],
                         {'s1': spectrum_digest(make_hist())})


class TestSpectraDigest(DbTestCase):
    def test_format(self):
        digest = spectrum_digest(make_hist())
        units_, bins, sha = digest.split(' ')
        self.assertEqual((units_, bins), ('dru/keV/mBq', 'keV'))
        self.assertRegex(sha, '^[0-9a-f]{40}$')
        self.assertEqual(spectrum_digest(None), 'none')

    def test_depends_on_content_only(self):
        # separately built spectra have different random variable ids
        self.assertEqual(spectrum_digest(make_hist()),
                         spectrum_digest(make_hist()))
        base = spectrum_digest(make_hist())
        self.assertNotEqual(base, spectrum_digest(make_hist(offset=1)))
        self.assertNotEqual(base, spectrum_digest(make_hist(unit='dru')))
        self.assertNotEqual(base, spectrum_digest(make_hist(edges=11)))
        shifted = Histogram(make_hist().hist,
                            (np.arange(11) + 1) * units.keV)
        self.assertNotEqual(base, spectrum_digest(shifted))
        wider = Histogram(make_hist().hist, np.arange(11) * units.eV)
        self.assertNotEqual(base, spectrum_digest(wider))

    def test_stored_digest_matches_raw_spectra(self):
        h = make_hiteff(spectra=dict(s1=make_hist(), s2=make_hist(1)))
        stored = raw(h)
        self.assertEqual(sorted(stored['spectra_digest']), ['s1', 's2'])
        self.assertEqual(HitEfficiency.digests_from_son(stored['spectra']),
                         stored['spectra_digest'])

    def test_updates_with_spectra(self):
        h = make_hiteff()
        full = HitEfficiency.objects.all_fields().get(id=h.id)
        full.add_spectrum('s2', make_hist(2))
        self.assertEqual(sorted(raw(h)['spectra_digest']), ['s1', 's2'])
        full.spectra.set('s1', make_hist(5))
        full.save()
        self.assertEqual(raw(h)['spectra_digest']['s1'],
                         spectrum_digest(make_hist(5)))

    def test_rebuild_only_updates_changed(self):
        h1 = make_hiteff(source='K40')
        h2 = make_hiteff(source='U238')
        coll = HitEfficiency._get_collection()
        coll.update_one({'_id': h1.id},
                        {'$set': {'spectra_digest': {'s1': 'stale'}}})
        before = raw(h2)
        self.assertEqual(rebuild_spectra_digests('main'), 1)
        self.assertEqual(raw(h1)['spectra_digest'],
                         {'s1': spectrum_digest(make_hist())})
        self.assertEqual(raw(h2), before)
        self.assertEqual(rebuild_spectra_digests('main'), 0)


class DigestDiffMixin:
    """ Two versions of a hit efficiency whose spectrum s1 differs """
    def make_versions(self):
        self.h = make_hiteff()
        vc.create_version('b', 'main')
        edited = HitEfficiency.select_version('b').all_fields().get(
            source='K40')
        edited.spectra.set('s1', make_hist(5))
        edited.save()
        self.old = spectrum_digest(make_hist())
        self.new = spectrum_digest(make_hist(5))


class TestDigestDiff(DigestDiffMixin, DbTestCase):
    def entries(self):
        result = compare_document(HitEfficiency, self.h.original_id,
                                  'main', 'b')
        return {entry.pathstr: entry for entry in result.entries}

    def test_changed_spectrum(self):
        self.make_versions()
        entries = self.entries()
        self.assertEqual(list(entries), ['spectra_digest.s1'])
        entry = entries['spectra_digest.s1']
        self.assertEqual((entry.kind, entry.left, entry.right),
                         ('changed', self.old, self.new))

    def test_diff_loads_no_spectra(self):
        self.make_versions()
        result = compare_document(HitEfficiency, self.h.original_id,
                                  'main', 'b')
        for doc in (result.left, result.right):
            self.assertFalse(doc.spectra.is_complete())

    def test_added_and_removed_spectra(self):
        self.make_versions()
        edited = HitEfficiency.select_version('b').all_fields().get(
            source='K40')
        edited.spectra.set('s2', make_hist(2))
        edited.save()
        entries = self.entries()
        self.assertEqual(entries['spectra_digest.s2'].kind, 'added')
        self.assertEqual(entries['spectra_digest.s2'].right,
                         spectrum_digest(make_hist(2)))
        result = compare_document(HitEfficiency, self.h.original_id,
                                  'b', 'main')
        kinds = {e.pathstr: e.kind for e in result.entries}
        self.assertEqual(kinds['spectra_digest.s2'], 'removed')

    def test_unit_change_is_visible(self):
        self.h = make_hiteff()
        vc.create_version('b', 'main')
        edited = HitEfficiency.select_version('b').all_fields().get(
            source='K40')
        edited.spectra.set('s1', make_hist(unit='dru/mBq/eV'))
        edited.save()
        entry = self.entries()['spectra_digest.s1']
        self.assertIn('dru/keV/mBq', entry.left)
        self.assertIn('dru/eV/mBq', entry.right)

    def test_scalar_edit_does_not_touch_spectra_entries(self):
        self.h = make_hiteff(scalars=dict(v1='1 dru/mBq'))
        vc.create_version('b', 'main')
        edited = HitEfficiency.select_version('b').get(source='K40')
        edited.scalars['v1'] = scalar(2.)
        edited.save()
        self.assertEqual(sorted(self.entries()), ['scalars.v1'])

    def test_missing_digest_is_a_difference_until_rebuilt(self):
        self.h = make_hiteff()
        vc.create_version('b', 'main')
        edited = HitEfficiency.select_version('b').get(source='K40')
        edited.scalars['v1'] = scalar(2.)
        edited.save()
        HitEfficiency._get_collection().update_one(
            {'_id': self.h.id}, {'$unset': {'spectra_digest': ''}})
        self.assertIn('spectra_digest.s1', self.entries())
        rebuild_spectra_digests('main')
        self.assertNotIn('spectra_digest.s1', self.entries())

    def test_spectrum_named_units_hides_per_name_entries(self):
        """ Known limit: diff treats a dict with a 'units' or 'str' key as
        one quantity, so with such a spectrum name the digests are compared
        as a whole instead of by spectrum
        """
        self.h = make_hiteff(spectra=dict(units=make_hist(), s1=make_hist()))
        vc.create_version('b', 'main')
        edited = HitEfficiency.select_version('b').all_fields().get(
            source='K40')
        edited.spectra.set('s1', make_hist(5))
        edited.save()
        entries = self.entries()
        self.assertEqual(list(entries), ['spectra_digest'])
        self.assertEqual(entries['spectra_digest'].kind, 'changed')


class TestDigestDiffPage(DigestDiffMixin, AppTestCase):
    def setUp(self):
        super().setUp()
        vc.create_version('main')
        self.make_versions()

    def test_diff_page_shows_digests(self):
        url = self.url('hitefficiency.diff', 'main',
                       itemid=str(self.h.original_id), other_version='b')
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        html = self.html(response)
        self.assertIn('spectra_digest.s1', html)
        self.assertIn(self.old, html)
        self.assertIn(self.new, html)


class TestMigrationAddSpectraDigest(DbTestCase):
    def test_backfills_and_drops_thumbnails(self):
        db = mongoengine.get_db()
        h = make_hiteff(spectra=dict(s1=make_hist(), s2=make_hist(1)))
        c = Component(name='c', attachments=[attachment()]).save()
        # a document as version 1 stored it
        db[HitEfficiency._get_collection_name()].update_one(
            {'_id': h.id}, {'$unset': {'spectra_digest': ''}})
        db[Component._get_collection_name()].update_one(
            {'_id': c.id},
            {'$set': {'attachments.0.thumbnail': Binary(b'thumb')}})
        old_h, old_c = raw(h), raw(c)
        self.assertNotIn('spectra_digest', old_h)
        self.assertIn('thumbnail', old_c['attachments'][0])

        add_spectra_digest(db)

        new_h, new_c = raw(h), raw(c)
        self.assertEqual(new_h['spectra_digest'],
                         {'s1': spectrum_digest(make_hist()),
                          's2': spectrum_digest(make_hist(1))})
        self.assertNotIn('thumbnail', new_c['attachments'][0])
        self.assertEqual(new_c['attachments'][0]['data'], b'hello')
        for old, new in ((old_h, new_h), (old_c, new_c)):
            for key in ('modified', 'revision', 'version_tags'):
                self.assertEqual(old[key], new[key])

    def test_rerunnable(self):
        db = mongoengine.get_db()
        h = make_hiteff()
        c = Component(name='c', attachments=[attachment()]).save()
        before = (raw(h), raw(c))
        add_spectra_digest(db)
        self.assertEqual((raw(h), raw(c)), before)

    def test_documents_without_spectra(self):
        db = mongoengine.get_db()
        h = make_hiteff(spectra={})
        db[HitEfficiency._get_collection_name()].update_one(
            {'_id': h.id}, {'$unset': {'spectra_digest': ''}})
        add_spectra_digest(db)
        self.assertEqual(raw(h)['spectra_digest'], {})

    def test_other_versions_documents_too(self):
        """ Every stored copy is migrated, whatever its version """
        db = mongoengine.get_db()
        h = make_hiteff()
        vc.create_version('b', 'main')
        edited = HitEfficiency.select_version('b').get(source='K40')
        edited.scalars['v1'] = scalar(2.)
        edited.save()
        db[HitEfficiency._get_collection_name()].update_many(
            {}, {'$unset': {'spectra_digest': ''}})
        add_spectra_digest(db)
        stored = list(HitEfficiency._get_collection().find())
        self.assertEqual(len(stored), 2)
        for doc in stored:
            self.assertEqual(doc['spectra_digest'],
                             {'s1': spectrum_digest(make_hist())})
        self.assertIn(h.id, {doc['_id'] for doc in stored})


class TestMigrationAddSpectraKeys(DbTestCase):
    def unset_keys(self, *docs):
        HitEfficiency._get_collection().update_many(
            {'_id': {'$in': [d.id for d in docs]}},
            {'$unset': {'spectra_keys': ''}})

    def test_backfills_from_the_stored_spectra(self):
        h = make_hiteff(spectra=dict(s1=make_hist(), s2=make_hist(1)))
        self.unset_keys(h)
        self.assertNotIn('spectra_keys', raw(h))
        add_spectra_keys(mongoengine.get_db())
        self.assertEqual(raw(h)['spectra_keys'], ['s1', 's2'])

    def test_null_is_unknown_too(self):
        h = make_hiteff()
        HitEfficiency._get_collection().update_one(
            {'_id': h.id}, {'$set': {'spectra_keys': None}})
        add_spectra_keys(mongoengine.get_db())
        self.assertEqual(raw(h)['spectra_keys'], ['s1'])

    def test_documents_without_spectra(self):
        h = make_hiteff(spectra={})
        self.unset_keys(h)
        add_spectra_keys(mongoengine.get_db())
        self.assertEqual(raw(h)['spectra_keys'], [])

    def test_leaves_the_rest_alone_and_is_rerunnable(self):
        h = make_hiteff()
        other = make_hiteff(source='Co60')
        self.unset_keys(h)
        before, before_other = raw(h), raw(other)
        add_spectra_keys(mongoengine.get_db())
        add_spectra_keys(mongoengine.get_db())
        self.assertEqual(raw(other), before_other)
        after = raw(h)
        self.assertEqual(after.pop('spectra_keys'), ['s1'])
        self.assertEqual(after, before)

    def test_every_version_is_migrated(self):
        make_hiteff()
        vc.create_version('b', 'main')
        edited = HitEfficiency.select_version('b').get(source='K40')
        edited.scalars['v1'] = scalar(2.)
        edited.save()
        coll = HitEfficiency._get_collection()
        coll.update_many({}, {'$unset': {'spectra_keys': ''}})
        add_spectra_keys(mongoengine.get_db())
        self.assertEqual([d['spectra_keys'] for d in coll.find()],
                         [['s1'], ['s1']])

    def test_import_rebuilds_the_keys(self):
        h = make_hiteff()
        self.unset_keys(h)
        self.assertEqual(rebuild_spectra_digests('main'), 1)
        self.assertEqual(raw(h)['spectra_keys'], ['s1'])
        self.assertEqual(rebuild_spectra_digests('main'), 0)


class TestHitEffSpectra(DbTestCase):
    def test_new_document_answers_from_its_spectra(self):
        h = HitEfficiency(source='K40', location='c1',
                          spectra=dict(s1=make_hist(), s2=make_hist(1)))
        self.assertEqual(h.spectra.names(), ['s1', 's2'])
        self.assertTrue(h.spectra.is_complete())
        self.assertIsNone(h.spectra_keys)
        h.save()
        self.assertEqual(h.spectra_keys, ['s1', 's2'])
        self.assertEqual(raw(h)['spectra_keys'], ['s1', 's2'])

    def test_a_document_without_spectra_stores_an_empty_list(self):
        h = make_hiteff(spectra={})
        self.assertEqual(raw(h)['spectra_keys'], [])
        self.assertEqual(raw(h)['spectra_digest'], {})

    def test_default_query_knows_names_not_data(self):
        make_hiteff(spectra=dict(s1=make_hist(), s2=make_hist(1)))
        he = HitEfficiency.select_version('main').get(source='K40')
        self.assertEqual(he.spectra.names(), ['s1', 's2'])
        self.assertEqual(he.spectra.loaded(), [])
        self.assertFalse(he.spectra.is_complete())
        with self.assertRaises(SpectrumNotLoaded):
            he.spectra['s1']

    def test_metadata_save_keeps_spectra_and_rois(self):
        settings = get_settings('main')
        settings.hiteffdbconfig.rois = [SpectrumROI(
            spectrum='s1', start=0 * units.keV, stop=5 * units.keV,
            mode='integrate')]
        settings.save()
        he = make_hiteff()
        before = raw(he)
        self.assertEqual(len(before['rois']), 1)
        part = HitEfficiency.select_version('main').get(source='K40')
        part.nprimaries = 5
        part.save()
        after = raw(he)
        for key in ('spectra', 'spectra_keys', 'spectra_digest', 'rois'):
            self.assertEqual(after[key], before[key], key)
        self.assertEqual(after['nprimaries'], 5)

    def test_edits_need_every_spectrum_loaded(self):
        he = make_hiteff()
        before = raw(he)
        part = HitEfficiency.select_version('main').get(source='K40')
        with self.assertRaises(SpectrumNotLoaded):
            part.add_spectrum('s2', make_hist(1))
        with self.assertRaises(SpectrumNotLoaded):
            part.rename_spectrum('s1', 's3')
        with self.assertRaises(SpectrumNotLoaded):
            part.remove_spectrum('s1')
        self.assertEqual(raw(he), before)

    def test_edits_of_a_loaded_document_write_only_what_changed(self):
        he = make_hiteff(spectra=dict(s1=make_hist(), s2=make_hist(1)))
        whole = HitEfficiency.select_version('main').all_fields().get(
            source='K40')
        whole.add_spectrum('s3', make_hist(2))
        whole.rename_spectrum('s1', 'a1')
        whole.remove_spectrum('s2')
        stored = raw(he)
        self.assertEqual(sorted(stored['spectra']), ['a1', 's3'])
        self.assertEqual(sorted(stored['spectra_keys']), ['a1', 's3'])
        self.assertEqual(stored['spectra_digest'],
                         {'a1': spectrum_digest(make_hist()),
                          's3': spectrum_digest(make_hist(2))})

    def test_clone_needs_every_spectrum_loaded(self):
        he = make_hiteff()
        part = HitEfficiency.select_version('main').get(source='K40')
        with self.assertRaises(SpectrumNotLoaded):
            part.clone()
        whole = HitEfficiency.select_version('main').all_fields().get(
            source='K40')
        copy = whole.clone()
        self.assertEqual(copy.spectra.names(), ['s1'])
        self.assertIsNotNone(copy.spectra['s1'])
        self.assertNotEqual(copy.id, he.id)


class TestRoiGuards(DbTestCase):
    def setUp(self):
        super().setUp()
        self.roi = SpectrumROI(spectrum='s1', start=0 * units.keV,
                               stop=5 * units.keV, mode='integrate')
        self.h = make_hiteff(scalars=dict(v1='1 dru/mBq'))

    def test_evaluate_raises_on_partial(self):
        he = HitEfficiency.select_version('main').get(source='K40')
        with self.assertRaisesRegex(ValueError, 'not loaded'):
            self.roi.evaluate(he, store=False)
        he = HitEfficiency.select_version('main').all_fields().get(
            source='K40')
        self.assertIsNotNone(self.roi.evaluate(he, store=False))

    def test_evaluate_with_the_linked_spectrum_loaded(self):
        # the document has s1 and s2; the ROI links to s1
        he = HitEfficiency.select_version('main').all_fields().get(
            source='K40')
        he.add_spectrum('s2', make_hist(1))
        query = HitEfficiency.select_version('main')(source='K40')
        he = with_spectra(query, ['s1']).get()
        self.assertIsNotNone(self.roi.evaluate(he, store=False))
        other = SpectrumROI(spectrum='s2', start=0 * units.keV,
                            stop=5 * units.keV, mode='integrate')
        with self.assertRaisesRegex(ValueError, 'not loaded'):
            other.evaluate(he, store=False)

    def test_a_spectrum_that_does_not_exist_is_not_an_error(self):
        he = HitEfficiency.select_version('main').get(source='K40')
        missing = SpectrumROI(spectrum='nope', start=0 * units.keV,
                              stop=5 * units.keV, mode='integrate')
        self.assertIsNone(missing.evaluate(he, store=False))
        unlinked = SpectrumROI(start=0 * units.keV, stop=5 * units.keV,
                               mode='integrate')
        self.assertIsNone(unlinked.evaluate(he, store=False))

    def test_removing_a_linked_spectrum_does_not_trip_the_guard(self):
        settings = get_settings('main')
        settings.hiteffdbconfig.rois = [self.roi]
        settings.save()
        he = HitEfficiency.select_version('main').all_fields().get(
            source='K40')
        he.remove_spectrum('s1')
        stored = raw(HitEfficiency.select_version('main').get(source='K40'))
        # mongoengine stores no key for an empty list
        self.assertEqual(stored.get('spectra_keys', []), [])

    def test_saving_settings_stores_rois(self):
        settings = get_settings('main')
        settings.hiteffdbconfig.rois = [self.roi]
        settings.save()
        self.assertEqual(list(raw(self.h)['rois']), [self.roi.key])
