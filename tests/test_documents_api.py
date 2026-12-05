""" The JSON API of the documents """
import datetime
import json
import unittest
import uuid
from unittest import mock
import flask
import mongoengine
import numpy as np
from bson import ObjectId
from werkzeug.exceptions import MethodNotAllowed, NotFound
from bgexplorer.application import documents_api
from bgexplorer.application.api import APIError
from bgexplorer.application.app import create_app
from bgexplorer.application.etag import document_etag
from bgexplorer.jobs import models as job_models
from bgexplorer.models.asymmetric import AsymmetricUncertainty
from bgexplorer.models.common import units
from bgexplorer.models.component import Assembly, Component, Placement
from bgexplorer.models.emissionspec import EmissionSource, EmissionSpec
from bgexplorer.models.fields import InlineAttachment
from bgexplorer.models.hiteff import HitEfficiency
from bgexplorer.models.histogram import Histogram
from bgexplorer.models.sourceterm import SourceTerm
from bgexplorer.versioning import control as vc
from bgexplorer.versioning.history import VersionEvent
from bgexplorer.versioning.record import VersionRecord
from bgexplorer.versioning.verdoc import versioned_classes
from bgexplorer.models.settings import VersionSettings
from bgexplorer.versioning.locks import acquire_lock, release_lock
from tests.dbutil import TEST_MONGODB_URI, reset_collections
from tests.test_app import reset_database
from tests.test_app_components import AppTestCase
from tests.test_jobs_edits import EagerEditCase, only_job

API = '/api/v1'


class DocCase(unittest.TestCase):
    """ An app, a database and one document of each class, in `main` """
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
        reset_collections(VersionRecord, VersionSettings, VersionEvent,
                          job_models.Job, *versioned_classes())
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
    """ The default query of a HitEfficiency leaves out `spectra` """
    def test_a_whole_or_unsaved_document_leaves_nothing_out(self):
        for doc in (self.whole(self.hiteff), HitEfficiency()):
            self.assertFalse(documents_api.left_out(doc, 'spectra'))
            self.assertFalse(documents_api.left_out(doc, 'source'))

    def test_the_default_query_leaves_out_what_the_class_excludes(self):
        h = self.fresh(self.hiteff)
        self.assertTrue(documents_api.left_out(h, 'spectra'))
        self.assertFalse(documents_api.left_out(h, 'source'))


class TestLeftOutThroughTheFacade(DocCase):
    def test_a_partly_loaded_spectra_field_is_left_out(self):
        whole = self.whole(self.hiteff)
        whole.spectra.set('s2', whole.spectra['s1'])
        whole.save()
        part = HitEfficiency.select_version('main').all_fields().only(
            'source', 'original_id', 'spectra_keys', 'spectra.s1').get(
            original_id=self.hiteff.original_id)
        self.assertFalse(part.spectra.is_complete())
        self.assertTrue(documents_api.left_out(part, 'spectra'))

    def test_only_spectra_can_be_left_out(self):
        h = self.fresh(self.hiteff)
        self.assertFalse(any(documents_api.left_out(h, name)
                             for name in documents_api.public_names(
                                 HitEfficiency) if name != 'spectra'))

    def test_document_json_shows_spectra_only_when_complete(self):
        self.assertIn('spectra', documents_api.document_json(
            self.whole(self.hiteff)))
        self.assertNotIn('spectra', documents_api.document_json(
            self.fresh(self.hiteff)))

    def test_document_json_limited_to_fields(self):
        j = documents_api.document_json(self.whole(self.hiteff),
                                        fields=['source'])
        self.assertEqual(set(j), {'id', 'source'})
        self.assertEqual(j['source'], self.hiteff.source)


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
        json.dumps(j)
        self.assertEqual(list(j['spectra']), ['s1'])
        s1 = j['spectra']['s1']
        # the stored arrays are decoded to plain lists
        self.assertEqual(s1['value'], [0., 1., 2., 3., 4.])
        self.assertEqual(len(s1['sigma']), 5)
        self.assertEqual(len(s1['sigmaup']), 5)
        self.assertTrue(all(isinstance(x, float)
                            for x in s1['sigma'] + s1['sigmaup']))
        self.assertEqual(s1['bins'], [0., 1., 2., 3., 4., 5.])
        self.assertEqual((s1['units'], s1['binsunit']), ('dru/mBq', 'keV'))
        j = documents_api.document_json(self.fresh(self.hiteff))
        json.dumps(j)
        self.assertNotIn('spectra', j)
        self.assertEqual(j['spectra_keys'], ['s1'])

    def test_uuids_are_strings(self):
        ids = [uuid.uuid4(), uuid.uuid4()]
        h = HitEfficiency(source='Co60', location='c1',
                          scalars=dict(v1='0.1 dru/mBq'), uuids=ids).save()
        j = documents_api.document_json(self.whole(h))
        json.dumps(j)
        self.assertEqual(j['uuids'], sorted(str(u) for u in ids))

    def test_a_free_form_dict_that_looks_like_an_array_is_left_alone(self):
        c = Component(name='m', mass='1 kg', extra_metadata={
            'dtype': 'x', 'data': 'y'}).save()
        j = documents_api.document_json(self.whole(c))
        json.dumps(j)
        self.assertEqual(j['extra_metadata'], {'dtype': 'x', 'data': 'y'})

    def test_an_array_that_fails_to_decode_does_not_raise(self):
        broken = [
            # too few bytes for the dtype and shape
            {'dtype': '<f8', 'shape': [3], 'data': b'abc'},
            # no shape
            {'dtype': '<f8', 'data': b'\x00' * 8},
            # a corrupt compressed stream
            {'dtype': '<f8', 'shape': [1], 'data': b'bad', 'zlib': True},
            # not a dtype
            {'dtype': 'nonsense', 'shape': [1], 'data': b'\x00' * 8},
        ]
        for value in broken:
            with self.subTest(value=value):
                out = documents_api.json_value(value)
                json.dumps(out)
                self.assertEqual(out, {k: v for k, v in value.items()
                                       if k != 'data'})
        # a real one is still decoded
        self.assertEqual(documents_api.json_value(
            {'dtype': '<f8', 'shape': [2],
             'data': np.arange(2.).tobytes()}), [0., 1.])

    def test_non_finite_floats_are_null(self):
        out = documents_api.json_value({
            'a': [1.0, float('nan'), float('-inf')], 'b': float('inf'),
            'c': 2.5, 'd': {'dtype': '<f8', 'shape': [3], 'data': np.array(
                [1., np.inf, 3.]).tobytes()}})
        json.dumps(out, allow_nan=False)
        self.assertEqual(out, {'a': [1.0, None, None], 'b': None, 'c': 2.5,
                               'd': [1.0, None, 3.0]})

    def test_bytes_in_a_list_are_dropped(self):
        self.assertEqual(documents_api.json_value({'a': [b'x', 1]}),
                         {'a': [1]})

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
        for fields, keys in (({'name'}, ['id', 'name']),
                             ({'name', 'type'}, ['id', 'name', 'type'])):
            j = documents_api.document_json(doc, fields)
            json.dumps(j)
            self.assertEqual(sorted(j), keys)

    def test_a_source_term_shows_only_its_list(self):
        # the spec's U238 also makes terms for its daughters, in no set order
        term = SourceTerm.select_version('main')(source__name='U238').first()
        self.assertIsNotNone(term)
        j = documents_api.document_json(term)
        json.dumps(j)
        self.assertEqual(j['type'], 'sourceterm')
        self.assertLessEqual(set(j), {'id', 'type'}
                             | set(documents_api.SOURCETERM_FIELDS))
        self.assertIn(j['assemblyRoot'],
                      {self.pid(self.comp), self.pid(self.assembly)})
        self.assertEqual(j['spec'], self.pid(self.spec))
        self.assertEqual(j['source']['name'], 'U238')
        self.assertIn('value', j['rate_multiplier'])
        self.assertIsInstance(j['assemblyPath'], list)
        self.assertIsInstance(j['livetimes'], list)
        for name in ('placement_ids', 'stamp', 'componentName', 'material',
                     'assemblyPathStr', 'confidence_rating'):
            self.assertNotIn(name, j)

    def test_an_unsaved_document_has_no_id(self):
        j = documents_api.document_json(Component())
        json.dumps(j)
        self.assertIsNone(j['id'])


class TestQuantities(DocCase):
    def test_a_quantity_has_value_units_str_and_display(self):
        j = documents_api.document_json(self.whole(self.comp))
        json.dumps(j)
        self.assertEqual(j['mass'], {'value': 2.0, 'units': 'kg',
                                     'str': '2 kg', 'display': '2 kg'})

    def test_an_uncertain_quantity_has_its_sigmas(self):
        spec = documents_api.document_json(self.whole(self.spec))
        json.dumps(spec)
        row = next(s for s in spec['sources'] if s['name'] == 'U238')['rate']
        self.assertEqual((row['value'], row['sigma'], row['sigmaup']),
                         (10.0, 1.0, 1.0))
        self.assertEqual((row['units'], row['str']),
                         ('mBq/kg', '10 +- 1 mBq/kg'))
        self.assertIn('display', row)

    def test_quantities_in_maps_are_reached(self):
        j = documents_api.document_json(self.whole(self.hiteff))
        json.dumps(j)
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

    def test_non_finite_quantities_are_null(self):
        mass = documents_api.quantity_json(
            Component._fields['mass'], {'value': float('inf'), 'units': 'kg'})
        json.dumps(mass, allow_nan=False)
        self.assertIsNone(mass['value'])
        self.assertEqual(mass['units'], 'kg')
        rate = documents_api.quantity_json(
            EmissionSource._fields['rate'],
            {'value': 3.0, 'sigma': float('nan'), 'sigmaup': float('inf'),
             'units': 'mBq/kg'})
        json.dumps(rate, allow_nan=False)
        self.assertEqual((rate['value'], rate['sigma'], rate['sigmaup']),
                         (3.0, None, None))
        self.assertEqual(rate['units'], 'mBq/kg')

    def test_what_is_shown_can_be_sent_back(self):
        """ For each stored form of a quantity, the JSON shown, put through
        `quantity_input`, gives the quantity that is stored """
        rate = EmissionSource._fields['rate']
        mass = Component._fields['mass']
        multiplier = SourceTerm._fields['rate_multiplier']
        derived = EmissionSpec(name='s2', sources=[
            EmissionSource(name='U238', rate='10 +- 1 mBq/kg'),
            EmissionSource(name='U235', rate=self.spec.sources[0].rate * 2),
        ]).save()
        spec = self.whole(derived).to_mongo().to_dict()
        term = SourceTerm.select_version('main').first().to_mongo().to_dict()
        cases = [
            ('str', mass, self.whole(self.comp).to_mongo()['mass']),
            ('str and id', rate, spec['sources'][0]['rate']),
            ('derived', rate, spec['sources'][1]['rate']),
            ('plain dict', multiplier, term['rate_multiplier']),
        ]
        for name, field, stored in cases:
            with self.subTest(form=name):
                shown = documents_api.quantity_json(field, stored)
                json.dumps(shown)
                back = field.to_mongo(field.to_python(
                    documents_api.quantity_input(field, shown)))
                self.assertEqual(json.dumps(documents_api.json_value(back),
                                            sort_keys=True),
                                 json.dumps(documents_api.json_value(stored),
                                            sort_keys=True))


class TestMergePatch(unittest.TestCase):
    def test_rfc_7396_examples(self):
        cases = [
            ({'a': 'b'}, {'a': 'c'}, {'a': 'c'}),
            ({'a': 'b'}, {'b': 'c'}, {'a': 'b', 'b': 'c'}),
            ({'a': 'b'}, {'a': None}, {}),
            ({'a': 'b', 'b': 'c'}, {'a': None}, {'b': 'c'}),
            ({'a': ['b']}, {'a': 'c'}, {'a': 'c'}),
            ({'a': 'c'}, {'a': ['b']}, {'a': ['b']}),
            ({'a': {'b': 'c'}}, {'a': {'b': 'd', 'c': None}}, {'a': {'b': 'd'}}),
            ({'a': [{'b': 'c'}]}, {'a': [1]}, {'a': [1]}),
            (['a', 'b'], ['c', 'd'], ['c', 'd']),
            ({'a': 'b'}, ['c'], ['c']),
            ({'a': 'foo'}, None, None),
            ({'a': 'foo'}, 'bar', 'bar'),
            ({'e': None}, {'a': 1}, {'e': None, 'a': 1}),
            ([1, 2], {'a': 'b', 'c': None}, {'a': 'b'}),
            ({}, {'a': {'bb': {'ccc': None}}}, {'a': {'bb': {}}}),
        ]
        for target, patch, expected in cases:
            with self.subTest(target=target, patch=patch):
                self.assertEqual(
                    documents_api.merge_patch(target, patch), expected)

    def test_the_target_is_not_changed(self):
        target = {'a': {'b': 1}}
        documents_api.merge_patch(target, {'a': {'b': None}})
        self.assertEqual(target, {'a': {'b': 1}})


class TestApplyBody(DocCase):
    def roundtrip(self, doc):
        return json.loads(json.dumps(documents_api.document_json(doc)))

    def test_a_round_trip_changes_nothing_for_every_class(self):
        for original in (self.spec, self.comp, self.assembly, self.hiteff):
            for replace in (False, True):
                with self.subTest(type=type(original).__name__,
                                  replace=replace):
                    doc = self.whole(original)
                    self.assertFalse(documents_api.apply_body(
                        doc, self.roundtrip(doc), replace=replace))

    def test_a_patch_changes_only_what_it_names(self):
        c = self.whole(self.comp)
        self.assertTrue(documents_api.apply_body(
            c, {'comment': 'hello', 'mass': '3 kg'}))
        self.assertEqual(c.comment, 'hello')
        self.assertIn('3', str(c.mass))
        self.assertEqual(c.name, 'c1')

    def test_a_quantity_is_set_by_its_str_or_a_plain_string(self):
        for body in ({'mass': {'str': '3 kg'}}, {'mass': '3 kg'},
                     {'mass': {'str': '3 kg', 'value': 99, 'units': 'g',
                               'display': 'ignored'}}):
            with self.subTest(body=body):
                c = self.whole(self.comp)
                self.assertTrue(documents_api.apply_body(c, body))
                self.assertIn('3', str(c.mass))
                self.assertIn('kg', str(c.mass))

    def test_value_units_and_display_alone_do_not_set_a_quantity(self):
        c = self.whole(self.comp)
        self.assertFalse(documents_api.apply_body(
            c, {'mass': {'value': 99, 'units': 'g', 'display': '99 g'}}))
        self.assertIn('2', str(c.mass))

    def test_a_derived_quantity_survives_a_round_trip(self):
        leaf = EmissionSource(name='U238', rate='10 +- 1 mBq/kg')
        spec = EmissionSpec(name='s2', sources=[
            leaf, EmissionSource(name='U235', rate=leaf.rate * 2)]).save()
        doc = self.whole(spec)
        self.assertFalse(documents_api.apply_body(
            doc, self.roundtrip(doc), replace=True))

    def test_null_removes_a_field_in_a_patch(self):
        c = self.whole(self.comp)
        documents_api.apply_body(c, {'comment': 'hello'})
        self.assertTrue(documents_api.apply_body(c, {'comment': None}))
        self.assertFalse(c.comment)

    def test_put_resets_what_the_body_leaves_out(self):
        c = self.whole(self.comp)
        c.comment = 'keep me?'
        self.assertTrue(documents_api.apply_body(
            c, {'name': 'renamed', 'mass': '2 kg'}, replace=True))
        self.assertEqual(c.name, 'renamed')
        self.assertFalse(c.comment)

    def test_bad_values_name_the_field(self):
        c = self.whole(self.comp)
        with self.assertRaises(APIError) as caught:
            documents_api.apply_body(c, {'mass': 'garbage'})
        self.assertEqual(caught.exception.status, 400)
        self.assertIn('mass', caught.exception.fields)

    def test_unknown_fields_are_refused(self):
        with self.assertRaises(APIError) as caught:
            documents_api.apply_body(self.whole(self.comp), {'bogus': 1})
        self.assertEqual(caught.exception.fields, {'bogus': 'unknown field'})

    def test_read_only_fields_may_be_echoed_but_not_changed(self):
        c = self.whole(self.comp)
        current = self.roundtrip(c)
        self.assertFalse(documents_api.apply_body(
            c, {'revision': current['revision'], 'id': current['id'],
                'type': 'component'}))
        with self.assertRaises(APIError) as caught:
            documents_api.apply_body(c, {'revision': 99})
        self.assertEqual(caught.exception.fields, {'revision': 'read-only'})
        with self.assertRaises(APIError) as caught:
            documents_api.apply_body(self.whole(self.hiteff),
                                     {'scalars_keys': ['x']})
        self.assertIn('scalars_keys', caught.exception.fields)

    def test_a_document_that_was_not_loaded_whole_is_refused(self):
        with self.assertRaises(ValueError):
            documents_api.apply_body(self.fresh(self.hiteff), {'source': 'x'})

    def test_a_blank_document_is_filled_by_a_put(self):
        c = Component(version_tag='main')
        self.assertTrue(documents_api.apply_body(
            c, {'name': 'new', 'mass': '2 kg'}, replace=True))
        c.save()
        self.assertEqual(self.fresh(c).name, 'new')
        h = HitEfficiency(version_tag='main')
        documents_api.apply_body(
            h, {'source': 'K40', 'location': 'c1',
                'scalars': {'v': '1 dru/mBq'}}, replace=True)
        h.save()
        self.assertEqual(self.fresh(h).scalars_keys, ['v'])

    def test_scalars_merge_and_delete_by_key(self):
        h = self.whole(self.hiteff)
        documents_api.apply_body(h, {'scalars': {'v2': '0.2 dru/mBq'}})
        h.save()
        h = self.whole(self.hiteff)
        self.assertEqual(h.scalars_keys, ['v1', 'v2'])
        self.assertTrue(documents_api.apply_body(h, {'scalars': {'v1': None}}))
        self.assertEqual(sorted(h.scalars), ['v2'])

    def test_editing_a_generated_source_makes_it_an_override(self):
        spec = self.whole(self.spec)
        generated = [s for s in spec.sources if s.generated_from is not None]
        self.assertTrue(generated, "the fixture should have a decay chain")
        body = self.roundtrip(spec)
        row = next(r for r in body['sources']
                   if r['name'] == generated[0].name)
        row['rate'] = {'str': '12 +- 1 mBq/kg'}
        self.assertTrue(documents_api.apply_body(
            spec, {'sources': body['sources']}))
        spec.save()
        spec = self.fresh(self.spec)
        edited = next(s for s in spec.sources if s.name == generated[0].name)
        self.assertIsNone(edited.generated_from)
        others = [s for s in spec.sources if s.name != generated[0].name
                  and s.name != 'U238']
        self.assertTrue(all(s.generated_from is not None for s in others))


class TestFetchDocument(DocCase):
    def test_a_document_is_found_by_its_public_id(self):
        copy = self.diverge(self.comp)
        found = documents_api.fetch_document(
            Component, 'b', self.pid(self.comp))
        self.assertEqual(found.id, copy.id)
        self.assertEqual(documents_api.fetch_document(
            Component, 'main', self.pid(self.comp)).id, self.comp.id)

    def test_a_subclass_is_found_through_its_base(self):
        found = documents_api.fetch_document(
            Component, 'main', self.pid(self.assembly))
        self.assertIsInstance(found, Assembly)

    def test_unknown_and_malformed_ids_are_404(self):
        for objid in (str(ObjectId()), 'nonsense', ''):
            with self.subTest(objid=objid):
                with self.assertRaises(APIError) as caught:
                    documents_api.fetch_document(Component, 'main', objid)
                self.assertEqual(caught.exception.status, 404)

    def test_a_document_of_another_version_is_404(self):
        vc.create_version('empty')
        with self.assertRaises(APIError) as caught:
            documents_api.fetch_document(
                Component, 'empty', self.pid(self.comp))
        self.assertEqual(caught.exception.status, 404)

    def test_the_default_query_leaves_out_heavy_fields_unless_whole(self):
        c = Component(name='f', mass='1 kg', attachments=[InlineAttachment(
            filename='a.txt', data=b'\x00binary\xff')]).save()
        lean = documents_api.fetch_document(Component, 'main', self.pid(c))
        self.assertFalse(lean.attachments[0].data)
        whole = documents_api.fetch_document(
            Component, 'main', self.pid(c), whole=True)
        self.assertEqual(whole.attachments[0].data, b'\x00binary\xff')
        h = documents_api.fetch_document(
            HitEfficiency, 'main', self.pid(self.hiteff))
        self.assertEqual(h.spectra.loaded(), [])
        h = documents_api.fetch_document(
            HitEfficiency, 'main', self.pid(self.hiteff), whole=True)
        self.assertEqual(h.spectra.loaded(), ['s1'])


class TestFieldsQuery(DocCase):
    def test_none_is_the_default_query(self):
        qs = HitEfficiency.select_version('main')
        self.assertIs(documents_api.fields_query(qs, None), qs)

    def test_a_field_the_default_excludes_is_loaded_when_asked(self):
        h = documents_api.fields_query(
            HitEfficiency.select_version('main'), {'spectra'}).get(
                original_id=self.hiteff.original_id)
        self.assertEqual(h.spectra.loaded(), ['s1'])

    def test_only_the_asked_fields_and_the_id_are_loaded(self):
        c = documents_api.fields_query(
            Component.select_version('main'), {'id', 'type', 'name'}).get(
                original_id=self.comp.original_id)
        self.assertEqual(c.name, 'c1')
        self.assertEqual(str(c.original_id), self.pid(self.comp))

    def test_a_branch_loads_with_its_version_tags(self):
        vc.create_version('b', 'main')
        c = documents_api.fields_query(
            Component.select_version('b'), {'name'}).get(
                original_id=self.comp.original_id)
        self.assertEqual(c.name, 'c1')
        self.assertEqual(c.active_version, 'b')

    def test_a_subclass_field_can_be_asked_of_the_base(self):
        a = documents_api.fields_query(
            Component.select_version('main'), {'children'}).get(
                original_id=self.assembly.original_id)
        self.assertIsInstance(a, Assembly)
        self.assertEqual(len(a.children), 1)


class TestResolveType(DocCase):
    def test_none_and_the_class_itself(self):
        self.assertIs(documents_api.resolve_type(Component, None), Component)
        self.assertIs(documents_api.resolve_type(Component, 'component'),
                      Component)

    def test_a_subclass(self):
        self.assertIs(documents_api.resolve_type(Component, 'assembly'),
                      Assembly)

    def test_anything_else_is_a_400_on_type(self):
        for name in ('hitefficiency', 'nonsense'):
            with self.subTest(name=name):
                with self.assertRaises(APIError) as caught:
                    documents_api.resolve_type(Component, name)
                self.assertEqual(caught.exception.status, 400)
                self.assertIn('type', caught.exception.fields)


class TestRequireCurrent(DocCase):
    def test_a_stale_etag_is_412_and_a_current_one_passes(self):
        c = self.fresh(self.comp)
        documents_api.require_current(c, None)
        documents_api.require_current(c, document_etag(c))
        documents_api.require_current(c, '*')
        with self.assertRaises(APIError) as caught:
            documents_api.require_current(c, 'W/"stale"')
        self.assertEqual(caught.exception.status, 412)


class TestCollections(unittest.TestCase):
    def test_the_collections_are_the_names_of_the_ui(self):
        self.assertEqual(list(documents_api.COLLECTIONS), [
            'component', 'emission', 'hiteff', 'activation', 'sourceterm'])

    def test_a_type_belongs_to_its_collection_and_is_not_its_name(self):
        of = documents_api.COLLECTION_OF
        self.assertEqual(of['component'], 'component')
        self.assertEqual(of['assembly'], 'component')
        self.assertEqual(of['emissionspec'], 'emission')
        self.assertEqual(of['cosmogenicactivation'], 'emission')
        self.assertEqual(of['hitefficiency'], 'hiteff')
        self.assertEqual(of['activatedmaterial'], 'activation')
        self.assertEqual(of['sourceterm'], 'sourceterm')

    def test_every_public_name_is_its_own_db_field(self):
        for collection, base in documents_api.COLLECTIONS.items():
            for cls in documents_api.family(base):
                for name in documents_api.public_names(cls):
                    with self.subTest(cls=cls.__name__, name=name):
                        self.assertEqual(cls._fields[name].db_field, name)

    def test_visible_names_cover_the_subclasses(self):
        self.assertIn('children', documents_api.visible_names(Component))
        self.assertIn('spectra', documents_api.visible_names(HitEfficiency))
        for name in ('_id', '_cls', 'original_id', 'version_tags'):
            self.assertNotIn(name, documents_api.visible_names(Component))


class TestList(DocCase):
    def get(self, collection, **query):
        return self.client.get(self.url(collection), query_string=query)

    def test_a_list_has_items_the_total_and_the_page(self):
        r = self.get('component')
        self.assertEqual(r.status_code, 200)
        body = r.get_json()
        self.assertEqual(sorted(d['name'] for d in body['items']),
                         ['a1', 'c1'])
        self.assertEqual((body['total'], body['limit'], body['offset']),
                         (2, 100, 0))
        self.assertEqual({d['type'] for d in body['items']},
                         {'component', 'assembly'})

    def test_the_default_leaves_out_spectra_and_fields_asks_for_them(self):
        row = self.get('hiteff').get_json()['items'][0]
        self.assertNotIn('spectra', row)
        self.assertEqual(row['spectra_keys'], ['s1'])
        row = self.get('hiteff', fields='source,spectra').get_json()[
            'items'][0]
        self.assertEqual(sorted(row), ['id', 'source', 'spectra'])
        self.assertEqual(list(row['spectra']), ['s1'])
        self.assertEqual(row['source'], 'K40')

    def test_fields_limits_the_keys_but_keeps_the_id(self):
        rows = self.get('component', fields='name').get_json()['items']
        self.assertTrue(all(sorted(r) == ['id', 'name'] for r in rows))

    def test_a_subclass_field_can_be_asked_of_the_collection(self):
        rows = {r['id']: r for r in self.get(
            'component', fields='children').get_json()['items']}
        self.assertEqual(
            rows[self.pid(self.assembly)]['children'][0]['component'],
            self.pid(self.comp))
        self.assertEqual(rows[self.pid(self.comp)],
                         {'id': self.pid(self.comp)})

    def test_an_integer_parameter_is_digits_only(self):
        for raw in (' 5', '1_000', '5 ', '+5', '1.0', ''):
            with self.subTest(limit=raw):
                self.assertEqual(self.get('component', limit=raw)
                                 .status_code, 400)
        self.assertEqual(self.get('component', limit='5').status_code, 200)

    def test_paging_and_sort(self):
        c3 = Component(name='c3', mass='1 kg').save()
        # explicit stamps: saves in a row can share a millisecond
        start = datetime.datetime(2020, 1, 1)
        for days, doc in enumerate((self.comp, self.assembly, c3)):
            Component._get_collection().update_one(
                {'original_id': doc.original_id},
                {'$set': {'modified': start + datetime.timedelta(days)}})
        names = lambda **q: [d['name'] for d in self.get(
            'component', **q).get_json()['items']]
        self.assertEqual(names(), ['c3', 'a1', 'c1'])
        self.assertEqual(names(sort='-modified'), ['c3', 'a1', 'c1'])
        self.assertEqual(names(sort='modified'), ['c1', 'a1', 'c3'])
        self.assertEqual(names(limit=1, offset=1), ['a1'])
        body = self.get('component', limit=1).get_json()
        self.assertEqual(body['total'], 3)
        self.assertEqual(len(body['items']), 1)

    def test_bad_queries_are_400_with_the_parameter(self):
        for query, field in ((dict(limit=0), 'limit'),
                             (dict(limit=501), 'limit'),
                             (dict(limit='x'), 'limit'),
                             (dict(offset=-1), 'offset'),
                             (dict(sort='name'), 'sort'),
                             (dict(fields='bogus'), 'fields'),
                             (dict(fields=''), 'fields')):
            with self.subTest(query=query):
                self.assertError(self.get('component', **query), 400, field)

    def test_the_list_validator_changes_after_a_write(self):
        first = self.get('component')
        self.assertEqual(self.get('component').headers.get('ETag'),
                         first.headers.get('ETag'))
        c = self.whole(self.comp)
        c.comment = 'changed'
        c.save()
        self.assertNotEqual(self.get('component').headers.get('ETag'),
                            first.headers.get('ETag'))

    def test_a_source_term_list_shows_its_explicit_fields_only(self):
        rows = self.get('sourceterm').get_json()['items']
        self.assertTrue(rows)
        for row in rows:
            self.assertLessEqual(set(row), {'id', 'type'}
                                 | set(documents_api.SOURCETERM_FIELDS))

    def test_an_unknown_collection_or_version_is_404(self):
        self.assertEqual(self.client.get(
            f'{API}/versions/main/widgets').status_code, 404)
        self.assertError(self.client.get(self.url(
            'component', version='nope')), 404)

    def test_a_read_in_a_branch_has_the_public_id(self):
        copy = self.diverge(self.comp)
        rows = self.client.get(self.url('component', version='b')).get_json()[
            'items']
        row = next(r for r in rows if r['name'] == 'c1')
        self.assertEqual(row['id'], self.pid(self.comp))
        self.assertNotIn(str(copy.id), json.dumps(rows))

    def test_fields_in_a_branch(self):
        """ a document loaded under a version other than the default needs
        its version_tags, which `fields` must not leave out """
        self.diverge(self.comp)
        response = self.client.get(self.url('component', version='b'),
                                   query_string={'fields': 'name'})
        self.assertEqual(response.status_code, 200, response.get_json())
        rows = response.get_json()['items']
        self.assertEqual(sorted(r['name'] for r in rows), ['a1', 'c1'])
        self.assertTrue(all(sorted(r) == ['id', 'name'] for r in rows))


class TestRead(DocCase):
    def test_a_document_with_its_validators(self):
        r = self.client.get(self.url('component', self.pid(self.comp)))
        self.assertEqual(r.status_code, 200)
        body = r.get_json()
        self.assertEqual((body['id'], body['name'], body['type']),
                         (self.pid(self.comp), 'c1', 'component'))
        self.assertEqual(body['mass']['str'], '2 kg')
        self.assertTrue(r.headers['ETag'].startswith('W/"'))
        self.assertIn('Last-Modified', r.headers)

    def test_if_none_match_gives_304_until_the_document_changes(self):
        url = self.url('component', self.pid(self.comp))
        etag = self.client.get(url).headers['ETag']
        r = self.client.get(url, headers={'If-None-Match': etag})
        self.assertEqual(r.status_code, 304)
        self.assertEqual(r.headers['ETag'], etag)
        c = self.whole(self.comp)
        c.comment = 'x'
        c.save()
        self.assertEqual(self.client.get(
            url, headers={'If-None-Match': etag}).status_code, 200)

    def test_a_stale_if_match_on_a_get_is_412_with_the_current_etag(self):
        url = self.url('component', self.pid(self.comp))
        stale = self.client.get(url).headers['ETag']
        c = self.whole(self.comp)
        c.comment = 'x'
        c.save()
        current = self.client.get(url).headers['ETag']
        r = self.client.get(url, headers={'If-Match': stale})
        self.assertError(r, 412)
        self.assertEqual(r.headers['ETag'], current)
        self.assertEqual(self.client.get(
            url, headers={'If-Match': current}).status_code, 200)

    def test_spectra_are_inline(self):
        body = self.client.get(self.url(
            'hiteff', self.pid(self.hiteff))).get_json()
        self.assertEqual(list(body['spectra']), ['s1'])

    def test_attachment_bytes_never_leave(self):
        c = Component(name='f', mass='1 kg', attachments=[InlineAttachment(
            filename='a.txt', data=b'\x00binary\xff')]).save()
        body = self.client.get(self.url('component', self.pid(c))).get_json()
        self.assertEqual(body['attachments'][0]['filename'], 'a.txt')
        self.assertNotIn('data', body['attachments'][0])

    def test_a_subclass_is_read_through_its_collection(self):
        body = self.client.get(self.url(
            'component', self.pid(self.assembly))).get_json()
        self.assertEqual(body['type'], 'assembly')
        self.assertEqual(body['children'][0]['component'],
                         self.pid(self.comp))

    def test_a_source_term_has_no_document_validators(self):
        # the page ETag of the version is still added to a read in a version
        term = SourceTerm.select_version('main').first()
        r = self.client.get(self.url('sourceterm', str(term.original_id)))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.get_json()['type'], 'sourceterm')
        self.assertNotIn('Last-Modified', r.headers)
        self.assertFalse(r.headers.get('ETag', '').startswith('W/'))

    def test_unknown_and_malformed_ids_are_404(self):
        for objid in (str(ObjectId()), 'nonsense'):
            self.assertError(self.client.get(
                self.url('component', objid)), 404)
        self.assertError(self.client.get(self.url(
            'component', self.pid(self.hiteff))), 404)

    def test_a_read_is_not_a_write(self):
        before = self.fresh(self.comp).revision
        self.client.get(self.url('component', self.pid(self.comp)))
        self.assertEqual(self.fresh(self.comp).revision, before)


class TestRouting(DocCase):
    """ `<objid:objid>` takes ids only, so static segments next to it (plan
    06's `tabledata`, this plan's `bulk`) are never taken for a document """
    DOCUMENT_ENDPOINTS = {'api.get_document', 'api.list_documents'}

    def endpoint(self, path, method='GET'):
        adapter = self.app.url_map.bind('localhost')
        try:
            return adapter.match(f'{API}/versions/main/{path}',
                                 method=method)[0]
        except (NotFound, MethodNotAllowed):
            return None

    def test_a_static_segment_is_not_taken_for_an_object_id(self):
        pid = self.pid(self.comp)
        for collection in documents_api.COLLECTIONS:
            with self.subTest(collection=collection):
                self.assertNotIn(self.endpoint(f'{collection}/tabledata'),
                                 self.DOCUMENT_ENDPOINTS)
                self.assertNotIn(self.endpoint(
                    f'{collection}/{pid}/tabledata/contributions'),
                    self.DOCUMENT_ENDPOINTS)
                self.assertNotIn(self.endpoint(f'{collection}/bulk'),
                                 self.DOCUMENT_ENDPOINTS)

    def test_a_real_id_is_still_a_document(self):
        pid = self.pid(self.comp)
        self.assertEqual(self.endpoint(f'component/{pid}'),
                         'api.get_document')
        self.assertEqual(self.endpoint(f'component/{pid.upper()}'),
                         'api.get_document')
        self.assertEqual(self.endpoint('component'), 'api.list_documents')

    def test_anything_else_in_the_id_place_is_a_json_404(self):
        for segment in ('nonsense', 'bulk', self.pid(self.comp)[:-1]):
            with self.subTest(segment=segment):
                self.assertError(self.client.get(
                    self.url('component', segment)), 404)


class TestCreate(DocCase):
    def post(self, collection, body, **kw):
        return self.client.post(self.url(collection), json=body, **kw)

    def test_creates_an_assembly_through_the_component_collection(self):
        r = self.post('component', {'type': 'assembly', 'name': 'a2'})
        self.assertEqual(r.status_code, 201, r.get_data(as_text=True))
        body = r.get_json()
        self.assertEqual((body['type'], body['name']), ('assembly', 'a2'))
        self.assertTrue(r.headers['Location'].endswith(
            f"/versions/main/component/{body['id']}"))
        self.assertTrue(r.headers['ETag'].startswith('W/"'))
        self.assertEqual(Assembly.select_version('main').get(
            original_id=ObjectId(body['id'])).name, 'a2')

    def test_creates_a_component_and_a_hit_efficiency(self):
        r = self.post('component', {'name': 'c9', 'mass': '3 kg'})
        self.assertEqual(r.status_code, 201, r.get_data(as_text=True))
        self.assertEqual(r.get_json()['type'], 'component')
        r = self.post('hiteff',
                      {'source': 'Th232', 'location': 'c9',
                       'scalars': {'v1': '0.3 dru/mBq'}})
        self.assertEqual(r.status_code, 201, r.get_data(as_text=True))
        self.assertEqual(r.get_json()['scalars_keys'], ['v1'])

    def test_a_missing_required_field_is_400_with_the_field(self):
        self.assertError(self.post('hiteff', {}), 400, 'source')
        self.assertError(self.post('component', {'mass': '1 kg'}), 400,
                         'name')
        self.assertEqual(Component.select_version('main').count(), 2)

    def test_the_client_does_not_choose_the_id(self):
        self.assertError(self.post('component', {
            'id': str(ObjectId()), 'name': 'x', 'mass': '1 kg'}), 400, 'id')
        self.assertEqual(Component.select_version('main').count(), 2)

    def test_the_type_must_belong_to_the_collection(self):
        self.assertError(self.post('component', {
            'type': 'hitefficiency', 'name': 'x'}), 400, 'type')
        self.assertError(self.post('component', {
            'type': 3, 'name': 'x'}), 400, 'type')

    def test_a_tag_is_403_and_a_source_term_collection_405(self):
        vc.create_tag('v1', 'main')
        r = self.client.post(self.url('component', version='v1'),
                             json={'name': 'x', 'mass': '1 kg'})
        self.assertError(r, 403)
        r = self.post('sourceterm', {})
        self.assertError(r, 405)
        self.assertEqual(r.headers['Allow'], 'GET, HEAD, OPTIONS')

    def test_a_body_that_is_not_json_is_415_and_not_an_object_400(self):
        r = self.client.post(self.url('component'), data='name=x')
        self.assertEqual(r.status_code, 415)
        self.assertError(self.client.post(
            self.url('component'), json=['name']), 400)


class TestPatch(DocCase):
    def patch(self, body, doc=None, **kw):
        doc = doc or self.comp
        return self.client.patch(self.url('component', self.pid(doc)),
                                 json=body, **kw)

    def test_a_patch_changes_only_what_it_names(self):
        got = self.client.get(self.url('component', self.pid(self.comp)))
        before, etag_before = got.get_json(), got.headers['ETag']
        r = self.patch({'comment': 'hi'})
        self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
        body = r.get_json()
        self.assertEqual((body['comment'], body['name']), ('hi', 'c1'))
        self.assertEqual(body['revision'], before['revision'] + 1)
        self.assertNotEqual(r.headers['ETag'], etag_before)
        self.assertEqual(self.fresh(self.comp).comment, 'hi')

    def test_a_patch_that_changes_nothing_does_not_save(self):
        url = self.url('component', self.pid(self.comp))
        got = self.client.get(url)
        r = self.client.patch(url, json=got.get_json())
        self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
        self.assertEqual(r.headers['ETag'], got.headers['ETag'])
        self.assertEqual(r.get_json()['revision'],
                         got.get_json()['revision'])
        self.assertEqual(self.fresh(self.comp).revision,
                         got.get_json()['revision'])
        r = self.patch({'name': 'c1'})
        self.assertEqual(r.headers['ETag'], got.headers['ETag'])

    def test_a_quantity_is_patched_by_its_str(self):
        r = self.patch({'mass': {'str': '3 kg', 'value': 99, 'units': 'g'}})
        self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
        self.assertEqual((r.get_json()['mass']['value'],
                          r.get_json()['mass']['str']), (3.0, '3 kg'))

    def test_value_units_and_display_alone_change_nothing(self):
        got = self.client.get(self.url('component', self.pid(self.comp)))
        r = self.patch({'mass': {'value': 99, 'units': 'g'}})
        self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
        self.assertEqual(r.headers['ETag'], got.headers['ETag'])

    def test_null_removes_a_field(self):
        self.patch({'comment': 'hi'})
        r = self.patch({'comment': None})
        self.assertEqual(r.status_code, 200)
        self.assertNotIn('comment', r.get_json())
        self.assertFalse(self.fresh(self.comp).comment)

    def test_a_patch_in_a_branch_forks_the_document_and_keeps_its_id(self):
        vc.create_version('b', 'main')
        r = self.client.patch(self.url('component', self.pid(self.comp),
                                       version='b'), json={'comment': 'b'})
        self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
        self.assertEqual(r.get_json()['id'], self.pid(self.comp))
        self.assertEqual(self.fresh(self.comp, 'b').comment, 'b')
        self.assertFalse(self.fresh(self.comp, 'main').comment)

    def test_validation_errors_are_400_with_fields(self):
        self.assertError(self.patch({'mass': 'garbage'}), 400, 'mass')
        self.assertError(self.patch({'bogus': 1}), 400, 'bogus')
        self.assertError(self.patch({'revision': 99}), 400, 'revision')
        self.assertError(self.patch({'name': None}), 400, 'name')
        self.assertEqual(self.fresh(self.comp).name, 'c1')

    def test_if_match_with_a_stale_etag_is_412_with_the_current_etag(self):
        url = self.url('component', self.pid(self.comp))
        stale = self.client.get(url).headers['ETag']
        self.patch({'comment': 'one'})
        current = self.client.get(url).headers['ETag']
        r = self.patch({'comment': 'two'}, headers={'If-Match': stale})
        self.assertError(r, 412)
        self.assertEqual(r.headers['ETag'], current)
        self.assertEqual(self.fresh(self.comp).comment, 'one')
        r = self.patch({'comment': 'two'}, headers={'If-Match': current})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.fresh(self.comp).comment, 'two')

    def test_without_if_match_a_patch_is_accepted(self):
        r = self.patch({'comment': 'free'})
        self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
        self.assertEqual(self.fresh(self.comp).comment, 'free')

    def test_if_match_is_checked_again_inside_the_job(self):
        before = self.fresh(self.comp).revision
        with mock.patch.object(documents_api, 'check_preconditions',
                               side_effect=[None, APIError("changed", 412)]):
            r = self.patch({'comment': 'late'},
                           headers={'If-Match': 'W/"anything"'})
        self.assertError(r, 412)
        self.assertEqual(self.fresh(self.comp).revision, before)

    def test_unknown_documents_are_404_and_tags_403(self):
        self.assertError(self.client.patch(self.url(
            'component', str(ObjectId())), json={'comment': 'x'}), 404)
        vc.create_tag('v1', 'main')
        r = self.client.patch(self.url('component', self.pid(self.comp),
                                       version='v1'), json={'comment': 'x'})
        self.assertError(r, 403)

    def test_a_source_term_cannot_be_patched(self):
        term = SourceTerm.select_version('main').first()
        r = self.client.patch(self.url('sourceterm', str(term.original_id)),
                              json={'name': 'x'})
        self.assertError(r, 405)

    def test_attachments_survive_a_patch(self):
        c = Component(name='f', mass='1 kg', attachments=[InlineAttachment(
            filename='a.txt', data=b'\x00binary\xff')]).save()
        r = self.patch({'comment': 'x'}, doc=c)
        self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
        self.assertEqual(self.whole(c).attachments[0].data, b'\x00binary\xff')

    def test_a_hit_efficiency_scalar_is_merged(self):
        r = self.client.patch(
            self.url('hiteff', self.pid(self.hiteff)),
            json={'scalars': {'v2': '0.2 dru/mBq'}})
        self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
        self.assertEqual(r.get_json()['scalars_keys'], ['v1', 'v2'])


class TestPut(DocCase):
    def put(self, body, doc=None, **kw):
        doc = doc or self.comp
        return self.client.put(self.url('component', self.pid(doc)),
                               json=body, **kw)

    def test_put_resets_what_the_body_leaves_out(self):
        c = self.whole(self.comp)
        c.comment = 'bye'
        c.save()
        r = self.put({'name': 'c1', 'mass': '2 kg'})
        self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
        self.assertNotIn('comment', r.get_json())
        self.assertFalse(self.fresh(self.comp).comment)

    def test_the_body_of_a_get_is_a_valid_put(self):
        url = self.url('component', self.pid(self.comp))
        got = self.client.get(url)
        r = self.client.put(url, json=got.get_json())
        self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
        self.assertEqual(r.headers['ETag'], got.headers['ETag'])

    def test_a_stale_if_match_on_a_put_is_412_and_changes_nothing(self):
        url = self.url('component', self.pid(self.comp))
        stale = self.client.get(url).headers['ETag']
        c = self.whole(self.comp)
        c.comment = 'first'
        c.save()
        current = self.client.get(url).headers['ETag']
        r = self.put({'name': 'c1', 'mass': '2 kg', 'comment': 'second'},
                     headers={'If-Match': stale})
        self.assertError(r, 412)
        self.assertEqual(r.headers['ETag'], current)
        self.assertEqual(self.fresh(self.comp).comment, 'first')
        r = self.put({'name': 'c1', 'mass': '2 kg', 'comment': 'second'},
                     headers={'If-Match': current})
        self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
        self.assertEqual(self.fresh(self.comp).comment, 'second')

    def test_a_put_without_the_required_fields_is_400_and_changes_nothing(
            self):
        self.assertError(self.put({'comment': 'x'}), 400, 'name')
        self.assertEqual(self.fresh(self.comp).name, 'c1')

    def test_a_source_term_cannot_be_replaced(self):
        term = SourceTerm.select_version('main').first()
        self.assertError(self.client.put(
            self.url('sourceterm', str(term.original_id)), json={}), 405)


class TestDelete(DocCase):
    def delete(self, doc=None, **kw):
        doc = doc or self.comp
        return self.client.delete(self.url('component', self.pid(doc)), **kw)

    def test_delete_is_204_and_removes_it_from_this_version_only(self):
        vc.create_version('b', 'main')
        r = self.client.delete(self.url('component', self.pid(self.comp),
                                        version='b'))
        self.assertEqual(r.status_code, 204)
        self.assertEqual(r.get_data(), b'')
        self.assertEqual(Component.select_version('b').filter(
            original_id=self.comp.original_id).count(), 0)
        self.assertEqual(Component.select_version('main').filter(
            original_id=self.comp.original_id).count(), 1)

    def test_a_deleted_document_is_404(self):
        self.delete()
        self.assertError(self.client.get(self.url(
            'component', self.pid(self.comp))), 404)
        self.assertError(self.delete(), 404)

    def test_if_match_guards_a_delete(self):
        url = self.url('component', self.pid(self.comp))
        stale = self.client.get(url).headers['ETag']
        self.client.patch(url, json={'comment': 'x'})
        self.assertError(self.delete(headers={'If-Match': stale}), 412)
        self.assertEqual(self.client.get(url).status_code, 200)
        current = self.client.get(url).headers['ETag']
        self.assertEqual(self.delete(headers={'If-Match': current})
                         .status_code, 204)

    def test_a_tag_is_403_and_source_terms_405(self):
        vc.create_tag('v1', 'main')
        self.assertError(self.client.delete(self.url(
            'component', self.pid(self.comp), version='v1')), 403)
        term = SourceTerm.select_version('main').first()
        self.assertError(self.client.delete(self.url(
            'sourceterm', str(term.original_id))), 405)


class TestClone(DocCase):
    def clone(self, doc=None, body=None, version='main'):
        doc = doc or self.comp
        return self.client.post(
            self.url('component', self.pid(doc), '/clone', version),
            json={} if body is None else body)

    def test_clone_makes_a_named_copy_and_points_to_it(self):
        r = self.clone()
        self.assertEqual(r.status_code, 201, r.get_data(as_text=True))
        body = r.get_json()
        self.assertEqual(body['name'], 'c1 (copy)')
        self.assertNotEqual(body['id'], self.pid(self.comp))
        self.assertTrue(r.headers['Location'].endswith(
            f"/component/{body['id']}"))
        self.assertTrue(r.headers['ETag'].startswith('W/"'))
        self.assertEqual(Component.select_version('main').count(), 3)

    def test_an_assembly_is_cloned_as_an_assembly(self):
        self.assertEqual(self.clone(self.assembly).get_json()['type'],
                         'assembly')

    def test_clone_needs_a_json_body(self):
        r = self.client.post(self.url(
            'component', self.pid(self.comp), '/clone'))
        self.assertEqual(r.status_code, 415)

    def test_unknown_is_404_and_a_tag_403(self):
        self.assertError(self.client.post(self.url(
            'component', str(ObjectId()), '/clone'), json={}), 404)
        vc.create_tag('v1', 'main')
        self.assertError(self.clone(version='v1'), 403)


class TestBulk(DocCase):
    def bulk(self, collection, action, ids, version='main'):
        return self.client.post(
            self.url(collection, 'bulk', f'/{action}', version),
            json={'ids': ids})

    def test_bulk_delete(self):
        extra = Component(name='c2', mass='1 kg').save()
        r = self.bulk('component', 'delete',
                      [self.pid(self.comp), self.pid(extra)])
        self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
        body = r.get_json()
        self.assertEqual((body['succeeded'], body['failed']), (2, 0))
        self.assertEqual({row['id'] for row in body['results']},
                         {self.pid(self.comp), self.pid(extra)})
        self.assertTrue(all(row['ok'] and row['error'] is None
                            for row in body['results']))
        self.assertEqual(Component.select_version('main').filter(
            name__in=['c1', 'c2']).count(), 0)

    def test_a_partial_failure_is_200_with_per_item_results(self):
        r = self.bulk('component', 'delete',
                      [self.pid(self.comp), str(ObjectId()), 'nonsense'])
        self.assertEqual(r.status_code, 200)
        body = r.get_json()
        self.assertEqual((body['succeeded'], body['failed']), (1, 2))
        by_id = {row['id']: row for row in body['results']}
        self.assertTrue(by_id[self.pid(self.comp)]['ok'])
        self.assertFalse(by_id['nonsense']['ok'])
        self.assertTrue(by_id['nonsense']['error'])
        self.assertNotIn('url', by_id['nonsense'])

    def test_bulk_clone_reports_the_copies(self):
        r = self.bulk('component', 'clone',
                      [self.pid(self.comp), self.pid(self.assembly)])
        self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
        rows = r.get_json()['results']
        self.assertTrue(all(row['ok'] and row['copy'] for row in rows))
        self.assertTrue(all(row['copy'] != row['id'] for row in rows))
        names = sorted(Component.select_version('main').scalar('name'))
        self.assertEqual(names, ['a1', 'a1 (copy)', 'c1', 'c1 (copy)'])
        copy = self.client.get(self.url('component', rows[0]['copy']))
        self.assertEqual(copy.status_code, 200)

    def test_bulk_on_source_terms(self):
        terms = [str(t.original_id)
                 for t in SourceTerm.select_version('main')]
        self.assertTrue(terms)
        r = self.bulk('sourceterm', 'clone', terms[:1])
        self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
        self.assertEqual(r.get_json()['succeeded'], 1)
        self.assertTrue(r.get_json()['results'][0]['copy'])
        r = self.bulk('sourceterm', 'delete', terms[:1])
        self.assertEqual(r.get_json()['succeeded'], 1)

    def test_bad_bodies_are_400_on_ids(self):
        for body in ({}, {'ids': []}, {'ids': 'x'}, {'ids': [1]},
                     {'ids': ['x'] * (documents_api.MAX_BULK + 1)}):
            with self.subTest(body=str(body)[:30]):
                self.assertError(self.client.post(
                    self.url('component', 'bulk', '/delete'), json=body),
                    400, 'ids')

    def test_exactly_max_bulk_ids_are_accepted(self):
        r = self.bulk('component', 'delete', ['x'] * documents_api.MAX_BULK)
        self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
        self.assertEqual(r.get_json()['failed'], documents_api.MAX_BULK)

    def test_bulk_on_a_tag_is_403_and_makes_no_job(self):
        vc.create_tag('v1', 'main')
        before = job_models.Job.objects.count()
        self.assertError(self.bulk('component', 'delete',
                                   [self.pid(self.comp)], 'v1'), 403)
        self.assertEqual(job_models.Job.objects.count(), before)
        self.assertEqual(Component.select_version('v1').filter(
            original_id=self.comp.original_id).count(), 1)

    def test_bulk_is_not_confused_with_clone_of_an_object_named_bulk(self):
        r = self.bulk('component', 'clone', [self.pid(self.comp)])
        self.assertEqual(r.status_code, 200)
        self.assertIn('results', r.get_json())

    def test_an_unknown_action_is_404(self):
        self.assertEqual(self.client.post(
            self.url('component', 'bulk', '/explode'),
            json={'ids': ['x']}).status_code, 404)

    def test_the_other_classes_have_bulk_too(self):
        r = self.bulk('hiteff', 'delete', [self.pid(self.hiteff)])
        self.assertEqual(r.get_json()['succeeded'], 1)
        r = self.bulk('emission', 'clone', [self.pid(self.spec)])
        self.assertEqual(r.get_json()['succeeded'], 1)

    def test_the_list_validator_changes_after_a_bulk_delete(self):
        first = self.client.get(self.url('component')).headers.get('ETag')
        self.bulk('component', 'delete', [self.pid(self.assembly)])
        self.assertNotEqual(
            self.client.get(self.url('component')).headers.get('ETag'),
            first)

    def render(self, path, template="{{ document_api_url() }}"):
        with self.app.test_request_context(path):
            self.app.preprocess_request()
            return flask.render_template_string(template)

    def test_the_template_global_names_the_collection_of_the_page(self):
        for blueprint, collection in (
                ('component', 'component'), ('emission', 'emission'),
                ('hiteff', 'hiteff'), ('activation', 'activation')):
            with self.subTest(blueprint=blueprint):
                self.assertEqual(
                    self.render(f'/explore/main/{blueprint}/'),
                    f'{API}/versions/main/{collection}')

    def test_the_template_global_takes_a_collection_and_a_version(self):
        self.assertEqual(
            self.render('/explore/main/component/',
                        "{{ document_api_url('sourceterm') }}"),
            f'{API}/versions/main/sourceterm')


class TestBulkCloneFromVersion(DocCase):
    def setUp(self):
        super().setUp()
        vc.create_version('b', 'main')
        # only in b: a spec, and a component that uses it and `self.spec`
        self.spec_b = EmissionSpec(name='s2', version_tag='b', sources=[
            EmissionSource(name='Co60', rate='1 mBq/kg')]).save()
        self.comp_b = Component(name='c2', mass='2 kg', version_tag='b',
                                specs=[self.spec]).save()
        self.comp_b.attach(self.spec_b)
        self.comp_b.save()

    def clone(self, collection, docs, version='main', source='b', **body):
        return self.client.post(
            self.url(collection, 'bulk', '/clone', version),
            json={'ids': [self.pid(d) for d in docs],
                  'from_version': source, **body})

    def test_the_picks_are_copied_as_new_items(self):
        r = self.clone('emission', [self.spec_b])
        self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
        body = r.get_json()
        self.assertEqual((body['succeeded'], body['failed']), (1, 0))
        self.assertEqual(body['dropped_refs'], [])
        copy = EmissionSpec.select_version('main').get(name='s2')
        self.assertEqual(body['results'][0]['id'], self.pid(copy))
        self.assertNotEqual(copy.original_id, self.spec_b.original_id)
        self.assertEqual(copy.version_tags, ['main'])
        self.assertEqual(EmissionSpec.objects.get(
            original_id=self.spec_b.original_id).version_tags, ['b'])

    def test_a_link_to_what_the_target_lacks_is_dropped_and_reported(self):
        r = self.clone('component', [self.comp_b])
        body = r.get_json()
        self.assertEqual(body['succeeded'], 1, body)
        self.assertEqual(len(body['dropped_refs']), 1)
        copy = Component.select_version('main').get(name='c2')
        self.assertEqual({e.spec.original_id for e in copy.spec_entries},
                         {self.spec.original_id})

    def test_links_among_the_picks_follow_the_copies(self):
        child = Component(name='c3', mass='1 kg', version_tag='b').save()
        parent = Assembly(name='a2', version_tag='b',
                          children=[Placement(component=child)]).save()
        body = self.clone('component', [parent, child]).get_json()
        self.assertEqual((body['succeeded'], body['dropped_refs']), (2, []))
        new_child = Component.select_version('main').get(name='c3')
        new_parent = Assembly.select_version('main').get(name='a2')
        self.assertNotEqual(new_child.original_id, child.original_id)
        self.assertEqual(new_parent.children[0].component.original_id,
                         new_child.original_id)

    def test_the_spectra_of_a_hit_efficiency_are_copied(self):
        body = self.clone('hiteff', [self.hiteff]).get_json()
        self.assertEqual(body['succeeded'], 1, body)
        copies = [h for h in HitEfficiency.select_version('main').all_fields()
                  if h.original_id != self.hiteff.original_id]
        self.assertEqual(len(copies), 1)
        self.assertEqual(list(copies[0].spectra), ['s1'])

    def test_what_is_not_there_fails_that_item_only(self):
        r = self.client.post(
            self.url('component', 'bulk', '/clone'),
            json={'ids': [self.pid(self.comp_b), 'nonsense',
                          str(ObjectId()), self.pid(self.spec_b)],
                  'from_version': 'b'})
        self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
        body = r.get_json()
        self.assertEqual((body['succeeded'], body['failed']), (1, 3))
        self.assertTrue(all(row['error'] for row in body['results']
                            if not row['ok']))

    def test_refused_requests_make_no_job(self):
        vc.create_tag('v1', 'main')
        before = job_models.Job.objects.count()
        ids = [self.pid(self.comp_b)]
        for name, collection, action, version, body, status in (
                ('a tag', 'component', 'clone', 'v1', 'b', 403),
                ('itself', 'component', 'clone', 'main', 'main', 400),
                ('unknown', 'component', 'clone', 'main', 'nosuch', 404),
                ('not a string', 'component', 'clone', 'main', 1, 400),
                ('source terms', 'sourceterm', 'clone', 'main', 'b', 400),
                ('deleting', 'component', 'delete', 'main', 'b', 400)):
            with self.subTest(name):
                r = self.client.post(
                    self.url(collection, 'bulk', f'/{action}', version),
                    json={'ids': ids, 'from_version': body})
                self.assertEqual(r.status_code, status, r.get_json())
        self.assertEqual(job_models.Job.objects.count(), before)
        self.assertEqual(Component.select_version('main').count(), 2)


class TestBulkBarsUseTheApi(AppTestCase):
    def setUp(self):
        super().setUp()
        vc.create_version('main')
        self.spec = EmissionSpec(name='e1', sources=[
            EmissionSource(name='K40', rate='1 mBq/kg')]).save()
        self.c3 = Component(name='c3', mass='1 kg', specs=[self.spec]).save()

    def test_every_overview_with_a_bulk_bar_points_at_its_collection(self):
        pages = {'component.overview': 'component',
                 'emissionspec.overview': 'emission',
                 'hitefficiency.overview': 'hiteff',
                 'activatedmaterial.overview': 'activation'}
        for endpoint, collection in pages.items():
            with self.subTest(endpoint=endpoint):
                html = self.html(self.client.get(self.url(endpoint)))
                self.assertIn(
                    f'data-bulk-api="/api/v1/versions/main/{collection}"',
                    html)

    def test_every_overview_offers_clone_from_version_and_export_json(self):
        vc.create_version('b', 'main')
        pages = {'component.overview': 'component',
                 'emissionspec.overview': 'emission',
                 'hitefficiency.overview': 'hiteff',
                 'activatedmaterial.overview': 'activation'}
        for endpoint, collection in pages.items():
            with self.subTest(endpoint=endpoint):
                html = self.html(self.client.get(self.url(endpoint)))
                self.assertIn('data-clone-from="b"', html)
                self.assertIn('data-table-url="/api/v1/versions/b/'
                              f'{collection}/tabledata"', html)
                self.assertIn('id="bulk-export-json"', html)
                self.assertNotIn('data-clone-from="main"', html)

    def test_the_source_term_table_points_at_sourceterms(self):
        html = self.html(self.client.get(
            self.url('component.sourceterms', object=self.c3)))
        self.assertIn(
            'data-bulk-api="/api/v1/versions/main/sourceterm"', html)

    def test_the_status_page_url_is_on_the_bar(self):
        html = self.html(self.client.get(self.url('component.overview')))
        self.assertIn('data-jobs-status="/jobs/JOBID"', html)

    def test_the_script_posts_to_the_api_without_a_page_token(self):
        html = self.html(self.client.get(self.url('component.overview')))
        self.assertIn("_bar.dataset.bulkApi + '/bulk/' + action", html)
        self.assertNotIn('_csrf', html)
        self.assertNotIn("_base + '/bulk/'", html)

    def test_the_html_bulk_routes_are_gone(self):
        endpoints = {rule.endpoint for rule in self.app.url_map.iter_rules()}
        self.assertFalse([e for e in endpoints if 'bulk' in e
                          and not e.startswith('api.')], endpoints)

    def test_every_page_blueprint_with_documents_has_a_collection(self):
        for name in self.app.blueprints:
            cls = getattr(self.app.blueprints[name], 'doc_cls', None)
            if cls is not None:
                self.assertIn(name, documents_api.COLLECTION_OF)


class TestInTheBackground(EagerEditCase):
    def test_a_patch_during_a_lock_is_accepted_and_runs_afterwards(self):
        url = f'{API}/versions/b/component/{self.c1.original_id}'
        token = acquire_lock('b', 'someone else')
        try:
            r = self.client.patch(url, json={'comment': 'late'},
                                  headers={'Prefer': 'respond-async'})
            self.assertEqual(r.status_code, 202, r.get_data(as_text=True))
            self.assertIn('/jobs/', r.headers['Location'])
            job = only_job('save_json')
            self.assertIsNone(Component.select_version('b').get(
                original_id=self.c1.original_id).comment)
        finally:
            release_lock('b', token)
        self.assertEqual(self.finish(job.id).status, 'succeeded')
        self.assertEqual(Component.select_version('b').get(
            original_id=self.c1.original_id).comment, 'late')
        self.assertIsNone(Component.select_version('main').get(
            original_id=self.c1.original_id).comment)

    def test_a_create_and_a_put_during_a_lock_are_accepted_too(self):
        url = f'{API}/versions/b/component'
        token = acquire_lock('b', 'someone else')
        try:
            r = self.client.post(url, json={'name': 'new', 'mass': '1 kg'},
                                 headers={'Prefer': 'respond-async'})
            self.assertEqual(r.status_code, 202, r.get_data(as_text=True))
            self.assertIn('/jobs/', r.headers['Location'])
            r = self.client.put(f'{url}/{self.c1.original_id}',
                                json={'name': 'renamed', 'mass': '1 kg'},
                                headers={'Prefer': 'respond-async'})
            self.assertEqual(r.status_code, 202, r.get_data(as_text=True))
            self.assertIn('/jobs/', r.headers['Location'])
            self.assertEqual(
                sorted(c.name for c in Component.select_version('b')), ['c1'])
        finally:
            release_lock('b', token)
        for job in job_models.Job.objects:
            self.assertEqual(self.finish(job.id).status, 'succeeded')
        self.assertEqual(
            sorted(c.name for c in Component.select_version('b')),
            ['new', 'renamed'])

    def test_a_bulk_during_a_lock_is_accepted_too(self):
        token = acquire_lock('b', 'someone else')
        try:
            r = self.client.post(
                f'{API}/versions/b/component/bulk/clone',
                json={'ids': [str(self.c1.original_id)]},
                headers={'Prefer': 'respond-async'})
            self.assertEqual(r.status_code, 202, r.get_data(as_text=True))
            self.assertTrue(r.get_json()['id'])
            job = only_job('bulk_clone')
        finally:
            release_lock('b', token)
        job = self.finish(job.id)
        self.assertEqual(job.status, 'succeeded')
        self.assertEqual(job.result['succeeded'], 1)
