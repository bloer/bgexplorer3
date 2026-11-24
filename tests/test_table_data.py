""" Typed table cells and the table data endpoints """
import datetime
import json
import unittest
from unittest import mock
import numpy as np
from bson import ObjectId
from bgexplorer.application import table_api, table_data, tables
from bgexplorer.application.table_data import format_cell
from bgexplorer.application.tables import collection_of
from bgexplorer.models.assay import Assay
from bgexplorer.models.asymmetric import AsymmetricUncertainty
from bgexplorer.models.common import PublicationInfo, units
from bgexplorer.models.component import (Assembly, Component, Placement,
                                         PurchaseInfo)
from bgexplorer.models.budget import bom, table
from bgexplorer.models.budget.bom import Link
from bgexplorer.models.budget.filters import BudgetFilter
from bgexplorer.models.cosmogenic import ActivatedMaterial, CosmogenicIsotope
from bgexplorer.models.emissionspec import (EmissionSource, EmissionSpec,
                                            SourceCategory)
from bgexplorer.models.hiteff import HitEfficiency
from bgexplorer.models.settings import HitEffConfig, get_settings
from bgexplorer.versioning import control as vc
from tests.test_app_components import AppTestCase


class TestFormatCell(unittest.TestCase):
    def test_none(self):
        self.assertEqual(format_cell(None, 'plain'),
                         {'v': None, 'text': '', 'sort': None, 'href': None})

    def test_scalars(self):
        self.assertEqual(format_cell(True, 'plain')['sort'], 1)
        flag = format_cell(np.bool_(False), 'plain')
        self.assertEqual((flag['v'], flag['text'], flag['sort']),
                         (False, 'False', 0))
        json.dumps(flag, allow_nan=False)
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

    def test_typed_string_is_kept_verbatim(self):
        q = AsymmetricUncertainty(4.9e4, 6.2e3, 1.0e3) * units('mBq/kg')
        q._fromstr = '49 +- 6 Bq/kg'
        self.assertEqual(table_data.quantity_text(q, 'plain'), '49 +- 6 Bq/kg')
        self.assertEqual(table_data.quantity_text(q, 'latex'), '49 +- 6 Bq/kg')

    def test_cell_drops_none_extras(self):
        self.assertEqual(table_data.cell(3, '3'),
                         {'v': 3, 'text': '3', 'sort': 3, 'href': None})
        full = table_data.cell(3, '3', sort=1, href='/x', css='c',
                               title='t', note=None)
        self.assertEqual(full, {'v': 3, 'text': '3', 'sort': 1, 'href': '/x',
                                'class': 'c', 'title': 't'})

    def test_parts_cell(self):
        self.assertEqual(table_data.part('a'), {'text': 'a'})
        self.assertEqual(table_data.part('a', '/a', 'c', title='', note='n'),
                         {'text': 'a', 'href': '/a', 'class': 'c',
                          'note': 'n'})
        cell = table_data.parts_cell([table_data.part('A')], 'stack', 'A')
        self.assertEqual((cell['v'], cell['sort'], cell['layout']),
                         ('A', 'a', 'stack'))
        self.assertEqual(cell['parts'], [{'text': 'A'}])
        self.assertNotIn('class', cell)

    def test_envelope(self):
        columns = [table_data.column('k', 'K')]
        self.assertEqual(columns, [{'key': 'k', 'title': 'K',
                                    'sortable': True, 'searchable': True,
                                    'visible': True}])
        rows = [table_data.row('r1', [table_data.cell(1, '1')])]
        self.assertEqual(rows[0]['class'], '')
        self.assertEqual(
            table_data.envelope('plain', columns, rows, total=1),
            {'format': 'plain', 'columns': columns, 'data': rows, 'total': 1})


API = '/api/v1'


class TableFixture(AppTestCase):
    """ Fixture shared by the endpoint tests; has no tests of its own """
    def setUp(self):
        super().setUp()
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

    def probe(self):
        """ Register a table named ``probe`` for components, for one test """
        def handler(doc, fmt, version):
            return {'name': doc.name, 'format': fmt, 'version': version}
        patcher = mock.patch.dict(table_api.OBJECT_TABLES,
                                  {'probe': (handler, ('component',))})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_probe_table_is_served(self):
        self.probe()
        response = self.table(self.c1, 'probe')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json(),
                         {'name': 'c1', 'format': 'plain', 'version': 'main'})
        self.assertEqual(self.table(self.c1, 'probe',
                                    format='latex').get_json()['format'],
                         'latex')

    def test_probe_table_does_not_leak(self):
        self.assertNotIn('probe', table_api.OBJECT_TABLES)

    def test_unknown_version(self):
        self.probe()
        response = self.get(f'/component/{self.c1.original_id}'
                            '/tabledata/probe', version='nope')
        self.assertEqual(response.status_code, 404)

    def test_missing_document(self):
        self.probe()
        response = self.get('/component/' + '0' * 24 + '/tabledata/probe')
        self.assertEqual(response.status_code, 404)
        self.assertIn('no Component', response.get_json()['error']['message'])

    def test_bad_format(self):
        self.probe()
        response = self.table(self.c1, 'probe', format='html')
        self.assertEqual(response.status_code, 400)
        self.assertIn('format', response.get_json()['error']['message'])

    def test_table_of_another_collection(self):
        self.probe()
        response = self.table(self.e2, 'probe')
        self.assertEqual(response.status_code, 404)
        self.assertIn('probe', response.get_json()['error']['message'])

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


class TestContributions(TableFixture):
    def test_rows_match_the_model(self):
        data = self.table(self.a2, 'contributions').get_json()
        expected = table(self.a2, BudgetFilter.from_json(None))
        self.assertEqual([r['cells'][0]['text'] for r in data['data']],
                         [r['label'] for r in expected['rows']])
        self.assertEqual([r['class'] for r in data['data']],
                         [f"component depth{r['depth']}"
                          for r in expected['rows']])
        self.assertEqual([c['title'] for c in data['columns']][:2],
                         ['Component', 'Value [mdru]'])
        self.assertEqual(len(data['columns']), len(data['data'][0]['cells']))
        self.assertEqual((data['count'], data['ntotal'], data['filtered']),
                         (expected['count'], expected['ntotal'], False))
        json.dumps(data, allow_nan=False)

    def test_format(self):
        def values(**query):
            data = self.table(self.a2, 'contributions', **query).get_json()
            return [c for r in data['data'] for c in r['cells'][1:]
                    if c['text']]
        latex = values(format='latex')
        self.assertTrue(latex)
        self.assertTrue(all(c['text'].startswith('\\(') for c in latex))
        plain = values()
        self.assertFalse(any('\\(' in c['text'] for c in plain))
        self.assertEqual([c['v'] for c in plain], [c['v'] for c in latex])

    def test_filtered(self):
        data = self.table(self.a2, 'contributions',
                          filters='{"material": [{"key": "copper"}]}'
                          ).get_json()
        self.assertTrue(data['filtered'])
        self.assertTrue(0 < data['count'] < data['ntotal'])

    def test_relative_to(self):
        data = self.table(self.a1, 'contributions',
                          relativeto=str(self.a2.original_id)).get_json()
        labels = [r['cells'][0]['text'] for r in data['data']]
        self.assertIn('c2 label', labels)

    def test_needs_a_component(self):
        response = self.table(self.assay, 'contributions')
        self.assertEqual(response.status_code, 400)
        self.assertIn('Choose a component',
                      response.get_json()['error']['message'])
        response = self.table(self.assay, 'contributions',
                              relativeto=str(self.a2.original_id))
        self.assertEqual(response.status_code, 200)

    def test_errors(self):
        self.assertEqual(self.table(self.a2, 'contributions',
                                    filters='nope').status_code, 400)
        self.assertEqual(self.table(self.a2, 'contributions',
                                    format='html').status_code, 400)
        self.assertEqual(self.table(self.a2, 'contributions',
                                    relativeto=str(ObjectId())).status_code,
                         404)
        self.assertEqual(self.get('/component/not-an-id/tabledata/contributions'
                                  ).status_code, 404)

    def test_etag(self):
        path = f'{API}/versions/main/component/{self.a2.original_id}' \
               '/tabledata/contributions'
        first = self.client.get(path)
        etag = first.headers['ETag']
        again = self.client.get(path, headers={'If-None-Match': etag})
        self.assertEqual(again.status_code, 304)
        self.c3.name = 'renamed'
        self.c3.save()
        changed = self.client.get(path, headers={'If-None-Match': etag})
        self.assertEqual(changed.status_code, 200)


class TestBomCell(unittest.TestCase):
    def test_empty_text_and_numbers(self):
        for empty in (None, ()):
            self.assertEqual(tables.bom_cell(empty, 'plain')['text'], '')
        text = tables.bom_cell('some words', 'plain')
        self.assertEqual((text['text'], text['class'], text['title']),
                         ('some words', 'bom-text', 'some words'))
        number = tables.bom_cell(3.14159, 'plain')
        self.assertEqual((number['text'], number['class'], number['v']),
                         ('3.142', 'bom-number', 3.14159))

    def test_links_without_a_page(self):
        cell = tables.bom_cell((
            Link('x1', url='https://example.com/x1'),
            Link('bad', url='javascript:alert(1)'),
            Link('plain')), 'plain')
        self.assertEqual(cell['text'], 'x1; bad; plain')
        self.assertEqual((cell['class'], cell['layout']), ('bom-text', 'lines'))
        self.assertEqual(cell['parts'], [
            {'text': 'x1', 'href': 'https://example.com/x1', 'external': True},
            {'text': 'bad', 'class': 'text-secondary'},
            {'text': 'plain', 'class': 'text-secondary'}])


class TestBomTable(TableFixture):
    def rows(self, obj=None, **query):
        return self.table(obj or self.a2, 'billofmaterials', **query)

    def test_rows(self):
        data = self.rows().get_json()
        result = bom(self.a2)
        self.assertEqual(len(data['data']), len(result.rows))
        self.assertEqual([r['cells'][0]['text'] for r in data['data']],
                         ['', '1', '1.1', '1.2', '2', '3'])
        ids = [r['id'] for r in data['data']]
        self.assertEqual(len(set(ids)), len(ids))
        self.assertEqual([r['class'] for r in data['data']].count('bom-assembly'),
                         2)
        self.assertEqual([c['key'] for c in data['columns']],
                         [c.key for c in result.columns])
        self.assertTrue(all(len(r['cells']) == len(data['columns'])
                            for r in data['data']))
        self.assertIn(False, [c['visible'] for c in data['columns']])
        json.dumps(data, allow_nan=False)

    def test_links_follow_the_pages(self):
        data = self.rows().get_json()
        hrefs = {p['href'] for r in data['data'] for c in r['cells']
                 for p in c.get('parts', []) if 'href' in p}
        for obj in (self.a1, self.c1):
            self.assertIn(self.url('component.view',
                                   objid=str(obj.original_id)), hrefs)

    def test_only_components_have_one(self):
        # the assay is an emission spec: the table is 404 under its collection
        self.assertEqual(self.table(self.assay, 'billofmaterials').status_code,
                         404)
