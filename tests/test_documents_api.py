""" The JSON API of the documents """
import json
import unittest
import mongoengine
import numpy as np
from bgexplorer.application import documents_api
from bgexplorer.application.app import create_app
from bgexplorer.models.asymmetric import AsymmetricUncertainty
from bgexplorer.models.common import units
from bgexplorer.models.component import Assembly, Component, Placement
from bgexplorer.models.emissionspec import EmissionSource, EmissionSpec
from bgexplorer.models.fields import InlineAttachment
from bgexplorer.models.hiteff import HitEfficiency
from bgexplorer.models.histogram import Histogram
from bgexplorer.models.sourceterm import SourceTerm
from bgexplorer.versioning import control as vc
from tests.dbutil import TEST_MONGODB_URI, connect_test_db
from tests.test_app import reset_database

API = '/api/v1'


class DocCase(unittest.TestCase):
    """ An app, a database and one document of each class, in `main` """
    @classmethod
    def setUpClass(cls):
        connect_test_db()
        mongoengine.disconnect()

    def setUp(self):
        reset_database()
        self.app = create_app(config={'MONGODB_URI': TEST_MONGODB_URI,
                                      'TESTING': True, 'LOGIN_DISABLED': True,
                                      'WTF_CSRF_ENABLED': False})
        self.client = self.app.test_client()
        self.spec = EmissionSpec(name='s1', sources=[
            EmissionSource(name='U238', rate='10 +- 1 mBq/kg')]).save()
        self.comp = Component(name='c1', mass='2 kg',
                              specs=[self.spec]).save()
        self.assembly = Assembly(name='a1', children=[
            Placement(component=self.comp, weight=2)]).save()
        self.hiteff = HitEfficiency(
            source='K40', location='c1', scalars=dict(v1='0.1 dru/mBq'),
            spectra=dict(s1=Histogram(
                AsymmetricUncertainty.fromcounts(np.arange(5.))
                * units('dru/mBq'), np.arange(6.) * units.keV))).save()

    def tearDown(self):
        mongoengine.disconnect()

    def url(self, collection, objid=None, tail='', version='main'):
        base = f'{API}/versions/{version}/{collection}'
        return base if objid is None else f'{base}/{objid}{tail}'

    def pid(self, doc):
        return str(doc.original_id)

    def fresh(self, doc, tag='main'):
        """ `doc` as the default query of its class loads it """
        return type(doc).select_version(tag).get(original_id=doc.original_id)

    def whole(self, doc, tag='main'):
        """ `doc` with every field loaded, as a write needs it """
        return type(doc).select_version(tag).all_fields().get(
            original_id=doc.original_id)

    def diverge(self, doc, tag='b'):
        """ `doc` (a component) as it is in branch `tag` after an edit there:
        a copy with a storage id other than its public id """
        if not vc.version_exists(tag):
            vc.create_version(tag, 'main')
        copy = self.fresh(doc, tag)
        copy.comment = f'edited in {tag}'
        copy.save()
        copy = self.fresh(doc, tag)
        self.assertNotEqual(copy.id, copy.original_id)
        return copy

    def assertError(self, response, status, field=None):
        self.assertEqual(response.status_code, status, response.get_json())
        error = response.get_json()['error']
        self.assertTrue(error['message'])
        if field is not None:
            self.assertIn(field, error.get('fields', {}))
        return error


class TestPublicNames(unittest.TestCase):
    def test_public_names_are_the_allowlist_of_the_class(self):
        for cls in (Component, Assembly, EmissionSpec, HitEfficiency):
            with self.subTest(cls=cls.__name__):
                names = documents_api.public_names(cls)
                expected = {name for name in cls._fields
                            if not name.startswith('_')
                            and name not in documents_api.INTERNAL}
                self.assertEqual(set(names), expected)
                self.assertFalse(set(names) & {'_id', '_cls', 'id',
                                               'original_id', 'version_tags'})
        self.assertIn('children', documents_api.public_names(Assembly))
        self.assertNotIn('children', documents_api.public_names(Component))

    def test_a_source_term_shows_its_explicit_list(self):
        self.assertEqual(documents_api.public_names(SourceTerm),
                         list(documents_api.SOURCETERM_FIELDS))
        for name in documents_api.SOURCETERM_FIELDS:
            self.assertIn(name, SourceTerm._fields)


class TestLeftOut(DocCase):
    """ These need plan 02's default query, which leaves out `spectra` """
    def test_a_whole_or_unsaved_document_leaves_nothing_out(self):
        for doc in (self.whole(self.hiteff), HitEfficiency()):
            self.assertFalse(documents_api.left_out(doc, 'spectra'))
            self.assertFalse(documents_api.left_out(doc, 'source'))

    def test_the_default_query_leaves_out_what_the_class_excludes(self):
        h = self.fresh(self.hiteff)
        self.assertTrue(documents_api.left_out(h, 'spectra'))
        self.assertFalse(documents_api.left_out(h, 'source'))

    def test_an_only_query_leaves_out_everything_else(self):
        h = HitEfficiency.select_version('main').all_fields().only(
            'source', 'original_id').get(original_id=self.hiteff.original_id)
        self.assertTrue(documents_api.left_out(h, 'scalars'))
        self.assertTrue(documents_api.left_out(h, 'spectra'))
        self.assertFalse(documents_api.left_out(h, 'source'))

    def test_a_partly_excluded_field_is_not_left_out(self):
        c = Component(name='f', mass='1 kg', attachments=[InlineAttachment(
            filename='a.txt', data=b'x')]).save()
        self.assertFalse(documents_api.left_out(self.fresh(c), 'attachments'))


class TestDocumentJson(DocCase):
    def test_a_document_is_identified_by_its_public_id_and_type(self):
        copy = self.diverge(self.comp)
        j = documents_api.document_json(copy)
        self.assertEqual(j['id'], self.pid(self.comp))
        self.assertEqual(j['type'], 'component')
        self.assertNotIn(str(copy.id), json.dumps(j))
        for key in ('_id', '_cls', 'original_id', 'version_tags'):
            self.assertNotIn(key, j)

    def test_the_result_is_json_and_a_subclass_shows_its_own_fields(self):
        j = documents_api.document_json(self.whole(self.assembly))
        json.dumps(j)
        self.assertEqual(j['type'], 'assembly')
        self.assertEqual(j['children'][0]['component'], self.pid(self.comp))

    def test_spectra_are_shown_when_loaded_and_left_out_when_not(self):
        j = documents_api.document_json(self.whole(self.hiteff))
        self.assertEqual(list(j['spectra']), ['s1'])
        self.assertIsInstance(j['spectra']['s1'], dict)
        json.dumps(j)
        j = documents_api.document_json(self.fresh(self.hiteff))
        self.assertNotIn('spectra', j)
        self.assertEqual(j['spectra_keys'], ['s1'])

    def test_attachments_show_their_metadata_but_not_their_bytes(self):
        c = Component(name='f', mass='1 kg', attachments=[InlineAttachment(
            filename='a.txt', data=b'\x00binary\xff')]).save()
        for doc in (self.whole(c), self.fresh(c)):
            row = documents_api.document_json(doc)['attachments'][0]
            self.assertEqual(row['filename'], 'a.txt')
            self.assertIn('etag', row)
            self.assertNotIn('data', row)
            self.assertNotIn('thumbnail', row)
            json.dumps(row)

    def test_fields_limits_the_keys_but_keeps_the_id(self):
        doc = self.whole(self.comp)
        self.assertEqual(sorted(documents_api.document_json(
            doc, {'name'})), ['id', 'name'])
        self.assertEqual(sorted(documents_api.document_json(
            doc, {'name', 'type'})), ['id', 'name', 'type'])

    def test_a_source_term_shows_only_its_list(self):
        term = SourceTerm.select_version('main').first()
        j = documents_api.document_json(term)
        self.assertEqual(j['type'], 'sourceterm')
        self.assertLessEqual(set(j), {'id', 'type'}
                             | set(documents_api.SOURCETERM_FIELDS))

    def test_an_unsaved_document_has_no_id(self):
        self.assertIsNone(documents_api.document_json(Component())['id'])


class TestQuantities(DocCase):
    def test_a_quantity_has_value_units_str_and_display(self):
        j = documents_api.document_json(self.whole(self.comp))
        self.assertEqual(j['mass'], {'value': 2.0, 'units': 'kg',
                                     'str': '2 kg', 'display': '2 kg'})

    def test_an_uncertain_quantity_has_its_sigmas(self):
        spec = documents_api.document_json(self.whole(self.spec))
        row = next(s for s in spec['sources'] if s['name'] == 'U238')['rate']
        self.assertEqual((row['value'], row['sigma'], row['sigmaup']),
                         (10.0, 1.0, 1.0))
        self.assertEqual((row['units'], row['str']),
                         ('mBq/kg', '10 +- 1 mBq/kg'))
        self.assertIn('display', row)

    def test_quantities_in_maps_are_reached(self):
        j = documents_api.document_json(self.whole(self.hiteff))
        self.assertEqual(j['scalars']['v1']['str'], '0.1 dru/mBq')

    def test_a_derived_quantity_has_value_units_and_display(self):
        leaf = EmissionSource(name='U238', rate='10 +- 1 mBq/kg')
        spec = EmissionSpec(name='s2', sources=[
            leaf, EmissionSource(name='U235', rate=leaf.rate * 2)]).save()
        rows = {r['name']: r for r in documents_api.document_json(
            self.whole(spec))['sources']}
        rate = rows['U235']['rate']
        self.assertNotIn('str', rate)
        self.assertEqual((rate['value'], rate['units']), (20.0, 'mBq/kg'))
        self.assertIn('display', rate)
        json.dumps(rate)

    def test_quantity_input_and_key_ignore_the_output_only_keys(self):
        field = Component._fields['mass']
        shown = {'value': 2.0, 'units': 'kg', 'str': '2 kg', 'display': '2 kg'}
        self.assertEqual(documents_api.quantity_input(field, shown),
                         {'str': '2 kg'})
        self.assertEqual(documents_api.quantity_key(field, shown), '2 kg')
        self.assertEqual(documents_api.quantity_key(field, '2 kg'), '2 kg')
