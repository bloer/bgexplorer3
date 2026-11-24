""" Locked versions can only be changed by the lock holder, and operations on
versions are logged """
import unittest
from mongoengine import disconnect
from bson import ObjectId
from bgexplorer.versioning.control import (create_version, create_tag,
                                              delete_version)
from bgexplorer.versioning.verdoc import VersionLockedError
from bgexplorer.jobs import models
from bgexplorer.versioning.verdoc import versioned_classes
from bgexplorer.models.component import Component
from bgexplorer.versioning.record import get_record
from bgexplorer.versioning.locks import acquire_lock, release_lock, hold_locks
from bgexplorer.versioning.record import VersionRecord
from bgexplorer.versioning.history import (VersionEvent, EventAction,
                                       recent_events)
from tests.dbutil import connect_test_db
from tests.test_app_components import AppTestCase
from tests.test_jobs_app import clear_jobs


class TestVersionLock(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        connect_test_db()

    @classmethod
    def tearDownClass(cls):
        disconnect()

    def setUp(self):
        for cls in [VersionRecord, VersionEvent] + versioned_classes():
            cls.drop_collection()
        create_version('b')
        Component(name='c1', mass='1 kg', version_tag='b').save()
        create_version('b2', 'b')

    def get(self, tag='b'):
        return Component.objects.get(version_tags=tag, name='c1')

    def test_lock_blocks_writes(self):
        token = acquire_lock('b', 'test')
        c1 = self.get()
        c1.mass = '2 kg'
        with self.assertRaises(VersionLockedError):
            c1.save()
        with self.assertRaises(VersionLockedError):
            Component.select_version('b').update(set__mass='3 kg')
        with self.assertRaises(VersionLockedError):
            self.get().delete()
        with self.assertRaises(VersionLockedError):
            Component(name='c2', version_tag='b').save()
        with self.assertRaises(VersionLockedError):
            delete_version('b')
        # other versions are unaffected
        c1 = self.get('b2')
        c1.mass = '2 kg'
        c1.save()
        self.assertEqual(self.get().mass.m, 1)
        self.assertTrue(release_lock('b', token))
        self.assertIsNone(get_record('b').lock)
        c1 = self.get()
        c1.mass = '4 kg'
        c1.save()

    def test_second_acquire_fails(self):
        token = acquire_lock('b', 'first')
        with self.assertRaises(VersionLockedError) as cm:
            acquire_lock('b', 'second')
        self.assertIn('first', str(cm.exception))
        # a wrong token doesn't release it
        self.assertFalse(release_lock("b", ObjectId()))
        self.assertTrue(release_lock('b', token))
        with self.assertRaises(KeyError):
            acquire_lock('nosuchversion', 'test')

    def test_holder_can_write(self):
        with hold_locks(['b', 'b2'], 'test'):
            self.assertIsNotNone(get_record('b').lock)
            c1 = self.get()
            c1.mass = '2 kg'
            c1.save()
        self.assertIsNone(get_record('b').lock)
        self.assertIsNone(get_record('b2').lock)
        self.assertEqual(self.get().mass.m, 2)

    def test_hold_releases_on_failure(self):
        acquire_lock('b2', 'other')
        with self.assertRaises(VersionLockedError):
            with hold_locks(['b', 'b2'], 'test'):
                pass
        # the lock on 'b' was taken first, and released again
        self.assertIsNone(get_record('b').lock)
        with self.assertRaises(RuntimeError):
            with hold_locks(['b'], 'test'):
                raise RuntimeError()
        self.assertIsNone(get_record('b').lock)

    def test_branch_doesnt_copy_lock(self):
        with hold_locks(['b'], 'test'):
            create_version('b3', 'b')
        self.assertIsNone(get_record('b3').lock)

    def test_events(self):
        create_tag('t', 'b')
        delete_version('b2')
        actions = [(e.action, e.version, e.other_version)
                   for e in recent_events('b')]
        self.assertEqual(actions, [
            (EventAction.create_tag, 't', 'b'),
            (EventAction.create_branch, 'b2', 'b'),
            (EventAction.create_branch, 'b', None),
            ])
        self.assertEqual(recent_events('b2')[0].action, EventAction.delete)
        self.assertEqual(recent_events('t')[0].summary,
                         "Tag t created from b")


class TestLockPages(AppTestCase):
    def setUp(self):
        super().setUp()
        VersionEvent.drop_collection()
        clear_jobs()
        create_version('main')
        self.c1 = Component(name='c1', mass='1 kg').save()
        create_version('b', 'main')

    def test_history(self):
        html = self.html(self.client.get(self.url('overview', 'main')))
        self.assertIn('id="history"', html)
        self.assertIn('Branch b created from main', html)

    def test_locked_pages(self):
        acquire_lock('b', 'a merge')
        html = self.html(self.client.get(self.url('overview', 'b')))
        self.assertIn('id="lockwarning"', html)
        self.assertIn('locked by a merge', html)
        # an edit is not refused while locked: it is queued and waits
        url = self.url('component.edit', 'b', objid=self.c1.original_id)
        self.assertEqual(self.client.get(url).status_code, 200)
        response = self.client.post(url, data={'name': 'c1', 'mass': '2 kg'})
        self.assertEqual(response.status_code, 303)
        job = models.Job.objects.get()
        self.assertEqual(job.status, 'queued')
        self.assertEqual(self.mass('b'), 1)
        response = self.client.post(self.url('versions.unlock', 'b'))
        self.assertEqual(response.status_code, 302)
        self.assertIsNone(get_record('b').lock)
        self.assertEqual(recent_events('b')[0].action,
                         EventAction.clear_lock)
        # once the lock is gone the queued edit is done
        self.run_queued()
        self.assertEqual(models.Job.objects.get().status, 'succeeded')
        self.assertEqual(self.mass('b'), 2)
        response = self.client.post(url, data={'name': 'c1', 'mass': '3 kg'})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.mass('b'), 3)

    def test_other_changes_queue_while_locked(self):
        """ delete, clone and settings wait like an edit; none is done yet.
        Posted in this order because jobs run in the order they were
        submitted and the clone needs the component the delete removes """
        acquire_lock('b', 'a merge')
        c1 = Component.select_version('b').get(name='c1')
        for url in (self.url('component.clone', 'b', object=c1),
                    self.url('edit_settings', 'b'),
                    self.url('component.delete', 'b', object=c1)):
            response = self.client.post(url, data={'description': 'x'})
            self.assertEqual(response.status_code, 303, url)
        self.assertEqual(
            sorted(job.kind for job in models.Job.objects),
            ['clone_document', 'delete_document', 'save_settings'])
        for job in models.Job.objects:
            self.assertEqual(job.status, 'queued', job.kind)
        self.assertEqual(Component.select_version('b').count(), 1)
        self.assertNotEqual(get_record('b').description, 'x')
        release_lock('b')
        self.run_queued()
        for job in models.Job.objects:
            self.assertEqual(job.status, 'succeeded', job.kind)
        self.assertEqual(get_record('b').description, 'x')
        # the clone was made before the original was deleted
        self.assertEqual(
            [c.name for c in Component.select_version('b')], ['c1 (copy)'])

    def mass(self, version):
        """ The mass of c1 in `version`, in kg """
        return Component.select_version(version).get(name='c1').mass.to('kg').magnitude

    def run_queued(self):
        """ Run the queued jobs now, without waiting for their retry delay """
        models.Job.objects(status='queued').update(unset__not_before=True)
        self.app.extensions['jobs'].drain()
