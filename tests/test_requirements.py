""" Activity requirements: the specific activity each leaf component would
need to give a target rate """
from bgexplorer.models.asymmetric import AsymmetricUncertainty
from bgexplorer.models.budget.requirements import (
    activity_requirements, containing_components, parse_rate, rate_sources,
    requirement_rois)
from bgexplorer.models.common import units as unitreg
from bgexplorer.models.component import Component, Assembly, Placement
from bgexplorer.models.emissionspec import EmissionSource, Multiplier
from bgexplorer.models.hiteff import HitEfficiency, NormMultiplier
from bgexplorer.models.settings import HitEffConfig, get_settings
from bgexplorer.models.sourceterm import SourceTerm
from bgexplorer.models.termcalc import TermCalculator
from bgexplorer.versioning import control as vc
from tests.dbutil import reset_collections
from tests.test_app_components import AppTestCase


class RequirementsCase(AppTestCase):
    """ c1 (2 kg, copper) and c2 (1 kg, steel) have hit efficiencies. a1 has
    2 c1 and a c2, a2 has 3 a1 and 4 c1. The target is 5 mdru. The hit
    efficiencies are in dru/mBq, so 0.1 dru/mBq is 1e5 mdru per Bq
    """
    def setUp(self):
        super().setUp()
        vc.create_version('main')
        settings = get_settings('main')
        settings.hiteffdbconfig.display_scalars = dict(
            v1=HitEffConfig(display_name='Value', display_unit='mdru'))
        settings.save()
        for source, location, value in [('Th232', 'c1', 0.1),
                                        ('Th232', 'c2', 0.3),
                                        ('K40', 'c1', 0.05)]:
            HitEfficiency(source=source, location=location, scalars=dict(
                v1=f'{value} +- {value / 10} dru/mBq')).save()
        HitEfficiency(source='U238', location='c1', norm=NormMultiplier.flux,
                      scalars=dict(v1='0.1 +- 0.01 dru*s*cm**2')).save()
        self.c1 = Component(name='c1', mass='2 kg', location='c1',
                            material='copper').save()
        self.c2 = Component(name='c2', mass='1 kg', location='c2',
                            material='steel').save()
        self.a1 = Assembly(name='a1', children=[
            Placement(component=self.c1, weight=2),
            Placement(component=self.c2)]).save()
        self.a2 = Assembly(name='a2', children=[
            Placement(component=self.a1, weight=3),
            Placement(component=self.c1, weight=4)]).save()
        self.rate = unitreg.Quantity(5, 'mdru')

    def run_(self, component, **kwargs):
        return activity_requirements(component, 'v1', self.rate, **kwargs)

    def required(self, row, source, unit='mBq/kg'):
        return row.cells[source].required.to(unit).m


class TestActivityRequirements(RequirementsCase):
    def test_rate_sources(self):
        # U238 only has a flux hit efficiency
        self.assertEqual(rate_sources('main'), ['K40', 'Th232'])

    # 5 mdru / (0.1 dru/mBq) = 0.05 mBq, over 2 kg
    def test_leaf(self):
        result = self.run_(self.c1)
        self.assertEqual(result.sources, ('K40', 'Th232'))
        self.assertEqual(result.roi, 'v1')
        self.assertEqual(len(result.rows), 1)
        row = result.rows[0]
        self.assertEqual((row.component.text, row.copies), ('c1', 1))
        self.assertAlmostEqual(self.required(row, 'Th232'), 0.025, places=7)
        self.assertAlmostEqual(self.required(row, 'K40'), 0.05, places=7)
        cell = row.cells['Th232']
        self.assertEqual((cell.is_limit, cell.note), (False, ''))

    def test_without_assays(self):
        # the report ignores specs, and this part has none
        self.assertEqual(len(self.c1.specs), 0)
        self.assertEqual(SourceTerm.objects.count(), 0)
        self.run_(self.c1)
        self.assertEqual(SourceTerm.objects.count(), 0)

    def test_assembly_gives_leaves_only(self):
        result = self.run_(self.a1)
        self.assertEqual([r.component.text for r in result.rows], ['c1', 'c2'])
        c1, c2 = result.rows
        self.assertEqual((c1.copies, c2.copies), (2, 1))
        # the activity of each piece falls as there are more of them
        self.assertAlmostEqual(self.required(c1, 'Th232'), 0.025 / 2, places=7)
        self.assertAlmostEqual(self.required(c2, 'Th232'), 0.005 / 0.3,
                               places=7)
        self.assertEqual(c2.cells['K40'].note, 'no hit efficiency')
        self.assertIsNone(c2.cells['K40'].required)

    def test_copies_relative_to(self):
        # c1 is placed directly (4) and in a1 (3 * 2): 10 in a2
        result = self.run_(self.c1, relativeto=self.a2)
        self.assertEqual(result.rows[0].copies, 10)
        self.assertAlmostEqual(self.required(result.rows[0], 'Th232'),
                               0.025 / 10, places=7)
        self.assertEqual(result.relativeto.text, 'a2')

    def test_copies_only_through_requested(self):
        # the 4 direct placements of c1 in a2 are not in a1
        rows = {r.component.text: r
                for r in self.run_(self.a1, relativeto=self.a2).rows}
        self.assertEqual((rows['c1'].copies, rows['c2'].copies), (6, 3))

    def test_not_inside_relativeto(self):
        with self.assertRaisesRegex(ValueError, 'not inside'):
            self.run_(self.a2, relativeto=self.a1)

    def test_empty_assembly(self):
        empty = Assembly(name='empty').save()
        self.assertEqual(self.run_(empty).rows, ())

    def test_sources_filter(self):
        result = self.run_(self.c1, sources=['Th232'])
        self.assertEqual(result.sources, ('Th232',))
        self.assertEqual(list(result.rows[0].cells), ['Th232'])
        for bad in (['Nope'], ['U238']):
            with self.assertRaisesRegex(ValueError, bad[0]):
                self.run_(self.c1, sources=bad)

    def test_no_hit_efficiencies_at_all(self):
        reset_collections(HitEfficiency)
        result = self.run_(self.a1)
        self.assertEqual(result.sources, ())
        self.assertEqual([r.cells for r in result.rows], [{}, {}])

    def test_material_must_match(self):
        HitEfficiency(source='Co60', location='c1', material='steel',
                      scalars=dict(v1='0.4 dru/mBq')).save()
        cell = self.run_(self.c1, sources=['Co60']).rows[0].cells['Co60']
        self.assertIsNone(cell.required)
        HitEfficiency(source='Co60', location='c1', material='copper',
                      scalars=dict(v1='0.4 dru/mBq')).save()
        cell = self.run_(self.c1, sources=['Co60']).rows[0].cells['Co60']
        self.assertIsNotNone(cell.required)

    def test_no_mass(self):
        bare = Component(name='bare', location='c1').save()
        cell = self.run_(bare).rows[0].cells['Th232']
        self.assertIsNone(cell.required)
        self.assertEqual(cell.note, 'no mass')

    def test_missing_roi(self):
        settings = get_settings('main')
        settings.hiteffdbconfig.display_scalars = dict(
            v1=HitEffConfig(display_name='Value', display_unit='mdru'),
            v2=HitEffConfig(display_name='Other', display_unit='mdru'))
        settings.save()
        HitEfficiency(source='Pb210', location='c1',
                      scalars=dict(v2='0.1 dru/mBq')).save()
        cell = self.run_(self.c1, sources=['Pb210']).rows[0].cells['Pb210']
        self.assertEqual((cell.required, cell.note), (None, 'no v1'))

    def test_limit(self):
        he = HitEfficiency(source='Th232', location='c3', scalars=dict(
            v1='<0.2 dru/mBq')).save()
        c3 = Component(name='c3', mass='1 kg', location='c3').save()
        cell = self.run_(c3, sources=['Th232']).rows[0].cells['Th232']
        self.assertTrue(cell.is_limit)
        self.assertIn('upper limit', cell.note)
        upper = he.scalars['v1'].m.get_upper_limit(0.9)
        self.assertAlmostEqual(cell.required.to('mBq/kg').m, 0.005 / upper,
                               places=7)

    def test_limit_mixed(self):
        he = HitEfficiency(source='Th232', location='c3', scalars=dict(
            v1='<0.2 dru/mBq')).save()
        HitEfficiency(source='Th232', location='c3', scalars=dict(
            v1='0.1 +- 0.01 dru/mBq')).save()
        c3 = Component(name='c3', mass='1 kg', location='c3').save()
        cell = self.run_(c3, sources=['Th232']).rows[0].cells['Th232']
        self.assertTrue(cell.is_limit)
        upper = he.scalars['v1'].m.get_upper_limit(0.9)
        self.assertAlmostEqual(cell.required.to('mBq/kg').m,
                               0.005 / (upper + 0.1), places=7)

    def test_partial_coverage(self):
        # one placement is at a location with a hit efficiency, one not
        c4 = Component(name='c4', mass='1 kg').save()
        a4 = Assembly(name='a4', children=[
            Placement(component=c4, location='c1'),
            Placement(component=c4, location='nowhere')]).save()
        row = self.run_(a4).rows[0]
        self.assertEqual(row.copies, 2)
        cell = row.cells['Th232']
        self.assertAlmostEqual(self.required(row, 'Th232'), 0.05, places=7)
        self.assertIn('1 of 2 copies', cell.note)

    def test_hit_basis(self):
        nominal = self.run_(self.c1).rows[0].cells['Th232']
        upper = self.run_(self.c1, hit_basis='upper90').rows[0].cells['Th232']
        # a larger hit efficiency needs less activity
        self.assertLess(upper.required.to('mBq/kg').m,
                        nominal.required.to('mBq/kg').m)
        self.assertFalse(upper.is_limit)
        with self.assertRaisesRegex(ValueError, 'hit_basis'):
            self.run_(self.c1, hit_basis='best')

    def test_no_uncertainty_arithmetic(self):
        with self.assertNoLogs(level='WARNING'):
            row = self.run_(self.a2, relativeto=self.a2).rows[0]
        self.assertNotIsInstance(row.cells['Th232'].required.m,
                                 AsymmetricUncertainty)

    def test_round_trip(self):
        # a real mass-normalized source at the reported activity gives the
        # target, through the existing machinery
        row = self.run_(self.a1).rows[0]
        source = EmissionSource(name='Th232', multiplier=Multiplier.mass,
                                rate=row.cells['Th232'].required)
        term = SourceTerm(version_tag='main', assemblyRoot=self.a1,
                          assemblyPath=[self.a1.children[0]], source=source,
                          spec=None)
        term.derive()
        term.hiteffs = [HitEfficiency.select_version('main')(
            source='Th232', location='c1').first()]
        config = get_settings('main').hiteffdbconfig
        total = TermCalculator(config).scalars(term)['v1']
        self.assertAlmostEqual(float(total.nominal_value), 5, places=6)

    def test_bad_inputs(self):
        with self.assertRaisesRegex(ValueError, 'nope'):
            activity_requirements(self.c1, 'nope', self.rate)
        with self.assertRaisesRegex(ValueError, 'units'):
            activity_requirements(self.c1, 'v1', unitreg.Quantity(5, 'kg'))
        for text in ('abc', '5 notaunit', '', 'mdru',
                     #'(5 mdru', # this actually passes because parantheses are independently optional
                     '5 mdru / 0', '9**9**7 mdru', 'inf mdru'):
            with self.assertRaises(ValueError, msg=text):
                parse_rate(text)
        self.assertEqual(parse_rate('5 mdru'), self.rate)
        self.assertEqual(parse_rate(' 2.5e-1  mdru/s '),
                         unitreg.Quantity(0.25, 'mdru/s'))

    def test_rate_must_be_positive_and_finite(self):
        for text in ('0 mdru', '-5 mdru', '1e400 mdru'):
            with self.assertRaisesRegex(ValueError, 'positive', msg=text):
                activity_requirements(self.c1, 'v1', parse_rate(text))
        for value in (float('nan'), float('inf')):
            with self.assertRaisesRegex(ValueError, 'positive'):
                activity_requirements(self.c1, 'v1',
                                      unitreg.Quantity(value, 'mdru'))

    def test_helpers(self):
        self.assertEqual(requirement_rois('main'), [('v1', 'mdru')])
        self.assertEqual([c.name for c in containing_components(self.c1)],
                         ['a1', 'a2'])
        self.assertEqual(containing_components(self.a2), [])


class TestRequirementsTable(RequirementsCase):
    def table(self, obj, **query):
        return self.client.get(
            f'/api/v1/versions/main/component/{obj.original_id}'
            '/tabledata/activityrequirements',
            query_string=dict(query, format='plain'))

    def cells(self, data, index):
        return dict(zip((c['key'] for c in data['columns']),
                        data['data'][index]['cells']))

    def test_pivot(self):
        response = self.table(self.a1, roi='v1', rate='5 mdru')
        self.assertEqual(response.status_code, 200, response.get_json())
        data = response.get_json()
        self.assertEqual([c['key'] for c in data['columns']],
                         ['component', 'copies', 'source:K40',
                          'source:Th232'])
        self.assertEqual(data['columns'][3]['title'], 'Th232 [mBq/kg]')
        self.assertEqual((data['roi'], data['sources']),
                         ('v1', ['K40', 'Th232']))
        self.assertEqual(len(data['data']), 2)
        c1 = self.cells(data, 0)
        self.assertEqual(c1['component']['text'], 'c1')
        self.assertTrue(c1['component']['parts'][0]['href'])
        self.assertEqual(c1['copies']['v'], 2)
        self.assertAlmostEqual(c1['source:Th232']['v'], 0.0125, places=6)
        self.assertAlmostEqual(c1['source:K40']['v'], 0.025, places=6)
        c2 = self.cells(data, 1)
        self.assertIsNone(c2['source:K40']['v'])
        self.assertEqual(c2['source:K40']['text'], 'no hit efficiency')

    def test_limit_prefix(self):
        HitEfficiency(source='Th232', location='c3', scalars=dict(
            v1='<0.2 dru/mBq')).save()
        c3 = Component(name='c3', mass='1 kg', location='c3').save()
        data = self.table(c3, roi='v1', rate='5 mdru',
                          sources='Th232').get_json()
        cell = self.cells(data, 0)['source:Th232']
        self.assertTrue(cell['text'].startswith('> '), cell)
        self.assertIn('upper limit', cell['title'])

    def test_sources_and_relativeto(self):
        response = self.table(self.c1, roi='v1', rate='5 mdru',
                              relativeto=str(self.a2.original_id),
                              sources=['Th232'])
        data = response.get_json()
        self.assertEqual(data['sources'], ['Th232'])
        cells = self.cells(data, 0)
        self.assertEqual(cells['copies']['v'], 10)
        self.assertNotIn('source:K40', cells)

    def test_bad_requests(self):
        for query in ({}, {'roi': 'v1'}, {'rate': '5 mdru'},
                      {'roi': 'nope', 'rate': '5 mdru'},
                      {'roi': 'v1', 'rate': '5 kg'},
                      {'roi': 'v1', 'rate': 'abc'},
                      {'roi': 'v1', 'rate': '5 mdru / 0'},
                      {'roi': 'v1', 'rate': '9**9**7 mdru'},
                      {'roi': 'v1', 'rate': '0 mdru'},
                      {'roi': 'v1', 'rate': '-5 mdru'},
                      {'roi': 'v1', 'rate': '1e400 mdru'},
                      {'roi': 'v1', 'rate': '5 mdru', 'hit_basis': 'best'},
                      {'roi': 'v1', 'rate': '5 mdru', 'sources': 'U238'},
                      {'roi': 'v1', 'rate': '5 mdru',
                       'relativeto': str(self.a1.original_id)}):
            response = self.table(self.a2, **query)
            self.assertEqual(response.status_code, 400, query)
            self.assertTrue(response.get_json()['error']['message'])

    def test_only_components(self):
        url = ('/api/v1/versions/main/emission/'
               f'{self.c1.original_id}/tabledata/activityrequirements')
        self.assertIn(self.client.get(url).status_code, (404, 400))


class TestRequirementsPage(RequirementsCase):
    def page(self, obj, **query):
        return self.client.get(self.url(
            'component.activityrequirements', objid=str(obj.original_id),
            **query))

    def test_form(self):
        response = self.page(self.c1)
        self.assertEqual(response.status_code, 200)
        html = self.html(response)
        self.assertIn('Activity requirements', html)
        self.assertIn('name="roi"', html)
        self.assertIn('v1 [mdru]', html)
        self.assertIn('name="rate"', html)
        self.assertIn('name="hit_basis"', html)
        self.assertIn('name="sources"', html)
        self.assertIn('value="K40"', html)
        self.assertNotIn('value="U238"', html)
        # the containing assemblies can be chosen
        self.assertIn(f'value="{self.a2.original_id}"', html)
        # nothing to load until a target is given
        self.assertNotIn('/tabledata/activityrequirements', html)

    def test_loads_the_table(self):
        html = self.html(self.page(self.c1, roi='v1', rate='5 mdru',
                                   relativeto=str(self.a2.original_id),
                                   sources=['Th232']))
        self.assertIn(f'/component/{self.c1.original_id}/tabledata/'
                      'activityrequirements', html)
        self.assertIn('roi=v1', html)
        self.assertIn('sources=Th232', html)
        self.assertIn(f'relativeto={self.a2.original_id}', html)

    def test_no_hit_efficiencies(self):
        reset_collections(HitEfficiency)
        self.assertIn('hit efficiencies', self.html(self.page(self.c1)))

    def test_tab(self):
        html = self.html(self.client.get(self.url(
            'component.view', objid=str(self.c1.original_id))))
        self.assertIn(f'/component/{self.c1.original_id}/'
                      'activityrequirements', html)
