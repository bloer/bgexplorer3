""" `revision` and `modified` track every change to the content of a document.

The ETag of a document in the API is made from its storage id and `revision`
(see `application/etag.py`), so a write path that doesn't increase `revision`
would let two clients overwrite each other's changes unnoticed. These tests
pin the paths that were audited: the ones that write through mongoengine, and
the two raw bulk writes. Changes of tags only, which don't change content,
are pinned not to count.
"""
import time
import unittest
import numpy as np
from mongoengine import disconnect
from bgexplorer.models.asymmetric import AsymmetricUncertainty
from bgexplorer.models.common import units
from bgexplorer.models.component import Component
from bgexplorer.models.emissionspec import EmissionSpec, EmissionSource
from bgexplorer.models.fields import InlineAttachment
from bgexplorer.models.hiteff import HitEfficiency
from bgexplorer.models.histogram import Histogram
from bgexplorer.models.settings import (SpectrumROI, VersionSettings,
                                        get_settings)
from bgexplorer.models.sourceterm import SourceTerm
from bgexplorer.versioning.control import (create_branch, create_tag,
                                           create_version, delete_version)
from tests.dbutil import connect_test_db, reset_versioned

TRACKED = (Component, EmissionSpec, HitEfficiency, SourceTerm,
           VersionSettings)


def stored(cls, **query) -> dict:
    """ The `_id`, `revision` and `modified` of the one document of `cls`
    that matches `query`, as stored """
    docs = list(cls._get_collection().find(
        query, {'revision': 1, 'modified': 1}))
    assert len(docs) == 1, f"{len(docs)} {cls.__name__} match {query}"
    return docs[0]


def everything() -> dict:
    """ {(collection, _id): (revision, modified)} for all the documents """
    return {(cls.__name__, doc['_id']): (doc['revision'], doc['modified'])
            for cls in TRACKED
            for doc in cls._get_collection().find(
                {}, {'revision': 1, 'modified': 1})}


class TrackingCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        connect_test_db()

    @classmethod
    def tearDownClass(cls):
        disconnect()

    def setUp(self):
        reset_versioned()
        create_version('main')

    def assertBumped(self, before: dict, after: dict):
        self.assertGreater(after['revision'], before['revision'])
        self.assertGreater(after['modified'], before['modified'])

    def assertSame(self, before: dict, after: dict):
        self.assertEqual(after['revision'], before['revision'])
        self.assertEqual(after['modified'], before['modified'])

    def changes(self, cls, action, **query):
        """ Run `action` and return the stored state of the document of
        `cls` matching `query` from before and after it """
        before = stored(cls, **query)
        # `modified` has millisecond resolution
        time.sleep(0.01)
        action()
        return before, stored(cls, **query)


class TestMongoengineWrites(TrackingCase):
    def setUp(self):
        super().setUp()
        self.c1 = Component(name='c1', comment='a').save()
        self.c2 = Component(name='c2', comment='a').save()

    def get(self, name='c1'):
        return Component.select_version('main').get(name=name)

    def test_save_with_a_change(self):
        def edit():
            obj = self.get()
            obj.comment = 'b'
            obj.save()
        self.assertBumped(*self.changes(Component, edit, name='c1'))

    def test_save_without_a_change(self):
        """ also counts, which is why an API update that changes nothing must
        not save: it would change the ETag """
        before, after = self.changes(Component, lambda: self.get().save(),
                                     name='c1')
        self.assertBumped(before, after)
        self.assertEqual(after['revision'], before['revision'] + 1)

    def test_queryset_update_of_one_document(self):
        before, after = self.changes(
            Component, lambda: Component.select_version('main').filter(
                name='c1').update(set__comment='c'), name='c1')
        self.assertBumped(before, after)
        self.assertEqual(Component.select_version('main').get(
            name='c1').comment, 'c')

    def test_queryset_update_of_all_documents(self):
        before = {n: stored(Component, name=n) for n in ('c1', 'c2')}
        time.sleep(0.01)
        Component.select_version('main').update(set__comment='d')
        for name, was in before.items():
            self.assertBumped(was, stored(Component, name=name))

    def test_instance_update(self):
        self.assertBumped(*self.changes(
            Component, lambda: self.get().update(set__comment='e'),
            name='c1'))

    def test_attachments_pushed_and_pulled(self):
        attachment = InlineAttachment(data=b'x', filename='f.txt',
                                      mimetype='text/plain',
                                      description='d')
        attachment.clean()
        self.assertBumped(*self.changes(
            Component, lambda: self.get().modify(push__attachments=attachment),
            name='c1'))
        self.assertBumped(*self.changes(
            Component, lambda: self.get().modify(
                pull__attachments__id=self.get().attachments[0].id),
            name='c1'))
        self.assertEqual(self.get().attachments, [])

    def test_edit_of_a_shared_document_in_a_branch(self):
        """ The branch gets its own copy, which has the new revision; the
        copy that the other version keeps is not touched """
        create_branch('b2', 'main')
        main_before = stored(Component, name='c1')
        self.assertEqual(Component.select_version('b2').get(
            name='c1').id, main_before['_id'])
        time.sleep(0.01)
        obj = Component.select_version('b2').get(name='c1')
        obj.comment = 'z'
        obj.save()
        main_after = stored(Component, _id=main_before['_id'])
        self.assertSame(main_before, main_after)
        branch = Component.select_version('b2').get(name='c1')
        self.assertNotEqual(branch.id, main_before['_id'])
        self.assertBumped(main_before, stored(Component, _id=branch.id))

    def test_settings_update(self):
        settings = get_settings('main')
        before = stored(VersionSettings, version_tags='main')
        time.sleep(0.01)
        settings.update(set__hiteffdbconfig=settings.hiteffdbconfig)
        self.assertBumped(before, stored(VersionSettings,
                                         version_tags='main'))


class TestRawBulkWrites(TrackingCase):
    def spectrum_hiteff(self, location: str) -> HitEfficiency:
        return HitEfficiency(
            source='h', location=location, spectra={'v1': Histogram(
                AsymmetricUncertainty.fromcounts(np.arange(10.))
                * units('dru/mBq'), np.arange(11) * units.keV)}).save()

    def set_roi(self, version: str, stop: float):
        """ Define the ROI, which the hit efficiencies are evaluated with
        when the settings are saved """
        settings = get_settings(version)
        settings.hiteffdbconfig.rois = [
            SpectrumROI(spectrum='v1', display_name='peak', mode='average',
                        start=0 * units.keV, stop=stop * units.keV)]
        settings.save()

    def test_store_rois(self):
        """ Saving settings with other ROIs stores new values in the hit
        efficiencies with a bulk write """
        self.spectrum_hiteff('l1')
        self.spectrum_hiteff('l2')
        self.set_roi('main', 5)
        before = {loc: stored(HitEfficiency, location=loc)
                  for loc in ('l1', 'l2')}
        time.sleep(0.01)
        self.set_roi('main', 8)
        for loc, was in before.items():
            self.assertBumped(was, stored(HitEfficiency, location=loc))

    def test_store_rois_in_a_branch_splits_off_copies(self):
        """ The hit efficiencies that the branch shares are copied first, and
        only the copies change """
        self.spectrum_hiteff('l1')
        self.set_roi('main', 5)
        create_branch('b', 'main')
        main_before = stored(HitEfficiency, location='l1')
        time.sleep(0.01)
        self.set_roi('b', 8)
        self.assertSame(main_before,
                        stored(HitEfficiency, _id=main_before['_id']))
        branch = HitEfficiency.select_version('b').get(location='l1')
        self.assertNotEqual(branch.id, main_before['_id'])
        self.assertBumped(main_before, stored(HitEfficiency, _id=branch.id))

    def test_sourceterm_sync(self):
        """ The source terms that change when their component does are
        written in a bulk operation """
        spec = EmissionSpec(name='e1', sources=[
            EmissionSource(name='Th232', rate='10 +- 1 mBq/kg')]).save()
        component = Component(name='c1', mass='2 kg', specs=[spec]).save()
        first = stored(SourceTerm, version_tags='main')
        self.assertEqual(first['revision'], 1)
        time.sleep(0.01)
        component.mass = 4 * units.kg
        component.save()
        self.assertEqual(SourceTerm.objects.count(), 1)
        second = stored(SourceTerm, version_tags='main')
        self.assertBumped(first, second)


class TestTagOnlyChanges(TrackingCase):
    def test_branching_and_deleting_do_not_touch_shared_documents(self):
        """ Documents that versions share keep their `revision` and
        `modified` when a version is made or removed, because their content
        is the same: the ETag of a document read in `main` stays valid """
        spec = EmissionSpec(name='e1', sources=[
            EmissionSource(name='Th232', rate='10 +- 1 mBq/kg')]).save()
        Component(name='c1', mass='2 kg', specs=[spec]).save()
        HitEfficiency(source='Th232', location='c1',
                      scalars=dict(v1='0.1 dru/mBq')).save()
        before = everything()
        self.assertGreater(len(before), 3)
        time.sleep(0.01)

        create_branch('b', 'main')
        create_tag('t', 'b')
        self.assertEqual(everything(), before)

        # removing a document from a version only removes the tag
        Component.select_version('b').get(name='c1').delete()
        for key, state in before.items():
            self.assertEqual(everything().get(key, state), state, key)

        delete_version('b', allow_tags=False)
        self.assertEqual({k: v for k, v in everything().items()
                          if k in before}, before)


if __name__ == '__main__':
    unittest.main()
