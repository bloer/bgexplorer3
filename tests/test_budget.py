""" Filtered budget breakdowns for the results dashboard """
import unittest
from types import SimpleNamespace
from unittest import mock
import numpy as np
from bgexplorer.models.asymmetric import AsymmetricUncertainty
from bgexplorer.models.histogram import Histogram
from bgexplorer.models.budget import (BudgetFilter, dashboard, table,
                                      term_table)
from bgexplorer.models.budget.grouping import levels, placement_names
from bgexplorer.models.component import Component, Assembly, Placement
from bgexplorer.models.emissionspec import (EmissionSpec, EmissionSource,
                                            SourceCategory)
from bgexplorer.models.termcalc import TermCalculator
from bgexplorer.models.sourceterm import (SourceTerm, clear_results_cache,
                                          NO_CATEGORY)
from bgexplorer.models.common import (DimensionalityError, UnitMismatchError,
                                      units as unitreg)
from bgexplorer.models.hiteff import HitEfficiency
from bgexplorer.models.settings import (get_settings, HitEffConfig,
                                        SpectrumROI)
from bgexplorer.models.sourceterm import find_sourceterms
from bgexplorer.versioning import control as vc
from tests import results
from tests.test_app_components import AppTestCase


def keys(component=(), isotope='Th232', material='copper',
         category='assay'):
    return dict(component=tuple(component), isotope=isotope,
                material=material, category=category)


class TestBudgetFilter(unittest.TestCase):
    def test_empty(self):
        f = BudgetFilter()
        self.assertTrue(f.matches(keys()))
        self.assertEqual(f.todict(), {})
        self.assertTrue(BudgetFilter.from_json('').matches(keys()))

    def test_include_exclude(self):
        f = BudgetFilter(dict(isotope=[('Th232', False), ('K40', False)],
                              material=[('steel', True)]))
        # includes are OR'd
        self.assertTrue(f.matches(keys(isotope='K40')))
        self.assertFalse(f.matches(keys(isotope='U238')))
        # excludes reject
        self.assertFalse(f.matches(keys(material='steel')))
        # skip ignores one groupby's own entries
        self.assertTrue(f.matches(keys(isotope='U238'), skip='isotope'))
        self.assertFalse(f.matches(keys(isotope='U238'), skip='material'))
        self.assertTrue(f.passes('isotope', 'Th232'))
        self.assertTrue(f.passes('category', 'anything'))

    def test_component_paths(self):
        f = BudgetFilter(dict(component=[(['a'], False), (['a', 'b'], True)]))
        # matches everything below a placement
        self.assertTrue(f.matches(keys(['a'])))
        self.assertTrue(f.matches(keys(['a', 'c', 'd'])))
        self.assertFalse(f.matches(keys(['a', 'b', 'd'])))
        self.assertFalse(f.matches(keys(['c', 'a'])))
        self.assertFalse(f.matches(keys()))
        # everything must be below the root
        f = BudgetFilter(root=['a'])
        self.assertTrue(f.matches(keys(['a', 'b'])))
        self.assertFalse(f.matches(keys(['b'])))
        self.assertFalse(f.matches(keys(['b']), skip='component'))

    def test_json(self):
        text = ('{"root": ["a"], "component": [{"key": ["a", "b"]}],'
                ' "isotope": [{"key": "K40", "exclude": true}]}')
        f = BudgetFilter.from_json(text)
        self.assertEqual(f.root, ('a',))
        self.assertEqual(f.entries['component'], [(('a', 'b'), False)])
        self.assertEqual(f.entries['isotope'], [('K40', True)])
        self.assertEqual(f.todict(), dict(
            root=['a'], component=[dict(key=['a', 'b'], exclude=False)],
            isotope=[dict(key='K40', exclude=True)]))
        self.assertEqual(BudgetFilter.from_json('{"isotope": []}').entries,
                         {})
        for text in ('nope', '[]', '{"nope": []}', '{"isotope": "K40"}',
                     '{"isotope": [{"key": ["K40"]}]}',
                     '{"component": [{"key": "a"}]}', '{"root": "a"}',
                     '{"isotope": [{"exclude": true}]}'):
            with self.subTest(text=text):
                with self.assertRaises(ValueError):
                    BudgetFilter.from_json(text)


def place(pid, component):
    return SimpleNamespace(id=pid, name=pid, component=component)


class TestPlacementTree(unittest.TestCase):
    def test_levels(self):
        path = ('a', 'b', 'c', 'd')
        self.assertEqual(levels(path, 2), {1, 2})
        self.assertEqual(levels(path, 2, total=True), {0, 1, 2})
        self.assertEqual(levels(('a',), 2), {1})
        # no limit: every prefix of the path
        self.assertEqual(levels(path, None), {1, 2, 3, 4})
        self.assertEqual(levels(path, None, total=True), {0, 1, 2, 3, 4})
        self.assertEqual(levels((), None), {0})

    def test_placement_names(self):
        leaf = SimpleNamespace(children=[])
        chain = leaf
        for pid in ('p4', 'p3', 'p2', 'p1'):
            chain = SimpleNamespace(children=[place(pid, chain)])
        names = placement_names(chain, None)
        self.assertEqual(list(names), [('p1',), ('p1', 'p2'),
                                       ('p1', 'p2', 'p3'),
                                       ('p1', 'p2', 'p3', 'p4')])
        self.assertEqual(names[('p1', 'p2')], ('p2', True))
        self.assertEqual(names[('p1', 'p2', 'p3', 'p4')], ('p4', False))
        self.assertEqual(list(placement_names(chain, 2)),
                         [('p1',), ('p1', 'p2')])

    def test_circular_assembly(self):
        # saving refuses a circular assembly, but a merge or an import does
        # not check; the walk must still end
        x, y = SimpleNamespace(children=[]), SimpleNamespace(children=[])
        x.children.append(place('px', y))
        y.children.append(place('py', x))
        root = SimpleNamespace(children=[place('p0', x)])
        self.assertEqual(list(placement_names(root, None)),
                         [('p0',), ('p0', 'px')])
        # a placement of the root in itself
        root.children.append(place('p1', root))
        self.assertEqual(list(placement_names(root, None)),
                         [('p0',), ('p0', 'px')])


class TestDashboard(AppTestCase):
    def setUp(self):
        super().setUp()
        vc.create_version('main')
        HitEfficiency(source='Th232', location='c1',
                      scalars=dict(v1='0.1 +- 0.01 dru/mBq')).save()
        HitEfficiency(source='K40', location='c1',
                      scalars=dict(v1='0.2 +- 0.02 dru/mBq')).save()
        HitEfficiency(source='Th232', location='c2',
                      scalars=dict(v1='0.3 +- 0.03 dru/mBq')).save()
        HitEfficiency(source='Th232', location='c3',
                      scalars=dict(v1='0.5 +- 0.05 dru/mBq')).save()
        # c1 and c2 share e1, so their Th232 results are correlated
        self.e1 = EmissionSpec(name='e1', category=SourceCategory.assay,
                               sources=[
            EmissionSource(name='Th232', rate='10 +- 1 mBq/kg'),
            EmissionSource(name='K40', rate='<25 mBq/kg')]).save()
        self.e2 = EmissionSpec(name='e2', sources=[
            EmissionSource(name='Th232', rate='1 +- 0.5 mBq/kg')]).save()
        self.c1 = Component(name='c1', mass='2 kg', location='c1',
                            material='copper', specs=[self.e1]).save()
        self.c2 = Component(name='c2', mass='1 kg', location='c2',
                            material='steel', specs=[self.e1]).save()
        self.c3 = Component(name='c3', mass='1 kg', location='c3',
                            specs=[self.e2]).save()
        self.a1 = Assembly(name='a1', children=[
            Placement(component=self.c1, weight=2),
            Placement(component=self.c2, label='c2 label')]).save()
        self.a2 = Assembly(name='a2', children=[
            Placement(component=self.a1), Placement(component=self.c3)]).save()
        self.p_a1, self.p_c3 = (str(p.id) for p in self.a2.children)
        self.p_c1, self.p_c2 = (str(p.id) for p in self.a1.children)

    def total(self, obj, relativeto=None):
        return results.for_object(obj, relativeto).scalars['v1']

    def assertSame(self, value, expected):
        value = value.to(expected.u)
        self.assertAlmostEqual(value.m.nominal_value, expected.m.nominal_value)
        self.assertAlmostEqual(value.m.get_upper_limit(0.9),
                               expected.m.get_upper_limit(0.9))

    def labels(self, rows):
        return [(row['label'], row['depth']) for row in rows]

    def test_unfiltered(self):
        result = dashboard(self.a2, 'v1')
        self.assertEqual(result['count'], result['ntotal'])
        self.assertEqual(result['count'], 4)
        self.assertSame(result['total'], self.total(self.a2))
        self.assertSame(result['unfiltered'], result['total'])
        self.assertEqual(result['breadcrumb'], [((), 'a2')])
        # two levels of components, children after their parent
        rows = result['charts']['component']
        self.assertEqual(self.labels(rows), [
            ('a1', 0), ('c1', 1), ('c2 label', 1), ('c3', 0)])
        self.assertEqual(rows[0]['key'], (self.p_a1,))
        self.assertEqual(rows[1]['key'], (self.p_a1, self.p_c1))
        self.assertTrue(all(row['selected'] for row in rows))
        self.assertEqual([row['children'] for row in rows],
                         [True, False, False, False])
        # c1: 2 x 2 kg x 10 mBq/kg x 0.1 dru/mBq, plus a limit from K40
        # (2 x 2 kg x 25 mBq/kg x 0.2 dru/mBq), summed together
        c1 = rows[1]['value']
        self.assertAlmostEqual(c1.m.nominal_value, 4.)
        self.assertFalse(c1.m.isupperlimit())
        self.assertGreater(c1.m.get_upper_limit(0.9), 20.)
        self.assertSame(rows[0]['value'], self.total(self.a1, self.a2))
        # a row of only limits is a limit
        isotopes = {row['key']: row for row in result['charts']['isotope']}
        self.assertTrue(isotopes['K40']['value'].m.isupperlimit())
        self.assertAlmostEqual(isotopes['K40']['size'],
                               isotopes['K40']['value'].m.get_upper_limit(0.9))
        self.assertAlmostEqual(isotopes['Th232']['size'], 4. + 3. + 0.5)
        # each breakdown adds up to the total
        for groupby in ('isotope', 'material', 'category'):
            with self.subTest(groupby=groupby):
                values = [row['value'] for row in result['charts'][groupby]]
                self.assertSame(sum(values[1:], values[0]), result['total'])
        self.assertEqual(
            {row['key'] for row in result['charts']['material']},
            {'copper', 'steel', 'c3'})
        categories = {row['key']: row for row in result['charts']['category']}
        self.assertEqual(set(categories), {'assay', NO_CATEGORY})
        self.assertAlmostEqual(
            categories[NO_CATEGORY]['value'].m.nominal_value, 0.5)

    def test_spec_and_hiteff_relative_to_component(self):
        # an EmissionSpec's terms below a2 are drawn by a2's placements
        result = dashboard(self.e1, 'v1', relativeto=self.a2)
        self.assertEqual(result['count'], 3)
        self.assertEqual(result['breadcrumb'], [((), 'a2')])
        self.assertSame(result['total'], self.total(self.e1, self.a2))
        rows = result['charts']['component']
        self.assertEqual(self.labels(rows), [('a1', 0), ('c1', 1),
                                             ('c2 label', 1)])
        # the root can be a placement below a2
        result = dashboard(self.e1, 'v1',
                           BudgetFilter(root=[self.p_a1]), self.a2)
        self.assertEqual(result['breadcrumb'],
                         [((), 'a2'), ((self.p_a1,), 'a1')])
        self.assertEqual(self.labels(result['charts']['component']),
                         [('c1', 0), ('c2 label', 0)])
        # a HitEfficiency's, with the same scalars, and in the table
        he = HitEfficiency.objects(source='Th232', location='c3').first()
        result = dashboard(he, 'v1', relativeto=self.a2)
        self.assertEqual(result['count'], 1)
        self.assertEqual(self.labels(result['charts']['component']),
                         [('c3', 0)])
        self.assertEqual(table(he, relativeto=self.a2)['ntotal'], 1)
        # cached results are kept apart by object and component
        self.assertEqual(dashboard(self.e1, 'v1', relativeto=self.a1)['count'], 3)
        self.assertEqual(dashboard(self.e2, 'v1', relativeto=self.a2)['count'], 1)
        # with nothing to be relative to, there is nothing to draw
        with self.assertRaises(ValueError):
            dashboard(self.e1, 'v1')

    def test_filtered(self):
        f = BudgetFilter(dict(material=[('copper', False)]))
        result = dashboard(self.a2, 'v1', f)
        self.assertEqual(result['count'], 2)
        self.assertSame(result['total'], self.total(self.c1, self.a2))
        # other breakdowns only include copper
        isotopes = {row['key']: row for row in result['charts']['isotope']}
        self.assertAlmostEqual(isotopes['Th232']['value'].m.nominal_value, 4.)
        # rows stay put, but only copper's have values
        rows = result['charts']['component']
        self.assertEqual(self.labels(rows), [
            ('a1', 0), ('c1', 1), ('c2 label', 1), ('c3', 0)])
        self.assertEqual([row['value'] is not None for row in rows],
                         [True, True, False, False])
        self.assertTrue(all(row['selected'] for row in rows))
        # ordered by, and with, the unfiltered sizes
        unfiltered = dashboard(self.a2, 'v1')['charts']['component']
        self.assertEqual([row['size'] for row in rows],
                         [row['size'] for row in unfiltered])
        self.assertAlmostEqual(rows[1]['size'], 4.)
        self.assertSame(result['unfiltered'], self.total(self.a2))
        # but not the material breakdown itself, where the rest are dimmed
        materials = {row['key']: row['selected']
                     for row in result['charts']['material']}
        # c3 has no material, so is listed by its name
        self.assertEqual(materials, {'copper': True, 'steel': False,
                                     'c3': False})

        # exclude a component, and everything below it
        f = BudgetFilter(dict(component=[((self.p_a1,), True)]))
        result = dashboard(self.a2, 'v1', f)
        self.assertSame(result['total'], self.total(self.c3, self.a2))
        self.assertEqual([row['selected'] for row in
                          result['charts']['component']],
                         [False, False, False, True])

    def test_correlated(self):
        # both Th232 terms come from the same assay
        f = BudgetFilter(dict(isotope=[('Th232', False)],
                              component=[((self.p_a1,), False)]))
        result = dashboard(self.a2, 'v1', f)
        sts = [st for st in find_sourceterms(self.a2)
               if st.source.name == 'Th232' and st.component.name != 'c3']
        expected = results.from_sourceterms(sts).scalars['v1']
        self.assertSame(result['total'], expected)
        # which is more uncertain than adding them independently
        rows = {row['label']: row['value']
                for row in result['charts']['component']}
        independent = (rows['c1'].m.sigma**2 + rows['c2 label'].m.sigma**2)
        self.assertGreater(result['total'].m.sigma**2,
                           independent * 1.1)

    def test_root(self):
        f = BudgetFilter(root=[self.p_a1])
        result = dashboard(self.a2, 'v1', f)
        self.assertEqual(result['breadcrumb'],
                         [((), 'a2'), ((self.p_a1,), 'a1')])
        rows = result['charts']['component']
        self.assertEqual(self.labels(rows), [('c1', 0), ('c2 label', 0)])
        self.assertEqual(rows[0]['key'], (self.p_a1, self.p_c1))
        self.assertSame(result['total'], self.total(self.a1, self.a2))
        # the root applies to every breakdown
        self.assertNotIn('c3', {row['key'] for row in
                                result['charts']['material']})
        with self.assertRaises(ValueError):
            dashboard(self.a2, 'v1', BudgetFilter(root=[self.p_c1]))

    def test_confidence(self):
        """ Rows have the size-weighted mean rating of their terms """
        for name, rating in (('c1', 5), ('c2', 2)):
            comp = Component.select_version('main').get(name=name)
            comp.confidence_rating = rating
            comp.save()
        result = dashboard(self.a2, 'v1')
        isotopes = {row['key']: row for row in result['charts']['isotope']}
        # c1 4 (rated 5), c2 3 (rated 2), c3 0.5 (unrated)
        self.assertAlmostEqual(isotopes['Th232']['confidence']['mean'],
                               (4 * 5 + 3 * 2) / 7)
        self.assertAlmostEqual(isotopes['Th232']['confidence']['unrated'],
                               0.5 / 7.5)
        # a limit is weighted by its upper limit
        limit = isotopes['K40']['size']
        self.assertGreater(limit, 20.)
        self.assertEqual(isotopes['K40']['confidence'],
                         dict(mean=5., unrated=0.))

        # an assembly averages all the terms below it, not its children
        rows = {row['label']: row for row in result['charts']['component']}
        self.assertAlmostEqual(rows['a1']['confidence']['mean'],
                               (5 * (4 + limit) + 2 * 3) / (7 + limit))
        self.assertEqual(rows['a1']['confidence']['unrated'], 0.)
        self.assertEqual(rows['c2 label']['confidence'],
                         dict(mean=2., unrated=0.))
        self.assertEqual(rows['c3']['confidence'],
                         dict(mean=None, unrated=1.))

        # only the terms passing the filters count
        f = BudgetFilter(dict(material=[('copper', False)]))
        rows = {row['label']: row for row in
                dashboard(self.a2, 'v1', f)['charts']['component']}
        self.assertEqual(rows['a1']['confidence'], dict(mean=5., unrated=0.))
        self.assertIsNone(rows['c2 label']['value'])
        self.assertEqual(rows['c2 label']['confidence'],
                         dict(mean=None, unrated=0.))
        # and the unfiltered size is still what orders them
        f = BudgetFilter(dict(isotope=[('K40', True)]))
        isotopes = {row['key']: row for row in
                    dashboard(self.a2, 'v1', f)['charts']['isotope']}
        self.assertAlmostEqual(isotopes['Th232']['confidence']['mean'],
                         (4 * 5 + 3 * 2) / 7)

    def test_errors(self):
        with self.assertRaises(ValueError):
            dashboard(self.a2, 'nope')
        with self.assertRaises(ValueError):
            dashboard(self.a2, 'v1', groupbys=['nope'])
        result = dashboard(self.a2, 'v1', unit='mdru')
        self.assertAlmostEqual(result['total'].to('mdru').m.nominal_value,
                               result['total'].m.nominal_value)
        self.assertAlmostEqual(
            result['charts']['component'][1]['value'].m.nominal_value, 4000.)

    def test_own_sources(self):
        # a plain component has a single row, which can't be filtered on
        rows = dashboard(self.c1, 'v1')['charts']['component']
        self.assertEqual(self.labels(rows), [('c1', 0)])
        self.assertIsNone(rows[0]['key'])
        # a leaf child has no rows below it
        rows = dashboard(self.a1, 'v1')['charts']['component']
        self.assertEqual(self.labels(rows), [('c1', 0), ('c2 label', 0)])

    def test_table_matches_per_term_sums(self):
        """ Sums from the table equal adding each term's own values """
        from bgexplorer.models.asymmetric import sum_values
        from bgexplorer.models.sourceterm import load_hiteffs
        table_ = term_table(self.a2)
        config = get_settings('main').hiteffdbconfig
        sourceterms = {st.id: st for st in find_sourceterms(self.a2)}
        ordered = [sourceterms[_id] for _id in table_.ids]
        calculator = TermCalculator(config, load_hiteffs(ordered))
        legacy = [calculator.scalars(st)['v1'] for st in ordered]
        for idx in ([0], [1, 2], [0, 1, 2, 3], [3, 1], []):
            with self.subTest(idx=idx):
                expected = sum_values([legacy[i] for i in idx])
                got = table_.total('v1', idx)
                if expected is None:
                    self.assertIsNone(got)
                    continue
                self.assertAlmostEqual(got.mode, expected.mode)
                self.assertAlmostEqual(got.s0, expected.s0)
                self.assertAlmostEqual(got.s1, expected.s1)
                self.assertAlmostEqual(table_.total('v1', idx, 2.).mode,
                                       2 * expected.mode)
        mode, s0, s1 = table_.each('v1', range(len(table_)))
        for i, value in enumerate(legacy):
            self.assertAlmostEqual(mode[i], value.mode)
            self.assertAlmostEqual(s0[i], value.s0)
            self.assertAlmostEqual(s1[i], value.s1)
        # the size of a limit is its upper limit, otherwise the central value
        sizes = table_.sizes('v1')
        for i, value in enumerate(legacy):
            self.assertAlmostEqual(
                sizes[i], float(value.get_upper_limit(0.9)
                                if value.isupperlimit()
                                else value.nominal_value))

    def test_cache(self):
        terms = term_table(self.a2)
        self.assertIs(term_table(self.a2), terms)
        # every scalar of each term at once
        self.assertEqual(len(terms), 4)
        self.assertTrue(terms.having('v1').all())
        # and each filtered result
        text = '{"material": [{"key": "copper"}]}'
        result = dashboard(self.a2, 'v1', BudgetFilter.from_json(text))
        self.assertIs(dashboard(self.a2, 'v1', BudgetFilter.from_json(text)),
                      result)
        self.assertIsNot(dashboard(self.a2, 'v1'), result)
        self.assertIs(table(self.a2), table(self.a2))
        self.c3.mass = '2 kg'
        self.c3.save()
        self.assertIsNot(term_table(self.a2), terms)
        self.assertIsNot(dashboard(self.a2, 'v1', BudgetFilter.from_json(text)),
                         result)

    def recalculated(self, **kwargs):
        """ The TermTable of a2 and how many SourceTerms had to be calculated """
        with mock.patch.object(TermCalculator, 'hit_blocks',
                               autospec=True,
                               side_effect=TermCalculator.hit_blocks
                               ) as calculate:
            return term_table(self.a2, **kwargs), calculate.call_count

    def test_unchanged_terms_reused(self):
        from bgexplorer.models.budget import terms as budget_terms
        terms, count = self.recalculated()
        self.assertEqual(count, 5)
        self.assertEqual(self.recalculated()[1], 0)
        records = len(budget_terms._term_cache)
        # editing one component only recalculates its own SourceTerms
        self.c3.confidence_rating = 2
        self.c3.save()
        edited, count = self.recalculated()
        self.assertEqual(count, 1)
        self.assertIsNot(edited, terms)
        # as does a change in a rate
        self.e2.reload()
        self.e2.sources[0].rate = '2 +- 0.5 mBq/kg'
        self.e2.save()
        self.assertEqual(self.recalculated()[1], 1)
        # the tables of the old data are gone, and each SourceTerm has one
        # record however many times it changed
        self.assertEqual(len(budget_terms._table_cache), 1)
        self.assertEqual(len(budget_terms._term_cache), records)
        self.assertGreater(budget_terms._table_cache.nbytes, 0)
        # the result is the same as calculating everything
        reused = dashboard(self.a2, 'v1')
        clear_results_cache()
        self.assertEqual(self.recalculated()[1], 5)
        fresh = dashboard(self.a2, 'v1')
        self.assertSame(reused['total'], fresh['total'])
        self.assertEqual(reused['charts']['component'][-1]['key'],
                         fresh['charts']['component'][-1]['key'])
        # HitEfficiencies could change any of them
        clear_results_cache()
        term_table(self.a2)
        self.replace_hiteff('c3', v1='0.7 +- 0.05 dru/mBq')
        self.assertEqual(self.recalculated()[1], 5)

    def test_cold_load_in_chunks(self):
        from bgexplorer.models.budget import terms as budget_terms
        clear_results_cache()
        expected = dashboard(self.a2, 'v1')
        ids = term_table(self.a2).ids
        for spectra in (False, True):
            clear_results_cache()
            with mock.patch.object(budget_terms, '_LOAD_CHUNK', 2), \
                    mock.patch.object(budget_terms, '_SPECTRA_CHUNK', 2), \
                    mock.patch.object(budget_terms, 'load_hiteffs',
                                      side_effect=budget_terms.load_hiteffs
                                      ) as load:
                chunked = term_table(self.a2, spectra=spectra)
            # 5 SourceTerms, 2 at a time
            self.assertEqual(load.call_count, 3)
            if not spectra:
                self.assertEqual(chunked.ids, ids)
        clear_results_cache()
        with mock.patch.object(budget_terms, '_LOAD_CHUNK', 2):
            self.assertSame(dashboard(self.a2, 'v1')['total'],
                            expected['total'])

    def test_spectrum_tables(self):
        """ A table of one spectrum loads only that spectrum, sums like the
        table of all of them, and is for that spectrum only
        """
        from bgexplorer.models.budget import terms as budget_terms
        for hiteff in HitEfficiency.select_version('main').all_fields():
            for name, scale in (('s1', 1), ('s2', 2)):
                # c3 has no s2
                if name == 's2' and hiteff.location == 'c3':
                    continue
                hiteff.spectra.set(name, Histogram(
                    AsymmetricUncertainty(np.ones(10) * scale,
                                          np.ones(10) * .1)
                    * unitreg('dru/mBq/keV'), np.arange(11) * unitreg.keV))
            hiteff.save()
        clear_results_cache()
        everything = term_table(self.a2, spectra=True)
        real = budget_terms.load_hiteffs
        loaded = {}

        def spy(sourceterms, spectra=True):
            loaded[spectra] = real(sourceterms, spectra)
            return loaded[spectra]
        with mock.patch.object(budget_terms, 'load_hiteffs', side_effect=spy):
            s1 = term_table(self.a2, spectra='s1')
            s2 = term_table(self.a2, spectra='s2')
        for name in ('s1', 's2'):
            self.assertEqual({key for h in loaded[name].values()
                              for key in h.spectra.loaded()}, {name})
        # a table for each spectrum, shared
        self.assertIs(term_table(self.a2, spectra='s1'), s1)
        self.assertIsNot(s1, s2)
        self.assertIsNot(s1, everything)
        # terms whose hit efficiencies don't have the spectrum are left out
        self.assertEqual((len(everything), len(s1), len(s2)), (4, 4, 3))
        for name, table_ in (('s1', s1), ('s2', s2)):
            expected = everything.total_spectrum(
                name, np.flatnonzero(everything.having(name)))
            found = table_.total_spectrum(name, np.arange(len(table_)))
            for attr in ('mode', 's0', 's1'):
                np.testing.assert_allclose(getattr(found.hist.m, attr),
                                           getattr(expected.hist.m, attr))
        # the blocks' arrays aren't kept as well as the columns
        self.assertTrue(all(not block.values for block in s1._blocks))
        with self.assertRaises(KeyError):
            s1.columns('s2')

    def test_cache_budget_from_environment(self):
        from bgexplorer.models.sourceterm import cache_bytes
        with mock.patch.dict('os.environ', {'BGEXPLORER_CACHE_MB': '100'}):
            self.assertEqual(cache_bytes(.5), 50 * 2**20)
        with mock.patch.dict('os.environ', {'BGEXPLORER_CACHE_MB': 'junk'}):
            self.assertEqual(cache_bytes(.5), 256 * 2**20)

    def test_unstamped_terms(self):
        """ SourceTerms from before there were stamps are stamped when used """
        SourceTerm._get_collection().update_many({}, {'$unset': {'stamp': ''}})
        expected = dashboard(self.a2, 'v1')
        clear_results_cache()
        self.assertEqual(self.recalculated()[1], 5)
        self.assertEqual(SourceTerm.objects(stamp__exists=True).count(), 5)
        self.assertEqual(self.recalculated()[1], 0)
        self.assertSame(dashboard(self.a2, 'v1')['total'], expected['total'])

    def replace_hiteff(self, location, **scalars):
        HitEfficiency.objects.get(source='Th232', location=location).delete()
        HitEfficiency(source='Th232', location=location,
                      scalars=scalars).save()

    def test_mixed_units(self):
        """ Results are summed in the display units whatever their units
        were """
        expected = dashboard(self.a2, 'v1')
        self.replace_hiteff('c3', v1='500 +- 50 dru/Bq')
        result = dashboard(self.a2, 'v1')
        self.assertIsNot(result, expected)
        self.assertEqual(result['units'], expected['units'])
        self.assertSame(result['total'], expected['total'])
        for new, old in zip(result['charts']['component'],
                            expected['charts']['component']):
            self.assertSame(new['value'], old['value'])
        self.assertSame(dashboard(self.a2, 'v1', unit='mdru')['total'],
                        expected['total'])
        with self.assertRaises(DimensionalityError):
            dashboard(self.a2, 'v1', unit='kg')

    def test_mismatched_units(self):
        """ Saved data that doesn't fit the display units is an error, not a
        wrong sum
        """
        self.replace_hiteff('c1', v1='0.1 +- 0.01 dru/mBq',
                            other='1 +- 0.1 dru/mBq')
        self.replace_hiteff('c3', v1='0.5 +- 0.05 dru/mBq',
                            other='1 +- 0.1 dru/mBq')
        # validation rejects this, so go around it
        hiteff = HitEfficiency.objects.get(source='Th232', location='c3')
        hiteff.scalars['other'] = unitreg.Quantity(
            hiteff.scalars['other'].m, '1/mBq')
        hiteff.save(validate=False)
        with self.assertRaises(UnitMismatchError):
            dashboard(self.a2, 'v1')
        with self.assertRaises(UnitMismatchError):
            dashboard(self.a2, 'other')

    def show_columns(self):
        settings = get_settings('main')
        settings.hiteffdbconfig.display_scalars = dict(
            v1=HitEffConfig(display_name='Value', display_unit='mdru'),
            hidden=HitEffConfig(hide=True))
        settings.save()

    def test_table(self):
        self.show_columns()
        result = table(self.a2)
        self.assertEqual([(c['key'], c['name'], str(c['units']))
                          for c in result['columns']],
                         [('v1', 'Value', 'mdru')])
        self.assertEqual((result['count'], result['ntotal']), (4, 4))
        # the root's total, then two levels of placements in order
        rows = result['rows']
        self.assertEqual(self.labels(rows), [
            ('a2', 0), ('a1', 1), ('c1', 2), ('c2 label', 2), ('c3', 1)])
        values = [row['values']['v1'] for row in rows]
        self.assertSame(values[0], self.total(self.a2))
        self.assertSame(values[1], self.total(self.a1, self.a2))
        self.assertAlmostEqual(values[2].to('mdru').m.nominal_value, 4000.)

        # only what passes every filter, including the component's
        result = table(self.a2, BudgetFilter(dict(
            material=[('copper', False)], component=[((self.p_a1,), False)])))
        self.assertEqual(result['count'], 2)
        values = [row['values']['v1'] for row in result['rows']]
        self.assertSame(values[0], self.total(self.c1, self.a2))
        self.assertSame(values[2], values[0])
        self.assertEqual([v is None for v in values],
                         [False, False, False, True, True])
        result = table(self.a2, BudgetFilter(dict(
            component=[((self.p_c3,), False)])))
        self.assertEqual([row['values']['v1'] is None
                          for row in result['rows']],
                         [False, True, True, True, False])

        # below a drilled down root
        result = table(self.a2, BudgetFilter(root=[self.p_a1]))
        self.assertEqual(self.labels(result['rows']), [
            ('a1', 0), ('c1', 1), ('c2 label', 1)])
        self.assertSame(result['rows'][0]['values']['v1'],
                        self.total(self.a1, self.a2))
        with self.assertRaises(ValueError):
            table(self.a2, BudgetFilter(root=['nope']))
        # a plain component is a single row
        self.assertEqual(self.labels(table(self.c1)['rows']), [('c1', 0)])

    def deep_assembly(self):
        a3 = Assembly(name='a3', children=[
            Placement(component=self.a2)]).save()
        return Assembly(name='a4', children=[Placement(component=a3)]).save()

    def test_table_all_levels(self):
        self.show_columns()
        a4 = self.deep_assembly()
        # two levels of placements by default, as the chart has
        self.assertEqual(self.labels(table(a4)['rows']),
                         [('a4', 0), ('a3', 1), ('a2', 2)])
        result = table(a4, depth=None)
        rows = result['rows']
        self.assertEqual(self.labels(rows), [
            ('a4', 0), ('a3', 1), ('a2', 2), ('a1', 3), ('c1', 4),
            ('c2 label', 4), ('c3', 3)])
        self.assertEqual((result['count'], result['ntotal']), (4, 4))
        # a path is the placement ids from the top
        paths = [row['path'] for row in rows]
        self.assertEqual([len(path) for path in paths], [0, 1, 2, 3, 4, 4, 3])
        self.assertEqual(paths[0], ())
        self.assertEqual(paths[5][:3], paths[4][:3])
        self.assertEqual(paths[4][-1], self.p_c1)
        self.assertEqual(paths[3][-1], self.p_a1)
        values = [row['values']['v1'] for row in rows]
        self.assertSame(values[0], self.total(a4))
        self.assertSame(values[3], self.total(self.a1, a4))
        self.assertAlmostEqual(values[4].to('mdru').m.nominal_value, 4000.)

        # below a drilled down root, the paths still start at the top
        result = table(a4, BudgetFilter(root=paths[3]), depth=None)
        self.assertEqual(self.labels(result['rows']), [
            ('a1', 0), ('c1', 1), ('c2 label', 1)])
        self.assertEqual([row['path'] for row in result['rows']],
                         [paths[3], paths[4], paths[5]])

    def test_dashboard_all_levels(self):
        a4 = self.deep_assembly()
        shallow = dashboard(a4, 'v1')['charts']['component']
        self.assertEqual(self.labels(shallow), [('a3', 0), ('a2', 1)])
        # every level, each row followed by its own, with the same top rows
        deep = dashboard(a4, 'v1', depth=None)['charts']['component']
        self.assertEqual(self.labels(deep), [
            ('a3', 0), ('a2', 1), ('a1', 2), ('c1', 3), ('c2 label', 3),
            ('c3', 2)])
        self.assertEqual([(r['key'], r['size']) for r in deep[:2]],
                         [(r['key'], r['size']) for r in shallow])
        self.assertEqual([len(r['key']) for r in deep], [1, 2, 3, 4, 4, 3])

    def test_table_rois(self):
        # a flat 1 dru/mBq/keV spectrum, so the 0-5 keV ROI is 5 dru/mBq
        # all fields, so that the stored spectra keys and digest follow
        for hiteff in HitEfficiency.select_version('main').all_fields():
            hiteff.spectra.set('s1', Histogram(
                AsymmetricUncertainty(np.ones(10), np.zeros(10))
                * unitreg('dru/mBq/keV'), np.arange(11) * unitreg.keV))
            hiteff.save()
        settings = get_settings('main')
        settings.hiteffdbconfig.rois = [
            SpectrumROI(spectrum='s1', start=0 * unitreg.keV,
                        stop=5 * unitreg.keV, mode='integrate',
                        display_name='low', display_unit='dru'),
            SpectrumROI(spectrum='s1', start=5 * unitreg.keV,
                        stop=10 * unitreg.keV, mode='integrate',
                        display_name='high', display_unit='dru', hide=True),
            SpectrumROI(spectrum='s1', start=0 * unitreg.keV,
                        stop=10 * unitreg.keV, mode='integrate',
                        display_name='v1', display_unit='dru')]
        settings.save()
        self.show_columns()
        result = table(self.a2)
        # ROIs follow the scalars; a hidden ROI is left out, and a scalar
        # replaces an ROI with its key
        self.assertEqual([(c['key'], c['name'], str(c['units']))
                          for c in result['columns']],
                         [('v1', 'Value', 'mdru'), ('low', 'low', 'dru')])
        # c3: 1 mBq/kg x 1 kg x 5 dru/mBq
        c3 = result['rows'][4]
        self.assertEqual(c3['label'], 'c3')
        self.assertAlmostEqual(c3['values']['low'].to('dru').m.nominal_value,
                               5.)
        # ROIs are filtered like scalars
        result = table(self.a2, BudgetFilter(dict(
            component=[((self.p_c3,), False)])))
        self.assertEqual([row['values']['low'] is None
                          for row in result['rows']],
                         [False, True, True, True, False])
        page = self.html(self.client.get(self.url('component.results',
                                                  object=self.a2)))
        self.assertIn('<th>low [dru]</th>', page)
        self.assertNotIn('<th>high', page)

    def test_table_html(self):
        self.show_columns()
        page = self.html(self.client.get(self.url('component.results',
                                                  object=self.a2)))
        # the page has the headings, and the rows are requested after it
        self.assertIn('<th>Value [mdru]</th>', page)
        self.assertNotIn('<tr class="component', page)
        self.assertNotIn('passing the budget filters', page)
        self.assertIn(f'/component/{self.a2.original_id}/tabledata/contributions',
                      page)
        url = (f'/api/v1/versions/main/component/'
               f'{self.a2.original_id}/tabledata/contributions')
        data = self.client.get(url).get_json()
        self.assertEqual(data['columns'][1]['title'], 'Value [mdru]')
        self.assertIn('component depth2', [r['class'] for r in data['data']])
        # the id of a row is its dotted path of placement ids; the top has none
        self.assertEqual([r['id'] for r in data['data']], [
            None, self.p_a1, f'{self.p_a1}.{self.p_c1}',
            f'{self.p_a1}.{self.p_c2}', self.p_c3])
        self.assertFalse(data['filtered'])
        data = self.client.get(url, query_string=dict(
            filters='{"material": [{"key": "copper"}]}',
            format='latex')).get_json()
        self.assertTrue(data['filtered'])
        self.assertEqual((data['count'], data['ntotal']), (2, 4))
        total = self.total(self.c1, self.a2).to('mdru').m
        self.assertIn('\\({:LS}\\)'.format(total),
                      [c['text'] for r in data['data'] for c in r['cells']])
        response = self.client.get(url, query_string=dict(filters='nope'))
        self.assertEqual(response.status_code, 400)
        # relative to a parent assembly
        data = self.client.get(
            f'/api/v1/versions/main/component/'
            f'{self.a1.original_id}/tabledata/contributions',
            query_string=dict(relativeto=str(self.a2.original_id))).get_json()
        labels = [r['cells'][0]['text'] for r in data['data']]
        self.assertIn('c2 label', labels)
        self.assertNotIn('c3', labels)

    def test_json(self):
        url = self.url('component.dashboard_json', object=self.a2)
        data = self.client.get(url).get_json()
        self.assertEqual(data['scalar'], 'v1')
        self.assertEqual(data['units'], 'dru')
        self.assertEqual((data['count'], data['ntotal']), (4, 4))
        self.assertEqual(data['filters'], {})
        self.assertEqual(data['breadcrumb'], [dict(key=[], label='a2')])
        self.assertEqual(set(data['charts']),
                         {'component', 'isotope', 'material', 'category'})
        rows = data['charts']['component']
        self.assertEqual(rows[1]['key'], [self.p_a1, self.p_c1])
        self.assertEqual(rows[1]['depth'], 1)
        self.assertAlmostEqual(rows[1]['size'], 4.)
        self.assertEqual([row['children'] for row in rows],
                         [True, False, False, False])
        self.assertAlmostEqual(rows[1]['value']['value'], 4.)
        self.assertFalse(data['total']['is_limit'])
        self.assertGreater(data['total']['upper_limit'],
                           data['total']['value'])
        isotopes = {row['key']: row for row in data['charts']['isotope']}
        self.assertTrue(isotopes['K40']['value']['is_limit'])
        # nothing is rated yet
        self.assertEqual(rows[1]['confidence'], dict(mean=None, unrated=1.))
        c1 = Component.select_version('main').get(name='c1')
        c1.confidence_rating = 4
        c1.save()
        data2 = self.client.get(url).get_json()
        self.assertEqual(data2['charts']['component'][1]['confidence'],
                         dict(mean=4., unrated=0.))
        # totals are also formatted, like the contributions table
        total = self.total(self.a2).to('dru').m
        self.assertEqual(data['total']['text'], '{:S}'.format(total))
        self.assertEqual(data['total']['latex'], '{:LS}'.format(total))
        self.assertEqual(data['unfiltered']['text'], data['total']['text'])
        data = self.client.get(url, query_string=dict(
            filters='{"isotope": [{"key": "K40"}]}')).get_json()
        self.assertTrue(data['total']['is_limit'])
        self.assertTrue(data['total']['text'].startswith('<'))

        filters = ('{"root": ["%s"], "material": [{"key": "copper"}]}'
                   % self.p_a1)
        data = self.client.get(url, query_string=dict(
            filters=filters, unit='mdru')).get_json()
        self.assertEqual(data['count'], 2)
        self.assertEqual(data['units'], 'mdru')
        self.assertGreater(data['unfiltered']['upper_limit'],
                           data['total']['upper_limit'])
        self.assertEqual(data['filters']['material'],
                         [dict(key='copper', exclude=False)])
        self.assertEqual([c['label'] for c in data['breadcrumb']],
                         ['a2', 'a1'])
        self.assertEqual([row['selected'] for row in
                          data['charts']['material']], [True, False])

        for query in (dict(scalar='nope'), dict(unit='kg'),
                      dict(filters='nope'), dict(filters='{"root": ["x"]}')):
            with self.subTest(query=query):
                response = self.client.get(url, query_string=query)
                self.assertEqual(response.status_code, 400)
                self.assertIn('message', response.get_json()['error'])
        # relative to a parent assembly
        data = self.client.get(self.url(
            'component.dashboard_json', object=self.a1,
            relativeto=self.a2)).get_json()
        self.assertEqual([row['label'] for row in data['charts']['component']],
                         ['c1', 'c2 label'])
