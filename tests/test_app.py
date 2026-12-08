""" Smoke tests for the web application: every GET endpoint should render
for every object without errors
"""
import os
import re
import unittest
import flask
import mongoengine
from bson import ObjectId
from io import BytesIO
from html import unescape
from bgexplorer.application import documents_api
from bgexplorer.application.app import create_app
from bgexplorer.models.component import Component, Assembly, Placement
from bgexplorer.models.emissionspec import EmissionSpec, EmissionSource
from bgexplorer.models.hiteff import HitEfficiency
from bgexplorer.models.cosmogenic import ActivatedMaterial, CosmogenicIsotope
from bgexplorer.versioning.verdoc import VersionedDocument
from bgexplorer.models.settings import get_settings
from bgexplorer.versioning import control as vc
from bgexplorer.versioning.record import get_record
from bgexplorer.models.histogram import Histogram
from bgexplorer.models.users import User
from bgexplorer.models.asymmetric import AsymmetricUncertainty
from bgexplorer.models.common import units
from tests import load_example
from tests.dbutil import TEST_MONGODB_URI, connect_test_db, reset_collections
import numpy as np

# populating the full examples takes a few minutes, so is opt-in
RUN_EXAMPLES = bool(os.environ.get('BGEXPLORER_TEST_EXAMPLES'))

# endpoints that aren't pages, or need a job (see test_jobs_app)
SKIP_ENDPOINTS = {'static', 'jobs.status', 'jobs.status_json', 'jobs.download',
                  'api.get_job',
                  # data endpoints with their own tests (test_table_data.py)
                  'api.collection_tabledata', 'api.object_tabledata'}

# endpoints whose GET doesn't return 200 with the test fixtures
EXPECTED_STATUS = {'admin.logo': 404,  # no logo is set
                   'auth.setup': 404,  # logins are disabled
                   'api.plan_merge': 400,  # needs a source version
                   # activated materials have no source terms of their own
                   'activatedmaterial.sourceterms': 404,
                   # results of these need a component to be relative to
                   **{f'{bp}.{ep}': 400 for bp in ('emissionspec', 'hitefficiency')
                      for ep in ('dashboard_json', 'spectrum_json')}}


def reset_database(drop=False):
    """ Remove every document from the test database. The indexes are kept
    unless `drop`: building them again costs about a second whenever an app
    starts, but a test of startup on a new database needs them gone
    """
    connect_test_db()
    db = mongoengine.get_db()
    for name in db.list_collection_names():
        if drop:
            db.drop_collection(name)
        else:
            db[name].delete_many({})
    mongoengine.disconnect()


class AppSmokeTest:
    """ Mixin: subclasses must set `version` and populate the database in
    `populate`
    """
    version = VersionedDocument.get_default_tag()
    # max objects per collection to test
    maxobjects = None
    # more app config, which wins over the settings below
    app_config = {}

    @classmethod
    def populate(cls):
        raise NotImplementedError

    @classmethod
    def setUpClass(cls):
        reset_database()
        cls.app = create_app(config={'MONGODB_URI': TEST_MONGODB_URI,
                                     'TESTING': True, 'LOGIN_DISABLED': True,
                                     'WTF_CSRF_ENABLED': False,
                                     **cls.app_config})
        cls.populate()
        # for the user admin pages
        User(name='smoketest').save()

    @classmethod
    def tearDownClass(cls):
        mongoengine.disconnect()

    def setUp(self):
        self.client = self.app.test_client()

    def objects(self, blueprint):
        cls = self.app.blueprints[blueprint].doc_cls
        return list(cls.select_version(self.version)[:self.maxobjects])

    def urls(self):
        """ Yield (endpoint, url) for every GET endpoint and object """
        for rule in self.app.url_map.iter_rules():
            if ('GET' not in rule.methods or rule.endpoint in SKIP_ENDPOINTS
                    or rule.endpoint.endswith('.static')):
                continue
            values = {}
            if 'active_version' in rule.arguments:
                values['active_version'] = self.version
            # items not loaded from the active version are named 'itemid'
            itemkey = 'objid' if 'objid' in rule.arguments else 'itemid'
            if 'collection' in rule.arguments:
                # the document API: one rule for every collection
                for collection, cls in documents_api.COLLECTIONS.items():
                    if itemkey in rule.arguments:
                        objects = list(cls.select_version(
                            self.version)[:self.maxobjects])
                    else:
                        objects = [None]
                    for obj in objects:
                        built = dict(values, collection=collection)
                        if obj is not None:
                            built[itemkey] = str(obj.original_id)
                        yield rule.endpoint, rule.build(built)[1]
                continue
            if itemkey not in rule.arguments:
                objects = [None]
            else:
                blueprint = rule.endpoint.split('.')[0]
                objects = self.objects(blueprint)
                self.assertTrue(objects, f"No objects to test {rule}")
            if 'other_version' in rule.arguments:
                values['other_version'] = self.version
            for obj in objects:
                if obj is not None:
                    values[itemkey] = str(obj.original_id)
                if 'userid' in rule.arguments:
                    for user in User.objects:
                        yield rule.endpoint, rule.build(
                            dict(values, userid=str(user.id)))[1]
                    continue
                if 'attachmentid' in rule.arguments:
                    for attachment in getattr(obj, 'attachments', []):
                        yield rule.endpoint, rule.build(
                            dict(values, attachmentid=str(attachment.id)))[1]
                    continue
                yield rule.endpoint, rule.build(values)[1]

    def check_get(self, endpoint, url):
        response = self.client.get(url)
        self.assertEqual(response.status_code,
                         EXPECTED_STATUS.get(endpoint, 200),
                         f"{endpoint}: GET {url}")
        return response

    def test1_get_all(self):
        tested = set()
        for endpoint, url in self.urls():
            tested.add(endpoint)
            with self.subTest(url=url):
                self.check_get(endpoint, url)
        # make sure the url discovery found everything
        for endpoint in ('index', 'overview', 'component.view',
                         'component.get_attachment',
                         'emissionspec.get_attachment',
                         'emissionspec.sourceterms', 'hitefficiency.view',
                         'component.diff', 'hitefficiency.diff',
                         'export_version', 'api.export_version',
                         'versions.import_file',
                         'activatedmaterial.view',
                         'activatedmaterial.get_attachment',
                         'versions.new', 'versions.delete',
                         'edit_settings', 'api.list_versions',
                         'api.get_version', 'api.list_documents',
                         'api.get_document'):
            self.assertIn(endpoint, tested)

    def test3_relativeto(self):
        """ component views relative to an assembly """
        for assembly in Assembly.select_version(self.version)[:3]:
            for placement in assembly.children:
                with self.app.test_request_context():
                    flask.g.active_version = self.version
                    url = flask.url_for('component.view',
                                        object=placement.component,
                                        relativeto=assembly)
                self.check_get('component.view', url)


class TestAppSmall(AppSmokeTest, unittest.TestCase):
    """ A small model covering every collection """
    def loaded(self, endpoint, obj, field):
        """ Is `field` loaded for `obj` at `endpoint`? """
        blueprint = self.app.blueprints[endpoint.split('.')[0]]
        with self.app.test_request_context():
            flask.g.active_version = self.version
            url = flask.url_for(endpoint, object=obj)
        with self.app.test_request_context(url):
            self.app.preprocess_request()
            obj = flask.g.object
            if field == 'spectra':
                return obj.spectra.is_complete()
            return obj.attachments_loaded()

    def test4_deferred_fields(self):
        """ Large fields are left out of the default queries, so pages that
        don't need them don't load them, and endpoints that do reload them
        """
        hiteff = HitEfficiency.select_version(self.version).get(source='Th232')
        c1 = Component.select_version(self.version).get(name='c1')
        self.assertFalse(self.loaded('hitefficiency.view', hiteff, 'spectra'))
        self.assertFalse(self.loaded('component.view', c1, 'attachments'))
        with self.app.test_request_context():
            flask.g.active_version = self.version
            hiteff_url = flask.url_for('hitefficiency.get_json', object=hiteff)
            c1_url = flask.url_for('component.get_json', object=c1)
        self.assertIn('s1', self.client.get(hiteff_url).get_json()['spectra'])
        # populate() attached b'hello'
        self.assertIn('aGVsbG8=',
                      self.client.get(c1_url).get_data(as_text=True))

    def relativeto_url(self, endpoint, obj, **values):
        with self.app.test_request_context():
            flask.g.active_version = self.version
            return flask.url_for(endpoint, object=obj, **values)

    def test5_relativeto(self):
        """ the component that results are relative to is chosen, shown and
        kept in links
        """
        get = lambda name: Component.select_version(self.version).get(name=name)
        e1 = EmissionSpec.select_version(self.version).get(name='e1')
        hiteff = HitEfficiency.select_version(self.version).get(source='Th232')
        a1, a2, c1 = get('a1'), get('a2'), get('c1')

        # the picker lists every level that has the spec, roots first
        url = self.relativeto_url('emissionspec.choose_relativeto', e1)
        html = self.client.get(url).get_data(as_text=True)
        rows = re.findall(r'<td><a href="[^"]*relativeto=(\w+)[^"]*">([^<]*)</a>',
                          html)
        self.assertEqual([name for _, name in rows], ['a2', 'a1', 'c1', 'c2'])
        self.assertEqual(rows[0][0], str(a2.original_id))
        # layers with no hit efficiencies are marked, and can be hidden
        self.assertEqual(html.count('no hit efficiencies</span>'),
                         html.count('<tr class="text-secondary">'))
        self.assertGreater(html.count('<tr class="text-secondary">'), 0)
        url = self.relativeto_url('emissionspec.choose_relativeto', e1,
                                  hide_empty=1)
        shown = self.client.get(url).get_data(as_text=True)
        self.assertNotIn('<tr class="text-secondary">', shown)
        self.assertIn('>a1</a>', shown)
        self.assertNotIn('>c2</a>', shown)
        # only those with hit efficiencies for the hit efficiency
        url = self.relativeto_url('hitefficiency.choose_relativeto', hiteff,
                                  next='sourceterms')
        html = self.client.get(url).get_data(as_text=True)
        self.assertIn(self.relativeto_url('hitefficiency.sourceterms', hiteff,
                                          relativeto=a1), unescape(html))
        # the page the picker goes on to is limited
        self.assertEqual(self.client.get(self.relativeto_url(
            'emissionspec.choose_relativeto', e1, next='edit')).status_code,
            400)

        # results need a component to be relative to
        url = self.relativeto_url('emissionspec.results', e1)
        html = self.client.get(url).get_data(as_text=True)
        self.assertIn('relativeto-choices', html)
        self.assertNotIn('Showing results relative to', html)
        self.assertEqual(self.client.get(self.relativeto_url(
            'emissionspec.dashboard_json', e1)).status_code, 400)

        # and show them when chosen, in links that keep it
        url = self.relativeto_url('emissionspec.results', e1, relativeto=a1)
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        html = unescape(response.get_data(as_text=True))
        self.assertIn('Showing results relative to', html)
        self.assertIn(self.relativeto_url('emissionspec.sourceterms', e1,
                                          relativeto=a1), html)
        self.assertNotIn(self.relativeto_url('emissionspec.sourceterms', e1)
                         + '"', html)
        url = self.relativeto_url('emissionspec.dashboard_json', e1,
                                  relativeto=a1)
        self.assertEqual(self.client.get(url).get_json()['ntotal'], 2)
        # the clear link doesn't keep it
        self.assertIn(self.relativeto_url('emissionspec.results', e1,
                                          relativeto=None), html)
        # it follows to the spec's component pages too
        html = unescape(self.client.get(self.relativeto_url(
            'component.sourceterms', c1, relativeto=a2)).get_data(as_text=True))
        self.assertIn(self.relativeto_url('component.results', c1,
                                          relativeto=a2), html)
        # but not to other versions, which may not have it
        self.assertEqual(self.client.get(self.relativeto_url(
            'component.view', c1, relativeto='nonsense')).status_code, 404)
        self.assertEqual(self.client.get(self.relativeto_url(
            'component.view', c1, relativeto=str(ObjectId()))).status_code, 404)

    @classmethod
    def populate(cls):
        HitEfficiency(source='Th232', location='c1',
                      scalars=dict(v1='0.1 +- 0.01 dru/mBq'),
                      spectra=dict(s1=Histogram(
                          AsymmetricUncertainty.fromcounts(np.arange(5.))
                          * units('dru/mBq'), np.arange(6.) * units.keV)),
                      ).save()
        HitEfficiency(source='K40', location='a1',
                      scalars=dict(v1='<0.2 dru/mBq')).save()
        e1 = EmissionSpec(name='e1', sources=[
            EmissionSource(name='Th232', rate='10 +- 1 mBq/kg'),
            EmissionSource(name='K40', rate='<25 mBq/kg'),
            EmissionSource(name='U238', rate='1 ppb'),
            ]).save()
        c1 = Component(name='c1', mass='2 kg', location='c1',
                       specs=[e1]).save()
        c1.add_owned_spec(EmissionSpec(name='c1 Co60', sources=[
            EmissionSource(name='Co60', rate='2 mBq/kg')]))
        c2 = Component(name='c2', surface_area='1 m**2', specs=[e1]).save()
        a1 = Assembly(name='a1', location='a1', children=[
            Placement(component=c1, weight=2),
            Placement(component=c2, label='c2 label'),
            ]).save()
        Assembly(name='a2', components=[a1, c1]).save()
        m1 = ActivatedMaterial(name='m1', isotopes=[CosmogenicIsotope(
            isotope='Co60', activationrate='97 +- 10 1/kg/day')]).save()

        # add an attachment through the web interface
        client = cls.app.test_client()
        with cls.app.test_request_context():
            flask.g.active_version = cls.version
            urls = [flask.url_for('component.add_attachments', object=c1),
                    flask.url_for('emissionspec.add_attachments', object=e1),
                    flask.url_for('activatedmaterial.add_attachments',
                                  object=m1)]
        for url in urls:
            response = client.post(url, data=dict(
                fupload=(BytesIO(b'hello'), 'hello.txt'),
                description='test attachment'))
            assert response.status_code == 302, response.status_code


class TestAppVersions(unittest.TestCase):
    """ Pages to manage versions """
    @classmethod
    def setUpClass(cls):
        reset_database()
        cls.app = create_app(config={'MONGODB_URI': TEST_MONGODB_URI,
                                     'TESTING': True, 'LOGIN_DISABLED': True,
                                     'WTF_CSRF_ENABLED': False})

    @classmethod
    def tearDownClass(cls):
        mongoengine.disconnect()

    def setUp(self):
        for version in vc.list_versions():
            if version.version_tag != 'main':
                vc.delete_version(version.version_tag)
        reset_collections(Component)
        self.c1 = Component(name='c1').save()
        vc.create_tag('v1', 'main', description='first tag')
        self.client = self.app.test_client()

    def url(self, endpoint, **values):
        with self.app.test_request_context():
            return flask.url_for(endpoint, **values)

    def test_index(self):
        html = self.client.get('/').get_data(as_text=True)
        self.assertIn('first tag', html)
        self.assertIn(self.url('overview', active_version='v1'), html)
        self.assertIn(self.url('overview', active_version='main'), html)
        vc.create_branch('b1', 'main')
        html = self.client.get('/').get_data(as_text=True)
        self.assertIn(self.url('versions.delete', active_version='b1'), html)
        # admins can delete tags, but nobody the default version
        self.assertIn(self.url('versions.delete', active_version='v1'), html)
        html2 = self.client.get(self.url('overview', active_version='v1'))
        self.assertIn(self.url('versions.delete', active_version='v1'),
                      html2.get_data(as_text=True))
        self.assertNotIn(self.url('versions.delete', active_version='main'),
                         html)
        html2 = self.client.get(self.url('overview', active_version='main'))
        self.assertNotIn(self.url('versions.delete', active_version='main'),
                         html2.get_data(as_text=True))

    def test_new(self):
        url = self.url('versions.new')
        response = self.client.get(url, query_string={'from': 'v1',
                                                      'type': 'tag'})
        self.assertEqual(response.status_code, 200)
        self.assertIn('<option value="v1" selected>',
                      response.get_data(as_text=True))
        response = self.client.post(url, data={'version_tag': 'b1',
                                               'from': 'v1', 'type': 'branch',
                                               'description': 'a branch'})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.location,
                         self.url('overview', active_version='b1'))
        record = get_record('b1')
        self.assertTrue(record.editable)
        self.assertEqual(record.description, 'a branch')
        self.assertEqual(Component.select_version('b1').count(), 1)
        # the flash message is shown
        html = self.client.get(response.location).get_data(as_text=True)
        self.assertIn("Created branch 'b1' from 'v1'", unescape(html))

        response = self.client.post(url, data={'version_tag': 'b1'})
        self.assertEqual(response.status_code, 400)
        self.assertIn('already exists', response.get_data(as_text=True))
        response = self.client.post(url, data={'version_tag': 't2',
                                               'type': 'tag'})
        self.assertEqual(response.status_code, 400)
        self.assertFalse(vc.version_exists('t2'))

    def test_delete(self):
        vc.create_branch('b1', 'main')
        url = self.url('versions.delete', active_version='b1')
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertIn('id="deleteversion"', response.get_data(as_text=True))
        response = self.client.post(url)
        self.assertEqual(response.status_code, 302)
        self.assertFalse(vc.version_exists('b1'))
        self.assertEqual(Component.select_version('main').count(), 1)
        self.assertEqual(self.client.get(url).status_code, 404)

        url = self.url('versions.delete', active_version='main')
        html = self.client.get(url).get_data(as_text=True)
        self.assertNotIn('id="deleteversion"', html)
        self.assertEqual(self.client.post(url).status_code, 403)
        self.assertEqual(self.client.post(url, data={'confirm': 'main'})
                         .status_code, 403)
        self.assertTrue(vc.version_exists('main'))

    def test_delete_tag(self):
        url = self.url('versions.delete', active_version='v1')
        html = self.client.get(url).get_data(as_text=True)
        self.assertIn('id="deleteversion"', html)
        self.assertIn('name="confirm"', html)
        self.assertIn('Tags are permanent', unescape(html))
        # a button that stays disabled until the name is typed
        self.assertIn('id="deletebutton" disabled', html)
        for data in ({}, {'confirm': ''}, {'confirm': 'V1'},
                     {'confirm': 'main'}):
            with self.subTest(data=data):
                response = self.client.post(url, data=data)
                self.assertEqual(response.status_code, 400)
                self.assertIn('must be the name of the tag',
                              unescape(response.get_data(as_text=True)))
                self.assertTrue(vc.version_exists('v1'))
        response = self.client.post(url, data={'confirm': 'v1'})
        self.assertEqual(response.status_code, 302)
        self.assertFalse(vc.version_exists('v1'))
        self.assertEqual(Component.select_version('main').count(), 1)

    def test_delete_branch_needs_no_confirmation(self):
        vc.create_branch('b1', 'main')
        url = self.url('versions.delete', active_version='b1')
        self.assertNotIn('name="confirm"',
                         self.client.get(url).get_data(as_text=True))

    def test_route_names_as_versions(self):
        """ versions named like top-level routes don't collide with them """
        for tag in ('api', 'versions', 'component'):
            vc.create_version(tag, 'main')
            url = self.url('component.view', active_version=tag,
                           objid=str(self.c1.original_id))
            self.assertEqual(url, f'/explore/{tag}/component/'
                                  f'{self.c1.original_id}')
            self.assertEqual(self.client.get(url).status_code, 200)
            self.assertEqual(self.client.get(f'/explore/{tag}').status_code,
                             200)
        self.assertEqual(self.client.get('/api/v1/versions').status_code, 200)

    def test_unknown_version(self):
        response = self.client.get('/explore/nope')
        self.assertEqual(response.status_code, 404)
        self.assertIn("Version 'nope' does not exist",
                      unescape(response.get_data(as_text=True)))
        self.assertEqual(self.client.get('/explore/nope/component/').status_code,
                         404)
        self.assertFalse(vc.version_exists('nope'))
        response = self.client.get('/api/v1/nothing')
        self.assertEqual(response.status_code, 404)
        self.assertIn('error', response.get_json())

    def test_readonly(self):
        c1 = Component.select_version('v1').get()
        edit = self.url('component.edit', active_version='v1', object=c1)
        view = self.url('component.view', active_version='v1', object=c1)
        html = self.client.get(view).get_data(as_text=True)
        self.assertIn('tag: read-only', html)
        self.assertNotIn(edit, html)
        self.assertEqual(self.client.get(edit).status_code, 403)
        response = self.client.post(edit, data={'name': 'changed'})
        self.assertEqual(response.status_code, 403)
        self.assertIn('read-only', response.get_data(as_text=True))
        attach = self.url('component.add_attachments', active_version='v1',
                          object=c1)
        response = self.client.post(attach, data=dict(
            fupload=(BytesIO(b'hello'), 'hello.txt'), description='x'))
        self.assertEqual(response.status_code, 403)
        c1.reload()
        self.assertEqual(c1.name, 'c1')
        self.assertEqual(len(c1.attachments), 0)
        # the branch can be edited
        edit = self.url('component.edit', active_version='main',
                        object=self.c1)
        self.assertIn(edit, self.client.get(self.url(
            'component.view', active_version='main', object=self.c1))
            .get_data(as_text=True))
        self.assertEqual(self.client.get(edit).status_code, 200)

    def test_settings(self):
        HitEfficiency(source='K40', location='c1',
                      scalars=dict(v1='0.1 dru/mBq')).save()
        url = self.url('edit_settings', active_version='main')
        html = self.client.get(self.url('overview', active_version='main'))\
            .get_data(as_text=True)
        self.assertIn(url, html)
        html = self.client.get(url).get_data(as_text=True)
        self.assertIn('name="hiteffdbconfig.display_scalars[v1].display_unit"',
                      html)
        self.assertIn('name="addsources.source"', html)
        scalar = 'hiteffdbconfig.display_scalars[v1]'
        data = {
            'description': 'edited',
            '_listfields': ['addsources', 'hiteffdbconfig.rois',
                            'hiteffdbconfig.extra_columns', 'editable'],
            'addsources.source': ['Th232'],
            'addsources.newsource': ['Ra228'],
            'addsources.ratio': ['0.5'],
            'addsources.ratiotype': ['abundance'],
            'addsources.comment': [''],
            'hiteffdbconfig.extra_columns': ['material', ''],
            f'{scalar}.display_name': 'V1',
            f'{scalar}.display_unit': 'mdru',
            f'{scalar}.description': '',
            f'{scalar}.link_spectrum': '',
            f'{scalar}.hide': 'true',
            'hiteffdbconfig.rois.display_name': ['roi1', 'roi2'],
            'hiteffdbconfig.rois.link_spectrum': ['s1', 's2'],
            'hiteffdbconfig.rois.start': ['1 keV', '2 keV'],
            'hiteffdbconfig.rois.stop': ['10 keV', '20 keV'],
            'hiteffdbconfig.rois.mode': ['integrate', 'average'],
            'hiteffdbconfig.rois.binwidths': ['false', 'true'],
            'hiteffdbconfig.rois.hide': ['true', 'false'],
            # not editable here
            'version_tag': 'hacked',
            'editable': 'false',
        }
        response = self.client.post(url, data=data)
        self.assertEqual(response.status_code, 302,
                         response.get_data(as_text=True))
        self.assertEqual(response.location,
                         self.url('overview', active_version='main'))
        record = get_record('main')
        self.assertEqual(record.description, 'edited')
        self.assertTrue(record.editable)
        settings = get_settings('main', create=False)
        self.assertEqual(len(settings.addsources), 1)
        self.assertEqual(settings.addsources[0].ratio, 0.5)
        self.assertEqual(settings.addsources[0].ratiotype.value, 'abundance')
        config = settings.hiteffdbconfig
        self.assertEqual(config.extra_columns, ['material'])
        self.assertEqual(str(config.display_scalars['v1'].display_unit),
                         'mdru')
        self.assertEqual(config.display_scalars['v1'].display_name, 'V1')
        self.assertTrue(config.display_scalars['v1'].hide)
        self.assertEqual([r.display_name for r in config.rois],
                         ['roi1', 'roi2'])
        self.assertEqual(config.rois[0].mode.value, 'integrate')
        self.assertEqual(config.rois[1].start.m, 2)
        self.assertEqual([r.binwidths for r in config.rois], [False, True])
        self.assertEqual([r.hide for r in config.rois], [True, False])
        # the form shows the saved values
        html = self.client.get(url).get_data(as_text=True)
        self.assertIn('value="2 keV"', html)
        self.assertIn('<option value="integrate" selected>', html)

        # errors are shown and nothing is saved
        response = self.client.post(url, data={f'{scalar}.display_unit': 'kg',
                                               'description': 'x'})
        self.assertEqual(response.status_code, 400)
        self.assertIn('hiteffdbconfig.display_scalars',
                      response.get_data(as_text=True))
        response = self.client.post(url, data={
            f'{scalar}.display_unit': 'notaunit',
            'hiteffdbconfig.rois.display_name': ['roi1'],
            'hiteffdbconfig.rois.start': ['1 keV'],
            'hiteffdbconfig.rois.stop': ['bogus'],
            'addsources.source': ['U238'],
            'addsources.newsource': ['U238']})
        self.assertEqual(response.status_code, 400)
        html = response.get_data(as_text=True)
        self.assertIn('hiteffdbconfig.display_scalars.v1.display_unit', html)
        self.assertIn('hiteffdbconfig.rois.0.stop', html)
        self.assertIn('is-invalid', html)
        response = self.client.post(url, data={
            'addsources.source': ['U238'], 'addsources.newsource': ['U238']})
        self.assertEqual(response.status_code, 400)
        html = unescape(response.get_data(as_text=True))
        self.assertIn('addsources.0.newsource', html)
        self.assertIn('must be different', html)
        settings.reload()
        self.assertEqual(get_record('main').description, 'edited')
        self.assertEqual(str(config.display_scalars['v1'].display_unit),
                         'mdru')

        # lists can be emptied
        response = self.client.post(url, data={
            '_listfields': ['addsources', 'hiteffdbconfig.rois']})
        self.assertEqual(response.status_code, 302)
        settings.reload()
        self.assertEqual(len(settings.addsources), 0)
        self.assertEqual(len(settings.hiteffdbconfig.rois), 0)
        self.assertEqual(settings.hiteffdbconfig.extra_columns, ['material'])

        # tags can't be edited
        tagurl = self.url('edit_settings', active_version='v1')
        self.assertNotIn(tagurl, self.client.get(self.url(
            'overview', active_version='v1')).get_data(as_text=True))
        self.assertEqual(self.client.get(tagurl).status_code, 403)
        self.assertEqual(self.client.post(tagurl, data={'description': 'x'})
                         .status_code, 403)
        self.assertEqual(get_record('v1').description,
                         'first tag')


class TestCSRF(unittest.TestCase):
    """ Forms need a CSRF token; the JSON API doesn't """
    @classmethod
    def setUpClass(cls):
        reset_database()
        cls.app = create_app(config={'MONGODB_URI': TEST_MONGODB_URI,
                                     'TESTING': True, 'LOGIN_DISABLED': True})

    @classmethod
    def tearDownClass(cls):
        mongoengine.disconnect()

    def test_csrf(self):
        client = self.app.test_client()
        response = client.post('/versions/new', data={'version_tag': 'b1'})
        self.assertEqual(response.status_code, 400)
        self.assertFalse(vc.version_exists('b1'))
        # with the token from the form
        html = client.get('/versions/new').get_data(as_text=True)
        token = html.split('name="csrf_token" value="')[1].split('"')[0]
        response = client.post('/versions/new', data={'version_tag': 'b1',
                                                      'csrf_token': token})
        self.assertEqual(response.status_code, 302)
        self.assertTrue(vc.version_exists('b1'))
        response = client.post('/api/v1/versions',
                               json={'version_tag': 'b2'})
        self.assertEqual(response.status_code, 201)


@unittest.skipUnless(RUN_EXAMPLES, "set BGEXPLORER_TEST_EXAMPLES=1 to run")
class TestAppExamples(AppSmokeTest, unittest.TestCase):
    """ The full examples models """
    version = 'examples-qis'
    maxobjects = 5

    @classmethod
    def populate(cls):
        qis = load_example('qis')
        qis.populate_example(version_tag=cls.version, clean=True)
        m1 = ActivatedMaterial(version_tag=cls.version, name='m1', isotopes=[
            CosmogenicIsotope(isotope='Co60',
                              activationrate='97 +- 10 1/kg/day')]).save()
        c1 = Component.select_version(cls.version).first()
        e1 = EmissionSpec.select_version(cls.version).first()
        with cls.app.test_request_context():
            flask.g.active_version = cls.version
            urls = [flask.url_for('component.add_attachments', object=c1),
                    flask.url_for('emissionspec.add_attachments', object=e1),
                    flask.url_for('activatedmaterial.add_attachments',
                                  object=m1)]
        for url in urls:
            cls.app.test_client().post(url, data=dict(
                fupload=(BytesIO(b'hello'), 'hello.txt'), description='test'))


if __name__ == '__main__':
    unittest.main()
