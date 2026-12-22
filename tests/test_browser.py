""" Plots in a real (headless) browser.

Needs the optional dev tools `pip install playwright` and
`playwright install chromium`; the tests are skipped without them. If
Chromium's system libraries are installed somewhere unusual, point
BGEXPLORER_BROWSER_LIBS at them (it is added to the browser's
LD_LIBRARY_PATH).
"""
import csv
import io
import json
import os
import re
import threading
import unittest
from unittest import mock
from urllib.parse import urlencode
import numpy as np
from werkzeug.serving import make_server
from bgexplorer.application.plotting import ONE_SIGMA_CL
from bgexplorer.models.asymmetric import AsymmetricUncertainty
from bgexplorer.models.budget import bom
from bgexplorer.models.common import units
from bgexplorer.models.component import Component, Assembly, Placement
from bgexplorer.models.cosmogenic import (ActivatedMaterial, CosmogenicIsotope,
                                          CosmogenicActivation)
from bgexplorer.models.emissionspec import EmissionSpec, EmissionSource
from bgexplorer.models.histogram import Histogram
from bgexplorer.models.hiteff import HitEfficiency
from bgexplorer.models.users import User, Role
from bgexplorer.versioning import control as vc
from tests.dbutil import reset_collections
from tests.test_app_components import AppTestCase
from tests.test_radiopurity import fixture
from tests.test_requirements import RequirementsCase

try:
    from playwright.sync_api import sync_playwright, Error as PlaywrightError
except ImportError:
    sync_playwright = None


def spectrum(counts):
    counts = np.asarray(counts, dtype=float)
    return Histogram(AsymmetricUncertainty.fromcounts(counts)
                     * units('dru/mBq'),
                     np.arange(len(counts) + 1.) * units.keV)


# what plotly actually draws, which can overflow its div
SPECTRUM_SVG = '#spectrumplot .main-svg >> nth=0'


def brightness(colour):
    """ 0 to 255, of a computed `rgb(...)` colour """
    return sum(map(int, re.findall(r'\d+', colour)[:3])) / 3


class BrowserTestCase(AppTestCase):
    """ Serves the app on a local port and opens pages in Chromium """
    @classmethod
    def setUpClass(cls):
        if sync_playwright is None:
            raise unittest.SkipTest("playwright is not installed")
        super().setUpClass()
        env = dict(os.environ)
        if libs := os.environ.get('BGEXPLORER_BROWSER_LIBS'):
            env['LD_LIBRARY_PATH'] = ':'.join(
                filter(None, [libs, env.get('LD_LIBRARY_PATH')]))
        cls.playwright = sync_playwright().start()
        try:
            cls.browser = cls.playwright.chromium.launch(env=env)
        except PlaywrightError as e:
            cls.playwright.stop()
            # tearDownClass isn't called when setUpClass raises
            super().tearDownClass()
            raise unittest.SkipTest(f"Can't launch chromium: {e}")
        cls.server = make_server('127.0.0.1', 0, cls.app, threaded=True)
        cls.base = f'http://127.0.0.1:{cls.server.server_port}'
        cls.thread = threading.Thread(target=cls.server.serve_forever,
                                      daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.browser.close()
        cls.playwright.stop()
        super().tearDownClass()

    def open(self, url, dark=False):
        """ Open `url` in a new page, failing the test on any JS error. With
        `dark`, the dark mode is saved first, as the profile page's button does
        """
        page = self.browser.new_page(viewport=dict(width=1400, height=900))
        self.errors = []
        page.on('pageerror', lambda e: self.errors.append(str(e)))
        page.on('console', lambda m: m.type == 'error'
                and self.errors.append(f'{m.text} {m.location}'))
        self.addCleanup(page.close)
        self.addCleanup(lambda: self.assertEqual(self.errors, []))
        if dark:
            page.add_init_script("localStorage.setItem('bgx-theme', 'dark')")
        page.goto(self.base + url)
        return page

    def wait_plot(self, page, selector):
        page.locator(selector).scroll_into_view_if_needed()
        page.wait_for_selector(f'{selector} .js-plotly-plot', timeout=10000)
        page.wait_for_timeout(200)


class TestPlotsInBrowser(BrowserTestCase):
    def setUp(self):
        super().setUp()
        vc.create_version('main')
        self.hiteff = HitEfficiency(
            source='Th232', location='c1',
            scalars=dict(v1='0.1 +- 0.01 dru/mBq'),
            spectra=dict(s1=spectrum([1, 2, 0, 4, 5, 0]),
                         s2=spectrum([3, 3, 2, 1, 0, 0]))).save()
        HitEfficiency(source='K40', location='c2',
                      scalars=dict(v1='0.3 +- 0.03 dru/mBq')).save()
        e1 = EmissionSpec(name='e1', sources=[
            EmissionSource(name='Th232', rate='10 +- 1 mBq/kg'),
            EmissionSource(name='K40', rate='<25 mBq/kg')]).save()
        self.c1 = Component(name='c1', mass='2 kg', location='c1',
                            material='copper', specs=[e1]).save()
        self.c2 = Component(name='c2', mass='1 kg', location='c2',
                            material='steel', specs=[e1]).save()
        self.a1 = Assembly(name='a1', children=[
            Placement(component=self.c1, weight=2),
            Placement(component=self.c2)]).save()

    def check_below(self, page, above, below):
        """ `below` is visible and entirely under `above` """
        top = page.locator(above).bounding_box()
        bottom = page.locator(below)
        self.assertTrue(bottom.is_visible(), f"{below} is hidden")
        box = bottom.bounding_box()
        self.assertGreaterEqual(box['y'], top['y'] + top['height'] - 1,
                                f"{below} overlaps {above}")

    def check_contains(self, page, outer, inner):
        """ `inner` is drawn within `outer`'s box, i.e. in the page flow """
        box = page.locator(outer).bounding_box()
        drawn = page.locator(inner).bounding_box()
        self.assertLessEqual(drawn['y'] + drawn['height'],
                             box['y'] + box['height'] + 1,
                             f"{inner} overflows {outer}")

    def switch_spectra(self, page):
        """ Change the selection and scales, checking the layout each time """
        options = page.locator('#spectrumplot select option')
        # a plain click selects only s2, a ctrl-click adds s1
        for step, modifiers in ((1, []), (0, ['Control'])):
            options.nth(step).click(modifiers=modifiers)
            page.wait_for_timeout(200)
            yield step
        for toggle in ('#spectrumplot_logx', '#spectrumplot_logy'):
            page.locator(toggle).click()
            page.wait_for_timeout(200)
            yield toggle

    def test_hiteff_spectra_layout(self):
        page = self.open(self.url('hitefficiency.view', object=self.hiteff))
        self.wait_plot(page, '#spectrumplot')
        self.check_below(page, SPECTRUM_SVG, '#otherversions')
        for step in self.switch_spectra(page):
            with self.subTest(step=step):
                self.check_contains(page, '#spectrumplot', SPECTRUM_SVG)
                self.check_below(page, SPECTRUM_SVG, '#otherversions')

    def wait_spectrum(self, page):
        page.wait_for_function("""() => {
            const div = document.getElementById('spectrumplot');
            return div.plot && !div.classList.contains('loading')
                && (div.plot._fullLayout || div.plot.textContent);}""",
            timeout=10000)
        page.wait_for_timeout(200)

    def spectrum_names(self, page):
        """ The names of the curves in the spectrum's legend """
        return page.evaluate("""() => document.getElementById('spectrumplot')
            .plot.data.filter(t => t.showlegend !== false).map(t => t.name)""")

    def test_component_spectra_layout(self):
        page = self.open(self.url('component.results', object=self.a1))
        self.wait_plot(page, '#spectrumplot')
        self.wait_spectrum(page)
        self.assertEqual(self.spectrum_names(page), ['Total'])
        steps = [('#spectrumplot_spectrum', 's2'),
                 ('#spectrumplot_groupby', 'isotope'),
                 ('#spectrumplot_logx', None), ('#spectrumplot_logy', None)]
        for selector, value in steps:
            with self.subTest(step=selector):
                if value is None:
                    page.locator(selector).click()
                else:
                    page.select_option(selector, value)
                self.wait_spectrum(page)
                self.check_contains(page, '#spectrumplot', SPECTRUM_SVG)
        # only c1's Th232 has spectra
        self.assertEqual(self.spectrum_names(page), ['Total', 'Th232'])

    def test_spectrum_filters(self):
        a2 = Assembly(name='a2', children=[Placement(component=self.a1)]).save()
        page = self.open_dashboard(self.url('component.results', object=a2))
        page.select_option('#spectrumplot_groupby', 'material')
        self.wait_spectrum(page)
        self.assertEqual(self.spectrum_names(page), ['Total', 'copper'])
        # the spectrum follows the dashboard's filters
        self.click_row(page, 'material', 'copper')
        self.wait_spectrum(page)
        self.assertEqual(self.spectrum_names(page),
                         ['Filtered total', 'copper'])
        # c2's steel has no spectra
        self.click_row(page, 'material', 'steel')
        self.wait_spectrum(page)
        self.assertIn('Nothing passing the filters',
                      page.locator('#spectrumplot').inner_text())
        self.click_row(page, 'material', 'steel')
        self.wait_spectrum(page)
        self.assertEqual(self.spectrum_names(page), ['Total', 'copper'])

    def ranges(self, page):
        """ The x range of each budget panel, None for ones without a plot """
        return page.evaluate("""() => document.getElementById('budgetplot')
            .panels.map(p => p._fullLayout ? p._fullLayout.xaxis.range : null)""")

    def test_budget_shared_axis(self):
        page = self.open(self.url('component.results', object=self.a1))
        page.locator('#budgetplot').scroll_into_view_if_needed()
        page.wait_for_function("""() => {
            const div = document.getElementById('budgetplot');
            return div.panels && div.panels.every(p => p._fullLayout);}""",
            timeout=10000)
        full = self.ranges(page)
        self.assertEqual(len(full), 4)
        for r in full[1:]:
            self.assertEqual(r, full[0])
        # covers every row: 2 kg x 2 x 10 mBq/kg x 0.1 dru/mBq = 4 +- 0.6 dru
        # from c1's Th232, and c2's K40 limit, 1 kg x 25 mBq/kg x 0.3 dru/mBq
        low, high = full[0]
        self.assertLess(low, np.log10(3.4))
        self.assertGreater(high, np.log10(7.5))

        # hiding rows keeps the range
        page.fill('#budgetplot_threshold', '50')
        page.dispatch_event('#budgetplot_threshold', 'change')
        page.wait_for_timeout(500)
        rows = page.evaluate("""() => document.getElementById('budgetplot')
            .panels.map(p => p._fullLayout ? p.data[p.data.length-1].y.length : 0)""")
        self.assertLess(min(rows), 2)
        for r in self.ranges(page):
            if r is not None:
                self.assertEqual(r, full[0])

        # zooming one panel zooms the others
        page.evaluate("""() => Plotly.relayout(
            document.getElementById('budgetplot').panels[0],
            {'xaxis.range[0]': 0, 'xaxis.range[1]': 0.5})""")
        page.wait_for_timeout(500)
        for r in self.ranges(page):
            if r is not None:
                self.assertEqual(r, [0, 0.5])

    def open_dashboard(self, url, **kwargs):
        page = self.open(url, **kwargs)
        page.locator('#budgetplot').scroll_into_view_if_needed()
        self.wait_dashboard(page)
        return page

    def wait_dashboard(self, page):
        page.wait_for_function("""() => {
            const div = document.getElementById('budgetplot');
            return div.panels && !div.classList.contains('loading')
                && div.panels.every(p => p._fullLayout || p.textContent);}""",
            timeout=10000)

    def wait_labels(self, page, selector, dark):
        """ The first axis label at `selector` is light (dark mode) or dark """
        page.wait_for_function("""([selector, dark]) => {
            const text = document.querySelector(selector);
            if(!text)
                return false;
            const rgb = getComputedStyle(text).fill.match(/\\d+/g).slice(0, 3);
            const brightness = rgb.reduce((a, b) => +a + +b, 0) / 3;
            return dark ? brightness > 150 : brightness < 100;}""",
            arg=[selector, dark], timeout=10000)

    def panel_js(self, groupby):
        return (f"document.querySelector("
                f"'#budgetplot .bgplot[data-groupby=\"{groupby}\"]')")

    def rows(self, page, groupby):
        """ The labels shown in a panel """
        return page.evaluate(f"""() => {self.panel_js(groupby)}
            ._fullLayout.yaxis.categoryarray.map(
                label => label.replace(/\\u200b/g, ''))""")

    def values(self, page, groupby):
        """ The labels of the rows with something drawn, in order """
        shown = page.evaluate(f"""() => {self.panel_js(groupby)}
            .data.map(t => t.y).flat()""")
        return [row for row in self.rows(page, groupby) if row in shown]

    def click_row(self, page, groupby, label, modifiers=(), wait=True,
                  toggle=False):
        """ Click a row's y axis label, or the show/hide marker before it """
        mark = 'toggle' if toggle else ''
        x, y = page.evaluate(f"""([label, mark]) => {{
            const p = {self.panel_js(groupby)};
            const i = p._fullLayout.yaxis.categoryarray.findIndex(
                l => l.replace(/\\u200b/g, '') === label);
            const tick = [...p.querySelectorAll('.ytick')].find(
                t => t.__data__.x === i);
            if(!tick)
                throw new Error('no row ' + label);
            let target = tick.querySelector('text');
            if(mark)
                target = [...tick.querySelectorAll('tspan')].find(
                    t => t.dataset[mark]);
            const box = target.getBoundingClientRect();
            return [box.left + box.width / 2, box.top + box.height / 2];}}""",
            [label, mark])
        for key in modifiers:
            page.keyboard.down(key)
        page.mouse.move(x, y)
        page.mouse.click(x, y)
        if wait:
            for key in modifiers:
                page.keyboard.up(key)
            page.wait_for_timeout(100)
            self.wait_dashboard(page)

    def assertDrawn(self, page):
        """ Once any animation settles, every panel draws exactly its
        data: one marker and error bar per point, in its row, and no
        leftovers
        """
        page.wait_for_function("""() => document.getElementById('budgetplot')
            .panels.every(p => !p._fullLayout || [...p.querySelectorAll(
                '.scatterlayer .trace')].every(g => {
                const trace = p.data[g.__data__[0].trace.index];
                const n = trace.x.length, ya = p._fullLayout.yaxis;
                const points = [...g.querySelectorAll('.point')];
                return points.length === n
                    && g.querySelectorAll('.errorbar path.xerror').length === n
                    && points.every(pt => Math.abs(
                        +pt.getAttribute('transform').split(',')[1].replace(')', '')
                        - ya.l2p(p._rowids.indexOf(trace.y[pt.__data__.i]))) < 2);
            }))""", timeout=3000)

    def table_rows(self, page):
        """ The component column of the contributions table, once it has
        caught up with the filters
        """
        page.wait_for_function("""() => !document.getElementById('resultstable')
            .classList.contains('loading')""", timeout=5000)
        return page.locator('#resultstable tbody td:first-child').all_inner_texts()

    def yranges(self, page):
        return page.evaluate("""() => document.getElementById('budgetplot')
            .panels.map(p => p._fullLayout.yaxis.range)""")

    def info(self, page):
        return page.locator('#budgetplot .dashboard-info').inner_text()

    def test_dashboard_filters(self):
        a2 = Assembly(name='a2', children=[Placement(component=self.a1)]).save()
        url = self.url('component.results', object=a2)
        page = self.open_dashboard(url)
        self.assertIn('2 of 2 source terms', self.info(page))
        yranges = self.yranges(page)
        self.assertEqual(self.rows(page, 'component'), ['a1', 'c2', 'c1'])
        self.assertEqual(self.rows(page, 'material'), ['steel', 'copper'])
        self.assertEqual(self.table_rows(page), ['a2', 'a1', 'c1', 'c2'])
        table = page.locator('#resultstable')
        self.assertNotIn('budget filters', table.inner_text())

        self.assertIn('Total:', self.info(page))
        self.assertNotIn('Unfiltered', self.info(page))

        # clicking inside a plot doesn't filter
        box = page.evaluate(f"""() => {{
            const p = {self.panel_js('material')}, fl = p._fullLayout;
            const box = p.getBoundingClientRect();
            return [box.left + fl._size.l + fl._size.w / 2,
                    box.top + fl._size.t + fl.yaxis.l2p(1)];}}""")
        page.mouse.click(*box)
        page.wait_for_timeout(200)
        self.assertIn('2 of 2 source terms', self.info(page))

        # keep only copper: the other panels only show c1's Th232
        self.click_row(page, 'material', 'copper')
        self.assertIn('1 of 2 source terms', self.info(page))
        self.assertIn('copper', self.info(page))
        self.assertIn('Filtered total:', self.info(page))
        self.assertIn('Unfiltered total:', self.info(page))
        self.assertEqual(self.values(page, 'isotope'), ['Th232'])
        # the rows don't move, though K40's is now empty
        self.assertDrawn(page)
        self.assertEqual(self.yranges(page), yranges)
        # with the same rows
        self.assertEqual(self.rows(page, 'isotope'), ['K40', 'Th232'])
        # but its own panel still shows both, with copper shaded
        self.assertEqual(self.rows(page, 'material'), ['steel', 'copper'])
        shapes = page.evaluate(
            f"() => {self.panel_js('material')}.layout.shapes.length")
        self.assertEqual(shapes, 1)
        self.assertIn('copper', page.evaluate('() => location.hash'))
        # the table follows
        self.table_rows(page)
        self.assertIn('Only the 1 of 2 source terms', table.inner_text())

        # ctrl-click removes copper instead
        self.click_row(page, 'material', 'copper', ['Control'])
        self.assertIn('not copper', self.info(page))
        self.assertEqual(self.values(page, 'isotope'), ['K40'])
        self.assertDrawn(page)

        page.locator('#budgetplot .dashboard-reset').click()
        self.wait_dashboard(page)
        self.assertIn('2 of 2 source terms', self.info(page))
        self.assertDrawn(page)
        self.table_rows(page)
        self.assertNotIn('budget filters', table.inner_text())
        self.assertEqual(self.rows(page, 'isotope'), ['K40', 'Th232'])

        # shift-clicks are applied together when shift is released
        self.click_row(page, 'isotope', 'Th232', ['Shift'], wait=False)
        self.click_row(page, 'isotope', 'K40', wait=False)
        self.assertIn('Release shift', self.info(page))
        page.keyboard.up('Shift')
        self.wait_dashboard(page)
        self.assertNotIn('Release shift', self.info(page))
        self.assertIn('2 of 2 source terms', self.info(page))
        self.assertIn('K40', self.info(page))
        self.assertIn('Th232', self.info(page))
        page.locator('#budgetplot .dashboard-reset').click()
        self.wait_dashboard(page)

        # there is no drill down: no marker before a1, and selecting it
        # leaves the rows as they are, with no button or breadcrumb
        self.assertEqual(page.evaluate(f"""() => [...{self.panel_js('component')}
            .querySelectorAll('.ytick tspan title')].length"""), 0)
        self.click_row(page, 'component', 'a1')
        self.assertEqual(self.rows(page, 'component'), ['a1', 'c2', 'c1'])
        self.assertEqual(page.locator(
            '#budgetplot .dashboard-drilldown, #budgetplot .breadcrumb').count(), 0)
        page.locator('#budgetplot .dashboard-reset').click()
        self.wait_dashboard(page)

        # an old link that drilled into a1 is shown from the top
        root = {'root': [str(a2.children[0].id)]}
        page = self.open_dashboard(url + '#' + urlencode({'filters': json.dumps(root)}))
        self.assertEqual(self.rows(page, 'component'), ['a1', 'c2', 'c1'])
        self.assertEqual(self.table_rows(page), ['a2', 'a1', 'c1', 'c2'])

        # the filters are kept in the url
        self.click_row(page, 'material', 'steel')
        hash = page.evaluate('() => location.hash')
        page = self.open_dashboard(url + hash)
        self.assertIn('1 of 2 source terms', self.info(page))
        self.assertEqual(self.values(page, 'isotope'), ['K40'])

    def test_dashboard_component_levels(self):
        a2 = Assembly(name='a2', children=[Placement(component=self.a1)]).save()
        a3 = Assembly(name='a3', children=[Placement(component=a2)]).save()
        a4 = Assembly(name='a4', children=[Placement(component=a3)]).save()
        page = self.open_dashboard(self.url('component.results', object=a4))
        # two levels, and what is inside the second collapsed
        def shown():
            return self.rows(page, 'component')
        self.assertEqual(shown(), ['a3', 'a2'])
        self.click_row(page, 'component', 'a2', toggle=True)
        self.assertEqual(shown(), ['a3', 'a2', 'a1'])
        self.click_row(page, 'component', 'a1', toggle=True)
        self.assertEqual(shown(), ['a3', 'a2', 'a1', 'c2', 'c1'])
        # the state survives filtering, and closing a2 hides all inside it
        self.click_row(page, 'material', 'steel')
        self.assertEqual(shown(), ['a3', 'a2', 'a1', 'c2', 'c1'])
        self.click_row(page, 'component', 'a2', toggle=True)
        self.assertEqual(shown(), ['a3', 'a2'])
        self.assertDrawn(page)
        self.click_row(page, 'component', 'a2', toggle=True)
        self.assertEqual(shown(), ['a3', 'a2', 'a1', 'c2', 'c1'])

    def test_budget_confidence_colours(self):
        self.c1.confidence_rating = 5
        self.c1.save()
        page = self.open_dashboard(self.url('component.results', object=self.a1))

        # the drawn markers, by row: fill colour, and the hover text
        def drawn():
            return page.evaluate(f"""() => {{
                const p = {self.panel_js('component')};
                const out = {{}};
                for(const g of p.querySelectorAll('.scatterlayer .trace'))
                    for(const pt of g.querySelectorAll('.point')) {{
                        const trace = p.data[g.__data__[0].trace.index];
                        const path = pt.matches('path') ? pt : pt.querySelector('path');
                        out[trace.y[pt.__data__.i]] = [path.style.fill,
                            trace.customdata[pt.__data__.i].slice(-1)[0]];
                    }}
                return out;}}""")

        def rgb(colour):
            return 'rgb(%d, %d, %d)' % tuple(
                int(colour[i:i+2], 16) for i in (1, 3, 5))

        points = drawn()
        self.assertEqual(points['c1'][0], rgb('#b675e0'))
        self.assertIn('5.0', points['c1'][1])
        self.assertEqual(points['c2'][0], rgb('#495057'))
        self.assertIn('not rated', points['c2'][1])

        key = page.locator('#budgetplot .dashboard-key')
        self.assertTrue(key.is_visible())
        self.assertIn('unrated', key.inner_text())

        # the colours survive filtering
        self.click_row(page, 'material', 'copper')
        self.assertDrawn(page)
        self.assertEqual(drawn()['c1'][0], rgb('#b675e0'))

    def test_dark_mode_plots(self):
        """ in the dark mode the plots are drawn in the page's colours, with
        the colours that would vanish on it replaced """
        page = self.open_dashboard(self.url('component.results', object=self.a1),
                                   dark=True)
        self.wait_plot(page, '#spectrumplot')
        for selector in ['#budgetplot .ytick text', '#spectrumplot .xtick text']:
            self.wait_labels(page, selector, True)
        self.assertDrawn(page)
        # the unrated markers' swatch in the key, and the spectrum's total line
        self.assertEqual(
            page.locator('#budgetplot .dashboard-key .rounded-circle').last
            .evaluate('e => getComputedStyle(e).backgroundColor'),
            'rgb(173, 181, 189)')
        self.assertEqual(page.evaluate(
            "() => document.querySelector('#spectrumplot .js-plotly-plot')"
            ".data.find(t => t.name === 'Total').line.color"), '#f8f9fa')

    def test_dark_mode_spectra(self):
        page = self.open(self.url('hitefficiency.view', object=self.hiteff),
                         dark=True)
        self.wait_plot(page, '#spectrumplot')
        self.wait_labels(page, '#spectrumplot .xtick text', True)

    def test_limit_bins(self):
        page = self.open(self.url('hitefficiency.view', object=self.hiteff))
        self.wait_plot(page, '#spectrumplot')
        traces = page.evaluate("""() => document.querySelector(
            '#spectrumplot .js-plotly-plot').data.map(t => ({
                name: t.name, x: t.x, y: t.y, fill: t.fill, mode: t.mode}))""")
        # s1 = [1, 2, 0, 4, 5, 0]: bins 2 and 5 are limits, only shaded
        self.assertFalse([t for t in traces if 'markers' in t['mode']])
        (line,) = [t for t in traces if t['name'] == 's1']
        # each measured bin is a full step, broken at the limits
        self.assertEqual(line['x'], [0, 1, 1, 2, None, 3, 4, 4, 5, None])
        self.assertEqual(line['y'][:4], [1, 1, 2, 2])
        # the band runs over every bin, up to the limits' 1 sigma limit
        (band,) = [t for t in traces if t['fill'] == 'toself']
        n = len(band['x']) // 2
        self.assertEqual(band['x'][:n], [0, 1, 1, 2, 2, 3, 3, 4, 4, 5, 5, 6])
        hist = self.hiteff.spectra['s1'].hist.m
        self.assertAlmostEqual(band['y'][4], hist[2].ppf(ONE_SIGMA_CL))
        self.assertGreater(band['y'][4], 0)
        self.assertLess(band['y'][4], hist[2].ppf(0.9))


class TestTablesInBrowser(BrowserTestCase):
    """ The tables rendered from the table data endpoints """
    def setUp(self):
        super().setUp()
        vc.create_version('main')
        HitEfficiency(source='Th232', location='c1',
                      scalars=dict(v1='0.1 +- 0.01 dru/mBq')).save()
        HitEfficiency(source='K40', location='c2',
                      scalars=dict(v1='0.3 +- 0.03 dru/mBq')).save()
        self.e1 = EmissionSpec(name='e1', sources=[
            EmissionSource(name='Th232', rate='10 +- 1 mBq/kg'),
            EmissionSource(name='K40', rate='<25 mBq/kg')]).save()
        self.c1 = Component(name='c1', mass='2 kg', location='c1',
                            material='copper', specs=[self.e1]).save()
        self.c2 = Component(name='c2', mass='1 kg', location='c2',
                            material='steel', specs=[self.e1]).save()
        self.a1 = Assembly(name='a1', children=[
            Placement(component=self.c1, weight=2),
            Placement(component=self.c2)]).save()

    def loaded(self, page, selector):
        page.wait_for_function(
            """(selector) => !document.querySelector(selector)
                .classList.contains('loading')""", arg=selector, timeout=5000)

    def test_results_table(self):
        page = self.open(self.url('component.results', object=self.a1))
        self.loaded(page, '#resultstable')
        self.assertEqual(page.locator(
            '#resultstable tbody td:first-child').all_inner_texts(),
            ['a1', 'c1', 'c2'])
        self.assertEqual(page.locator(
            '#resultstable tr.component.depth1').count(), 2)
        # typeset by MathJax or plain, but never empty
        self.assertTrue(page.locator(
            '#resultstable tbody tr:first-child td:nth-child(2)'
            ).inner_text().strip())

    def shown(self, page):
        return page.locator('#resultstable tbody tr:visible td:first-child'
                            ).all_inner_texts()

    def test_results_table_levels(self):
        a2 = Assembly(name='a2', children=[Placement(component=self.a1)]).save()
        a3 = Assembly(name='a3', children=[Placement(component=a2)]).save()
        a4 = Assembly(name='a4', children=[Placement(component=a3)]).save()
        page = self.open(self.url('component.results', object=a4))
        self.loaded(page, '#resultstable')
        # every level is in the table; below the second, collapsed
        self.assertEqual(page.locator('#resultstable tbody tr').count(), 6)
        self.assertEqual(self.shown(page), ['a4', 'a3', 'a2'])
        # a row with rows below it has a toggle, the top and the leaves do not
        self.assertEqual(page.locator('#resultstable .results-toggle').count(), 3)
        a2_toggle = page.locator(
            '#resultstable tr[data-depth="2"] .results-toggle')
        self.assertEqual(a2_toggle.get_attribute('aria-expanded'), 'false')
        a2_toggle.click()
        self.assertEqual(a2_toggle.get_attribute('aria-expanded'), 'true')
        self.assertEqual(self.shown(page), ['a4', 'a3', 'a2', 'a1'])
        # c1 and c2 wait for a1 to open; closing a2 hides a1, and keeps a1's state
        page.locator('#resultstable tr[data-depth="3"] .results-toggle').click()
        self.assertEqual(self.shown(page), ['a4', 'a3', 'a2', 'a1', 'c1', 'c2'])
        a2_toggle.click()
        self.assertEqual(self.shown(page), ['a4', 'a3', 'a2'])
        a2_toggle.click()
        self.assertEqual(self.shown(page), ['a4', 'a3', 'a2', 'a1', 'c1', 'c2'])
        page.get_by_role('button', name='Collapse all').click()
        self.assertEqual(self.shown(page), ['a4', 'a3'])
        page.get_by_role('button', name='Expand all').click()
        self.assertEqual(self.shown(page), ['a4', 'a3', 'a2', 'a1', 'c1', 'c2'])

    def export(self, page, kind):
        with page.expect_download() as download:
            page.get_by_role('button', name='Export ' + kind).click()
        with open(download.value.path(), 'rb') as f:
            return f.read()

    def test_results_table_export(self):
        """ both exports have every level, with the outline of the bill of
        materials, depth and path, and the raw numbers; the CSV writes text
        that looks like a formula as text """
        a2 = Assembly(name='=1+1', children=[Placement(component=self.a1)]).save()
        a3 = Assembly(name='a3', children=[
            Placement(component=a2), Placement(component=self.a1)]).save()
        a4 = Assembly(name='a4', children=[Placement(component=a3)]).save()
        page = self.open(self.url('component.results', object=a4))
        self.loaded(page, '#resultstable')
        self.assertEqual(self.shown(page), ['a4', 'a3', '=1+1', 'a1'])
        raw = self.export(page, 'CSV')
        self.assertTrue(raw.startswith(b'\xef\xbb\xbf'))
        self.assertNotIn(b'\\(', raw)
        head, *rows = csv.reader(io.StringIO(raw.decode('utf-8-sig')))
        self.assertEqual(head[:4], ['outline', 'depth', 'path', 'component'])
        self.assertIn('[', head[4])
        # the outline of the bill of materials: the number among its siblings
        self.assertEqual([row[0] for row in rows], [
            '', '1', '1.1', '1.1.1', '1.1.1.1', '1.1.1.2', '1.2', '1.2.1',
            '1.2.2'])
        self.assertEqual(
            [(r.outline, '.'.join(r.key.placement_ids)) for r in bom(a4).rows],
            [(row[0], row[2]) for row in rows])
        self.assertEqual([row[1] for row in rows], list('012344233'))
        self.assertEqual([row[3] for row in rows], [
            'a4', 'a3', "'=1+1", 'a1', 'c1', 'c2', 'a1', 'c1', 'c2'])
        self.assertEqual(rows[0][2], '')
        self.assertTrue(rows[4][2].startswith(rows[3][2] + '.'))
        for row in rows:
            float(row[4])
        # the uncertainties follow the values: a lower and an upper one each
        n = (len(head) - 4) // 3
        # ... with the unit last, like the value's heading
        base, _, unit = head[4].rpartition(' [')
        self.assertEqual(head[4 + n:6 + n],
                         [f'{base} lower uncertainty [{unit}',
                          f'{base} upper uncertainty [{unit}'])
        # c2 only has a limit (K40 has no hit efficiency at c1, Th232 none at
        # c2): its uncertainties are empty, the others' are numbers
        for row in rows:
            if row[3] == 'c2':
                self.assertEqual(row[4 + n:6 + n], ['', ''])
            else:
                self.assertGreaterEqual(float(row[4 + n]), 0)
                self.assertGreater(float(row[5 + n]), 0)
        # the same with every row hidden but the top ones
        page.get_by_role('button', name='Collapse all').click()
        self.assertEqual(self.export(page, 'CSV'), raw)
        full = json.loads(self.export(page, 'JSON'))
        self.assertEqual(list(full), ['_export', 'rows'])
        self.assertEqual(full['_export']['version_tag'], 'main')
        self.assertEqual(full['_export']['object'],
                         {'id': str(a4.original_id), 'name': 'a4'})
        exported = full['rows']
        self.assertEqual([list(row) for row in exported], [head] * 9)
        self.assertEqual([row['outline'] for row in exported],
                         [row[0] for row in rows])
        self.assertEqual([row['component'] for row in exported], [
            'a4', 'a3', '=1+1', 'a1', 'c1', 'c2', 'a1', 'c1', 'c2'])
        self.assertEqual([row['depth'] for row in exported],
                         [0, 1, 2, 3, 4, 4, 2, 3, 3])
        self.assertEqual([row[head[4]] for row in exported],
                         [float(row[4]) for row in rows])
        self.assertEqual([row[head[5 + n]] for row in exported],
                         [float(row[5 + n]) if row[5 + n] else None
                          for row in rows])
        # a zero is a number: data-order is left out of its cell, the export
        # is not. After an error there is nothing to export.
        page.evaluate("""() => bgtables.showContributions(
            document.getElementById('resultstable'),
            {data: [{id: null, class: 'component depth0',
                     cells: [{text: 'z', sort: 'z'}, {text: '', sort: 0}]}]})""")
        zero = json.loads(self.export(page, 'JSON'))['rows']
        self.assertEqual(zero[0]['component'], 'z')
        self.assertEqual(zero[0][head[4]], 0)
        # a cell without uncertainties (a limit) leaves them empty, in both
        self.assertEqual([zero[0][head[4 + n]], zero[0][head[5 + n]]],
                         [None, None])
        (zero_csv,) = list(csv.reader(io.StringIO(
            self.export(page, 'CSV').decode('utf-8-sig'))))[1:]
        self.assertEqual(zero_csv[4 + n:6 + n], ['', ''])
        page.evaluate("""() => {
            window.downloads = 0;
            HTMLAnchorElement.prototype.click = () => window.downloads++;
        }""")
        page.get_by_role('button', name='Export CSV').click()
        self.assertEqual(page.evaluate('window.downloads'), 1)
        page.evaluate("""() => bgtables.contributionsError(
            document.getElementById('resultstable'), 'failed')""")
        page.get_by_role('button', name='Export CSV').click()
        page.get_by_role('button', name='Export JSON').click()
        self.assertEqual(page.evaluate('window.downloads'), 1)

    def test_results_export_name(self):
        """ the name goes into the page as an attribute and comes back intact """
        name = '''a'"<b>&amp;'''
        a = Assembly(name=name, children=[Placement(component=self.a1)]).save()
        page = self.open(self.url('component.results', object=a))
        self.loaded(page, '#resultstable')
        meta = json.loads(self.export(page, 'JSON'))['_export']
        self.assertEqual(meta['object']['name'], name)

    def test_bom(self):
        self.c1.description = '<script>window.injected = 1</script>'
        self.c1.save()
        page = self.open(self.url('component.billofmaterials',
                                  objid=str(self.a1.original_id)))
        page.wait_for_selector('#bom tbody tr')
        self.assertEqual(page.locator('#bom tbody tr').count(), 3)
        self.assertEqual(page.locator('#bom tbody tr.bom-assembly').count(), 1)
        link = page.locator('#bom tbody a[href*="/component/"] >> nth=0')
        self.assertTrue(link.get_attribute('href'))
        self.assertEqual(page.locator('#bom script').count(), 0)
        self.assertIsNone(page.evaluate('window.injected'))

    def test_content_fills_width(self):
        """ no empty bands left and right of the page """
        page = self.open(self.url('component.overview'))
        page.wait_for_selector('#dtable tbody td:nth-child(2) a')
        self.assertEqual(page.locator('#content').bounding_box()['width'], 1400)

    def test_page_has_no_extra_scrollbar(self):
        """ a table page fits its box at any window width: no second vertical
        bar next to the table's own, neither inside the page nor on the
        window, the table is not cut off and the footer stays at the bottom
        (at half width the tabs and the nav bar wrap and take more room) """
        pages = [
            (self.url('component.overview'), '#dtable tbody td:nth-child(2) a'),
            (self.url('component.billofmaterials',
                      objid=str(self.a1.original_id)), '#bom tbody tr'),
            (self.url('component.sourceterms', object=self.a1),
             '#dtable tbody tr.sourceterm'),
        ]
        fit = """() => {
            const foot = pagefooter.getBoundingClientRect();
            const scroll = document.querySelector(
                '#pagecontent div.dataTables_scroll').getBoundingClientRect();
            const se = document.scrollingElement;
            return {content: content.scrollHeight - content.clientHeight,
                    window: se.scrollHeight - se.clientHeight,
                    window_wide: se.scrollWidth - se.clientWidth,
                    footer_off_bottom: Math.round(foot.bottom) - innerHeight,
                    table_under_footer: Math.max(0,
                        Math.round(scroll.bottom - foot.top))};
        }"""
        ok = dict(content=0, window=0, window_wide=0, footer_off_bottom=0,
                  table_under_footer=0)
        for url, rows in pages:
            page = self.open(url)
            page.wait_for_selector(rows)
            with self.subTest(url=url, size='1400x900'):
                self.assertEqual(page.evaluate(fit), ok)
            # half a scaled screen: the nav bar and the tabs wrap. First
            # narrowed while the page is open, then loaded that narrow
            page.set_viewport_size(dict(width=768, height=700))
            page.wait_for_timeout(300)
            with self.subTest(url=url, size='768x700 resized'):
                self.assertEqual(page.evaluate(fit), ok)
            page.reload()
            page.wait_for_selector(rows)
            with self.subTest(url=url, size='768x700 loaded'):
                self.assertEqual(page.evaluate(fit), ok)

    def test_overview(self):
        """ the overview table is built from its headers and the data
        endpoint, with server text shown as text """
        self.c1.description = '<img src=x onerror="window.injected=1">'
        self.c1.save()
        page = self.open(self.url('component.overview'))
        page.wait_for_selector('#dtable tbody td:nth-child(2) a')
        names = page.locator('#dtable tbody td:nth-child(2) a'
                             ).all_inner_texts()
        self.assertIn('c1', names)
        self.assertEqual(page.locator('#dtable tbody img').count(), 0)
        self.assertIsNone(page.evaluate('window.injected'))
        # sorting by mass is by value, in kg
        # (DataTables keeps an invisible copy of the headings for sizing)
        page.locator('th:visible', has_text='Mass').first.click()
        # c2 (1 kg) comes first once the table is sorted
        page.wait_for_function(
            """() => { const link = document.querySelector(
                '#dtable tbody td:nth-child(2) a');
                return link && link.textContent === 'c2'; }""")
        masses = [units(text).to('kg').m for text in page.locator(
            '#dtable tbody td:nth-child(6)').all_inner_texts()]
        self.assertEqual(masses, sorted(masses))
        page.locator('#dtable_filter input').fill('img')
        # (the description is searchable as the text it is, not as markup)
        page.wait_for_function(
            "() => document.querySelectorAll('#dtable tbody tr').length === 1"
            " && document.querySelector('#dtable tbody td a')")
        page.locator('#dtable tbody td.select-checkbox').first.click()
        self.assertEqual(page.locator('#bulk-count').inner_text().strip(),
                         '1 selected')

    def test_dark_mode(self):
        """ in the dark mode the table headings, the page and the check box of
        a selected row are not the light colours they are otherwise """
        def shades(page):
            page.wait_for_selector('#dtable tbody td.select-checkbox')
            if not page.locator('tr.selected').count():
                page.locator('#dtable tbody td.select-checkbox').first.click()
            def shade(element, style):
                return brightness(element.evaluate(f'e => {style}'))
            return [
                shade(page.locator('th:visible', has_text='Mass').first,
                      'getComputedStyle(e).backgroundColor'),
                shade(page.locator('#content'),
                      'getComputedStyle(e).backgroundColor'),
                shade(page.locator('tr.selected td.select-checkbox').first,
                      "getComputedStyle(e, '::before').borderTopColor")]

        heading, content, box = shades(self.open(self.url('component.overview')))
        self.assertGreater(heading, 200)
        self.assertGreater(content, 200)
        self.assertLess(box, 100)
        page = self.open(self.url('component.overview'), dark=True)
        heading, content, box = shades(page)
        self.assertEqual(page.get_attribute('html', 'data-bs-theme'), 'dark')
        self.assertLess(heading, 100)
        self.assertLess(content, 100)
        self.assertGreater(box, 150)

    def select_first_row(self, page):
        page.wait_for_selector('#dtable tbody td.select-checkbox')
        page.locator('#dtable tbody td.select-checkbox').first.click()
        page.wait_for_function(
            "document.querySelector('#bulk-count').textContent.includes('1 selected')")

    def test_bulk_clone_runs_once(self):
        """ a double click on Clone makes one copy of each, and the page says so """
        page = self.open(self.url('component.overview'))
        self.select_first_row(page)
        posts = []
        page.on('request', lambda r: r.method == 'POST' and posts.append(r.url))
        page.locator('#bulk-clone').dblclick()
        page.wait_for_selector('.alert-success:has-text("Cloned 1 item")')
        self.assertEqual(len(posts), 1)
        self.assertEqual(Component.objects(name__endswith='(copy)').count()
                         + Assembly.objects(name__endswith='(copy)').count(), 1)
        # the message is shown once
        page.reload()
        page.wait_for_selector('#dtable tbody td.select-checkbox')
        self.assertEqual(page.locator('.alert-success').count(), 0)

    def test_bulk_network_failure(self):
        """ a request that does not get through is reported, and can be retried """
        page = self.open(self.url('component.overview'))
        self.select_first_row(page)
        page.route('**/bulk/clone', lambda route: route.abort())
        messages = []

        def answer(dialog):
            messages.append(dialog.message)
            dialog.accept()
        page.on('dialog', answer)
        page.locator('#bulk-clone').click()
        page.wait_for_function(
            "!document.querySelector('#bulk-clone').disabled")
        self.assertEqual(len(messages), 1)
        self.assertIn('The request failed', messages[0])
        self.assertEqual(Component.objects(name__endswith='(copy)').count(), 0)
        # the browser logs the failed request
        self.errors[:] = [e for e in self.errors if 'ERR_FAILED' not in e]

    def test_export_csv_has_one_header_row_of_the_columns(self):
        page = self.open(self.url('component.overview'))
        self.select_first_row(page)
        with page.expect_download() as download:
            page.locator('#bulk-export').click()
        with open(download.value.path(), encoding='utf-8') as f:
            lines = f.read().splitlines()
        self.assertEqual(len(lines), 2)
        header, row = (line.split('","') for line in lines)
        self.assertEqual(len(header), len(row))
        self.assertEqual(header[0], '"Name')

    def test_sourceterms(self):
        """ the source terms table pages, searches and sorts on the server """
        page = self.open(self.url('component.sourceterms', object=self.a1))
        rows = '#dtable tbody tr.sourceterm'
        page.wait_for_selector(rows)
        self.assertEqual(page.locator(rows).count(), 4)
        # the path is a breadcrumb, the assembly of the page is the active one
        self.assertEqual(page.locator(
            rows + ':first-child .breadcrumb-item').first.inner_text(), 'a1')
        self.assertEqual(page.locator(
            rows + ':first-child .breadcrumb-item.active').count(), 1)
        page.wait_for_selector('text=no match for K40 at c1')
        # the server searches and sorts
        page.fill('#dtable_filter input', 'K40')
        page.wait_for_function(
            "document.querySelectorAll('#dtable tbody tr.sourceterm').length"
            " === 2")
        page.fill('#dtable_filter input', '')
        page.wait_for_function(
            "document.querySelectorAll('#dtable tbody tr.sourceterm').length"
            " === 4")
        # (DataTables keeps an invisible copy of the headings for sizing)
        page.locator('th:visible', has_text='Source').first.click()
        page.wait_for_function(
            "document.querySelector('#dtable tbody tr.sourceterm "
            "td:nth-child(4)').textContent.startsWith('K40')")
        # selecting a row
        page.locator('#dtable tbody td.select-checkbox').first.click()
        self.assertEqual(page.locator('#bulk-count').inner_text().strip(),
                         '1 selected')

    def test_reference_picker_table(self):
        cu = ActivatedMaterial(name='Cu', material='copper').save()
        page = self.open(self.url('emissionspec.edit',
                                  type='cosmogenicactivation'))
        page.click('button.referenceSelector')
        link = '#selectReferenceModalBody tbody td a'
        page.wait_for_selector(link)
        self.assertEqual(page.locator(link).all_inner_texts(), ['Cu'])
        page.click(link)
        page.wait_for_selector('#selectReferenceModal', state='hidden')
        self.assertEqual(page.input_value('#material input'),
                         str(cu.original_id))

    def test_reference_picker_error(self):
        page = self.open(self.url('emissionspec.edit',
                                  type='cosmogenicactivation'))
        page.evaluate("document.querySelector('button.referenceSelector')"
                      ".dataset.url = '/api/v1/versions/main/nonsense/tabledata'")
        page.click('button.referenceSelector')
        page.wait_for_selector('#selectReferenceModalBody:has-text("Could not load")')
        # the console reports the failed request
        self.errors[:] = [e for e in self.errors if '(NOT FOUND)' not in e]


class TestCloneAndExportInBrowser(BrowserTestCase):
    """ Clone from version and Export JSON on an overview page """
    def setUp(self):
        super().setUp()
        vc.create_version('main')
        vc.create_version('b', 'main')
        # after the branch, so each is in its own version only
        for name in ('own', 'own2'):
            Component(name=name, mass='1 kg', version_tag='main').save()
        for name in ('x1', 'x2', 'x3'):
            Component(name=name, mass='1 kg', version_tag='b').save()

    def names(self, version):
        return sorted(c.name for c in Component.select_version(version))

    def test_clone_from_version(self):
        page = self.open(self.url('component.overview'))
        page.wait_for_selector('#dtable tbody td.select-checkbox')
        page.click('#clonefrom')
        # not the version of the page
        self.assertEqual(page.locator('[data-clone-from]').evaluate_all(
            "items => items.map(i => i.dataset.cloneFrom)"), ['b'])
        page.click('[data-clone-from="b"]')
        page.wait_for_selector('#selectReferenceModal.show')
        rows = '#selectReferenceModalBody tbody tr'
        page.wait_for_selector(rows + ' a')
        page.wait_for_timeout(500)
        self.assertEqual(page.locator(rows + ' a').all_inner_texts(),
                         ['x1', 'x2', 'x3'])
        # the header checkbox of the picker ticks the picker's rows only
        page.locator('#selectReferenceModal .dataTables_scrollHead '
                     '.select-all').check()
        self.assertIn('3 selected', page.inner_text('#selectReferenceSummary'))
        self.assertEqual(page.locator('#dtable tbody tr.selected').count(), 0)
        self.assertEqual(page.evaluate('bgtables.state.selected.size'), 0)
        page.locator(rows, has_text='x3').locator('td.select-checkbox').click()
        page.click('#selectReferenceAdd')
        page.wait_for_selector('.alert-success:has-text("Cloned 2 items from \'b\'")')
        self.assertEqual(self.names('main'), ['own', 'own2', 'x1', 'x2'])
        self.assertEqual(self.names('b'), ['x1', 'x2', 'x3'])
        # the copies are new items, which the table lists
        page.wait_for_selector('#dtable tbody td:nth-child(2) a')
        self.assertEqual(sorted(page.locator('#dtable tbody td:nth-child(2) a'
                                             ).all_inner_texts()),
                         ['own', 'own2', 'x1', 'x2'])

    def test_export_json(self):
        page = self.open(self.url('component.overview'))
        page.wait_for_selector('#dtable tbody td.select-checkbox')
        for row in range(2):
            page.locator('#dtable tbody td.select-checkbox').nth(row).click()
        with page.expect_download() as download:
            page.click('#bulk-export-json')
        self.assertEqual(download.value.suggested_filename, 'export.json')
        with open(download.value.path(), encoding='utf-8') as f:
            documents = json.load(f)
        self.assertEqual(sorted(d['name'] for d in documents), ['own', 'own2'])
        for d in documents:
            self.assertEqual(next(iter(d)), '_export')
            self.assertEqual(d['_export']['version_tag'], 'main')


class TestEmissionSpecEditor(BrowserTestCase):
    def setUp(self):
        super().setUp()
        vc.create_version('main')
        self.spec = EmissionSpec(name='e1', sources=[
            EmissionSource(name='U238', rate='10 +- 1 mBq/kg')]).save()

    def test_override_badge(self):
        """ editing a generated source marks it as an override """
        page = self.open(self.url('emissionspec.edit', object=self.spec))
        rows = page.locator('#sources tbody tr')
        self.assertEqual(rows.count(), 3)
        self.assertEqual(page.locator('.badge.generated').count(), 2)
        ra226 = rows.nth(2)
        self.assertIn('default (from U238)', ra226.inner_text())
        ra226.locator('input[name="sources.rate"]').fill('4 mBq/kg')
        self.assertEqual(ra226.locator('.badge').inner_text(), 'override')
        self.assertEqual(page.locator('.badge.generated').count(), 1)
        # a select counts as an edit too
        u235 = rows.nth(1)
        u235.locator('select[name="sources.category"]').select_option('radon')
        self.assertEqual(page.locator('.badge.generated').count(), 0)
        # adding a row works, and has no badge
        page.click('button[data-tableid="sources"]')
        self.assertEqual(rows.count(), 4)
        self.assertEqual(rows.nth(3).locator('.badge').count(), 0)


class TestReferencePicker(BrowserTestCase):
    def setUp(self):
        super().setUp()
        vc.create_version('main')
        self.cu = ActivatedMaterial(name='Cu', isotopes=[CosmogenicIsotope(
            isotope='Co60', activationrate='97 1/kg/day')]).save()
        self.spec = CosmogenicActivation(name='a1', material=self.cu).save()
        ActivatedMaterial(name='Fe', isotopes=[CosmogenicIsotope(
            isotope='Mn54', activationrate='30 1/kg/day')]).save()

    def material(self):
        return EmissionSpec.objects.get(name='a1').material

    def choose(self, page, picker, name):
        picker.locator('button.referenceSelector').click()
        # bootstrap ignores hide() until the modal has finished opening
        page.wait_for_function("document.getElementById("
                               "'selectReferenceModal').classList"
                               ".contains('show')")
        page.wait_for_timeout(500)
        page.locator(f'#selectReferenceModalBody a:text-is("{name}")').click()
        page.wait_for_selector('#selectReferenceModal', state='hidden')

    def test_choose_and_clear(self):
        url = self.url('emissionspec.edit', object=self.spec)
        page = self.open(url)
        picker = page.locator('#material')
        self.assertEqual(picker.locator('.referencename').inner_text(), 'Cu')
        self.choose(page, picker, 'Fe')
        self.assertEqual(picker.locator('.referencename').inner_text(), 'Fe')
        page.click('#mainform button[type=submit] >> nth=0')
        page.wait_for_url(self.base + self.url('emissionspec.view',
                                               object=self.spec))
        self.assertEqual(self.material().name, 'Fe')
        self.assertEqual([s.name for s in EmissionSpec.objects.get(
            name='a1').sources], ['Mn54'])

        # a material is required, so clearing it is an error
        page.goto(self.base + url)
        self.assertEqual(picker.locator('.referencename').inner_text(), 'Fe')
        picker.locator('button.referenceClear').click()
        self.assertEqual(picker.locator('.referencename').inner_text(),
                         'none')
        page.click('#mainform button[type=submit] >> nth=0')
        page.wait_for_selector('#toperror')
        self.assertEqual(self.material().name, 'Fe')
        # the form is shown again with a 400, which the console reports
        self.errors[:] = [e for e in self.errors if '(BAD REQUEST)' not in e]


class TestSpecEntryEditor(BrowserTestCase):
    def setUp(self):
        super().setUp()
        vc.create_version('main')
        self.becu = EmissionSpec(name='BeCu', sources=dict(
            U238='1 mBq/kg')).save()
        self.radon = EmissionSpec(name='radon', sources=dict(
            Pb210='1 mBq/kg')).save()
        HitEfficiency(source='Pb210', location='Package Outer Surface'
                      ).save()
        self.package = Component(name='package', mass='1 kg',
                                 location='Package', specs=[self.becu]
                                 ).save()

    def test_attach_with_settings(self):
        page = self.open(self.url('component.edit', object=self.package))
        page.click('#specsfieldset button:text-is("Add")')
        # adding a row opens the picker for its spec
        page.wait_for_function("document.getElementById("
                               "'selectReferenceModal').classList"
                               ".contains('show')")
        page.wait_for_timeout(500)
        page.locator('#selectReferenceModalBody a:text-is("radon")').click()
        page.wait_for_selector('#selectReferenceModal', state='hidden')
        row = page.locator('#spec_entries tbody tr').last
        row.locator('select[name="spec_entries.confidence_rating"]'
                    ).select_option('2')
        row.locator('select[name="spec_entries.location_mode"]'
                    ).select_option('suffix')
        # locations autocomplete in added rows too
        page.wait_for_function(
            "document.querySelector('#spec_entries tbody tr:last-child "
            "datalist').options.length > 0")
        row.locator('input[name="spec_entries.location"]').fill(' Outer')
        page.click('#mainform button[type=submit] >> nth=0')
        page.wait_for_url(self.base + self.url('component.view',
                                               object=self.package))
        package = Component.objects.get(name='package')
        entry = package.find_spec_entry(self.radon)
        self.assertEqual((entry.confidence_rating, entry.location,
                          entry.location_mode.value),
                         (2, ' Outer', 'suffix'))
        # the page previews the result
        self.assertIn('Package Outer', page.locator('#specstable').inner_text())

    def test_new_spec_modal(self):
        page = self.open(self.url('component.view', object=self.package))
        page.click('#newownspec')
        page.wait_for_selector('#newownspecmodal.show')
        page.wait_for_timeout(500)
        page.select_option('#newownspectype', 'emissionspec')
        page.select_option('#newownspecconfidence', '3')
        page.select_option('#newownspecmode', 'prefix')
        page.wait_for_function(
            "document.querySelector('#newownspeclocations').options.length"
            " > 0")
        page.fill('#newownspeclocation', 'Hot ')
        page.click('#newownspecsubmit')
        page.wait_for_selector('#mainform')
        page.fill('#name', 'own spec')
        page.click('#mainform button[type=submit] >> nth=0')
        page.wait_for_url(self.base + self.url('component.view',
                                               object=self.package))
        package = Component.objects.get(name='package')
        entry = package.spec_entries[-1]
        self.assertEqual(entry.spec.name, 'own spec')
        self.assertEqual((entry.confidence_rating, entry.location,
                          entry.location_mode.value),
                         (3, 'Hot ', 'prefix'))
        self.assertIn('Hot Package', page.locator('#specstable').inner_text())


class TestMultiReferencePicker(BrowserTestCase):
    """ Add on a list of references opens a picker where any number of rows
    can be ticked; rows are made for what is chosen only
    """
    SPECS = '#spec_entries tbody tr'
    ROWS = '#selectReferenceModalBody tbody tr'

    def setUp(self):
        super().setUp()
        vc.create_version('main')
        for name in ('BeCu', 'radon', 'steel', 'teflon'):
            EmissionSpec(name=name, sources=dict(U238='1 mBq/kg')).save()
        self.c1 = Component(name='c1', mass='1 kg').save()
        self.c2 = Component(name='c2', mass='1 kg').save()
        self.package = Component(name='package', mass='1 kg').save()
        self.assembly = Assembly(name='asm', children=[
            Placement(component=self.c1)]).save()

    def open_picker(self, page, button):
        page.click(button)
        page.wait_for_selector('#selectReferenceModal.show')
        # the rows are loaded after the modal opens
        page.wait_for_selector(self.ROWS + ' a')
        page.wait_for_timeout(500)

    def edit_package(self):
        page = self.open(self.url('component.edit', object=self.package))
        self.open_picker(page, '#specsfieldset button:text-is("Add")')
        return page

    def tick(self, page, name):
        page.locator(self.ROWS, has_text=name).locator(
            'td.select-checkbox').click()

    def summary(self, page):
        return page.inner_text('#selectReferenceSummary')

    def test_dismissing_adds_nothing(self):
        page = self.edit_package()
        # a ticked row doesn't count until it is added
        self.tick(page, 'radon')
        page.click('#selectReferenceModal .btn-close')
        page.wait_for_selector('#selectReferenceModal', state='hidden')
        self.assertEqual(page.locator(self.SPECS).count(), 0)
        self.open_picker(page, '#specsfieldset button:text-is("Add")')
        self.assertIn('Tick rows', self.summary(page))
        page.keyboard.press('Escape')
        page.wait_for_selector('#selectReferenceModal', state='hidden')
        self.assertEqual(page.locator(self.SPECS).count(), 0)
        self.open_picker(page, '#specsfieldset button:text-is("Add")')
        page.click('#selectReferenceModal .modal-footer button:text-is("Cancel")')
        page.wait_for_selector('#selectReferenceModal', state='hidden')
        self.assertEqual(page.locator(self.SPECS).count(), 0)
        # so the form can be saved as it was
        page.click('#mainform button[type=submit] >> nth=0')
        page.wait_for_url(self.base + self.url('component.view',
                                               object=self.package))
        self.assertEqual(Component.objects.get(name='package').specs, ())

    def test_dismissing_adds_no_child(self):
        page = self.open(self.url('component.edit', object=self.assembly))
        self.open_picker(page, 'button[data-tableid="children"]')
        page.click('#selectReferenceModal .btn-close')
        page.wait_for_selector('#selectReferenceModal', state='hidden')
        self.assertEqual(page.locator('#children tbody tr').count(), 1)
        page.click('#mainform button[type=submit] >> nth=0')
        page.wait_for_url(self.base + self.url('component.view',
                                               object=self.assembly))
        self.assertEqual(len(Assembly.objects.get(name='asm').children), 1)

    def test_add_several(self):
        page = self.edit_package()
        self.tick(page, 'radon')
        self.tick(page, 'steel')
        self.assertIn('2 selected', self.summary(page))
        self.assertIn('radon', self.summary(page))
        self.assertIn('steel', self.summary(page))
        self.assertEqual(page.inner_text('#selectReferenceAdd'),
                         'Add 2 selected')
        page.click('#selectReferenceAdd')
        page.wait_for_selector('#selectReferenceModal', state='hidden')
        self.assertEqual(page.locator(self.SPECS).count(), 2)
        page.click('#mainform button[type=submit] >> nth=0')
        page.wait_for_url(self.base + self.url('component.view',
                                               object=self.package))
        package = Component.objects.get(name='package')
        self.assertEqual(sorted(entry.spec.name
                                for entry in package.spec_entries),
                         ['radon', 'steel'])

    def test_add_several_children(self):
        page = self.open(self.url('component.edit', object=self.assembly))
        self.open_picker(page, 'button[data-tableid="children"]')
        self.tick(page, 'c2')
        self.tick(page, 'package')
        page.click('#selectReferenceAdd')
        page.wait_for_selector('#selectReferenceModal', state='hidden')
        self.assertEqual(page.locator('#children tbody tr').count(), 3)
        page.click('#mainform button[type=submit] >> nth=0')
        page.wait_for_url(self.base + self.url('component.view',
                                               object=self.assembly))
        assembly = Assembly.objects.get(name='asm')
        self.assertEqual(sorted(child.component.name
                                for child in assembly.children),
                         ['c1', 'c2', 'package'])

    def test_search_keeps_the_selection(self):
        page = self.edit_package()
        search = page.locator('#selectReferenceModalBody input[type=search]')
        self.tick(page, 'BeCu')
        search.fill('steel')
        self.assertEqual(page.locator(self.ROWS).count(), 1)
        self.tick(page, 'steel')
        # the row the search hides is still counted and named
        self.assertIn('2 selected', self.summary(page))
        self.assertIn('BeCu', self.summary(page))
        # the header checkbox ticks only what the search shows
        search.fill('teflon')
        page.locator('#selectReferenceModal .dataTables_scrollHead '
                     '.select-all').check()
        self.assertIn('3 selected', self.summary(page))
        self.assertNotIn('radon', self.summary(page))
        search.fill('')
        self.assertEqual(page.locator(self.ROWS + '.selected').count(), 3)
        page.click('#selectReferenceAdd')
        page.wait_for_selector('#selectReferenceModal', state='hidden')
        self.assertEqual(page.locator(self.SPECS).count(), 3)

    def test_clear_selection(self):
        page = self.edit_package()
        self.tick(page, 'radon')
        self.assertTrue(page.locator('#selectReferenceAdd').is_enabled())
        page.click('#selectReferenceClear')
        self.assertIn('Tick rows', self.summary(page))
        self.assertTrue(page.locator('#selectReferenceAdd').is_disabled())
        self.assertEqual(page.locator(self.ROWS + '.selected').count(), 0)

    def test_name_adds_just_that_one(self):
        page = self.edit_package()
        self.tick(page, 'BeCu')
        page.locator('#selectReferenceModalBody a:text-is("radon")').click()
        page.wait_for_selector('#selectReferenceModal', state='hidden')
        self.assertEqual(page.locator(self.SPECS).count(), 1)
        self.assertEqual(page.locator(self.SPECS + ' a:not(.btn)').inner_text(),
                         'radon')

    def test_single_picker_has_no_checkboxes(self):
        cu = ActivatedMaterial(name='Cu', isotopes=[CosmogenicIsotope(
            isotope='Co60', activationrate='97 1/kg/day')]).save()
        spec = CosmogenicActivation(name='a1', material=cu).save()
        page = self.open(self.url('emissionspec.edit', object=spec))
        page.click('#material button.referenceSelector')
        page.wait_for_selector('#selectReferenceModal.show')
        page.wait_for_selector(self.ROWS + ' a')
        self.assertEqual(page.locator(
            '#selectReferenceModalBody .select-checkbox').count(), 0)
        self.assertFalse(page.locator('#selectReferenceFooter').is_visible())


class TestRadonExposureEditor(BrowserTestCase):
    def setUp(self):
        super().setUp()
        vc.create_version('main')

    def test_add_period(self):
        page = self.open(self.url('emissionspec.edit', type='radonexposure'))
        page.fill('input[name="name"]', 'cleanroom radon')
        page.click('button[data-tableid="periods"]')
        row = page.locator('#periods tbody tr').last
        row.locator('input[name="periods.radonlevel"]').fill('10 Bq/m**3')
        row.locator('input[name="periods.duration"]').fill('3 day')
        page.click('#mainform button[type=submit] >> nth=0')
        page.wait_for_selector('h2:text-is("Radon exposure")')
        spec = EmissionSpec.objects.get(name='cleanroom radon')
        self.assertEqual(spec.periods[0].columnheight, 10 * units.cm)
        self.assertIn('Pb210', page.locator('h2:text-is("Sources") + table')
                      .inner_text())


class TestRadiopuritySpinner(BrowserTestCase):
    def setUp(self):
        super().setUp()
        vc.create_version('main')
        # hold the search open until the test has seen the spinner
        self.release = threading.Event()
        self.addCleanup(self.release.set)

        def post(*args, **kwargs):
            self.release.wait(10)
            return mock.Mock(text=fixture('mumetal'))
        patcher = mock.patch('bgexplorer.models.radiopurity.requests.post',
                             side_effect=post)
        patcher.start()
        self.addCleanup(patcher.stop)

    def submit(self, page, button):
        """ Click `button`, and return the spinner's state as the form is
        submitted. It's reported from the submit event, since the page may
        not be readable once it is navigating
        """
        states = []
        name = f'report{id(states)}'
        page.expose_function(name, lambda state: states.append(state))
        # added after the page's own listener, so runs after it
        page.evaluate("""([button, name]) => {
            document.querySelector(button).form.addEventListener(
                'submit', () => window[name]({
                    shown: getComputedStyle(
                        document.getElementById('searching'))
                        .display !== 'none',
                    message: document.getElementById('searchingmessage')
                        .textContent,
                    disabled: document.querySelector(button).disabled}));
        }""", [button, name])
        page.click(button, no_wait_after=True)
        while not states:
            page.wait_for_timeout(50)
        return states[0]

    def test_spinner(self):
        page = self.open(self.url('radiopurity.search'))
        self.assertFalse(page.locator('#searching').is_visible())
        page.fill('#q', 'mumetal')
        state = self.submit(page, '#searchform button[type=submit]')
        self.assertEqual(state, dict(
            shown=True, disabled=True,
            message='Searching radiopurity.org\u2026'))
        self.release.set()
        page.wait_for_selector('#importform')
        self.assertFalse(page.locator('#searching').is_visible())
        self.assertTrue(page.locator('#searchform button[type=submit]')
                        .is_enabled())

        self.release.clear()
        state = self.submit(page, '#importselected')
        self.assertEqual(state['message'],
                         'Importing from radiopurity.org\u2026')
        self.assertTrue(state['shown'] and state['disabled'])
        self.release.set()
        page.wait_for_url(self.base + self.url('emissionspec.overview'))


class TestLoginInBrowser(BrowserTestCase):
    LOGIN_DISABLED = False

    def setUp(self):
        super().setUp()
        reset_collections(User)
        vc.create_version('main')
        self.c1 = Component(name='c1', mass='1 kg').save()
        user = User(name='u1', role=Role.editor)
        user.set_password('correct horse')
        user.save()

    def test_login(self):
        view = self.url('component.view', object=self.c1)
        page = self.open(view)
        self.assertEqual(page.locator('a:text-is("Edit")').count(), 0)
        page.click('#loginlink')
        page.fill('#username', 'u1')
        page.fill('#password', 'wrong password')
        page.click('#loginform button[type=submit]')
        self.assertTrue(page.locator('#loginerror').is_visible())
        # a failed login is a 401, which the browser reports as an error
        self.errors = [e for e in self.errors if '401' not in e]
        page.fill('#password', 'correct horse')
        page.click('#loginform button[type=submit]')
        page.wait_for_url(self.base + view)
        self.assertEqual(page.locator('#profilelink').inner_text(), 'u1')
        page.click('.nav-tabs .dropdown-toggle')
        page.click('a:text-is("Edit")')
        page.wait_for_url(self.base + self.url('component.edit',
                                               object=self.c1))
        page.click('#logoutform button')
        self.assertTrue(page.locator('#loginlink').is_visible())

    def test_dark_mode_button(self):
        """ the profile page's button switches Bootstrap's colour mode, and
        the choice is kept for the other pages """
        view = self.url('component.view', object=self.c1)
        page = self.open(view)
        page.click('#loginlink')
        page.fill('#username', 'u1')
        page.fill('#password', 'correct horse')
        page.click('#loginform button[type=submit]')
        page.wait_for_url(self.base + view)
        page.click('#profilelink')
        page.wait_for_selector('#theme-toggle')
        toggle = page.locator('#theme-toggle')
        theme = lambda: page.get_attribute('html', 'data-bs-theme')
        self.assertEqual(theme(), 'light')
        self.assertEqual(toggle.inner_text(), 'Dark mode')
        toggle.click()
        self.assertEqual(theme(), 'dark')
        self.assertEqual(toggle.inner_text(), 'Light mode')
        page.goto(self.base + view)
        self.assertEqual(theme(), 'dark')
        page.click('#profilelink')
        page.wait_for_selector('#theme-toggle')
        self.assertEqual(toggle.inner_text(), 'Light mode')
        toggle.click()
        self.assertEqual(theme(), 'light')
        page.goto(self.base + view)
        self.assertEqual(theme(), 'light')


class TestMergeInBrowser(BrowserTestCase):
    def setUp(self):
        super().setUp()
        vc.create_version('main')
        Component(name='c1').save()
        vc.create_version('b', 'main')
        Component(name='new', version_tag='b').save()

    def test_merge(self):
        page = self.open(self.url('overview', 'main'))
        page.click('#actionslink')
        page.click('#mergelink')
        page.select_option('#source', 'b')
        page.check('#rule-source')
        page.click('#mergeoptions button[type=submit]')
        page.wait_for_selector('#mergeform')
        self.assertIn('new', page.inner_text('.merge-add'))
        page.click('#mergeform button[type=submit]')
        page.wait_for_selector('#history')
        self.assertIn('Merged b into main', page.inner_text('#history'))
        self.assertEqual(Component.select_version('main')
                         (name='new').count(), 1)


class TestActivityRequirementsInBrowser(BrowserTestCase, RequirementsCase):
    def requirements(self, obj, **query):
        return self.open(self.url('component.activityrequirements',
                                  objid=str(obj.original_id), **query))

    def test_table_columns_and_export(self):
        page = self.requirements(self.a1, roi='v1', rate='5 mdru')
        page.wait_for_selector('#requirements tbody tr')
        self.assertEqual(page.locator('#requirements tbody tr').count(), 2)
        self.assertEqual(page.locator('#requirements thead th').all_inner_texts(),
                         ['Component', 'Copies', 'K40 [mBq/kg]',
                          'Th232 [mBq/kg]'])
        self.assertTrue(page.locator(
            '#requirements tbody a[href*="/component/"] >> nth=0'
            ).get_attribute('href'))
        self.assertEqual(page.locator('#requirements tbody tr:nth-child(2) '
                                      'td:nth-child(3)').inner_text(),
                         'no hit efficiency')
        # a source column can be hidden and restored
        page.get_by_role('button', name='Columns').click()
        page.locator('a.buttons-columnVisibility',
                     has_text='Th232 [mBq/kg]').click()
        page.wait_for_function(
            "document.querySelectorAll('#requirements thead th').length == 3")
        # the export is of what is shown
        page.keyboard.press('Escape')
        page.wait_for_selector('.dt-button-collection', state='detached')
        with page.expect_download() as download:
            page.locator('.buttons-csv').click()
        with open(download.value.path(), encoding='utf-8') as f:
            header = f.readline()
        self.assertIn('K40 [mBq/kg]', header)
        self.assertNotIn('Th232', header)
        page.get_by_role('button', name='Columns').click()
        page.locator('a.buttons-colvisRestore').click()
        page.wait_for_function(
            "document.querySelectorAll('#requirements thead th').length == 4")
        page.keyboard.press('Escape')
        page.wait_for_selector('.dt-button-collection', state='detached')
        with page.expect_download() as download:
            page.locator('.buttons-csv').click()
        with open(download.value.path(), encoding='utf-8') as f:
            self.assertIn('Th232 [mBq/kg]', f.readline())

    def test_relativeto_copies(self):
        page = self.requirements(self.c1, roi='v1', rate='5 mdru',
                                 relativeto=str(self.a2.original_id))
        page.wait_for_selector('#requirements tbody tr')
        self.assertEqual(page.locator(
            '#requirements tbody td:nth-child(2)').inner_text(), '10')
        self.assertEqual(page.locator('#relativeto').evaluate(
            'select => select.selectedOptions[0].textContent'), 'a2')

    def test_bad_rate_is_shown(self):
        page = self.requirements(self.c1, roi='v1', rate='abc')
        page.wait_for_selector('#requirements-error:not(.d-none)')
        self.assertIn('abc', page.locator('#requirements-error').inner_text())
        # the browser logs the failed request
        self.errors[:] = [e for e in self.errors if '400' not in e]

    def test_tab_leads_to_the_form(self):
        page = self.open(self.url('component.view',
                                  objid=str(self.c1.original_id)))
        page.get_by_role('link', name='Activity Requirements').click()
        page.wait_for_selector('#requirements-form')
        self.assertEqual(page.locator('#requirements').count(), 0)
