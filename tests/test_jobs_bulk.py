""" Bulk delete and clone as jobs, through the document API """
import threading
import time
import unittest
from unittest import mock
from bson import ObjectId
from bgexplorer.application import job_kinds
from bgexplorer.jobs import models
from bgexplorer.models.component import Component
from bgexplorer.models.emissionspec import EmissionSpec, EmissionSource
from bgexplorer.models.sourceterm import SourceTerm
from bgexplorer.versioning import control as vc
from bgexplorer.versioning.locks import acquire_lock, release_lock
from tests.test_app_components import AppTestCase
from tests.test_jobs_app import clear_jobs
from tests.test_jobs_edits import EagerEditCase, ThreadedEditCase, only_job
from tests.test_table_data import SOURCETERM_FIELDS

API = '/api/v1'
ASYNC = {'Prefer': 'respond-async'}


def bulk_url(action, version, collection='component'):
    return f'{API}/versions/{version}/{collection}/bulk/{action}'


class BulkCase(AppTestCase):
    def setUp(self):
        super().setUp()
        clear_jobs()
        vc.create_version('main')
        self.docs = [Component(name=f'c{i}', mass='1 kg').save()
                     for i in (1, 2, 3)]
        vc.create_version('b', 'main')

    def ids(self, *docs):
        return [str(d.original_id) for d in docs]

    def post(self, action, ids, version='b'):
        return self.client.post(bulk_url(action, version), json={'ids': ids})

    def names(self, version='b'):
        return sorted(c.name for c in Component.select_version(version))


class TestBulkDelete(BulkCase):
    def test_deletes_and_reports_each_item(self):
        c1, c2, c3 = self.docs
        response = self.post('delete', self.ids(c1, c2))
        self.assertEqual(response.status_code, 200)
        body = response.get_json()
        self.assertEqual((body['succeeded'], body['failed']), (2, 0))
        self.assertEqual([r['id'] for r in body['results']],
                         self.ids(c1, c2))
        self.assertEqual([r['ok'] for r in body['results']], [True, True])
        self.assertEqual(self.names(), ['c3'])
        self.assertEqual(len(self.names('main')), 3)
        job = only_job()
        self.assertEqual((job.kind, job.scope, job.status),
                         ('bulk_delete', 'b', 'succeeded'))
        self.assertEqual(job.origin, bulk_url('delete', 'b'))

    def test_one_failing_item_does_not_stop_the_others(self):
        c1, c2, c3 = self.docs
        missing = str(ObjectId())
        response = self.post('delete', [str(c1.original_id), missing,
                                        str(c3.original_id)])
        self.assertEqual(response.status_code, 200)
        body = response.get_json()
        self.assertEqual([r['ok'] for r in body['results']],
                         [True, False, True])
        self.assertEqual((body['succeeded'], body['failed']), (2, 1))
        self.assertEqual(body['results'][1]['id'], missing)
        self.assertTrue(body['results'][1]['error'])
        self.assertEqual(self.names(), ['c2'])

    def test_an_unexpected_error_is_logged_and_reported_not_swallowed(self):
        c1, c2, _ = self.docs
        real = job_kinds._delete_one

        def flaky(doc):
            if doc.name == 'c1':
                raise RuntimeError('boom')
            real(doc)
        with mock.patch.object(job_kinds, '_delete_one', flaky), \
                self.assertLogs(job_kinds.log, 'ERROR'):
            body = self.post('delete', self.ids(c1, c2)).get_json()
        self.assertEqual([r['ok'] for r in body['results']], [False, True])
        self.assertIn('boom', body['results'][0]['error'])

    def test_a_read_only_version_is_refused_and_makes_no_job(self):
        vc.create_tag('t', 'main')
        response = self.post('delete', self.ids(*self.docs), version='t')
        self.assertEqual(response.status_code, 403)
        self.assertTrue(response.get_json()['error']['message'])
        self.assertEqual(models.Job.objects.count(), 0)
        self.assertEqual(len(self.names('t')), 3)

    def test_a_bad_body_is_a_400_and_makes_no_job(self):
        for body in ({}, {'ids': 'c1'}, {'ids': [1, 2]}):
            response = self.client.post(bulk_url('delete', 'b'), json=body)
            self.assertEqual(response.status_code, 400, body)
            self.assertIn('ids', response.get_json()['error']['fields'])
        self.assertEqual(models.Job.objects.count(), 0)

    def test_an_empty_selection_is_a_400_and_makes_no_job(self):
        response = self.post('delete', [])
        self.assertEqual(response.status_code, 400)
        self.assertIn('ids', response.get_json()['error']['fields'])
        self.assertEqual(models.Job.objects.count(), 0)
        self.assertEqual(len(self.names()), 3)


class TestBulkClone(BulkCase):
    def test_clones_with_a_new_name_and_reports_the_copy(self):
        c1, c2, _ = self.docs
        response = self.post('clone', self.ids(c1, c2))
        self.assertEqual(response.status_code, 200)
        body = response.get_json()
        self.assertEqual((body['succeeded'], body['failed']), (2, 0))
        self.assertEqual(self.names(),
                         ['c1', 'c1 (copy)', 'c2', 'c2 (copy)', 'c3'])
        copy = Component.select_version('b').get(name='c1 (copy)')
        self.assertEqual(body['results'][0]['copy'], str(copy.original_id))
        self.assertEqual(only_job().kind, 'bulk_clone')

    def test_one_failing_item_does_not_stop_the_others(self):
        c1, _, c3 = self.docs
        missing = str(ObjectId())
        body = self.post('clone', [str(c1.original_id), missing,
                                   str(c3.original_id)]).get_json()
        self.assertEqual([r['ok'] for r in body['results']],
                         [True, False, True])
        self.assertEqual((body['succeeded'], body['failed']), (2, 1))
        self.assertEqual(body['results'][1]['id'], missing)
        self.assertTrue(body['results'][1]['error'])
        self.assertEqual(len(self.names()), 5)

    def test_a_read_only_version_is_refused(self):
        vc.create_tag('t', 'main')
        self.assertEqual(self.post('clone', self.ids(*self.docs), 't')
                         .status_code, 403)
        self.assertEqual(models.Job.objects.count(), 0)
        self.assertEqual(len(self.names('t')), 3)


class TestBulkInTheBackground(ThreadedEditCase):
    def setUp(self):
        super().setUp()
        self.c2 = Component(name='c2', mass='1 kg').save()
        self.c3 = Component(name='c3', mass='1 kg').save()
        vc.create_version('c', 'main')

    def post(self, action, ids, version='c'):
        return self.client.post(bulk_url(action, version), json={'ids': ids},
                                headers=ASYNC)

    def count(self):
        return Component.select_version('c').count()

    def test_a_locked_version_makes_the_job_wait_not_fail(self):
        # a foreign lock, as a merge holds it: not hold_locks, which would
        # let this thread write
        token = acquire_lock('c', 'a merge')
        try:
            response = self.post('delete', [str(self.c1.original_id)])
            self.assertEqual(response.status_code, 202)
            self.assertEqual(response.get_json()['id'], str(only_job().id))
            self.assertIn('/jobs/', response.headers['Location'])
            self.finish(only_job().id, 1.0)
            self.assertEqual(only_job().status, 'queued')
            self.assertEqual(self.count(), 3)
        finally:
            release_lock('c', token)
        job = self.finish(only_job().id)
        self.assertEqual(job.status, 'succeeded')
        self.assertEqual(self.count(), 2)

    def test_a_lock_after_some_items_are_done_does_not_repeat_them(self):
        real = job_kinds._clone_one
        calls = []

        def lock_on_second(doc):
            calls.append(doc.name)
            if len(calls) == 2:
                raise job_kinds.VersionLockedError('locked')
            return real(doc)
        with mock.patch.object(job_kinds, '_clone_one', lock_on_second):
            self.post('clone',
                      [str(self.c1.original_id), str(self.c2.original_id)])
            job = self.finish(only_job().id)
        self.assertEqual(job.status, 'succeeded')
        names = [c.name for c in Component.select_version('c')]
        self.assertEqual(names.count('c1 (copy)'), 1)
        results = job.result['results']
        self.assertEqual([r['ok'] for r in results], [True, False])
        self.assertEqual(calls, ['c1', 'c2'])

    def test_two_bulk_operations_on_one_version_never_run_at_once(self):
        events = []
        lock = threading.Lock()

        def slow_delete(doc):
            with lock:
                events.append(('start', doc.name))
            time.sleep(0.15)
            doc.delete()
            with lock:
                events.append(('end', doc.name))
        with mock.patch.object(job_kinds, '_delete_one', slow_delete):
            first = self.post('delete', [str(self.c1.original_id),
                                         str(self.c2.original_id)])
            second = self.post('delete', [str(self.c3.original_id)])
            self.assertEqual((first.status_code, second.status_code),
                             (202, 202))
            for job in models.Job.objects(kind='bulk_delete'):
                self.finish(job.id, 10)
        self.assertEqual(events, [('start', 'c1'), ('end', 'c1'),
                                  ('start', 'c2'), ('end', 'c2'),
                                  ('start', 'c3'), ('end', 'c3')])
        self.assertEqual(self.count(), 0)

    def test_a_clone_waits_for_a_delete_of_the_same_version(self):
        events = []

        def slow_delete(doc):
            events.append(('delete start', doc.name))
            time.sleep(0.3)
            doc.delete()
            events.append(('delete end', doc.name))
        real_clone = job_kinds._clone_one

        def clone(doc):
            events.append(('clone', doc.name))
            return real_clone(doc)
        with mock.patch.object(job_kinds, '_delete_one', slow_delete), \
                mock.patch.object(job_kinds, '_clone_one', clone):
            self.post('delete', [str(self.c1.original_id)])
            self.post('clone', [str(self.c2.original_id)])
            for job in models.Job.objects:
                self.finish(job.id, 10)
        self.assertEqual(events, [('delete start', 'c1'),
                                  ('delete end', 'c1'), ('clone', 'c2')])


class TestSourceTermBulk(AppTestCase):
    def setUp(self):
        super().setUp()
        clear_jobs()
        vc.create_version('main')
        spec = EmissionSpec(name='e3', sources=[
            EmissionSource(name=f'S{i}', rate='1 mBq/kg')
            for i in range(3)]).save()
        self.c3 = Component(name='c3', mass='1 kg', specs=[spec]).save()
        rows = self.client.get(
            f'/api/v1/versions/main/component/{self.c3.original_id}'
            '/tabledata/sourceterms',
            query_string={'fields': SOURCETERM_FIELDS}).get_json()['data']
        self.ids = [row['id'] for row in rows]
        self.count = SourceTerm.select_version('main').count

    def post(self, action, ids, version='main'):
        return self.client.post(bulk_url(action, version, 'sourceterm'),
                                json={'ids': ids})

    def test_clone_and_delete_report_each_item(self):
        before = self.count()
        body = self.post('clone', self.ids[:2]).get_json()
        self.assertEqual((body['succeeded'], body['failed']), (2, 0))
        self.assertEqual(self.count(), before + 2)
        body = self.post('delete', self.ids[:2]).get_json()
        self.assertEqual((body['succeeded'], body['failed']), (2, 0))
        self.assertEqual(self.count(), before)
        self.assertEqual(
            [j.kind for j in models.Job.objects.order_by('created')],
            ['sourceterms_bulk_clone', 'sourceterms_bulk_delete'])

    def test_one_failing_item_does_not_stop_the_others(self):
        before = self.count()
        missing = str(ObjectId())
        body = self.post('delete', [self.ids[0], missing, self.ids[1]]
                         ).get_json()
        self.assertEqual([r['ok'] for r in body['results']],
                         [True, False, True])
        self.assertEqual(body['results'][1]['id'], missing)
        self.assertTrue(body['results'][1]['error'])
        self.assertEqual(self.count(), before - 2)

    def test_a_missing_or_malformed_id_reads_like_other_collections(self):
        body = self.post('delete', ['x', str(ObjectId())]).get_json()
        for result in body['results']:
            self.assertFalse(result['ok'])
            self.assertIn('No SourceTerm with id', result['error'])
            self.assertIn('may have been deleted', result['error'])

    def test_a_read_only_version_is_refused(self):
        vc.create_tag('t', 'main')
        response = self.post('delete', self.ids, version='t')
        self.assertEqual(response.status_code, 403)
        self.assertEqual(models.Job.objects.count(), 0)


class TestSourceTermBulkInTheBackground(EagerEditCase):
    def test_a_locked_version_makes_the_job_wait(self):
        spec = EmissionSpec(name='e3', sources=[
            EmissionSource(name='S0', rate='1 mBq/kg')]).save()
        c3 = Component(name='c3', mass='1 kg', specs=[spec]).save()
        vc.create_version('d', 'main')
        rows = self.client.get(
            f'/api/v1/versions/d/component/{c3.original_id}'
            '/tabledata/sourceterms',
            query_string={'fields': SOURCETERM_FIELDS}).get_json()['data']
        ids = [row['id'] for row in rows]
        before = SourceTerm.select_version('d').count()
        token = acquire_lock('d', 'a merge')
        try:
            response = self.client.post(
                bulk_url('clone', 'd', 'sourceterm'), json={'ids': ids},
                headers=ASYNC)
            self.assertEqual(response.status_code, 202)
        finally:
            release_lock('d', token)
        self.assertEqual(self.finish(only_job().id).status, 'succeeded')
        self.assertEqual(SourceTerm.select_version('d').count(),
                         before + len(ids))


if __name__ == '__main__':
    unittest.main()
