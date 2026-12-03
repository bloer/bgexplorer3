import os
import re
import unittest
from pathlib import Path
from unittest import mock
from mongoengine import (Document, StringField, ListField, MapField,
                         queryset_manager, disconnect)
from bgexplorer.models.spectrafield import (SpectraField, Spectra,
                                            SpectrumNotLoaded, fetch_mode)
from tests.dbutil import connect_test_db, reset_collections


def _digest(value):
    return 'none' if value is None else f'd:{value}'


class Doc(Document):
    """ Stands in for a HitEfficiency: heavy `spectra` excluded by default """
    meta = {'collection': 'spectrafield_doc'}

    @queryset_manager
    def objects(cls, qs):
        return qs.exclude('spectra')

    title = StringField()
    spectra = SpectraField(StringField(), digest=_digest, default=dict,
                           required=False)
    spectra_keys = ListField(StringField(), default=None)
    spectra_digest = MapField(StringField(), default=dict)

    def clean(self):
        self.spectra.derive_for_save()


def raw(doc):
    return Doc._get_collection().find_one({'_id': doc.id})


def strict():
    return mock.patch.dict(os.environ, {'BGEXPLORER_SPECTRA_FETCH': 'strict'})


def lazy():
    return mock.patch.dict(os.environ, {'BGEXPLORER_SPECTRA_FETCH': 'lazy'})


class SpectraTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        connect_test_db()

    @classmethod
    def tearDownClass(cls):
        disconnect()

    def setUp(self):
        reset_collections(Doc)

    def saved(self, **spectra):
        spectra = spectra or dict(a='x', b='y', c='z')
        return Doc(title='t', spectra=spectra).save()

    def excluded(self, **spectra):
        """ The saved document as the default query loads it """
        return Doc.objects.get(id=self.saved(**spectra).id)


class TestNew(SpectraTestCase):
    def test_new_document_answers_from_its_data(self):
        doc = Doc(spectra=dict(a='x', b='y'))
        self.assertEqual(doc.spectra.names(), ['a', 'b'])
        self.assertIn('a', doc.spectra)
        self.assertEqual(len(doc.spectra), 2)
        self.assertEqual(list(doc.spectra), ['a', 'b'])
        self.assertEqual(doc.spectra['a'], 'x')
        self.assertTrue(doc.spectra.is_complete())

    def test_new_document_without_spectra(self):
        doc = Doc()
        self.assertEqual(doc.spectra.names(), [])
        doc.save()
        self.assertEqual(raw(doc)['spectra_keys'], [])

    def test_save_derives_keys_and_digest(self):
        doc = self.saved(a='x', b='y')
        self.assertEqual(raw(doc)['spectra_keys'], ['a', 'b'])
        self.assertEqual(raw(doc)['spectra_digest'],
                         {'a': 'd:x', 'b': 'd:y'})

    def test_class_access_gives_the_field(self):
        self.assertIsInstance(Doc.spectra, SpectraField)


class TestExcluded(SpectraTestCase):
    def test_names_are_free(self):
        doc = self.excluded()
        with strict():
            self.assertEqual(doc.spectra.names(), ['a', 'b', 'c'])
            self.assertIn('b', doc.spectra)
            self.assertNotIn('q', doc.spectra)
            self.assertEqual(len(doc.spectra), 3)
            self.assertEqual(doc.spectra.loaded(), [])
            self.assertFalse(doc.spectra.is_complete())

    def test_strict_data_access_raises(self):
        doc = self.excluded()
        with strict():
            with self.assertRaises(SpectrumNotLoaded):
                doc.spectra['a']
            with self.assertRaises(SpectrumNotLoaded):
                doc.spectra.get('a')
            with self.assertRaises(SpectrumNotLoaded):
                doc.spectra.items()
            with self.assertRaises(SpectrumNotLoaded):
                doc.spectra.values()
        self.assertTrue(issubclass(SpectrumNotLoaded, ValueError))

    def test_unknown_name_is_a_keyerror_not_a_load_error(self):
        doc = self.excluded()
        with strict():
            with self.assertRaises(KeyError):
                doc.spectra['q']
            self.assertIsNone(doc.spectra.get('q'))
            self.assertEqual(doc.spectra.get('q', 5), 5)

    def test_lazy_fetches_only_that_spectrum(self):
        doc = self.excluded()
        with lazy(), self.assertLogs('bgexplorer.models.spectrafield',
                                     'WARNING') as logs:
            self.assertEqual(doc.spectra['b'], 'y')
        self.assertIn(str(doc.id), logs.output[0])
        self.assertEqual(doc.spectra.loaded(), ['b'])
        self.assertEqual(doc._get_changed_fields(), [])
        self.assertFalse(doc.spectra.is_complete())

    def test_lazy_fetch_does_not_refetch(self):
        doc = self.excluded()
        with lazy():
            with self.assertLogs('bgexplorer.models.spectrafield',
                                 'WARNING'):
                doc.spectra['b']
            with self.assertNoLogs('bgexplorer.models.spectrafield',
                                   'WARNING'):
                doc.spectra['b']

    def test_lazy_items_fetches_the_missing_ones(self):
        doc = self.excluded()
        with lazy(), self.assertLogs('bgexplorer.models.spectrafield',
                                     'WARNING'):
            self.assertEqual(dict(doc.spectra.items()),
                             dict(a='x', b='y', c='z'))
        self.assertTrue(doc.spectra.is_complete())
        self.assertEqual(doc._get_changed_fields(), [])

    def test_metadata_save_leaves_spectra_alone(self):
        doc = self.excluded()
        doc.title = 'changed'
        doc.save()
        stored = raw(doc)
        self.assertEqual(stored['title'], 'changed')
        self.assertEqual(stored['spectra'], dict(a='x', b='y', c='z'))
        self.assertEqual(stored['spectra_keys'], ['a', 'b', 'c'])
        self.assertEqual(stored['spectra_digest'],
                         dict(a='d:x', b='d:y', c='d:z'))

    def test_to_mongo_of_excluded_document_is_a_known_hazard(self):
        # to_mongo() shows the excluded field as empty: only save(), which
        # goes through _delta(), is safe. Nothing outside the facade and
        # the model may use it
        doc = self.excluded()
        self.assertEqual(doc.to_mongo()['spectra'], {})
        self.assertEqual(doc.to_mongo()['spectra_keys'], ['a', 'b', 'c'])
        self.assertEqual(doc._delta(), ({}, {}))

    def test_reload_keeps_the_names_and_the_data(self):
        doc = self.excluded()
        doc.reload()
        with strict():
            self.assertEqual(doc.spectra.names(), ['a', 'b', 'c'])
        doc.title = 'after reload'
        doc.save()
        self.assertEqual(raw(doc)['spectra'], dict(a='x', b='y', c='z'))
        self.assertEqual(raw(doc)['spectra_keys'], ['a', 'b', 'c'])


class TestPartial(SpectraTestCase):
    def test_only_one_spectrum_loaded(self):
        doc = self.saved()
        part = Doc.objects.all_fields().only('title', 'spectra_keys',
                                             'spectra_digest', 'spectra.b'
                                             ).get(id=doc.id)
        with strict():
            self.assertEqual(part.spectra.loaded(), ['b'])
            self.assertEqual(part.spectra['b'], 'y')
            with self.assertRaises(SpectrumNotLoaded):
                part.spectra['a']
            self.assertFalse(part.spectra.is_complete())

    def test_all_fields_is_complete(self):
        doc = self.saved()
        whole = Doc.objects.all_fields().get(id=doc.id)
        with strict():
            self.assertTrue(whole.spectra.is_complete())
            self.assertEqual(dict(whole.spectra.items()),
                             dict(a='x', b='y', c='z'))
            whole.spectra.require_complete()

    def test_loaded_items_is_what_is_in_memory(self):
        doc = self.saved()
        part = Doc.objects.all_fields().only('title', 'spectra_keys',
                                             'spectra_digest', 'spectra.b'
                                             ).get(id=doc.id)
        with strict():
            self.assertEqual(part.spectra.loaded_items(), [('b', 'y')])
        with strict():
            self.assertEqual(self.excluded().spectra.loaded_items(), [])

    def test_require_complete_raises_in_both_modes(self):
        doc = self.excluded()
        for mode in (strict, lazy):
            with mode(), self.assertRaises(SpectrumNotLoaded):
                doc.spectra.require_complete()
        self.assertEqual(doc.spectra.loaded(), [])


class TestWrites(SpectraTestCase):
    def test_set_without_loading(self):
        doc = self.excluded()
        with strict():
            doc.spectra.set('d', 'w')
        self.assertEqual(doc.spectra.names(), ['a', 'b', 'c', 'd'])
        self.assertEqual(sorted(doc._get_changed_fields()),
                         ['spectra.d', 'spectra_digest.d', 'spectra_keys'])
        doc.save()
        stored = raw(doc)
        self.assertEqual(stored['spectra'],
                         dict(a='x', b='y', c='z', d='w'))
        self.assertEqual(stored['spectra_keys'], ['a', 'b', 'c', 'd'])
        self.assertEqual(stored['spectra_digest']['d'], 'd:w')
        self.assertEqual(stored['spectra_digest']['a'], 'd:x')

    def test_set_overwrites_and_updates_digest(self):
        doc = self.excluded()
        doc.spectra.set('b', 'new')
        doc.save()
        stored = raw(doc)
        self.assertEqual(stored['spectra'], dict(a='x', b='new', c='z'))
        self.assertEqual(stored['spectra_keys'], ['a', 'b', 'c'])
        self.assertEqual(stored['spectra_digest']['b'], 'd:new')

    def test_remove_a_spectrum_that_was_never_loaded(self):
        doc = self.excluded()
        with strict():
            doc.spectra.remove('b')
        self.assertNotIn('b', doc.spectra)
        doc.save()
        stored = raw(doc)
        self.assertEqual(stored['spectra'], dict(a='x', c='z'))
        self.assertEqual(stored['spectra_keys'], ['a', 'c'])
        self.assertEqual(stored['spectra_digest'], dict(a='d:x', c='d:z'))

    def test_remove_a_loaded_spectrum_keeps_the_others(self):
        doc = self.excluded()
        with lazy(), self.assertLogs('bgexplorer.models.spectrafield',
                                     'WARNING'):
            doc.spectra['b']
        doc.spectra.remove('b')
        doc.save()
        self.assertEqual(raw(doc)['spectra'], dict(a='x', c='z'))

    def test_remove_unknown_is_a_keyerror(self):
        doc = self.excluded()
        with self.assertRaises(KeyError):
            doc.spectra.remove('q')

    def test_rename_without_loading_the_others(self):
        doc = self.excluded()
        with lazy(), self.assertLogs('bgexplorer.models.spectrafield',
                                     'WARNING'):
            doc.spectra.rename('b', 'bb')
        self.assertEqual(doc.spectra.loaded(), ['bb'])
        doc.save()
        stored = raw(doc)
        self.assertEqual(stored['spectra'], dict(a='x', bb='y', c='z'))
        self.assertEqual(sorted(stored['spectra_keys']), ['a', 'bb', 'c'])
        self.assertEqual(stored['spectra_digest'],
                         dict(a='d:x', bb='d:y', c='d:z'))

    def test_rename_in_strict_mode_needs_the_data(self):
        doc = self.excluded()
        with strict(), self.assertRaises(SpectrumNotLoaded):
            doc.spectra.rename('b', 'bb')
        self.assertEqual(doc.spectra.names(), ['a', 'b', 'c'])

    def test_replace_rederives_keys_and_digest(self):
        doc = self.excluded()
        doc.spectra.replace(dict(n='1', m='2'))
        self.assertEqual(doc.spectra.names(), ['n', 'm'])
        self.assertEqual(doc.spectra_digest, dict(n='d:1', m='d:2'))
        doc.save()
        stored = raw(doc)
        self.assertEqual(stored['spectra'], dict(n='1', m='2'))
        self.assertEqual(stored['spectra_keys'], ['n', 'm'])
        self.assertEqual(stored['spectra_digest'], dict(n='d:1', m='d:2'))

    def test_assignment_rederives_keys_and_digest(self):
        doc = self.excluded()
        doc.spectra = dict(n='1')
        self.assertEqual(doc.spectra.names(), ['n'])
        doc.save()
        stored = raw(doc)
        self.assertEqual(stored['spectra'], dict(n='1'))
        self.assertEqual(stored['spectra_keys'], ['n'])
        self.assertEqual(stored['spectra_digest'], dict(n='d:1'))

    def test_new_document_writes(self):
        doc = Doc()
        doc.spectra.set('a', 'x')
        doc.spectra.set('b', 'y')
        doc.spectra.remove('a')
        doc.save()
        self.assertEqual(raw(doc)['spectra'], dict(b='y'))
        self.assertEqual(raw(doc)['spectra_keys'], ['b'])
        self.assertEqual(raw(doc)['spectra_digest'], dict(b='d:y'))

    def test_a_loaded_document_resaved_keeps_keys_in_step(self):
        doc = self.saved()
        whole = Doc.objects.all_fields().get(id=doc.id)
        whole.spectra.set('d', 'w')
        whole.spectra.remove('a')
        whole.save()
        stored = raw(doc)
        self.assertEqual(stored['spectra'], dict(b='y', c='z', d='w'))
        self.assertEqual(sorted(stored['spectra_keys']), ['b', 'c', 'd'])


class TestDottedNames(SpectraTestCase):
    def test_dotted_name_round_trip(self):
        doc = self.saved(**{'a.b': 'x', 'c': 'y'})
        self.assertEqual(raw(doc)['spectra'], {'a.b': 'x', 'c': 'y'})
        part = Doc.objects.get(id=doc.id)
        with lazy(), self.assertLogs('bgexplorer.models.spectrafield',
                                     'WARNING'):
            self.assertEqual(part.spectra['a.b'], 'x')
        self.assertEqual(part.spectra.loaded().count('a.b'), 1)
        self.assertEqual(part._get_changed_fields(), [])

    def test_dotted_name_set_and_remove_on_excluded_document(self):
        doc = self.excluded(c='y')
        with lazy(), self.assertLogs('bgexplorer.models.spectrafield',
                                     'WARNING'):
            doc.spectra.set('a.b', 'x')
        doc.save()
        self.assertEqual(raw(doc)['spectra'], {'a.b': 'x', 'c': 'y'})
        again = Doc.objects.get(id=doc.id)
        with lazy(), self.assertLogs('bgexplorer.models.spectrafield',
                                     'WARNING'):
            again.spectra.remove('a.b')
        again.save()
        self.assertEqual(raw(doc)['spectra'], {'c': 'y'})
        self.assertEqual(raw(doc)['spectra_keys'], ['c'])

    def test_dotted_name_write_needs_everything_in_strict_mode(self):
        doc = self.excluded(c='y')
        with strict(), self.assertRaises(SpectrumNotLoaded):
            doc.spectra.set('a.b', 'x')
        self.assertEqual(doc._get_changed_fields(), [])


class TestLegacy(SpectraTestCase):
    def legacy(self):
        """ A stored document from before spectra_keys existed """
        coll = Doc._get_collection()
        return coll.insert_one({'title': 't',
                                'spectra': dict(a='x', b='y')}).inserted_id

    def test_strict_names_raise(self):
        id_ = self.legacy()
        doc = Doc.objects.get(id=id_)
        with strict(), self.assertRaises(SpectrumNotLoaded):
            doc.spectra.names()
        with strict(), self.assertRaises(SpectrumNotLoaded):
            'a' in doc.spectra

    def test_is_complete_is_false_not_an_error(self):
        doc = Doc.objects.get(id=self.legacy())
        with strict():
            self.assertFalse(doc.spectra.is_complete())
        with lazy():
            self.assertFalse(doc.spectra.is_complete())
        self.assertEqual(doc.spectra.loaded(), [])

    def test_lazy_fetches_the_whole_field(self):
        doc = Doc.objects.get(id=self.legacy())
        with lazy(), self.assertLogs('bgexplorer.models.spectrafield',
                                     'WARNING'):
            self.assertEqual(doc.spectra.names(), ['a', 'b'])
        self.assertTrue(doc.spectra.is_complete())
        self.assertEqual(doc._get_changed_fields(), [])

    def test_write_in_strict_mode_raises_rather_than_guess(self):
        doc = Doc.objects.get(id=self.legacy())
        with strict(), self.assertRaises(SpectrumNotLoaded):
            doc.spectra.set('c', 'z')

    def test_only_other_fields_is_unknown(self):
        doc = self.saved()
        part = Doc.objects.all_fields().only('title').get(id=doc.id)
        with strict():
            self.assertFalse(part.spectra.is_complete())
            with self.assertRaises(SpectrumNotLoaded):
                part.spectra.names()


class TestFetchMode(unittest.TestCase):
    def test_default_is_lazy(self):
        with mock.patch.dict(os.environ):
            os.environ.pop('BGEXPLORER_SPECTRA_FETCH', None)
            self.assertEqual(fetch_mode(), 'lazy')

    def test_read_at_call_time(self):
        with strict():
            self.assertEqual(fetch_mode(), 'strict')
        with lazy():
            self.assertEqual(fetch_mode(), 'lazy')

    def test_unknown_mode_is_an_error(self):
        with mock.patch.dict(os.environ,
                             {'BGEXPLORER_SPECTRA_FETCH': 'strcit'}):
            with self.assertRaises(ValueError):
                fetch_mode()


class TestNoBackdoor(unittest.TestCase):
    def test_spectra_data_is_read_only_through_the_facade(self):
        # `_data['spectra']` and `to_mongo()['spectra']` show a spectrum that
        # was left out of the query as missing, instead of raising
        src = Path(__file__).resolve().parent.parent / 'src'
        pattern = re.compile(
            r"""_data(\[|\.get\()\s*['"]spectra['"]"""
            r"""|to_mongo\([^)]*\)\s*(\[|\.get\()\s*['"]spectra['"]""")
        allowed = {'spectrafield.py', 'hiteff.py'}
        found = [f'{path.name}:{n}'
                 for path in src.rglob('*.py') if path.name not in allowed
                 for n, line in enumerate(path.read_text().splitlines(), 1)
                 if pattern.search(line)]
        self.assertEqual(found, [])

    def test_the_pattern_finds_what_it_is_for(self):
        pattern = re.compile(
            r"""_data(\[|\.get\()\s*['"]spectra['"]"""
            r"""|to_mongo\([^)]*\)\s*(\[|\.get\()\s*['"]spectra['"]""")
        for line in ("x = doc._data['spectra']", 'doc._data.get("spectra")',
                     "doc.to_mongo()['spectra']"):
            self.assertTrue(pattern.search(line), line)
        self.assertFalse(pattern.search("doc._data['spectra_keys']"))


class TestSpectraClass(unittest.TestCase):
    def test_walkable_by_mongoengine_change_tracking(self):
        self.assertEqual(Spectra._reverse_db_field_map, {})


if __name__ == '__main__':
    unittest.main()
