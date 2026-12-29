""" `make_version_file`: a version file made from documents that are not saved """
import contextlib
import io
import os
import re
import tempfile
import unittest
from pathlib import Path

import mongoengine
from bson import ObjectId
from mongoengine import ValidationError
from mongoengine.base import get_document
from mongoengine.connection import ConnectionFailure

from bgexplorer.versioning import control as vc
from bgexplorer.versioning.archive import (export_version, import_version,
                                           read_version_file)
from bgexplorer.versioning.diff import diff_versions, find_refs
from bgexplorer.versioning.history import VersionEvent
from bgexplorer.versioning.record import VersionRecord
from bgexplorer.versioning.verdoc import primary_classes, versioned_classes
from bgexplorer.models.assay import Assay
from bgexplorer.models.component import Component, Assembly, Placement
from bgexplorer.models.cosmogenic import (ActivatedMaterial, CosmogenicIsotope,
                                          CosmogenicActivation,
                                          ActivationPeriod)
from bgexplorer.models.emissionspec import EmissionSpec
from bgexplorer.models.hiteff import HitEfficiency
from bgexplorer.models.settings import (VersionSettings, HitEffConfig, AddSource,
                                        get_settings, using_settings)
from bgexplorer.models.sourceterm import SourceTerm
from bgexplorer.models.versionfile import make_version_file
from tests import load_example
from tests.dbutil import connect_test_db, reset_collections
from tests.test_versionfile import spectrum, sourceterm_signature


def oid(n: int) -> ObjectId:
    return ObjectId(f'{n:024x}')


def build(tag=None) -> list:
    """ The documents of a small model, in an order they can be saved in. Their
    `original_id`s are fixed, so two builds are the same items. `tag` is the
    version to save them to
    """
    def doc(cls, n, **kwargs):
        return cls(original_id=oid(n), version_tag=tag, **kwargs)

    cu = doc(ActivatedMaterial, 1, name='Cu', material='copper',
             isotopes=[CosmogenicIsotope(isotope='Co60',
                                         activationrate='97 +- 10 1/kg/day')])
    activation = doc(CosmogenicActivation, 2, name='Cu activation',
                     material=cu, periods=[ActivationPeriod(duration='30 day')])
    assay = doc(Assay, 3, name='assay',
                sources=dict(U238='10 mBq/kg', K40='1 +- 0.1 mBq/kg'))
    c1 = doc(Component, 4, name='c1', mass='1 kg', location='c1',
             specs=[assay, activation])
    c2 = doc(Component, 5, name='c2', mass='2 kg')
    owned = doc(EmissionSpec, 6, name='owned', owner=c2,
                sources=dict(Th232='<3 mBq/kg'))
    c2.attach(owned)
    hiteff = doc(HitEfficiency, 7, source='K40', location='c1',
                 scalars=dict(v1='0.1 +- 0.01 dru/mBq'),
                 spectra=dict(s1=spectrum([1, 2, 0, 4])))
    top = doc(Assembly, 8, name='top', children=[
        Placement(component=c1, weight=2), Placement(component=c2)])
    everything = doc(Assembly, 9, name='everything', components=[top, c1])
    return [cu, activation, assay, owned, hiteff, c1, c2, top, everything]


def build_settings() -> VersionSettings:
    """ Settings that differ from the defaults in what cleaning uses """
    settings = VersionSettings(addsources=[
        AddSource(source='U238', newsource='Ra226')])
    settings.hiteffdbconfig.extra_columns = ['material']
    return settings


def make(documents, **kwargs):
    """ The file's manifest and, by class, its documents loaded """
    buf = io.BytesIO()
    make_version_file(buf, 'test', documents, **kwargs)
    buf.seek(0)
    manifest, sons = read_version_file(buf)
    return manifest, {cls: [get_document(son.get('_cls', cls._class_name)
                                         )._from_son(dict(son))
                            for son in group]
                      for cls, group in sons.items()}


class TestWithoutDatabase(unittest.TestCase):
    def setUp(self):
        # other test modules leave a connection registered, which would hide a
        # use of the database; with none, any use raises
        mongoengine.disconnect_all()

    def test_documents_are_filled_in_in_any_order(self):
        for docs in (build(), build()[::-1]):
            manifest, loaded = make(docs)
            self.assertEqual(manifest['counts'], dict(
                ActivatedMaterial=1, Component=4, EmissionSpec=3,
                HitEfficiency=1, VersionSettings=1))
            by_name = {d.name: d for group in loaded.values() for d in group
                       if getattr(d, 'name', None)}

            sources = {s.name: s for s in by_name['assay'].sources}
            self.assertEqual(sorted(sources),
                             ['K40', 'Ra226', 'U235', 'U238'])
            self.assertIsNone(sources['U238'].generated_from)
            self.assertEqual(sources['U235'].generated_from,
                             sources['U238'].id)
            self.assertIn('Co60', [s.name for s in
                                   by_name['Cu activation'].sources])

            self.assertEqual(by_name['top'].mass.to('kg').m, 4)
            self.assertEqual(by_name['everything'].mass.to('kg').m, 5)
            self.assertEqual(by_name['c1'].hierarchy_level, 1)
            self.assertEqual(by_name['top'].hierarchy_level, 2)
            self.assertEqual(by_name['everything'].hierarchy_level, 3)

            [hiteff] = loaded[HitEfficiency]
            self.assertEqual(hiteff.scalars_keys, ['v1'])
            self.assertEqual(hiteff.spectra_keys, ['s1'])
            [settings] = loaded[VersionSettings]
            config = settings.hiteffdbconfig
            self.assertEqual(config.display_scalars['v1'].display_unit,
                             hiteff.get_result_unit(hiteff.scalars['v1']))
            self.assertEqual(len(config.display_spectra['s1'].bin_edges), 5)

    def test_settings_given_are_used(self):
        _, loaded = make([*build(), build_settings()])
        assay = next(d for d in loaded[EmissionSpec] if d.name == 'assay')
        self.assertEqual(sorted(s.name for s in assay.sources),
                         ['K40', 'Ra226', 'U238'])
        [settings] = loaded[VersionSettings]
        self.assertEqual(settings.hiteffdbconfig.extra_columns, ['material'])

    def test_what_can_not_be_in_the_file(self):
        with self.assertRaisesRegex(ValueError, 'SourceTerm'):
            make_version_file(io.BytesIO(), 'test', [*build(), SourceTerm()])
        with self.assertRaisesRegex(ValueError, 'one VersionSettings'):
            make_version_file(io.BytesIO(), 'test',
                              [VersionSettings(), VersionSettings()])

    def test_a_bad_unit_names_the_document(self):
        settings = VersionSettings()
        settings.hiteffdbconfig.display_scalars = dict(
            v1=HitEffConfig(display_unit='kg'))
        buf = io.BytesIO()
        with self.assertRaisesRegex(ValidationError, 'K40 - c1'):
            make_version_file(buf, 'test', [settings, *build()])
        self.assertEqual(buf.getvalue(), b'')

    def test_a_hit_efficiency_must_match_the_ones_before_it(self):
        other = HitEfficiency(source='Th232', location='c1',
                              original_id=oid(20),
                              spectra=dict(s1=spectrum([1, 2, 3])))
        with self.assertRaisesRegex(ValidationError,
                                    '(?s)Th232 - c1.*same bins'):
            make_version_file(io.BytesIO(), 'test', [*build(), other])

    def test_settings_override_ends_with_the_context(self):
        mine = VersionSettings()
        with self.assertRaises(RuntimeError):
            with using_settings(mine):
                self.assertIs(get_settings('any'), mine)
                raise RuntimeError
        with self.assertRaises(ConnectionFailure):
            get_settings('any')

    def test_generated_from_is_not_a_reference(self):
        ids = [oid(1), oid(2)]
        son = dict(sources=[dict(id=ids[0], name='U238'),
                            dict(id=ids[1], name='U235', generated_from=ids[0])])
        self.assertEqual(list(find_refs(son)), [])

    def test_the_example_in_the_docs_runs(self):
        text = (Path(__file__).resolve().parent.parent / 'docs'
                / 'versions.md').read_text(encoding='utf-8')
        section = text.split('### Making a file from your own program')[1]
        code = re.search(r'```python\n(.*?)```', section, re.S).group(1)
        old = os.getcwd()
        with tempfile.TemporaryDirectory() as folder:
            os.chdir(folder)
            try:
                with contextlib.redirect_stdout(io.StringIO()) as out:
                    exec(compile(code, 'versions.md', 'exec'), {})
                with open('my_model.bgx.tar.gz', 'rb') as f:
                    manifest, sons = read_version_file(f)
            finally:
                os.chdir(old)
        self.assertEqual({k: v for k, v in manifest['counts'].items() if v},
                         dict(Component=2, EmissionSpec=1, HitEfficiency=1,
                              VersionSettings=1))
        self.assertTrue(out.getvalue().rstrip().endswith('OK'))
        [fridge] = [s for s in sons[Component] if s['name'] == 'fridge']
        self.assertEqual(fridge['mass'], dict(value=42.0, units='kg'))

    def test_qis(self):
        documents = load_example('qis').build_example()
        manifest, loaded = make(documents)
        self.assertEqual(manifest['counts'], {
            cls.__name__: sum(isinstance(d, cls) for d in documents)
            for cls in primary_classes()})
        self.assertEqual(manifest['counts']['HitEfficiency'], 153)
        self.assertEqual({cls.__name__: len(group)
                          for cls, group in loaded.items()},
                         manifest['counts'])


class TestSameAsSaving(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        connect_test_db()

    @classmethod
    def tearDownClass(cls):
        mongoengine.disconnect()

    def setUp(self):
        reset_collections(VersionRecord, VersionEvent, *versioned_classes())
        vc.create_version('saved')
        settings = get_settings('saved')
        mine = build_settings()
        settings.addsources = mine.addsources
        settings.hiteffdbconfig.extra_columns = (
            mine.hiteffdbconfig.extra_columns)
        settings.save()
        # the same documents go to the file first, then are saved: a second
        # build would give the embedded documents other ids
        docs = build('saved')
        buf = io.BytesIO()
        make_version_file(buf, 'built', [build_settings(), *docs[::-1]])
        buf.seek(0)
        import_version(buf, 'filed')
        for doc in docs:
            doc.save()

    def test_the_versions_are_the_same(self):
        comparison = diff_versions('saved', 'filed')
        self.assertEqual([(c.name, [i.name for i in c.only_left + c.only_right
                                    + c.differ])
                          for c in comparison.classes if c.changed], [])
        self.assertEqual(sum(len(c.equal) for c in comparison.classes),
                         len(build()) + 1)
        signature = sourceterm_signature('saved')
        self.assertTrue(signature)
        self.assertEqual(signature, sourceterm_signature('filed'))

    def test_a_saved_version_with_generated_sources_exports_and_imports(self):
        # the assay's Ra226 refers to its U238 by an embedded id, which the
        # check that everything referred to is in the file once refused
        buf = io.BytesIO()
        export_version('saved', buf)
        buf.seek(0)
        import_version(buf, 'copy')
        self.assertEqual(EmissionSpec.select_version('copy').count(), 3)

    def test_the_imported_version_exports_again(self):
        buf = io.BytesIO()
        export_version('filed', buf)
        buf.seek(0)
        manifest, _ = read_version_file(buf)
        self.assertEqual(manifest['counts']['EmissionSpec'], 3)
