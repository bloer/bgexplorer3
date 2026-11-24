""" Attachments, specs, spectra and imports as jobs """
import io
import os
import unittest
from unittest import mock
from bson import ObjectId
from bgexplorer.application import jobs as appjobs, job_kinds
from bgexplorer.jobs import models
from bgexplorer.models.component import Component
from bgexplorer.models.emissionspec import EmissionSpec, EmissionSource
from bgexplorer.versioning import control as vc
from bgexplorer.versioning.locks import acquire_lock, release_lock
from tests.test_app_components import AppTestCase
from tests.test_jobs_app import clear_jobs
from tests.test_jobs_edits import ThreadedEditCase, only_job


def upload_names(app) -> set:
    """ The uploaded files in the folder of the jobs' files, which other tests
    and runs share """
    with app.app_context():
        folder = appjobs.files_dir()
    return {name for name in os.listdir(folder) if name.startswith('upload-')}


def uploads_left(app, before: set) -> set:
    """ The uploaded files that were not there in the snapshot `before` """
    return upload_names(app) - before


class MutationCase(AppTestCase):
    def setUp(self):
        super().setUp()
        clear_jobs()
        vc.create_version('main')
        self.e1 = EmissionSpec(name='e1', sources=[
            EmissionSource(name='K40', rate='1 mBq/kg')]).save()
        self.c1 = Component(name='c1', mass='1 kg', specs=[self.e1]).save()
        vc.create_version('b', 'main')
        self.uploads_before = upload_names(self.app)
        self.addCleanup(self.check_no_uploads_left)

    def uploads_left(self) -> set:
        return uploads_left(self.app, self.uploads_before)

    def check_no_uploads_left(self):
        left = self.uploads_left()
        with self.app.app_context():
            folder = appjobs.files_dir()
        for name in left:
            appjobs.remove_upload(os.path.join(folder, name))
        self.assertEqual(left, set())


class TestAttachments(MutationCase):
    def attach(self, version='b', data=b'hello', name='note.txt'):
        return self.client.post(
            self.url('emissionspec.add_attachments', version, object=self.e1),
            data={'fupload': (io.BytesIO(data), name),
                  'description': 'a note'},
            content_type='multipart/form-data')

    def attachments(self, version='b'):
        return EmissionSpec.select_version(version).get(
            name='e1').attachments

    def test_add(self):
        response = self.attach()
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers['Location'],
                         self.url('emissionspec.attachments', 'b',
                                  object=self.e1))
        (attachment,) = self.attachments()
        self.assertEqual((attachment.filename, attachment.description),
                         ('note.txt', 'a note'))
        self.assertEqual(self.attachments('main'), [])
        job = only_job()
        self.assertEqual((job.kind, job.scope, job.status),
                         ('add_attachment', 'b', 'succeeded'))
        self.assertNotIn('data', job.params)
        self.assertEqual(job.result['succeeded'], 1)

    def test_delete(self):
        self.attach()
        (attachment,) = self.attachments()
        url = self.url('emissionspec.delete_attachment', 'b', object=self.e1,
                       attachmentid=str(attachment.id))
        response = self.client.post(url)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.attachments(), [])
        self.assertEqual(models.Job.objects(kind='delete_attachment').get()
                         .status, 'succeeded')
        self.assertIn(f'Removed attachment {attachment.filename}',
                      self.html(self.client.get(response.headers['Location'])))

    def test_deleting_an_unknown_attachment_is_a_404_and_makes_no_job(self):
        url = self.url('emissionspec.delete_attachment', 'b', object=self.e1,
                       attachmentid=str(ObjectId()))
        self.assertEqual(self.client.post(url).status_code, 404)
        self.assertEqual(models.Job.objects(kind='delete_attachment').count(),
                         0)

    def test_a_failing_job_is_reported_and_removes_the_upload(self):
        with mock.patch.object(job_kinds.InlineAttachment, 'clean',
                               side_effect=ValueError('too big')):
            response = self.attach()
        self.assertEqual(response.status_code, 302)
        self.assertEqual(only_job().status, 'failed')
        self.assertIn('too big', self.html(self.client.get(self.url(
            'emissionspec.attachments', 'b', object=self.e1))))
        self.assertEqual(self.attachments(), [])

    def test_a_version_that_became_read_only_removes_the_upload(self):
        """ The version was tagged while the job was queued """
        vc.create_tag('t', 'main')
        path = appjobs.save_upload(
            mock.Mock(save=lambda path: open(path, 'wb').close()))
        self.assertEqual(len(self.uploads_left()), 1)
        with self.assertRaises(job_kinds.Reported) as raised:
            job_kinds.add_attachment({
                'cls': 'EmissionSpec', 'version': 't',
                'objid': str(self.e1.original_id), 'path': path,
                'filename': 'note.txt', 'mimetype': 'text/plain',
                'description': 'a note'})
        self.assertIn('read-only', str(raised.exception))
        self.assertEqual(self.uploads_left(), set())

    def test_read_only_makes_no_job_and_leaves_no_file(self):
        vc.create_tag('t', 'main')
        self.assertEqual(self.attach('t').status_code, 403)
        self.assertEqual(models.Job.objects.count(), 0)


class TestAttachmentsInTheBackground(ThreadedEditCase):
    def test_add_waits_for_a_locked_version_and_keeps_the_file(self):
        before = upload_names(self.app)
        e1 = EmissionSpec(name='e1', sources=[
            EmissionSource(name='K40', rate='1 mBq/kg')]).save()
        vc.create_version('d', 'main')
        token = acquire_lock('d', 'a merge')
        try:
            response = self.client.post(
                self.url('emissionspec.add_attachments', 'd', object=e1),
                data={'fupload': (io.BytesIO(b'x'), 'n.txt'),
                      'description': 'd'},
                content_type='multipart/form-data')
            self.assertEqual(response.status_code, 303)
            self.finish(only_job().id, 1.0)
            self.assertEqual(only_job().status, 'queued')
            self.assertEqual(len(uploads_left(self.app, before)), 1)
        finally:
            release_lock('d', token)
        self.assertEqual(self.finish(only_job().id).status, 'succeeded')
        self.assertEqual(uploads_left(self.app, before), set())
        self.assertEqual(len(EmissionSpec.select_version('d').get(
            name='e1').attachments), 1)


if __name__ == '__main__':
    unittest.main()
