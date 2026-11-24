""" Typed table cells and the table data endpoints """
import datetime
import json
import unittest
from bgexplorer.application import table_data, tables
from bgexplorer.application.table_data import format_cell
from bgexplorer.application.tables import collection_of
from bgexplorer.models.asymmetric import AsymmetricUncertainty
from bgexplorer.models.common import units
from bgexplorer.models.emissionspec import SourceCategory
from bgexplorer.versioning import control as vc
from tests.test_app_components import AppTestCase


class TestFormatCell(unittest.TestCase):
    def test_none(self):
        self.assertEqual(format_cell(None, 'plain'),
                         {'v': None, 'text': '', 'sort': None, 'href': None})

    def test_scalars(self):
        self.assertEqual(format_cell(True, 'plain')['sort'], 1)
        self.assertEqual(format_cell(7, 'plain'),
                         {'v': 7, 'text': '7', 'sort': 7, 'href': None})
        self.assertEqual(format_cell(0.123456, 'plain')['text'], '0.123')
        self.assertEqual(format_cell(SourceCategory.assay, 'plain')['text'],
                         str(SourceCategory.assay.value))

    def test_nan_is_none(self):
        cell = format_cell(float('nan'), 'plain')
        self.assertEqual((cell['v'], cell['text']), (None, ''))
        json.dumps(cell, allow_nan=False)

    def test_string_and_href(self):
        self.assertEqual(format_cell('Abc', 'plain'),
                         {'v': 'Abc', 'text': 'Abc', 'sort': 'abc',
                          'href': None})
        self.assertEqual(format_cell('Abc', 'plain', href='/x')['href'], '/x')

    def test_datetime(self):
        cell = format_cell(datetime.datetime(2026, 1, 2, 3, 4, 5), 'plain')
        self.assertEqual(cell['text'], '2026-01-02 03:04')
        self.assertEqual(cell['v'], '2026-01-02T03:04:05')

    def test_quantity(self):
        q = AsymmetricUncertainty(4.9e4, 6.2e3, 1.0e3) * units('mBq/kg')
        plain = format_cell(q, 'plain')
        self.assertAlmostEqual(plain['v'], 4.9e4)
        self.assertTrue(plain['text'].endswith('mBq/kg'), plain['text'])
        latex = format_cell(q, 'latex')
        self.assertTrue(latex['text'].startswith('\\('), latex['text'])
        self.assertIn('\\mathrm{mBq}', latex['text'])
        self.assertEqual(latex['v'], plain['v'])
        json.dumps([plain, latex], allow_nan=False)

    def test_upper_limit_sorts_by_quantile(self):
        q = AsymmetricUncertainty.fromstring('<25') * units('mBq/kg')
        cell = format_cell(q, 'plain')
        self.assertIn('<25', cell['text'])
        self.assertAlmostEqual(cell['sort'], 25, delta=0.5)

    def test_bad_format(self):
        with self.assertRaises(ValueError):
            format_cell(1, 'html')
        with self.assertRaises(ValueError):
            table_data.check_format('')


API = '/api/v1'


class TableFixture(AppTestCase):
    """ Fixture shared by the endpoint tests; has no tests of its own """
    def setUp(self):
        super().setUp()
        from bgexplorer.models.assay import Assay
        from bgexplorer.models.common import PublicationInfo
        from bgexplorer.models.component import (Assembly, Component,
                                                 Placement, PurchaseInfo)
        from bgexplorer.models.cosmogenic import (ActivatedMaterial,
                                                  CosmogenicIsotope)
        from bgexplorer.models.emissionspec import (EmissionSource,
                                                    EmissionSpec)
        from bgexplorer.models.hiteff import HitEfficiency
        from bgexplorer.models.settings import HitEffConfig, get_settings
        vc.create_version('main')
        settings = get_settings('main')
        settings.hiteffdbconfig.display_scalars = dict(
            v1=HitEffConfig(display_name='Value', display_unit='mdru'))
        settings.save()
        self.hits = {
            (source, location): HitEfficiency(
                source=source, location=location,
                scalars=dict(v1=f'{value} +- 0.01 dru/mBq')).save()
            for source, location, value in [
                ('Th232', 'c1', 0.1), ('K40', 'c1', 0.2),
                ('Th232', 'c2', 0.3), ('Th232', 'c3', 0.5),
                ('Co60', 'c1', 0.4), ('Co60', 'c2', 0.6)]}
        self.assay = Assay(
            name='copper assay', category=SourceCategory.assay,
            publication=PublicationInfo(shortlabel='Smith 2020'),
            sources=[EmissionSource(name='Th232', rate='10 +- 1 mBq/kg'),
                     EmissionSource(name='K40', rate='<25 mBq/kg'),
                     EmissionSource(name='Co60', rate='2 +- 1 mBq/kg')]
        ).save()
        self.e2 = EmissionSpec(name='e2', sources=[
            EmissionSource(name='Th232', rate='1 +- 0.5 mBq/kg')]).save()
        self.c1 = Component(
            name='c1', mass='2 kg', location='c1', material='copper',
            description='a copper part', surface_area='5 cm**2',
            purchaseinfo=PurchaseInfo(vendor='Acme', partnum='X-1',
                                      link='https://example.com/x1'),
            specs=[self.assay]).save()
        self.c2 = Component(name='c2', mass='1 kg', location='c2',
                            material='steel', specs=[self.assay]).save()
        self.c3 = Component(name='c3', mass='1 kg', location='c3',
                            specs=[self.e2]).save()
        self.a1 = Assembly(name='a1', children=[
            Placement(component=self.c1, weight=2),
            Placement(component=self.c2, label='c2 label')]).save()
        self.a2 = Assembly(name='a2', children=[
            Placement(component=self.a1, weight=3),
            Placement(component=self.c3),
            Placement(component=self.c1, weight=4)]).save()
        self.cu = ActivatedMaterial(
            name='Cu', material='copper', isotopes=[
                CosmogenicIsotope(isotope='Co60',
                                  activationrate='97 +- 10 1/kg/day')]).save()

    def get(self, path, version='main', **query):
        return self.client.get(f'{API}/versions/{version}{path}',
                               query_string=query)

    def table(self, obj, name, **query):
        return self.get(f'/{collection_of(obj)}/{obj.original_id}'
                        f'/tabledata/{name}', **query)


class TestTableApi(TableFixture):
    def test_collection_names(self):
        self.assertEqual(
            [collection_of(o) for o in (self.c1, self.a1, self.assay,
                                        self.e2, self.cu,
                                        next(iter(self.hits.values())))],
            ['component', 'component', 'emission', 'emission', 'activation',
             'hiteff'])

    def test_unknown_collection(self):
        response = self.get(f'/nonsense/{self.c1.original_id}'
                            '/tabledata/sourceterms')
        self.assertEqual(response.status_code, 404)
        self.assertTrue(response.get_json()['error']['message'])

    def test_collection_without_tables(self):
        response = self.get(f'/sourceterm/{self.c1.original_id}'
                            '/tabledata/sourceterms')
        self.assertEqual(response.status_code, 404)

    def test_unknown_table(self):
        response = self.table(self.c1, 'nonsense')
        self.assertEqual(response.status_code, 404)
        self.assertIn('nonsense', response.get_json()['error']['message'])

    def test_unknown_version(self):
        self.assertEqual(self.table(self.c1, 'nonsense').status_code, 404)
        response = self.get(f'/component/{self.c1.original_id}'
                            '/tabledata/sourceterms', version='nope')
        self.assertEqual(response.status_code, 404)

    def test_objid_route_unaffected(self):
        """ plan 05's ``/<collection>/<objid>`` still serves the document """
        response = self.get(f'/component/{self.c1.original_id}')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()['name'], 'c1')

    def test_view_endpoints_follow_the_collection_prefix(self):
        for collection, endpoint in tables.VIEW_ENDPOINTS.items():
            self.assertTrue(
                self.url(f'{endpoint}.view', objid='x')
                .startswith(f'/explore/main/{collection}/'), collection)
