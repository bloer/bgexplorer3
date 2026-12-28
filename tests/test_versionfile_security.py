""" Hostile and odd version files, and what imported text does on the pages """
import io
import json
import os
import tarfile
import unittest
from unittest import mock
from bson import ObjectId, json_util
from mongoengine import disconnect
import bgexplorer.models.signals  # noqa: F401, sets the file format's name
from bgexplorer.application import jobs as appjobs
from bgexplorer.jobs import models as job_models
from bgexplorer.models.assay import Assay
from bgexplorer.models.component import Component
from bgexplorer.models.cosmogenic import ActivatedMaterial
from bgexplorer.models.emissionspec import EmissionSpec
from bgexplorer.models.hiteff import HitEfficiency
from bgexplorer.models.settings import VersionSettings
from bgexplorer.versioning import archive, control as vc
from bgexplorer.versioning.archive import (import_version, read_version_file,
                                           VersionFileError)
from bgexplorer.versioning.history import VersionEvent
from bgexplorer.versioning.record import VersionRecord, get_record
from bgexplorer.versioning.verdoc import versioned_classes
from tests.dbutil import connect_test_db, reset_collections
from tests.test_auth import AuthTestCase
from tests.test_app_components import AppTestCase
from tests.test_jobs_api import OperationCase
from tests.test_jobs_app import clear_jobs
from tests.test_versionfile import (make_file, make_model, export_bytes,
                                    read_members, snapshot)

# for a name (which can't hold a '/') and for text the file's manifest holds
XSS = ("<img src=x onerror=xssmarker()>", "<script>xssmarker()</script>")


def one_of_each() -> dict:
    """ {class: [document as the file holds it]}, written without a database """
    docs = {Component: [Component(original_id=ObjectId(), name='c1',
                                  mass='1 kg')],
            EmissionSpec: [Assay(original_id=ObjectId(), name='assay')],
            ActivatedMaterial: [ActivatedMaterial(
                original_id=ObjectId(), name='Cu', material='copper')],
            HitEfficiency: [HitEfficiency(original_id=ObjectId(), source='K40',
                                          location='c1')],
            VersionSettings: [VersionSettings(original_id=ObjectId())]}
    return {cls: [json_util.loads(json_util.dumps(
        doc.to_mongo(), json_options=archive.JSON_OPTIONS)) for doc in sons]
        for cls, sons in docs.items()}


def file_of(docs=None, manifest=None, members=None) -> bytes:
    """ A version file of `docs` ({class: [document]}, by default one of each
    kind), whose manifest has the fields of `manifest` changed, and whose files
    are replaced by `members` ({name: bytes})
    """
    docs = one_of_each() if docs is None else docs
    files = {f"{cls._get_collection_name()}.jsonl": b''.join(
        json_util.dumps(son, json_options=archive.JSON_OPTIONS).encode()
        + b'\n' for son in sons) for cls, sons in docs.items()}
    counts = {cls.__name__: len(sons) for cls, sons in docs.items()}
    files['manifest.json'] = json.dumps(dict(
        dict(format='bgexplorer-version', format_version=1, counts=counts),
        **(manifest or {}))).encode()
    files.update(members or {})
    return make_file(files)


def refused(data) -> VersionFileError:
    try:
        read_version_file(io.BytesIO(data))
    except VersionFileError as e:
        return e
    raise AssertionError("The file was accepted")


class TestHostileFiles(unittest.TestCase):
    def test_valid_file(self):
        manifest, docs = read_version_file(io.BytesIO(file_of()))
        self.assertEqual(sum(map(len, docs.values())), 5)

    def test_tar_members_that_are_not_plain_files(self):
        # members are only ever read, never extracted, but they are refused
        def member(name, type_, linkname=''):
            info = tarfile.TarInfo(name)
            info.type, info.linkname = type_, linkname
            return info
        good = file_of()
        cases = {
            'symlink': member('component.jsonl', tarfile.SYMTYPE,
                              '/etc/passwd'),
            'hardlink': member('component.jsonl', tarfile.LNKTYPE,
                               'manifest.json'),
            'directory': member('component.jsonl', tarfile.DIRTYPE),
            'parent': member('../component.jsonl', tarfile.REGTYPE),
            'absolute': member('/component.jsonl', tarfile.REGTYPE),
            'dot slash': member('./component.jsonl', tarfile.REGTYPE),
        }
        for case, info in cases.items():
            with self.subTest(case=case):
                buf = io.BytesIO()
                with tarfile.open(fileobj=buf, mode='w:gz') as tar:
                    manifest = tarfile.TarInfo('manifest.json')
                    data = read_members(good)['manifest.json']
                    manifest.size = len(data)
                    tar.addfile(manifest, io.BytesIO(data))
                    tar.addfile(info)
                self.assertIn(info.name, str(refused(buf.getvalue())))

    def test_a_member_in_the_file_twice(self):
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode='w:gz') as tar:
            for _ in range(2):
                info = tarfile.TarInfo('manifest.json')
                info.size = 2
                tar.addfile(info, io.BytesIO(b'{}'))
        self.assertIn('twice', str(refused(buf.getvalue())))

    def test_documents_that_are_refused(self):
        changes = {
            'unknown units': dict(mass=dict(value=1.0, units='parsec')),
            'junk mass': dict(mass='junk'),
            'level that is no number': dict(hierarchy_level='abc'),
            'query as a name': dict(name={'$regex': '.*'}),
            'operator as a key': dict(extra_metadata={'$set': 1}),
            'class as a list': {'_cls': ['Component']},
            'class as an object': {'_cls': {'a': 1}},
            'no original id': dict(original_id=None),
        }
        for case, change in changes.items():
            with self.subTest(case=case):
                docs = one_of_each()
                docs[Component][0].update(change)
                error = refused(file_of(docs))
                self.assertTrue(error.problems, error)

    def test_counts_that_are_not_an_object(self):
        for counts in ([], 'x', 5, None):
            with self.subTest(counts=counts):
                self.assertIn('counts', str(refused(
                    file_of(manifest=dict(counts=counts)))))

    def test_nesting_that_is_too_deep(self):
        deep = b'[' * 100000 + b'\n'
        for name in ('manifest.json', 'component.jsonl'):
            with self.subTest(name=name):
                error = refused(file_of(members={name: deep}))
                self.assertIn('recursion depth',
                              ' '.join([str(error)] + error.problems))

    def test_unknown_fields(self):
        # a typo, or a file from a newer release
        for cls in (EmissionSpec, ActivatedMaterial, VersionSettings):
            with self.subTest(cls=cls.__name__):
                docs = one_of_each()
                docs[cls][0]['zzz'] = 1
                error = refused(file_of(docs))
                self.assertTrue(any('zzz' in p for p in error.problems),
                                error.problems)


class TestFileInvariants(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        connect_test_db()

    @classmethod
    def tearDownClass(cls):
        disconnect()

    def setUp(self):
        reset_collections(VersionRecord, VersionEvent, *versioned_classes())
        make_model()

    def same_files(self, a, b):
        """ Two exports hold the same documents and counts """
        a, b = read_members(a), read_members(b)
        self.assertEqual(a.keys(), b.keys())
        for name in a:
            if name == 'manifest.json':
                a[name], b[name] = [
                    {k: v for k, v in json.loads(data).items() if k not in (
                        'exported', 'version_tag', 'description')}
                    for data in (a[name], b[name])]
            with self.subTest(name=name):
                self.assertEqual(a[name], b[name])

    def test_a_copy_of_a_copy_exports_the_same(self):
        exported = {'src': export_bytes('src')}
        for tag, source in (('copy1', 'src'), ('copy2', 'copy1')):
            import_version(io.BytesIO(exported[source]), tag)
            exported[tag] = export_bytes(tag)
            self.same_files(exported['src'], exported[tag])

    def test_an_empty_version_and_a_file_with_only_a_manifest(self):
        # importing adds the default settings, which a model's version has
        # anyway; after that the file stays the same
        vc.create_version('empty')
        import_version(io.BytesIO(export_bytes('empty')), 'empty1')
        import_version(io.BytesIO(file_of(docs={})), 'bare1')
        for tag in ('empty1', 'bare1'):
            with self.subTest(tag=tag):
                first = export_bytes(tag)
                counts = json.loads(read_members(first)['manifest.json'])[
                    'counts']
                self.assertEqual(counts['Component'], 0)
                import_version(io.BytesIO(first), f'{tag}-again')
                self.same_files(first, export_bytes(f'{tag}-again'))

    def all_or_nothing(self, changes):
        """ Import files whose manifest holds each of `changes`: each either
        fails and leaves the database as it was, or makes a complete version
        """
        for i, change in enumerate(changes):
            with self.subTest(change=change):
                before = snapshot()
                tag = f'odd{i}'
                try:
                    import_version(io.BytesIO(file_of(manifest=change)), tag)
                except Exception:
                    self.assertEqual(snapshot(), before)
                else:
                    self.assertIsNone(get_record(tag).lock)

    def test_manifest_fields_of_odd_types(self):
        self.all_or_nothing([dict(exported={'a.b': 1}), dict(exported=[1, 2]),
                             dict(description=7)])

    @unittest.expectedFailure
    def test_manifest_version_tag_that_is_not_text(self):
        # the history can't record it, which is found out after the documents
        # are inserted, so the error leaves a whole version behind
        self.all_or_nothing([dict(version_tag=5), dict(version_tag={'$a': 1})])


class TestImportedTextIsEscaped(AppTestCase):
    def setUp(self):
        super().setUp()
        VersionEvent.drop_collection()
        make_model('main')

    def hostile(self, **changes) -> bytes:
        members = read_members(export_bytes('main'))
        sons = [json_util.loads(line) for line in
                members['component.jsonl'].splitlines()]
        sons[0].update(name=XSS[0], **changes)
        members['component.jsonl'] = b'\n'.join(
            json_util.dumps(son, json_options=archive.JSON_OPTIONS).encode()
            for son in sons) + b'\n'
        manifest = json.loads(members['manifest.json'])
        members['manifest.json'] = json.dumps(
            dict(manifest, version_tag=XSS[1])).encode()
        return make_file(members)

    def post(self, data):
        return self.client.post(self.url('versions.import_file'), data={
            'file': (io.BytesIO(data), 'x.bgx.tar.gz'), 'version_tag': 'copy',
            'type': 'branch'})

    def assertEscaped(self, response, shown=True):
        raw = response.get_data(as_text=True)
        for payload in XSS:
            self.assertNotIn(payload, raw)
        if shown:
            self.assertIn('xssmarker', raw)
            self.assertIn('&lt;', raw)

    def test_names_and_the_manifest(self):
        self.assertEqual(self.post(self.hostile()).status_code, 302)
        component = Component.select_version('copy').get(name=XSS[0])
        for url in (self.url('index'), self.url('overview', 'copy'),
                    self.url('component.view', 'copy', object=component)):
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertEqual(response.status_code, 200)
                self.assertEscaped(response)

    def test_the_problems_listed(self):
        response = self.post(self.hostile(mass='junk'))
        self.assertEqual(response.status_code, 400)
        self.assertFalse(vc.version_exists('copy'))
        self.assertEscaped(response)


class TestImportCsrf(AppTestCase):
    app_config = {'WTF_CSRF_ENABLED': True}

    def setUp(self):
        super().setUp()
        clear_jobs()
        VersionEvent.drop_collection()
        make_model('main')
        self.data = export_bytes('main')

    def post(self, **extra):
        return self.client.post(self.url('versions.import_file'), data=dict(
            {'file': (io.BytesIO(self.data), 'x.bgx.tar.gz'),
             'version_tag': 'copy', 'type': 'branch'}, **extra))

    def test_the_form_needs_its_token(self):
        self.assertEqual(self.post().status_code, 400)
        self.assertFalse(vc.version_exists('copy'))
        self.assertEqual(job_models.Job.objects.count(), 0)
        html = self.client.get(self.url('versions.import_file')
                               ).get_data(as_text=True)
        token = html.split('name="csrf_token" value="')[1].split('"')[0]
        self.assertEqual(self.post(csrf_token=token).status_code, 302)
        self.assertTrue(vc.version_exists('copy'))


class TestSessionCookie(AuthTestCase):
    def test_same_site(self):
        # the API import is a form that needs no CSRF token, so a browser
        # must not send the session cookie with requests from other sites
        self.make_user('u1')
        cookies = self.login('u1').headers.getlist('Set-Cookie')
        session = [c for c in cookies if c.startswith('session=')]
        self.assertEqual(len(session), 1, cookies)
        self.assertIn('SameSite=Lax', session[0])
        self.assertIn('HttpOnly', session[0])


class TestUploadNames(OperationCase):
    def test_the_name_of_the_upload_is_not_used(self):
        real = appjobs.new_upload_path
        paths = []

        def spy():
            paths.append(real())
            return paths[-1]
        for n, name in enumerate(('../../evil.gz', 'evil<b>.gz')):
            for endpoint, status in (('versions.import_file', 302),
                                     ('api.import_version', 201)):
                with self.subTest(name=name, endpoint=endpoint):
                    form = self.upload(version_tag=f'copy{n}{status}')
                    form['file'] = (form['file'][0], name)
                    with mock.patch.object(appjobs, 'new_upload_path', spy):
                        response = self.client.post(self.url(endpoint),
                                                    data=form)
                    self.assertEqual(response.status_code, status)
                    self.assertRegex(os.path.basename(paths[-1]),
                                     r'^upload-[0-9a-f]{32}\.bgx$')
                    self.assertEqual(self.files(), [])
        folder = self.app.config['JOBS_FILES_DIR']
        for path in (folder, os.path.dirname(folder)):
            self.assertNotIn('evil.gz', os.listdir(path))
