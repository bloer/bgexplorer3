""" Attachments, specs, spectra and imports as jobs """
import io
import json
import os
import unittest
from unittest import mock
from bson import ObjectId
from bgexplorer.application import jobs as appjobs, job_kinds
from bgexplorer.jobs import models
from bgexplorer.models import radiopurity as rp
from bgexplorer.models.assay import Assay
from bgexplorer.models.component import Component
from bgexplorer.models.emissionspec import EmissionSpec, EmissionSource
from bgexplorer.models.hiteff import HitEfficiency
from bgexplorer.versioning import control as vc
from bgexplorer.versioning.locks import acquire_lock, release_lock
from bgexplorer.versioning.verdoc import VersionLockedError
from tests.test_app_components import AppTestCase
from tests.test_jobs_app import clear_jobs
from tests.test_jobs_edits import ThreadedEditCase, only_job
from tests.test_radiopurity import fixture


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

    def test_a_document_deleted_meanwhile_is_a_404_not_a_fault(self):
        path = appjobs.save_upload(
            mock.Mock(save=lambda path: open(path, 'wb').close()))
        with self.assertRaises(job_kinds.Reported) as raised:
            job_kinds.add_attachment({
                'cls': 'EmissionSpec', 'version': 'b',
                'objid': str(ObjectId()), 'path': path,
                'filename': 'note.txt', 'mimetype': 'text/plain',
                'description': 'a note'})
        self.assertEqual(raised.exception.job_data['status'], 404)
        self.assertIn('may have been deleted', str(raised.exception))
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


class TestMakeSpecific(MutationCase):
    def url_for_spec(self, version='b', specid=None):
        return self.url('component.make_specific', version, object=self.c1,
                        specid=specid or str(self.e1.original_id))

    def test_the_component_gets_its_own_copy(self):
        response = self.client.post(self.url_for_spec())
        self.assertEqual(response.status_code, 302)
        c1 = Component.select_version('b').get(name='c1')
        copy = c1.specs[0]
        self.assertEqual(copy.owner.original_id, c1.original_id)
        self.assertEqual(response.headers['Location'],
                         self.url('emissionspec.edit', 'b', object=copy))
        self.assertIn('c1 now has its own copy of e1',
                      self.html(self.client.get(response.headers['Location'])))
        job = only_job()
        self.assertEqual((job.kind, job.scope), ('make_specific', 'b'))
        self.assertEqual(job.result['succeeded'], 1)

    def test_the_copy_keeps_the_attachments_of_the_spec(self):
        EmissionSpec.select_version('b').get(name='e1').modify(
            push__attachments=job_kinds.InlineAttachment(
                data=b'hello', filename='note.txt', mimetype='text/plain',
                description='a note'))
        self.assertEqual(self.client.post(self.url_for_spec()).status_code,
                         302)
        copy = Component.select_version('b').get(name='c1').specs[0]
        self.assertEqual([(a.filename, a.data) for a in
                          EmissionSpec.select_version('b').all_fields().get(
                              original_id=copy.original_id).attachments],
                         [('note.txt', b'hello')])

    def test_unknown_spec_is_a_404_and_makes_no_job(self):
        response = self.client.post(self.url_for_spec(
            specid=str(ObjectId())))
        self.assertEqual(response.status_code, 404)
        self.assertEqual(models.Job.objects.count(), 0)

    def test_an_owned_spec_is_a_400(self):
        self.client.post(self.url_for_spec())
        c1 = Component.select_version('b').get(name='c1')
        response = self.client.post(self.url_for_spec(
            specid=str(c1.specs[0].original_id)))
        self.assertEqual(response.status_code, 400)

    def test_read_only(self):
        vc.create_tag('t', 'main')
        self.assertEqual(self.client.post(self.url_for_spec('t')).status_code,
                         403)
        self.assertEqual(models.Job.objects.count(), 0)

    def test_a_spec_deleted_before_the_job_runs_fails_the_job_with_a_404(self):
        job_id = self.app.extensions['jobs'].submit(
            'make_specific',
            {'version': 'b', 'objid': str(self.c1.original_id),
             'specid': str(ObjectId())}, scope='b')
        job = models.get(job_id)
        self.assertEqual(job.status, 'failed')
        self.assertEqual(job.result['status'], 404)


class TestMakeSpecificInTheBackground(ThreadedEditCase):
    def test_waits_for_a_locked_version(self):
        e1 = EmissionSpec(name='e1', sources=[
            EmissionSource(name='K40', rate='1 mBq/kg')]).save()
        c2 = Component(name='c2', mass='1 kg', specs=[e1]).save()
        vc.create_version('d', 'main')
        token = acquire_lock('d', 'a merge')
        try:
            response = self.client.post(self.url(
                'component.make_specific', 'd', object=c2,
                specid=str(e1.original_id)))
            self.assertEqual(response.status_code, 303)
        finally:
            release_lock('d', token)
        self.assertEqual(self.finish(only_job().id).status, 'succeeded')
        self.assertIsNotNone(Component.select_version('d').get(name='c2')
                             .specs[0].owner)


SPECTRUM = b"low,high,value\n0,1,2\n1,2,2\n2,10,2\n"
SPECTRUM_UNITS = dict(units='dru/mBq/keV', binsunit='keV')


class TestSpectra(MutationCase):
    def setUp(self):
        super().setUp()
        self.he = HitEfficiency(source='K40', location='c1',
                                scalars=dict(v1='0.1 dru/mBq')).save()
        vc.create_version('h', 'main')

    def post(self, action, **form):
        upload = form.pop('file', None)
        data = dict(form)
        if upload is not None:
            data['file'] = (io.BytesIO(upload[0]), upload[1])
        return self.client.post(
            self.url(f'hitefficiency.{action}_spectrum', 'h', object=self.he),
            data=data, content_type='multipart/form-data')

    def spectra(self):
        return HitEfficiency.select_version('h').all_fields().get(
            source='K40').spectra

    def flashed(self):
        return self.html(self.client.get(self.url(
            'hitefficiency.edit', 'h', object=self.he)))

    def test_import_rename_delete(self):
        response = self.post('import', file=(SPECTRUM, 's.csv'),
                             name='first', **SPECTRUM_UNITS)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers['Location'], self.url(
            'hitefficiency.edit', 'h', object=self.he) + '#spectra')
        self.assertIn("Imported spectrum 'first'", self.flashed())
        self.assertEqual(list(self.spectra()), ['first'])
        self.post('rename', name='first', newname=' second ')
        self.assertIn("Renamed spectrum 'first' to 'second'", self.flashed())
        self.assertEqual(list(self.spectra()), ['second'])
        self.post('delete', name='second')
        self.assertIn("Deleted spectrum 'second'", self.flashed())
        self.assertEqual(list(self.spectra()), [])
        self.assertEqual(sorted(j.kind for j in models.Job.objects),
                         ['delete_spectrum', 'import_spectrum',
                          'rename_spectrum'])

    def test_the_name_defaults_to_the_name_of_the_file(self):
        self.post('import', file=(SPECTRUM, 'mine.csv'), **SPECTRUM_UNITS)
        self.assertIn("Imported spectrum 'mine'", self.flashed())
        self.assertEqual(list(self.spectra()), ['mine'])

    def test_each_failure_is_flashed_as_before(self):
        response = self.post('import', name='x')
        self.assertIn('Choose a file to import', self.html(
            self.client.get(response.headers['Location'])))
        self.assertEqual(models.Job.objects.count(), 0)
        self.post('rename', name='nope', newname='x')
        self.assertIn("No spectrum 'nope'", self.flashed())
        self.post('delete', name='nope')
        self.assertIn("No spectrum 'nope'", self.flashed())
        self.post('import', file=(b'0 1 2\n3 4 5\n', 'bad.txt'), name='b')
        self.assertIn('contiguous', self.flashed())
        self.assertEqual(models.Job.objects(kind='import_spectrum').get()
                         .status, 'failed')
        self.assertEqual(self.uploads_left(), set())
        self.assertEqual(list(self.spectra()), [])

    def test_overwrite_is_needed_to_replace(self):
        for _ in range(2):
            self.post('import', file=(SPECTRUM, 's.csv'), name='s',
                      **SPECTRUM_UNITS)
        self.assertIn("Spectrum 's' already exists", self.flashed())
        self.post('import', file=(SPECTRUM, 's.csv'), name='s',
                  overwrite='on', **SPECTRUM_UNITS)
        self.assertIn("Imported spectrum 's'", self.flashed())

    def test_a_version_that_became_read_only_removes_the_upload(self):
        """ The version was tagged while the job was queued """
        vc.create_tag('t', 'h')
        path = appjobs.save_upload(
            mock.Mock(save=lambda path: open(path, 'wb').close()))
        self.assertEqual(len(self.uploads_left()), 1)
        with self.assertRaises(job_kinds.Reported) as raised:
            job_kinds.import_spectrum({
                'version': 't', 'objid': str(self.he.original_id),
                'path': path, 'filename': 's.csv', 'name': 's',
                'units': '', 'binsunit': '', 'overwrite': False})
        self.assertIn('read-only', str(raised.exception))
        self.assertEqual(self.uploads_left(), set())

    def test_read_only(self):
        vc.create_tag('t', 'h')
        for action in ('import', 'rename', 'delete'):
            with self.subTest(action=action):
                response = self.client.post(self.url(
                    f'hitefficiency.{action}_spectrum', 't', object=self.he),
                    data={'name': 'x'})
                self.assertEqual(response.status_code, 403)
        self.assertEqual(models.Job.objects.count(), 0)


class TestSpectraInTheBackground(ThreadedEditCase):
    def test_waits_for_a_locked_version_and_keeps_the_file(self):
        before = upload_names(self.app)
        he = HitEfficiency(source='K40', location='c1',
                           scalars=dict(v1='0.1 dru/mBq')).save()
        vc.create_version('h', 'main')
        token = acquire_lock('h', 'a merge')
        try:
            response = self.client.post(
                self.url('hitefficiency.import_spectrum', 'h', object=he),
                data={'file': (io.BytesIO(SPECTRUM), 's.csv'), 'name': 's',
                      **SPECTRUM_UNITS},
                content_type='multipart/form-data')
            self.assertEqual(response.status_code, 303)
            self.finish(only_job().id, 1.0)
            self.assertEqual(only_job().status, 'queued')
            self.assertEqual(len(uploads_left(self.app, before)), 1)
        finally:
            release_lock('h', token)
        self.assertEqual(self.finish(only_job().id).status, 'succeeded')
        self.assertEqual(uploads_left(self.app, before), set())
        self.assertEqual(list(HitEfficiency.select_version('h').all_fields()
                              .get(source='K40').spectra), ['s'])


class TestImportItem(MutationCase):
    def setUp(self):
        super().setUp()
        vc.create_version('e', 'main')
        c = Component.select_version('e').get(name='c1')
        c.description = 'newer'
        c.save()

    def import_url(self, version='b', source='e', objid=None):
        return self.url('component.import_from', version,
                        from_version=source,
                        itemid=objid or str(self.c1.original_id))

    def test_import(self):
        response = self.client.post(self.import_url())
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Component.select_version('b').get(name='c1')
                         .description, 'newer')
        self.assertEqual(response.headers['Location'],
                         self.url('component.view', 'b', object=self.c1))
        self.assertIn("Imported c1 from 'e'",
                      self.html(self.client.get(response.headers['Location'])))
        job = only_job()
        self.assertEqual((job.kind, job.scope), ('import_item', 'b'))
        self.assertEqual(job.result['succeeded'], 1)

    def test_unknown_item_and_version_are_404s(self):
        self.assertEqual(self.client.post(
            self.import_url(objid='nonsense')).status_code, 404)
        self.assertEqual(self.client.post(
            self.import_url(source='nope')).status_code, 404)

    def test_read_only(self):
        vc.create_tag('t', 'main')
        self.assertEqual(self.client.post(
            self.import_url('t')).status_code, 403)
        self.assertEqual(models.Job.objects.count(), 0)


class TestImportItemInTheBackground(ThreadedEditCase):
    def test_waits_for_a_locked_version(self):
        vc.create_version('e', 'main')
        c = Component.select_version('e').get(name='c1')
        c.description = 'newer'
        c.save()
        token = acquire_lock('b', 'a merge')
        try:
            response = self.client.post(self.url(
                'component.import_from', 'b', from_version='e',
                itemid=str(self.c1.original_id)))
            self.assertEqual(response.status_code, 303)
        finally:
            release_lock('b', token)
        self.assertEqual(self.finish(only_job().id).status, 'succeeded')
        self.assertEqual(Component.select_version('b').get(name='c1')
                         .description, 'newer')


class TestImportFile(MutationCase):
    def upload(self, data, name='docs.json', version='b'):
        return self.client.post(
            self.url('component.import_', version),
            data={'file': (io.BytesIO(data), name)},
            content_type='multipart/form-data')

    def exported(self):
        """ The JSON file that the export of c1 downloads """
        return self.client.get(self.url('component.get_json', 'b',
                                        object=self.c1)).get_data()

    def test_report_is_flashed_and_the_documents_are_listed_per_item(self):
        response = self.upload(self.exported())
        self.assertEqual(response.status_code, 302)
        job = only_job()
        self.assertEqual(job.kind, 'import_documents')
        self.assertEqual((job.result['succeeded'], job.result['failed']),
                         (1, 0))
        self.assertEqual(response.headers['Location'],
                         self.url('component.overview', 'b'))
        item = job.result['results'][0]
        self.assertTrue(item['ok'])
        self.assertEqual(item['url'], self.url('component.view', 'b',
                                               objid=item['id']))
        self.assertIn('Imported 1 documents', self.html(self.client.get(
            response.headers['Location'])))
        self.assertEqual(Component.select_version('b')(name='c1').count(), 2)
        self.assertEqual(self.uploads_left(), set())

    def test_the_report_is_plain_text_not_html(self):
        e2 = EmissionSpec(name='e2', version_tag='main').save()
        c2 = Component(name='c2', mass='1 kg', specs=[e2],
                       version_tag='main').save()
        data = self.client.get(self.url('component.get_json', 'main',
                                        object=c2)).get_data()
        # e2 is not in b: the reference to it is dropped
        response = self.upload(data)
        self.assertEqual(response.status_code, 302)
        messages = dict((category, text) for text, category in
                        only_job().result['messages'])
        self.assertTrue(messages['warning'].startswith(
            'Dropped references to documents not in this version: c2: '))
        self.assertNotIn('<', messages['warning'])
        html = self.html(self.client.get(response.headers['Location']))
        self.assertIn('Dropped references to documents not in this version',
                      html)
        self.assertNotIn('<ul>Dropped', html)

    def test_an_unreadable_file_is_the_400_page_it_always_was(self):
        response = self.upload(b'not json')
        self.assertEqual(response.status_code, 400)
        self.assertIn("Can't read docs.json", self.html(response))
        self.assertIn('not valid JSON', self.html(response))
        self.assertEqual(only_job().status, 'failed')
        self.assertEqual(self.uploads_left(), set())

    def test_a_document_that_cannot_be_imported_is_reported_per_item(self):
        # a document of another class is refused, the others are imported
        payload = json.dumps([{'_cls': 'EmissionSpec', 'name': 'bad'},
                              json.loads(self.exported())])
        response = self.upload(payload.encode())
        self.assertEqual(response.status_code, 302)
        job = only_job()
        self.assertEqual((job.result['succeeded'], job.result['failed']),
                         (1, 1))
        failed = [r for r in job.result['results'] if not r['ok']]
        self.assertEqual([r['id'] for r in failed], ['bad'])
        self.assertIn('not a Component', failed[0]['error'])
        html = self.html(self.client.get(response.headers['Location']))
        self.assertIn('Imported 1 documents', html)
        self.assertIn('Not imported: bad: ', html)
        self.assertEqual(self.uploads_left(), set())

    def test_a_version_that_became_read_only_removes_the_upload(self):
        """ The version was tagged while the job was queued """
        vc.create_tag('t', 'main')
        path = appjobs.save_upload(
            mock.Mock(save=lambda path: open(path, 'wb').close()))
        self.assertEqual(len(self.uploads_left()), 1)
        with self.assertRaises(job_kinds.Reported) as raised:
            job_kinds.import_documents_file({
                'cls': 'Component', 'version': 't', 'path': path,
                'filename': 'docs.json'})
        self.assertIn('read-only', str(raised.exception))
        self.assertEqual(self.uploads_left(), set())

    def test_a_locked_version_keeps_the_upload_for_the_retry(self):
        path = appjobs.save_upload(
            mock.Mock(save=lambda path: open(path, 'wb').close()))
        token = acquire_lock('b', 'a merge')
        try:
            with self.assertRaises(VersionLockedError):
                job_kinds.import_documents_file({
                    'cls': 'Component', 'version': 'b', 'path': path,
                    'filename': 'docs.json'})
            self.assertEqual(len(self.uploads_left()), 1)
        finally:
            release_lock('b', token)
            appjobs.remove_upload(path)

    def test_nothing_to_import(self):
        response = self.upload(b'[]')
        self.assertEqual(response.status_code, 302)
        self.assertEqual(only_job().result['results'], [])
        self.assertIn('Nothing to import', self.html(self.client.get(
            response.headers['Location'])))
        self.assertEqual(self.uploads_left(), set())

    def test_no_file(self):
        response = self.client.post(self.url('component.import_', 'b'),
                                    data={})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(models.Job.objects.count(), 0)

    def test_read_only(self):
        vc.create_tag('t', 'main')
        self.assertEqual(self.upload(b'[]', version='t').status_code, 403)
        self.assertEqual(models.Job.objects.count(), 0)
        self.assertEqual(self.uploads_left(), set())


def stubbed_records():
    """ Two radiopurity records with the ids r1 and r2, from the fixture """
    records, _ = rp.parse_results(fixture('mumetal'))
    for record, recid in zip(records, ['r1', 'r2']):
        record.raw = {**record.raw, '_id': recid}
    return records[:2]


class StubbedSearch:
    """ `rp.search` returns two records, or raises, without the network """
    def stub_search(self):
        patcher = mock.patch.object(rp, 'search', return_value=(
            stubbed_records(), []))
        self.search = patcher.start()
        self.addCleanup(patcher.stop)


class TestImportAssays(StubbedSearch, MutationCase):
    def setUp(self):
        super().setUp()
        self.stub_search()

    def post(self, selected, version='b'):
        return self.client.post(self.url('radiopurity.import_selected',
                                         version),
                                data={'q': 'copper', 'id': selected})

    def test_each_selected_record_is_a_result(self):
        response = self.post(['r1', 'missing', 'r2'])
        self.assertEqual(response.status_code, 302)
        job = only_job()
        self.assertEqual(job.kind, 'import_assays')
        self.assertEqual([r['ok'] for r in job.result['results']],
                         [True, False, True])
        self.assertEqual(Assay.select_version('b').count(), 2)
        text = self.html(self.client.get(response.headers['Location']))
        self.assertIn('Imported 2 assays', text)
        self.assertIn('Could not import missing: no longer in the search '
                      'results', text)

    def test_a_search_failure_is_flashed_and_goes_back(self):
        self.search.side_effect = rp.RadiopurityError('down')
        response = self.post(['r1'])
        self.assertEqual(only_job().status, 'failed')
        self.assertEqual(Assay.select_version('b').count(), 0)
        self.assertIn('down', self.html(self.client.get(
            response.headers['Location'])))

    def test_nothing_selected_makes_no_job(self):
        self.post([])
        self.assertEqual(models.Job.objects.count(), 0)
        self.search.assert_not_called()

    def test_the_search_page_stays_synchronous(self):
        """ GET reads only: it renders the results at once, makes no job
        and saves nothing """
        response = self.client.get(self.url('radiopurity.search', 'b',
                                            q='copper'))
        self.assertEqual(response.status_code, 200)
        self.search.assert_called_once()
        self.assertEqual(models.Job.objects.count(), 0)
        self.assertEqual(Assay.select_version('b').count(), 0)

    def test_read_only(self):
        vc.create_tag('t', 'main')
        self.assertEqual(self.post(['r1'], 't').status_code, 403)
        self.assertEqual(models.Job.objects.count(), 0)


class TestImportAssaysInTheBackground(StubbedSearch, ThreadedEditCase):
    def test_waits_for_a_locked_version(self):
        self.stub_search()
        token = acquire_lock('b', 'a merge')
        try:
            response = self.client.post(
                self.url('radiopurity.import_selected', 'b'),
                data={'q': 'copper', 'id': ['r1', 'r2']})
            self.assertEqual(response.status_code, 303)
            self.assertEqual(Assay.select_version('b').count(), 0)
        finally:
            release_lock('b', token)
        self.assertEqual(self.finish(only_job().id).status, 'succeeded')
        self.assertEqual(Assay.select_version('b').count(), 2)


if __name__ == '__main__':
    unittest.main()
