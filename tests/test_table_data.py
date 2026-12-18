""" Typed table cells and the table data endpoints """
import datetime
import json
import pathlib
import re
import unittest
from unittest import mock
import numpy as np
from bson import ObjectId
from bgexplorer.application import (relativeto, table_api, table_data,
                                    tables)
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
# the cells of the source terms table (the other test modules import this)
SOURCETERM_FIELDS = 'assemblyPath,spec,source,emissionrate,location,hiteffs'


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
        # the id of a row is its dotted path of placement ids; the top has none
        ids = [r['id'] for r in data['data']]
        self.assertEqual(ids, ['.'.join(r['path']) or None
                               for r in expected['rows']])
        self.assertEqual(len(set(ids)), len(ids))
        self.assertEqual([c['title'] for c in data['columns']][:2],
                         ['Component', 'Value [mdru]'])
        self.assertEqual(len(data['columns']), len(data['data'][0]['cells']))
        self.assertEqual((data['count'], data['ntotal'], data['filtered']),
                         (expected['count'], expected['ntotal'], False))
        json.dumps(data, allow_nan=False)

    def test_every_level(self):
        a3 = Assembly(name='a3', children=[Placement(component=self.a2)]).save()
        a4 = Assembly(name='a4', children=[Placement(component=a3)]).save()
        data = self.table(a4, 'contributions').get_json()
        # a4, a3, a2, then a2's a1 with its c1 and c2, its c3 and its own c1
        self.assertEqual([r['class'] for r in data['data']],
                         [f'component depth{n}'
                          for n in (0, 1, 2, 3, 4, 4, 3, 3)])
        ids = [r['id'] for r in data['data']]
        self.assertIsNone(ids[0])
        self.assertEqual(len(set(ids)), len(ids))
        # a row's id continues its parent's
        self.assertEqual(ids[4].rsplit('.', 1)[0], ids[3])
        self.assertEqual(ids[5].rsplit('.', 1)[0], ids[3])
        self.assertEqual(ids[3].rsplit('.', 1)[0], ids[2])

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

    def test_uncertainties(self):
        """ values have their 1 sigma uncertainties; a limit has none """
        data = self.table(self.a2, 'contributions').get_json()
        values = [c for r in data['data'] for c in r['cells'][1:] if c['text']]
        self.assertTrue(values)
        for cell in values:
            self.assertGreaterEqual(cell['err_minus'], 0)
            self.assertGreater(cell['err_plus'], 0)
        limit = EmissionSpec(name='lim', sources=[
            EmissionSource(name='K40', rate='<25 mBq/kg')]).save()
        c4 = Component(name='c4', mass='1 kg', location='c1',
                       specs=[limit]).save()
        (row,) = self.table(c4, 'contributions').get_json()['data']
        cell = row['cells'][1]
        self.assertGreater(cell['sort'], 0)
        self.assertNotIn('err_minus', cell)
        self.assertNotIn('err_plus', cell)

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

    def test_non_finite_numbers_are_empty_cells_not_nan(self):
        for value in (float('nan'), float('inf'), -float('inf')):
            cell = tables.bom_cell(value, 'plain')
            self.assertEqual((cell['v'], cell['text']), (None, ''))
            json.dumps(cell, allow_nan=False)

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

    def test_a_row_id_is_the_placement_path_to_its_component(self):
        data = self.rows().get_json()
        ids = [r['id'] for r in data['data']]
        ids_re = re.compile(r'[0-9a-f]{24}(\.[0-9a-f]{24})*')
        self.assertTrue(all(ids_re.fullmatch(i) for i in ids), ids)
        # the root's id is the document's, a part's is its path down from it
        self.assertEqual(ids[0], str(self.a2.original_id))
        self.assertTrue(any('.' in i for i in ids))
        self.assertIn(str(self.c1.original_id),
                      {i.split('.')[-1] for i in ids})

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


HEAD = re.compile(r'<th\b[^>]*>')
HEAD_FIELDS = re.compile(r'data-(field|fields|href|note|badge)="([^"]*)"')


def header_fields(html):
    """ The field paths the ``<th>`` of a page ask for, as the browser sends them
    (not those of the templates, the headings of the picker's tables) """
    paths = []
    for head in HEAD.findall(re.sub(r'<template\b.*?</template>', '', html,
                                    flags=re.S)):
        for key, value in HEAD_FIELDS.findall(head):
            paths += value.split(',') if key == 'fields' else [value]
    return list(dict.fromkeys(paths))


class TestCollectionTabledata(TableFixture):
    def tabledata(self, collection, fields, **query):
        response = self.get(f'/{collection}/tabledata', fields=fields, **query)
        self.assertEqual(response.status_code, 200,
                         response.get_data(as_text=True))
        return response.get_json()

    def row(self, data, name, field='name'):
        return [r for r in data['data']
                if r['cells'][field]['text'] == name][0]

    def names(self, collection, **query):
        data = self.tabledata(collection, 'name', **query)
        return [r['cells']['name']['text'] for r in data['data']]

    def test_a_version_other_than_main(self):
        """ documents loaded under a branch need their version tags """
        vc.create_version('b', 'main')
        response = self.get('/component/tabledata', version='b', fields='name')
        self.assertEqual(response.status_code, 200,
                         response.get_data(as_text=True))
        self.assertEqual(response.get_json()['version'], 'b')
        self.assertIn('c1', [r['cells']['name']['text']
                             for r in response.get_json()['data']])

    def test_component(self):
        paths = ['name', 'description', 'material', 'mass',
                 'purchaseinfo.vendor', 'purchaseinfo.partnum',
                 'hierarchy_level']
        data = self.tabledata('component', ','.join(paths))
        self.assertEqual(data['format'], 'plain')
        self.assertNotIn('columns', data)
        self.assertEqual(len(data['data']), 5)
        row = self.row(data, 'c1')
        self.assertEqual(row['id'], str(self.c1.original_id))
        self.assertEqual(row['class'], 'component')
        self.assertEqual(row['url'], self.url(
            'component.view', objid=str(self.c1.original_id)))
        cells = row['cells']
        self.assertEqual(set(cells), set(paths))
        self.assertEqual(cells['description']['text'], 'a copper part')
        self.assertEqual(cells['material']['text'], 'copper')
        self.assertEqual(cells['mass']['text'], '2 kg')
        self.assertEqual(cells['mass']['sort'], 2.0)
        self.assertEqual(cells['purchaseinfo.vendor']['text'], 'Acme')
        self.assertEqual(cells['purchaseinfo.partnum']['text'], 'X-1')
        # a component without purchase info has empty cells, not a missing key
        self.assertEqual(self.row(data, 'c2')['cells']['purchaseinfo.vendor']
                         ['text'], '')
        a2 = self.row(data, 'a2')
        self.assertEqual(a2['class'], 'assembly')
        self.assertGreater(a2['cells']['hierarchy_level']['v'], 1)

    def test_mass_sort_is_in_kg(self):
        self.c2.mass = '500 g'
        self.c2.save()
        cell = self.row(self.tabledata('component', 'name,mass'),
                        'c2')['cells']['mass']
        self.assertEqual(cell['text'], '500 g')
        self.assertAlmostEqual(cell['sort'], 0.5)

    def test_modified_is_a_timestamp(self):
        cell = self.row(self.tabledata('component', 'name,modified'),
                        'c1')['cells']['modified']
        self.assertIsInstance(cell['sort'], float)
        self.assertRegex(cell['text'], r'^\d{4}-\d\d-\d\d \d\d:\d\d$')

    def test_list_fields_are_parallel_items(self):
        data = self.tabledata(
            'emission', 'name,sources.name,sources.rate,sources.generated_from')
        cells = self.row(data, 'copper assay')['cells']
        self.assertEqual([i['text'] for i in cells['sources.name']['items']],
                         ['Th232', 'K40', 'Co60'])
        rates = cells['sources.rate']['items']
        self.assertEqual(len(rates), 3)
        self.assertEqual(len(cells['sources.generated_from']['items']), 3)
        self.assertIn('10', rates[0]['text'])
        self.assertAlmostEqual(rates[0]['sort'], 0.01)   # base units: 1/(s kg)
        self.assertIn('25', rates[1]['text'])
        e2 = self.row(data, 'e2')['cells']
        self.assertEqual([i['text'] for i in e2['sources.name']['items']],
                         ['Th232'])
        json.dumps(data, allow_nan=False)

    def test_reference_field_is_a_link_cell(self):
        self.c1.add_owned_spec(EmissionSpec(name='c1 own', sources=[
            EmissionSource(name='Th232', rate='1 mBq/kg')]))
        data = self.tabledata('emission', 'name,owner', owned=1)
        cell = self.row(data, 'c1 own')['cells']['owner']
        self.assertEqual(cell['text'], 'c1')
        self.assertEqual(cell['href'], self.url(
            'component.view', objid=str(self.c1.original_id)))
        self.assertEqual(self.row(data, 'copper assay')['cells']['owner']
                         ['text'], '')

    def test_assay_only_fields_on_the_base_collection(self):
        data = self.tabledata('emission', 'name,sample.vendor,publication.shortlabel')
        assay = self.row(data, 'copper assay')['cells']
        self.assertEqual(assay['publication.shortlabel']['text'], 'Smith 2020')
        self.assertEqual(assay['sample.vendor']['text'], '')
        self.assertEqual(self.row(data, 'e2')['cells']['sample.vendor']['text'],
                         '')

    def test_owned_and_type(self):
        self.c1.add_owned_spec(EmissionSpec(name='c1 own', sources=[
            EmissionSource(name='Th232', rate='1 mBq/kg')]))
        self.assertNotIn('c1 own', self.names('emission'))
        self.assertIn('c1 own', self.names('emission', owned=1))
        self.assertEqual(self.names('emission', type='Assay'),
                         ['copper assay'])
        self.assertEqual(sorted(self.names('component', type='Assembly')),
                         ['a1', 'a2'])
        response = self.get('/component/tabledata', fields='name',
                            type='Nonsense')
        self.assertEqual(response.status_code, 400)

    def test_hitefficiency(self):
        data = self.tabledata(
            'hiteff', 'source,location,nprimaries,primary_particle,norm')
        self.assertEqual(len(data['data']), 6)
        row = self.row(data, 'K40', 'source')
        self.assertEqual(row['cells']['location']['text'], 'c1')
        self.assertEqual(row['class'], 'hitefficiency')
        self.assertEqual(row['url'], self.url('hitefficiency.view',
                                               objid=row['id']))

    def test_hitefficiency_extra_columns(self):
        HitEfficiency(source='U238', location='c1', geometry='v2',
                      scalars=dict(v1='0.1 +- 0.01 dru/mBq')).save()
        data = self.tabledata('hiteff', 'source,location,geometry')
        geometry = {(r['cells']['source']['text'], r['cells']['location']['text']):
                    r['cells']['geometry']['text'] for r in data['data']}
        self.assertEqual(geometry[('U238', 'c1')], 'v2')
        self.assertEqual(geometry[('Th232', 'c1')], '')

    def test_activation(self):
        data = self.tabledata('activation', 'name,material,isotopes.isotope')
        row = self.row(data, 'Cu')
        self.assertEqual(row['class'], 'activatedmaterial')
        self.assertEqual(row['cells']['material']['text'], 'copper')
        self.assertEqual([i['text'] for i in
                          row['cells']['isotopes.isotope']['items']], ['Co60'])

    def test_text_is_data(self):
        self.c1.description = '<b>x</b> & "y"'
        self.c1.save()
        text = self.row(self.tabledata('component', 'name,description'),
                        'c1')['cells']['description']['text']
        self.assertEqual(text, '<b>x</b> & "y"')

    def test_overview_pages_ask_for_valid_fields(self):
        """ every header of every overview page names fields the endpoint accepts """
        settings = get_settings('main')
        settings.hiteffdbconfig.extra_columns = ['geometry']
        settings.save()
        for collection, endpoint in tables.VIEW_ENDPOINTS.items():
            with self.subTest(collection):
                html = self.html(self.client.get(self.url(f'{endpoint}.overview')))
                paths = header_fields(html)
                self.assertTrue(paths, 'the page declares no fields')
                self.assertIn(f'/{collection}/tabledata', html)
                self.assertEqual(self.get(f'/{collection}/tabledata',
                                          fields=','.join(paths)).status_code, 200)
        self.assertIn('geometry', header_fields(self.html(self.client.get(
            self.url('hitefficiency.overview')))))

    def test_a_bad_extra_column_leaves_the_others(self):
        """ an extra column the table cannot show is left out of the headings:
        it must not make the whole overview request a 400 """
        settings = get_settings('main')
        settings.hiteffdbconfig.extra_columns = [
            'scalars', 'geometry', '_cls', 'a,b', 'id']
        settings.save()
        html = self.html(self.client.get(self.url('hitefficiency.overview')))
        paths = header_fields(html)
        self.assertIn('geometry', paths)    # a dynamic field, as stored
        for bad in ('scalars', '_cls', 'a,b', 'id'):
            self.assertNotIn(bad, paths)
        self.assertEqual(self.get('/hiteff/tabledata',
                                  fields=','.join(paths)).status_code, 200)

    def test_format_and_errors(self):
        self.assertEqual(self.tabledata('component', 'name',
                                        format='latex')['format'], 'latex')
        self.assertEqual(self.get('/component/tabledata', fields='name',
                                  format='html').status_code, 400)
        self.assertEqual(self.get('/nonsense/tabledata', fields='name')
                         .status_code, 404)
        self.assertEqual(self.get('/sourceterm/tabledata', fields='name')
                         .status_code, 404)
        self.assertEqual(self.get('/component/tabledata', fields='name',
                                  version='nope').status_code, 404)

    def test_bad_fields(self):
        too_many = ','.join(f'name{i}' for i in range(table_api.MAX_FIELDS + 1))
        for fields in ('', ',', 'name,nonsense', 'name,_cls', 'name,_id',
                       'name,purchaseinfo', 'name,purchaseinfo.nonsense',
                       'name,.name', too_many):
            with self.subTest(fields=fields):
                response = self.get('/component/tabledata', fields=fields)
                self.assertEqual(response.status_code, 400)
                self.assertTrue(response.get_json()['error']['message'])
        self.assertEqual(self.get('/component/tabledata').status_code, 400)
        self.assertIn(str(table_api.MAX_FIELDS), self.get(
            '/component/tabledata', fields=too_many).get_json()['error']['message'])
        for fields in ('name,sources', 'name,sources.nonsense'):
            with self.subTest(fields=fields):
                self.assertEqual(self.get('/emission/tabledata', fields=fields)
                                 .status_code, 400)
        # maps (spectra, extra_metadata) are not table values
        for fields in ('source,spectra', 'source,extra_metadata'):
            with self.subTest(fields=fields):
                self.assertEqual(self.get('/hiteff/tabledata', fields=fields)
                                 .status_code, 400)

    def test_storage_ids_and_tags_are_not_fields(self):
        """ `id` would be the storage id of the row's version, which in a branch
        after an edit is not the id of the document's URL """
        vc.create_version('b', 'main')
        copy = Component.select_version('b').get(original_id=self.c1.original_id)
        copy.comment = 'edited in b'
        copy.save()
        copy = Component.select_version('b').get(original_id=self.c1.original_id)
        self.assertNotEqual(copy.id, copy.original_id)
        for version in ('main', 'b'):
            for fields in ('id', 'name,id', 'version_tags', 'original_id'):
                with self.subTest(version=version, fields=fields):
                    response = self.get('/component/tabledata', version=version,
                                        fields=fields)
                    self.assertEqual(response.status_code, 400)
                    self.assertIn(fields.split(',')[-1],
                                  response.get_json()['error']['message'])
        # the row's id is the document's id, in the branch too
        data = self.get('/component/tabledata', version='b',
                        fields='name').get_json()
        row = [r for r in data['data'] if r['cells']['name']['text'] == 'c1'][0]
        self.assertEqual(row['id'], str(self.c1.original_id))

    def test_paging_and_order(self):
        order = {'order[0][field]': 'name', 'order[0][dir]': 'asc'}
        data = self.tabledata('component', 'name', draw=3, start=1, length=2,
                              **order)
        self.assertEqual(data['draw'], 3)
        self.assertEqual((data['recordsTotal'], data['recordsFiltered']), (5, 5))
        self.assertEqual([r['cells']['name']['text'] for r in data['data']],
                         ['a2', 'c1'])
        order['order[0][dir]'] = 'desc'
        data = self.tabledata('component', 'name', length=2, **order)
        self.assertEqual([r['cells']['name']['text'] for r in data['data']],
                         ['c3', 'c2'])
        # without paging parameters all rows come back
        self.assertEqual(len(self.tabledata('component', 'name')['data']), 5)

    def test_search(self):
        data = self.tabledata('component', 'name,description,material',
                              **{'search[value]': 'copper'})
        self.assertEqual([r['cells']['name']['text'] for r in data['data']],
                         ['c1'])
        self.assertEqual((data['recordsTotal'], data['recordsFiltered']), (5, 1))
        # regex characters are text
        data = self.tabledata('component', 'name', **{'search[value]': '.*'})
        self.assertEqual(data['data'], [])
        response = self.get('/component/tabledata', fields='mass',
                            **{'search[value]': 'x'})
        self.assertEqual(response.status_code, 400)

    def test_bad_paging_and_order(self):
        bad = [{'length': 'abc'}, {'length': 0},
               {'length': table_api.MAX_TABLE_PAGE + 1},
               {'start': -1}, {'draw': 'x'},
               {'order[0][field]': 'mass'},           # not a stored scalar
               {'order[0][field]': 'description'},    # not in `fields`
               {'order[0][field]': 'name', 'order[0][dir]': 'sideways'}]
        for query in bad:
            with self.subTest(query=query):
                response = self.get('/component/tabledata',
                                    fields='name,mass', **query)
                self.assertEqual(response.status_code, 400)
                self.assertTrue(response.get_json()['error']['message'])
        response = self.get('/emission/tabledata', fields='name,sources.name',
                            **{'order[0][field]': 'sources.name'})
        self.assertEqual(response.status_code, 400)

    def test_tabledata_is_not_an_object_id(self):
        """ the static segment wins over plan 05's ``/<collection>/<objid>`` """
        self.assertEqual(self.get('/component/tabledata', fields='name')
                         .status_code, 200)
        self.assertEqual(self.get(f'/component/{self.c1.original_id}')
                         .status_code, 200)
        self.assertEqual(self.get('/component/tabledata').status_code, 400)

    def test_etag(self):
        response = self.get('/component/tabledata', fields='name')
        etag = response.headers['ETag']
        again = self.client.get(f'{API}/versions/main/component/tabledata',
                                query_string={'fields': 'name'},
                                headers={'If-None-Match': etag})
        self.assertEqual(again.status_code, 304)
        self.c1.description = 'changed'
        self.c1.save()
        changed = self.get('/component/tabledata', fields='name')
        self.assertEqual(changed.status_code, 200)
        self.assertNotEqual(changed.headers['ETag'], etag)


class TestSourceTerms(TableFixture):
    def page(self, obj, **query):
        query.setdefault('fields', SOURCETERM_FIELDS)
        response = self.table(obj, 'sourceterms', **query)
        self.assertEqual(response.status_code, 200,
                         response.get_data(as_text=True))
        return response.get_json()

    def test_cells(self):
        data = self.page(self.c1)
        self.assertNotIn('columns', data)
        self.assertEqual((data['draw'], data['recordsTotal'],
                          data['recordsFiltered'], len(data['data'])),
                         (0, 3, 3, 3))
        row = [r for r in data['data']
               if r['cells']['source']['text'].startswith('Th232: ')][0]
        self.assertEqual(row['class'], 'sourceterm')
        self.assertTrue(row['id'])
        self.assertEqual(set(row['cells']), set(SOURCETERM_FIELDS.split(',')))
        cells = row['cells']
        path = cells['assemblyPath']
        self.assertEqual(path['layout'], 'breadcrumb')
        self.assertEqual([(p['text'], p.get('active')) for p in path['parts']],
                         [('c1', True)])
        self.assertEqual(path['parts'][0]['href'], self.url(
            'component.view', objid=str(self.c1.original_id)))
        self.assertEqual(cells['spec']['text'], 'copper assay')
        self.assertEqual(cells['spec']['href'], self.url(
            'emissionspec.view', objid=str(self.assay.original_id)))
        self.assertIn('mBq/kg', cells['source']['text'])
        # 2 kg of 10 mBq/kg, in the reduced units the old table showed
        self.assertIn('1/s', cells['emissionrate']['text'])
        self.assertIsInstance(cells['emissionrate']['sort'], float)
        self.assertEqual(cells['location']['text'], 'c1')
        self.assertNotIn('class', cells['location'])
        hits = cells['hiteffs']
        self.assertEqual(hits['layout'], 'semicolon')
        self.assertEqual([p['text'] for p in hits['parts']], ['Th232, c1'])
        self.assertEqual(hits['parts'][0]['href'], self.url(
            'hitefficiency.view',
            objid=str(self.hits[('Th232', 'c1')].original_id)))

    def test_fields_choose_the_cells(self):
        data = self.page(self.c1, fields='source,location')
        for row in data['data']:
            self.assertEqual(set(row['cells']), {'source', 'location'})

    def test_breadcrumbs_relative_to_an_assembly(self):
        data = self.page(self.c1, relativeto=str(self.a2.original_id))
        self.assertEqual(data['recordsTotal'], 6)
        paths = sorted(tuple(p['text'] for p in r['cells']['assemblyPath']
                             ['parts']) for r in data['data'])
        self.assertEqual(paths, [('a2', 'a1', 'c1')] * 3 + [('a2', 'c1')] * 3)
        for r in data['data']:
            parts = r['cells']['assemblyPath']['parts']
            self.assertEqual([p['text'] for p in parts if p.get('active')],
                             ['c1'])
            if len(parts) == 3:
                self.assertEqual((parts[1]['note'], parts[2]['note']),
                                 (' (3)', ' (2)'))
            else:
                self.assertEqual(parts[1]['note'], ' (4)')

    def test_no_match_and_labels(self):
        data = self.page(self.a1)
        self.assertEqual(data['recordsTotal'], 6)
        texts = [r['cells']['hiteffs']['text'] for r in data['data']]
        self.assertIn('no match for K40 at c2', texts)
        labels = {p['text'] for r in data['data']
                  for p in r['cells']['assemblyPath']['parts']}
        self.assertEqual(labels, {'a1', 'c1', 'c2 label'})

    def test_other_collections(self):
        by_spec = self.page(self.assay)
        self.assertGreaterEqual(by_spec['recordsTotal'], 6)
        by_hit = self.page(self.hits[('Th232', 'c1')])
        self.assertTrue(by_hit['data'])
        for r in by_hit['data']:
            self.assertIn('Th232, c1', r['cells']['hiteffs']['text'])
        response = self.table(self.cu, 'sourceterms', fields='source')
        self.assertEqual(response.status_code, 404)
        self.assertIn('error', response.get_json())

    def test_activated_material_has_no_sourceterms_page(self):
        response = self.client.get(self.url(
            'activatedmaterial.sourceterms', objid=str(self.cu.original_id)))
        self.assertEqual(response.status_code, 404)
        self.assertIn('no source terms', response.get_data(as_text=True))

    def test_search_and_order(self):
        found = self.page(self.a1, **{'search[value]': 'k40'})
        self.assertEqual((found['recordsTotal'], found['recordsFiltered']),
                         (6, 2))
        by_source = self.page(self.a1, **{'order[0][field]': 'source.name',
                                          'order[0][dir]': 'desc'})
        self.assertEqual(
            [r['cells']['source']['text'].split(':')[0]
             for r in by_source['data']],
            ['Th232', 'Th232', 'K40', 'K40', 'Co60', 'Co60'])
        by_location = self.page(self.a1, **{'order[0][field]': 'location'})
        locations = [r['cells']['location']['text']
                     for r in by_location['data']]
        self.assertEqual(locations, sorted(locations))

    def test_text_is_data(self):
        # (a name cannot contain '/')
        self.c1.name = '<i>c1'
        self.c1.save()
        data = self.page(self.c1)
        self.assertEqual(
            data['data'][0]['cells']['assemblyPath']['parts'][0]['text'],
            '<i>c1')

    def test_errors(self):
        for query, status in (
                ({'relativeto': 'nonsense'}, 404),
                ({'relativeto': str(self.c3.original_id) * 2}, 404),
                ({'format': 'html'}, 400),
                ({'draw': 'x'}, 400), ({'start': 'x'}, 400),
                ({'start': -1}, 400),
                ({'length': 'x'}, 400), ({'length': 0}, 400),
                ({'length': 1001}, 400),
                ({'fields': 'nonsense'}, 400),
                ({'fields': 'source,assemblyPathStr'}, 400),
                ({'order[0][field]': 'spec'}, 400),
                ({'order[0][field]': 'nonsense'}, 400),
                ({'order[0][field]': 'location', 'order[0][dir]': 'up'}, 400)):
            with self.subTest(query=query):
                response = self.table(self.c1, 'sourceterms',
                                      **{'fields': SOURCETERM_FIELDS, **query})
                self.assertEqual(response.status_code, status)
                self.assertIn('message', response.get_json()['error'])
        # no fields at all
        self.assertEqual(self.table(self.c1, 'sourceterms').status_code, 400)

    def test_page_headings_are_valid(self):
        """ the page's headings ask for fields the endpoint has, and say how
        the server may order them """
        html = self.html(self.client.get(self.url(
            'component.sourceterms', objid=str(self.a1.original_id))))
        self.assertIn('data-server-side="1"', html)
        self.assertIn(
            f'{API}/versions/main/component/{self.a1.original_id}'
            '/tabledata/sourceterms', html)
        paths = header_fields(html)
        self.assertEqual(set(paths), set(SOURCETERM_FIELDS.split(',')))
        self.assertEqual(self.page(self.a1, fields=','.join(paths))
                         ['recordsTotal'], 6)
        for field in re.findall(r'data-sort-field="([^"]*)"', html):
            self.assertEqual(
                self.page(self.a1, **{'order[0][field]': field})
                ['recordsTotal'], 6, field)

    def test_etag(self):
        path = (f'{API}/versions/main/component/{self.c1.original_id}'
                '/tabledata/sourceterms')
        query = dict(fields=SOURCETERM_FIELDS, draw=1, start=0, length=10)
        etag = self.client.get(path, query_string=query).headers['ETag']
        again = self.client.get(path, query_string=query,
                                headers={'If-None-Match': etag})
        self.assertEqual(again.status_code, 304)


class TestReferencePicker(TableFixture):
    def test_reference_endpoints_are_collections(self):
        """ every `endpoint=` of a reference field is a collection with table
        data, so every reference picker has data to show """
        models = pathlib.Path(tables.__file__).parents[1] / 'models'
        endpoints = set()
        for path in models.rglob('*.py'):
            endpoints |= set(re.findall(r"endpoint='(\w+)'", path.read_text()))
        self.assertTrue(endpoints)
        self.assertLessEqual(endpoints, set(tables.ENDPOINT_COLLECTIONS))

    def test_edit_pages_carry_the_picker(self):
        for url, collection in (
                (self.url('emissionspec.edit', type='cosmogenicactivation'),
                 'activation'),
                (self.url('component.edit'), 'emission')):
            with self.subTest(url=url):
                html = self.html(self.client.get(url))
                self.assertIn(
                    f'data-collection="{collection}" '
                    f'data-url="{API}/versions/main/{collection}/tabledata"',
                    html)
                for name in tables.TABLE_COLLECTIONS:
                    self.assertIn(f'<template id="pickerheads-{name}">', html)

    def test_picker_headings_are_valid_fields(self):
        html = self.html(self.client.get(self.url('component.edit')))
        for collection in tables.TABLE_COLLECTIONS:
            with self.subTest(collection):
                segment = re.search(
                    rf'<template id="pickerheads-{collection}">(.*?)</template>',
                    html, re.DOTALL).group(1)
                paths = header_fields(segment)
                self.assertTrue(paths)
                self.assertEqual(self.get(f'/{collection}/tabledata',
                                          fields=','.join(paths)).status_code,
                                 200)

    def test_overview_pages_ignore_embedded(self):
        for endpoint in tables.VIEW_ENDPOINTS.values():
            with self.subTest(endpoint):
                html = self.html(self.client.get(
                    self.url(f'{endpoint}.overview', embedded=1)))
                self.assertIn('data-ajax-url="', html)
                self.assertNotIn('<tr class=', html)


class TestStickyEndpoints(TableFixture):
    def test_sticky_endpoints_exist(self):
        """ `relativeto.STICKY` names only endpoints that still exist """
        endpoints = {rule.endpoint for rule in self.app.url_map.iter_rules()}
        for name in relativeto.STICKY:
            with self.subTest(name=name):
                self.assertTrue(
                    any(f'{blueprint}.{name}' in endpoints
                        for blueprint in relativeto.BLUEPRINTS), name)
