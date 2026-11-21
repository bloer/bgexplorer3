# API-first 06: Table Data Endpoints Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking. Overview and shared contracts: `2026-11-21-api-first-00-overview.md`.

**Goal:** No endpoint returns HTML fragments for tables any more. Every table (overview, results/contributions, bill of materials, source terms, reference picker) is fetched from a typed data endpoint under `/api/v1/versions/<version>/tables/...` and rendered by JavaScript. Cells carry a typed value, a display text, a sort key and an optional link; LaTeX cells are typeset by MathJax on the client.

**Architecture:** Three small Python modules and one JS module.
`application/table_data.py` is pure: `format_cell(value, fmt)` and the JSON envelope helpers. `application/tables.py` builds the columns and rows of each table from the models (it imports `models` and `flask.url_for`, never `blueprints`). `application/table_api.py` registers two routes on the `api` blueprint and dispatches by table name. `static/bgtables.js` turns a response into DataTables rows, builds cell nodes (never HTML strings, so text is escaped by construction) and re-typesets MathJax. Tasks go one table at a time; the fragment endpoint of a table is deleted in the task that moves its consumer.

**Tech Stack:** Flask blueprints, MongoEngine models, DataTables 1.13.8 (bs5, Scroller, Select), MathJax 3 (CDN), unittest + Playwright (`tests/test_browser.py`).

**Spec:** `docs/superpowers/notes/2026-11-19-prebeta-review.md` section 7 (decision 4 of the overview: table-row fragment endpoints become data endpoints with a `format` parameter).

**Depends on:** plan 02 (`Role.OVERVIEW`, `fields_with`) and plan 03 (`documents.load_document`, the layering test). Plans 04 and 05 are independent of this one.

## Global Constraints

- Test command: `PYTHONPATH=src BGEXPLORER_TEST_MONGODB_URI=mongodb://127.0.0.1:27017/<db> /home/agent/workspace/.venv/bin/python -m pytest <path> -v`, from the worktree root, one pytest session at a time, never the full suite inside a task (the final task lists the targeted files).
- Layering (checked by `tests/test_layering.py` from plan 03): `table_api.py`, `tables.py`, `table_data.py` import nothing from `blueprints`. `tables.py` uses `flask.url_for` only.
- No storage ids in any response. Row ids and link targets use `original_id` as a string.
- Every JSON body must survive `json.dumps(..., allow_nan=False)`: non-finite floats become `None`.
- Text reaches the DOM through `textContent` / text nodes or an `esc()`-escaped string only. The old fragments put server-escaped HTML into JSON; the new renderer never builds HTML from data.
- Each task ends with the pages it touched working in a browser (procedure in Task 2, Step 8) and a commit on the feature branch. Never push.

## Review Focus

1. **Contract.** `format_cell` returns `{'v','text','sort','href'}`; the extra optional keys (`class`, `title`, `note`, `badge`, `badge_title`, `unit`, `parts`, `layout`) are the minimum the existing tables need (breadcrumbs, multi-link cells, owner badge, override tooltips). Is that acceptable, or should the multi-part cells be a separate type?
2. **Sort keys.** Quantity cells sort by the mode (upper limits by the 90 % quantile), as `source_sort_val` does today. Check that DataTables client-side ordering uses `sort` (the `render` function's `sort`/`type` branch) and not the display text.
3. **MathJax lifecycle.** `bgtables.typeset(root)` must be safe when MathJax is absent (pages without it), still loading (its startup typesets the page once it is ready), or has typeset the old rows (`typesetClear` before replacing rows). Tests assert text only; the CDN may be unreachable in the sandbox.
4. **Escaping.** Look for any `innerHTML` with data in `bgtables.js`. The DataTables `display` render escapes, then `createdCell` swaps in real nodes.
5. **Behaviour changes** (all deliberate): non-sortable `order[0][column]` on source terms is now a 400 (it was ignored); the breadcrumb highlight in source terms compares `original_id` (it compared the version-specific `id`); the overview thead is built server-side, so a row can disagree with the head only if specs change between page load and data fetch.
6. **Version/ETag.** The new GET endpoints sit under `/versions/<version>/` so `page_state()` gives them ETag/304 for free; Task 1 pins this with a test.
7. **Route clash.** `/tables/<kind>` must not be shadowed by plan 05's `/versions/<version>/<collection>`; werkzeug prefers static segments, but plan 05 should be rechecked after both land.

## Contract deviations from the overview (to be folded into the table by the overview owner)

| Item | Overview says | This plan |
|---|---|---|
| `format_cell` | `(value, fmt: str) -> dict` | `(value, fmt, href=None) -> dict`; same four keys, plus optional extra keys on cells built by `tables.py`. `fmt` is validated by `check_format` (ValueError, mapped to 400). |
| New modules | only `table_data.py` | also `application/tables.py`, `application/table_api.py`, `static/bgtables.js` |
| Endpoints | "under `/api/v1/versions/<v>/...` with a `format` parameter" | `GET .../tables/<kind>` (overview) and `GET .../tables/<kind>/<objid>/<table>` with `table` in `billofmaterials`, `contributions`, `sourceterms`; `format` defaults to `plain` |

## File Structure

| File | Change | Task |
|---|---|---|
| `src/bgexplorer/application/table_data.py` | create: cells, columns, envelope | 1 |
| `src/bgexplorer/application/table_api.py` | create: routes, dispatch, template globals; one `@object_table` per table | 1-6 |
| `src/bgexplorer/application/tables.py` | create: per-table builders | 2-6 |
| `src/bgexplorer/application/api.py` | register `table_api` before `return api` | 1 |
| `src/bgexplorer/application/static/bgtables.js` | create: renderer | 2-6 |
| `src/bgexplorer/application/static/bgplots.js` | `filteredTable` uses `bgtables` | 2 |
| `src/bgexplorer/application/blueprints.py` | delete `results_table`, `billofmaterials_rows`, `overview_data`, `table_rows`, `sourceterm_data`, `_SOURCETERM_SORT`, `_MAX_PAGE`, `overview_queryset`, `OVERVIEW_FIELDS`, then-unused imports (`math`, `bs4`) | 2-6 |
| `src/bgexplorer/application/relativeto.py` | drop `results_table`, `sourceterm_rows` from `STICKY` | 2, 6 |
| `src/bgexplorer/application/templates/` | `results_table.html` (skeleton), `results.html`, `view_billofmaterials.html`, `datatable.html`, `overview_*.html`, `forms.html`, `utils.html`, `view_sourceterms.html`; delete `bom_rows.html`, `overview_rows.html` | 2-7 |
| `tests/test_table_data.py` | create | 1-7 |
| `tests/test_browser.py`, `test_budget.py`, `test_plotting.py`, `test_unitcheck.py`, `test_overview_data` and others | convert tests that pin the old endpoints | 2-6 |

---

## Task 1: Typed cells and the API skeleton

**Files:**
- Create: `src/bgexplorer/application/table_data.py`, `src/bgexplorer/application/table_api.py`, `tests/test_table_data.py`
- Modify: `src/bgexplorer/application/api.py` (before `return api` in `create_api`), `tests/test_app.py` (smoke-test skip list)

**Interfaces:**
- Produces: `table_data.format_cell`, `check_format`, `quantity_text`, `magnitude_text`, `mode_of`, `sort_value`, `source_sort_value`, `cell`, `link_cell`, `part`, `parts_cell`, `column`, `row`, `envelope`; `table_api.register(api)`, `table_api.object_table(name, kinds)` decorator, `table_api.OBJECT_TABLES`; template globals `object_table_url`, `overview_table_url` (Task 4 adds the overview route, the global is defined now).
- Consumes: `models.fields.get_fromstr`; `documents.load_document` (plan 03); `api.APIError`.

- [ ] **Step 1: Write the failing tests for `format_cell`**

Create `tests/test_table_data.py`:

```python
""" Typed table cells and the table data endpoints """
import datetime
import json
import unittest
import flask
from bgexplorer.application import table_data
from bgexplorer.application.table_data import format_cell
from bgexplorer.application.tables import kind_of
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
```

- [ ] **Step 2: Run, expect ImportError**

Run: `PYTHONPATH=src BGEXPLORER_TEST_MONGODB_URI=mongodb://127.0.0.1:27017/bgx_plan06 /home/agent/workspace/.venv/bin/python -m pytest tests/test_table_data.py -v`
Expected: collection error `cannot import name 'table_data'`.

- [ ] **Step 3: Write `table_data.py`**

```python
""" Typed table cells: one JSON shape for every table the browser renders.

A cell is ``{'v': typed value, 'text': display text, 'sort': sort key,
'href': link or None}``; ``format='latex'`` wraps maths in ``\\(...\\)`` for
MathJax, ``'plain'`` is text only.  Builders may add optional keys (``class``,
``title``, ``note``, ``badge``, ``parts``, ``layout``, ``unit``).
"""
import datetime
import enum
import math
import numpy as np
import pint
from ..models.fields import get_fromstr

FORMATS = ('latex', 'plain')


def check_format(fmt):
    if fmt not in FORMATS:
        raise ValueError(f"format must be one of {', '.join(FORMATS)}, "
                         f"not {fmt!r}")
    return fmt


def finite(x):
    """ float(x), or None when x is not a finite number """
    try:
        x = float(x)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def mode_of(value):
    """ The most likely value of a number, quantity or uncertain number """
    m = getattr(value, 'm', value)
    return finite(getattr(m, 'mode', m))


def sort_value(value):
    """ Sort key: the mode, or the 90 % quantile for an upper limit """
    m = getattr(value, 'm', value)
    if hasattr(m, 'isupperlimit') and m.isupperlimit():
        return finite(m.ppf(0.9))
    return mode_of(value)


def source_sort_value(rate):
    """ Sort key of an emission rate, comparable across units where possible """
    try:
        rate = rate.to('Bq/kg')
    except pint.DimensionalityError:
        pass
    return sort_value(rate)


def magnitude_text(m, fmt):
    """ A number or uncertain number as text (``\\(..\\)`` for latex) """
    if hasattr(m, 'isupperlimit'):
        return f'\\({m:LS}\\)' if fmt == 'latex' else f'{m:S}'
    x = finite(m)
    if x is None:
        return ''
    return f'\\({x:.3g}\\)' if fmt == 'latex' else f'{x:.3g}'


def quantity_text(q, fmt, unit=None):
    """ A pint quantity as text; strings the user typed are kept verbatim """
    original = get_fromstr(q)
    if original:
        return original
    q = q.to(unit) if unit else q.to_reduced_units()
    if fmt == 'plain':
        return '{:.2g~P}'.format(q)
    magnitude = magnitude_text(q.m, 'latex')
    tex = '{:~L}'.format(q.units)
    if not magnitude or not tex:
        return magnitude
    return magnitude[:-2] + '\\,' + tex + '\\)'


def cell(v, text, sort=None, href=None, css=None, **extra):
    """ A typed cell; ``sort`` defaults to ``v``, None extras are dropped """
    result = {'v': v, 'text': text, 'sort': v if sort is None else sort,
              'href': href}
    if css:
        result['class'] = css
    result.update({k: x for k, x in extra.items() if x is not None})
    return result


def format_cell(value, fmt, href=None):
    """ Any scalar, enum, datetime, quantity or string as a typed cell """
    check_format(fmt)
    if value is None:
        return cell(None, '', href=href)
    if isinstance(value, bool):
        return cell(value, str(value), sort=int(value), href=href)
    if isinstance(value, enum.Enum):
        return cell(str(value.value), str(value.value), href=href)
    if isinstance(value, (int, np.integer)):
        return cell(int(value), str(int(value)), href=href)
    if isinstance(value, (float, np.floating)):
        x = finite(value)
        return cell(x, '' if x is None else f'{x:.3g}', href=href)
    if isinstance(value, datetime.datetime):
        return cell(value.isoformat(), value.strftime('%Y-%m-%d %H:%M'),
                     sort=value.timestamp(), href=href)
    if hasattr(value, 'm') and hasattr(value, 'units'):
        return cell(mode_of(value), quantity_text(value, fmt),
                     sort=sort_value(value), href=href,
                     unit=f'{value.units:~P}')
    text = get_fromstr(value) or str(value)
    return cell(text, text, sort=text.lower(), href=href)


def link_cell(text, href, css=None, **extra):
    return cell(text, text, sort=text.lower(), href=href, css=css, **extra)


def part(text, href=None, css=None, **extra):
    """ One piece of a multi-part cell; empty/None extras are dropped """
    result = {'text': text}
    if href:
        result['href'] = href
    if css:
        result['class'] = css
    result.update({k: x for k, x in extra.items() if x})
    return result


def parts_cell(parts, layout, text, sort=None, css=None, **extra):
    """ A cell made of links and text; ``text`` is the searchable summary """
    return cell(text, text, sort=text.lower() if sort is None else sort,
                 css=css, parts=parts, layout=layout, **extra)


def column(key, title, sortable=True, searchable=True, visible=True, **extra):
    result = {'key': key, 'title': title, 'sortable': sortable,
              'searchable': searchable, 'visible': visible}
    result.update({k: x for k, x in extra.items() if x is not None})
    return result


def row(rowid, cells, css=None):
    return {'id': rowid, 'class': css or '', 'cells': cells}


def envelope(fmt, columns, rows, **extra):
    return {'format': fmt, 'columns': columns, 'data': rows, **extra}
```

- [ ] **Step 4: Run the tests**

Same command. Expected: `TestFormatCell` passes (8 tests). If `f'{m:LS}'` raises for a non-AU object, `hasattr(m, 'isupperlimit')` already guards it.

- [ ] **Step 5: Write the failing API skeleton tests**

Append to `tests/test_table_data.py`:

```python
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
        return self.get(f'/tables/{kind_of(obj)}/{obj.original_id}/{name}',
                        **query)


class TestTableApi(TableFixture):
    def test_unknown_kind(self):
        response = self.get('/tables/nonsense/abc/sourceterms')
        self.assertEqual(response.status_code, 404)
        self.assertTrue(response.get_json()['error']['message'])

    def test_unknown_table(self):
        response = self.table(self.c1, 'nonsense')
        self.assertEqual(response.status_code, 404)
        self.assertIn('nonsense', response.get_json()['error']['message'])

    def test_unknown_version(self):
        self.assertEqual(self.table(self.c1, 'nonsense').status_code, 404)
        response = self.get(f'/tables/component/{self.c1.original_id}'
                            '/sourceterms', version='nope')
        self.assertEqual(response.status_code, 404)
```

`TableFixture` is a copy of the `TestBom` fixture (`tests/test_bom.py:28-72`) plus an `ActivatedMaterial`. Do not subclass or import `TestBom`: unittest would re-run all its tests under the new class.

- [ ] **Step 6: Confirm the fixture is a faithful copy**

Run: `diff <(sed -n 30,72p tests/test_bom.py) <(sed -n '/super().setUp()/,/self.cu = /p' tests/test_table_data.py)` is not required to be empty (imports are local), but the object definitions must match. Check by eye that the six `HitEfficiency` rows, the assay, `e2`, `c1`-`c3`, `a1`, `a2` are identical.

- [ ] **Step 7: Write `table_api.py`**

```python
""" Table data endpoints: ``/versions/<v>/tables/...`` (see tables.py) """
import functools
import bson.errors
import flask
from ..models.component import Component
from . import tables
from .api import APIError
from .documents import load_document
from .table_data import check_format

# table name -> (handler(doc, fmt), kinds it applies to)
OBJECT_TABLES = {}


def object_table(name, kinds):
    def decorator(handler):
        OBJECT_TABLES[name] = (handler, tuple(kinds))
        return handler
    return decorator


def api_errors(view):
    """ A ValueError (bad parameter, unit mismatch) is the client's fault """
    @functools.wraps(view)
    def wrapper(*args, **kwargs):
        try:
            return view(*args, **kwargs)
        except ValueError as error:
            raise APIError(str(error), status=400) from error
    return wrapper


def load(cls, version, objid):
    try:
        return load_document(cls, version, objid)
    except (LookupError, bson.errors.InvalidId) as error:
        raise APIError(f'There is no {cls.__name__} {objid!r} in version '
                       f'{version!r}', status=404) from error


def requested_format():
    return check_format(flask.request.args.get('format', 'plain'))


def relativeto(version):
    """ The component the page is relative to (``?relativeto=<id>``), or None """
    objid = flask.request.args.get('relativeto')
    return load(Component, version, objid) if objid else None


def register(api):
    @api.get('/versions/<active_version>/tables/<kind>/<objid>/<table>')
    @api_errors
    def table_object(kind, objid, table):
        cls = tables.TABLE_CLASSES.get(kind)
        if cls is None:
            raise APIError(f'Unknown kind {kind!r}', status=404)
        handler, kinds = OBJECT_TABLES.get(table, (None, ()))
        if handler is None or kind not in kinds:
            raise APIError(f'There is no {table!r} table for {kind!r}',
                           status=404)
        fmt = requested_format()
        version = flask.g.active_version
        return flask.jsonify(handler(load(cls, version, objid), fmt, version))

    @api.app_template_global()
    def object_table_url(obj, table, **query):
        """ URL of a table of ``obj``; the page's ``relativeto`` is carried """
        page_relativeto = flask.g.get('relativeto')
        if 'relativeto' not in query and page_relativeto is not None:
            query['relativeto'] = str(page_relativeto.original_id)
        return flask.url_for(
            'api.table_object', active_version=flask.g.active_version,
            kind=tables.kind_of(obj), objid=str(obj.original_id),
            table=table, **query)

    @api.app_template_global()
    def overview_table_url(clsname, **query):
        return flask.url_for(
            'api.table_overview', active_version=flask.g.active_version,
            kind=clsname.lower(), **query)
```

`flask.g.relativeto` is a `Component` document set by `relativeto.load_relativeto` for the pages of the `component`, `emissionspec` and `hitefficiency` blueprints (`relativeto.py:24-35`); the API accepts only its string `original_id`, hence the conversion. `object_table_url(obj, table, relativeto=None)` drops it (a `None` query value is omitted by `url_for`).

- [ ] **Step 8: `tables.py` stub with the class registry**

Create `src/bgexplorer/application/tables.py`:

```python
""" Columns and rows of the tables, built from the models (no blueprints) """
import flask
from ..models.component import Component
from ..models.cosmogenic import ActivatedMaterial
from ..models.emissionspec import EmissionSpec
from ..models.hiteff import HitEfficiency

TABLE_CLASSES = {'component': Component, 'emissionspec': EmissionSpec,
                 'hitefficiency': HitEfficiency,
                 'activatedmaterial': ActivatedMaterial}


def kind_of(doc_or_cls):
    """ ``'component'`` for a Component or Assembly, etc. """
    cls = doc_or_cls if isinstance(doc_or_cls, type) else type(doc_or_cls)
    for kind, base in TABLE_CLASSES.items():
        if issubclass(cls, base):
            return kind
    raise ValueError(f'{cls.__name__} has no tables')


def view_url(kind, doc, **query):
    return flask.url_for(f'{kind}.view', objid=str(doc.original_id), **query)
```

- [ ] **Step 9: Register in `create_api` and skip the smoke test**

In `api.py`, immediately before the final `return api` of `create_api`:

```python
    from . import table_api
    table_api.register(api)
    return api
```
In `tests/test_app.py` find `SKIP_ENDPOINTS` and add `'api.table_overview'` and `'api.table_object'` (data endpoints with their own tests).

- [ ] **Step 10: Run, then commit**

Run: `PYTHONPATH=src BGEXPLORER_TEST_MONGODB_URI=mongodb://127.0.0.1:27017/bgx_plan06 /home/agent/workspace/.venv/bin/python -m pytest tests/test_table_data.py -v`
Expected: all pass. Then `.../python -m pytest tests/test_layering.py -v` (if present). Commit: `git add -A && git commit -m "Add typed table cells and the table data API skeleton"`.

## Task 2: Results (contributions) table

The first real table, and the one that introduces `bgtables.js`. The page keeps its server-rendered headings; the rows come from `contributions`, and MathJax typesets the `\(..\)` cells.

**Files:**
- Create: `src/bgexplorer/application/static/bgtables.js`
- Modify: `application/tables.py`, `application/table_api.py`, `application/blueprints.py` (delete `results_table`, lines ~866-882), `application/relativeto.py` (`STICKY`), `templates/results_table.html`, `templates/results.html`, `templates/utils.html` (`plotscripts`), `static/bgplots.js` (`filteredTable`), `tests/test_table_data.py`, `tests/test_budget.py`, `tests/test_plotting.py`, `tests/test_unitcheck.py`, `tests/test_app.py`, `tests/test_browser.py`

**Interfaces:**
- Produces: `tables.contribution_columns(columns)`, `tables.contributions(obj, filters, relativeto, fmt)`; table `contributions` for kinds `component`, `emissionspec`, `hitefficiency`: `{format, columns, data, count, ntotal, filtered}`, each row `{id: None, class: 'component depth<N>', cells: [label, value...]}`; JS `bgtables.esc`, `fetchJson`, `fill`, `typeset`, `cellNode`, `showContributions`, `contributionsError`.
- Consumes: `models.budget.table`, `table_headings`, `BudgetFilter`, `plotting.unit_str`.

- [ ] **Step 1: Write the failing endpoint tests**

Append to `tests/test_table_data.py` (add `from bson import ObjectId` and `from bgexplorer.models.budget import table` and `from bgexplorer.models.budget.filters import BudgetFilter` to the imports):

```python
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
        self.assertEqual(self.get('/tables/component/not-an-id/contributions'
                                  ).status_code, 404)

    def test_etag(self):
        path = f'{API}/versions/main/tables/component/{self.a2.original_id}' \
               '/contributions'
        first = self.client.get(path)
        etag = first.headers['ETag']
        again = self.client.get(path, headers={'If-None-Match': etag})
        self.assertEqual(again.status_code, 304)
        self.c3.name = 'renamed'
        self.c3.save()
        changed = self.client.get(path, headers={'If-None-Match': etag})
        self.assertEqual(changed.status_code, 200)
```

Run: `.../python -m pytest tests/test_table_data.py -k TestContributions -v` (expect 404s from the unregistered `contributions` table: six failures).

- [ ] **Step 2: Add the contribution builders to `tables.py`**

Add to the imports of `tables.py`:

```python
from ..models.budget import table as budget_table
from . import table_data as td
from .plotting import unit_str
```
and append:

```python
def contribution_columns(columns):
    """ Columns of the contributions table for ``table_headings`` or
    ``table()['columns']`` (dict(key, name, units)); the label is first """
    return [td.column('component', 'Component', sortable=False)] + [
        td.column(c['key'], f"{c['name']} [{unit_str(c['units'])}]",
                  sortable=False)
        for c in columns]


def contributions(obj, filters, relativeto, fmt):
    """ budget.table as a data table, for the source terms passing
    ``filters``; raises ValueError for an unknown root or bad units """
    result = budget_table(obj, filters, relativeto=relativeto)
    rows = []
    for entry in result['rows']:
        cells = [td.format_cell(entry['label'], fmt)]
        for column in result['columns']:
            value = entry['values'][column['key']]
            if value is None:
                cells.append(td.cell(None, ''))
            else:
                cells.append(td.cell(td.mode_of(value),
                                     td.magnitude_text(value.m, fmt),
                                     sort=td.sort_value(value)))
        rows.append(td.row(None, cells, css=f"component depth{entry['depth']}"))
    return td.envelope(
        fmt, contribution_columns(result['columns']), rows,
        count=result['count'], ntotal=result['ntotal'],
        filtered=bool(filters.entries or filters.root))
```

- [ ] **Step 3: Register the `contributions` table**

In `table_api.py` add `from ..models.budget import BudgetFilter` to the imports, and above `register`:

```python
RESULT_KINDS = ('component', 'emissionspec', 'hitefficiency')


@object_table('contributions', RESULT_KINDS)
def contributions_table(obj, fmt, version):
    relative = relativeto(version)
    if not isinstance(obj, Component) and relative is None:
        raise APIError('Choose a component to show these results relative to',
                       status=400)
    filters = BudgetFilter.from_json(flask.request.args.get('filters'))
    return tables.contributions(obj, filters, relative, fmt)
```
(`from_json` and `table` raise `ValueError`, which `api_errors` turns into a 400 carrying the message, e.g. the unit mismatch text.)

- [ ] **Step 4: Run the endpoint tests**

Run: `.../python -m pytest tests/test_table_data.py -v`. Expected: all pass. If `test_etag` fails on the missing `ETag` header, check `request.endpoint` and `g.active_version` for the route in `app.py:129-147` (`page_state`).

- [ ] **Step 5: Write `bgtables.js`**

Create `src/bgexplorer/application/static/bgtables.js`:

```js
/* Renders the typed cells of the table data endpoints
 * (application/table_data.py) as DOM nodes and typesets the LaTeX in them.
 * Cell text reaches the page only as text nodes, so nothing in the data can
 * inject markup.
 */
/* A page can load this twice (datatable.scripts() and forms.formscripts()),
 * so the module is only built once */
var bgtables = window.bgtables || (function(){
    "use strict";

    /* Escape `text` for use inside an HTML string (the DataTables display
     * render, which is replaced by real nodes in createdCell) */
    function esc(text){
        return String(text).replace(/&/g, '&amp;').replace(/</g, '&lt;')
            .replace(/>/g, '&gt;').replace(/"/g, '&quot;');
    }

    /* GET `url` with the query `params` added, parsed as JSON; errors carry
     * the message of the API's error body */
    function fetchJson(url, params){
        const target = new URL(url, window.location.href);
        for(const [key, value] of Object.entries(params || {}))
            if(value !== undefined && value !== null)
                target.searchParams.set(key, value);
        return fetch(target).then(response =>
            response.json().catch(() => ({})).then(data => {
                if(!response.ok)
                    throw new Error((data.error && data.error.message)
                                    || response.statusText);
                return data;
            }));
    }

    function node(tag, className, text){
        const result = document.createElement(tag);
        if(className)
            result.className = className;
        if(text !== undefined)
            result.textContent = text;
        return result;
    }

    // the server only sends these; a second check in case it ever sends more
    function isSafeHref(href){
        return /^(https?:\/\/|\/|#|\?)/i.test(href);
    }

    function partNode(part){
        const linked = part.href && isSafeHref(part.href);
        const result = node(linked ? 'a' : 'span', part.class, part.text);
        if(linked){
            result.href = part.href;
            if(part.external){
                result.target = '_blank';
                result.rel = 'noopener';
            }
        }
        return result;
    }

    function partFragment(part){
        const fragment = document.createDocumentFragment();
        fragment.appendChild(partNode(part));
        if(part.note)
            fragment.appendChild(document.createTextNode(part.note));
        return fragment;
    }

    /* The content of a cell: its parts in their layout, or its text, linked
     * if it has an href, then its badge */
    function cellNode(cell){
        const fragment = document.createDocumentFragment();
        const parts = cell.parts || [];
        if(cell.layout === 'breadcrumb' && parts.length){
            const list = node('ol', 'breadcrumb mb-0 p-0 bg-transparent');
            for(const part of parts){
                const item = node('li', 'breadcrumb-item'
                                  + (part.active ? ' active' : ''));
                item.appendChild(partFragment(part));
                list.appendChild(item);
            }
            fragment.appendChild(list);
        }else if(parts.length){
            parts.forEach((part, i) => {
                if(i && cell.layout === 'lines')
                    fragment.appendChild(document.createElement('br'));
                else if(i)
                    fragment.appendChild(document.createTextNode(
                        cell.layout === 'semicolon' ? '; ' : ' '));
                fragment.appendChild(partFragment(part));
            });
        }else{
            fragment.appendChild(partNode({text: cell.text, href: cell.href}));
        }
        if(cell.note)
            fragment.appendChild(node('small', 'text-secondary ms-1', cell.note));
        if(cell.badge){
            const badge = node('span', 'badge text-bg-secondary ms-1', cell.badge);
            if(cell.badge_title)
                badge.title = cell.badge_title;
            fragment.appendChild(badge);
        }
        return fragment;
    }

    /* The text of a cell as it reads on the page: what the search matches and
     * the CSV export writes (the name, its note and its badge) */
    function cellText(cell){
        return [cell.text, cell.note, cell.badge].filter(Boolean).join(' ');
    }

    function styleCell(td, cell){
        if(cell.class)
            td.className = cell.class;
        if(cell.title)
            td.title = cell.title;
    }

    /* Replace the rows of `tbody` with `rows` (the `data` of a response) */
    function fill(tbody, rows){
        if(window.MathJax && MathJax.typesetClear)
            MathJax.typesetClear([tbody]);
        const fragment = document.createDocumentFragment();
        for(const row of rows){
            const tr = document.createElement('tr');
            if(row.class)
                tr.className = row.class;
            if(row.id)
                tr.dataset.original_id = row.id;
            for(const cell of row.cells){
                const td = document.createElement('td');
                styleCell(td, cell);
                td.appendChild(cellNode(cell));
                tr.appendChild(td);
            }
            fragment.appendChild(tr);
        }
        tbody.replaceChildren(fragment);
    }

    /* Typeset the `\(..\)` in `root` once MathJax is ready. Without MathJax
     * (a page that doesn't load it, or still loading: its own startup
     * typesets the whole page then) this does nothing. Never rejects. */
    let typesetting = Promise.resolve();
    function typeset(root){
        if(!window.MathJax)
            return typesetting;
        typesetting = typesetting
            .then(() => MathJax.startup && MathJax.startup.promise)
            .then(() => MathJax.typesetPromise
                  ? MathJax.typesetPromise([root]) : null)
            .catch(() => {});
        return typesetting;
    }

    const NOTES = 'p.results-table-filtered, p.results-table-error';

    /* Show a `contributions` response in `div`, which holds a table with its
     * headings and an empty tbody */
    function showContributions(div, data){
        div.querySelectorAll(NOTES).forEach(note => note.remove());
        if(data.filtered)
            div.prepend(node('p', 'text-secondary small mb-1 results-table-filtered',
                `Only the ${data.count} of ${data.ntotal} source terms `
                + 'passing the budget filters below.'));
        fill(div.querySelector('tbody'), data.data);
        return typeset(div);
    }

    function contributionsError(div, message){
        div.querySelectorAll(NOTES).forEach(note => note.remove());
        div.querySelector('tbody').replaceChildren();
        div.prepend(node('p', 'results-table-error text-danger', message));
    }

    return {esc: esc, fetchJson: fetchJson, cellNode: cellNode,
            cellText: cellText, styleCell: styleCell, fill: fill,
            typeset: typeset, showContributions: showContributions,
            contributionsError: contributionsError};
})();
```

- [ ] **Step 6: Templates and `bgplots.js`**

`templates/results_table.html`, replace the whole file with:

```html
{# The headings of the contributions table. Its rows come from the
   `contributions` table endpoint (bgtables.showContributions) #}
<table class="table table-sm table-hover">
    <thead>
        <tr><th>Component</th>{% for column in table.columns %}<th>{{ column.name }} [{{ unit_str(column.units) }}]</th>{% endfor %}</tr>
    </thead>
    <tbody></tbody>
</table>
```

`templates/results.html` line 21: replace `{% with filtered=false %}{% include "results_table.html" %}{% endwith %}` by `{% include "results_table.html" %}`. Lines 64 and 67: replace both `url_for('.results_table', object=g.object) | tojson` by `object_table_url(g.object, 'contributions') | tojson`.

`templates/utils.html` `plotscripts`: add the line before `bgplots.js`:

```html
<script src="{{ url_for('static', filename='bgtables.js') }}"></script>
```

`static/bgplots.js`: replace the comment and function `filteredTable` (lines ~912-952) by:

```js
    /* Keep the contributions table in `div` filtered like `dash`: request its
     * rows from the table data endpoint `url` for each change, including the
     * first, as the page has only its headings. `div` has the class "loading"
     * until the rows arrive
     */
    function filteredTable(div, url, dash){
        if(typeof div === 'string')
            div = document.getElementById(div);
        let shown = null, request = 0;
        dash.onFilter((filters, json) => {
            if(json === shown)
                return;
            shown = json;
            const mine = ++request;
            div.classList.add('loading');
            bgtables.fetchJson(url, {filters: json, format: 'latex'})
                .then(data => {
                    if(mine === request)
                        bgtables.showContributions(div, data);
                })
                .catch(error => {
                    if(mine !== request)
                        return;
                    shown = null;
                    bgtables.contributionsError(div, error.message);
                })
                .finally(() => {
                    if(mine === request)
                        div.classList.remove('loading');
                });
        });
    }
```
Also change the comment above `filteredTable`'s caller at line ~620 ("see `filteredTable`") only if it mentions HTML (`grep -n "HTML" src/bgexplorer/application/static/bgplots.js`).

- [ ] **Step 7: Remove the old endpoint and convert the tests that pinned it**

1. `blueprints.py`: delete the handler `results_table` (the `@self.get('/<objid>/results_table')` block, ~17 lines) and the comment in `results()` that says "the rows come from results_table" (reword: "the rows come from the contributions table endpoint"). Leave `markupsafe` for Task 7's import sweep.
2. `relativeto.py`: remove `'results_table'` from `STICKY`.
3. `tests/test_app.py`: in `EXPECTED_STATUS` remove `'results_table'` from the tuple (`for ep in ('dashboard_json', 'spectrum_json')`).
4. `tests/test_budget.py::test_table_html` (lines 651-677): keep lines 651-659 (the page has headings, no rows). Replace lines 660-677 with:

```python
        self.assertIn(f'/tables/component/{self.a2.original_id}/contributions',
                      page)
        url = (f'/api/v1/versions/main/tables/component/'
               f'{self.a2.original_id}/contributions')
        data = self.client.get(url).get_json()
        self.assertEqual(data['columns'][1]['title'], 'Value [mdru]')
        self.assertIn('component depth2', [r['class'] for r in data['data']])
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
            f'/api/v1/versions/main/tables/component/'
            f'{self.a1.original_id}/contributions',
            query_string=dict(relativeto=str(self.a2.original_id))).get_json()
        labels = [r['cells'][0]['text'] for r in data['data']]
        self.assertIn('c2 label', labels)
        self.assertNotIn('c3', labels)
```
5. `tests/test_plotting.py::test_pages` (lines 212-214): replace the three lines with

```python
        data = self.client.get(f'/api/v1/versions/main/tables/component/'
                               f'{self.a1.original_id}/contributions').get_json()
        self.assertIn('component depth1', [r['class'] for r in data['data']])
```
6. `tests/test_unitcheck.py::test_page_reports_mismatch` (lines 426-429): replace with

```python
        response = self.client.get(f'/api/v1/versions/main/tables/component/'
                                   f'{self.comp.original_id}/contributions')
        self.assertEqual(response.status_code, 400)
        self.assertIn('not the display unit',
                      response.get_json()['error']['message'])
```
and update the comment above it ("its request for the rows is reported").

- [ ] **Step 8: Browser verification**

Append to `tests/test_browser.py` (after `TestPlotsInBrowser`; `Component`, `Assembly`, `Placement`, `HitEfficiency`, `EmissionSpec`, `EmissionSource`, `vc` are already imported there):

```python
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
```

Run: `PYTHONPATH=src BGEXPLORER_TEST_MONGODB_URI=mongodb://127.0.0.1:27017/bgx_plan06 /home/agent/workspace/.venv/bin/python -m pytest tests/test_browser.py -k "TestTablesInBrowser or test_dashboard_filters" -v` (one session at a time). `BrowserTestCase.open` fails the test on any console error or page error, so a JS typo shows up as a failure. `test_dashboard_filters` already drives the table through the dashboard filters and reads `#resultstable tbody td:first-child`, so it is the regression test for `filteredTable`. The tests are skipped (not failed) when Playwright or Chromium is missing; then use the fallback:

*Manual fallback (Playwright MCP).* Create `serve_tables.py` in the worktree root (do not commit it):

```python
from werkzeug.serving import run_simple
from tests.test_table_data import TableFixture

TableFixture.setUpClass()
fixture = TableFixture('run')
fixture.setUp()
print('results:', fixture.url('component.results', object=fixture.a2))
run_simple('127.0.0.1', 5057, TableFixture.app, threaded=True)
```
Run it in the background with `PYTHONPATH=src:. BGEXPLORER_TEST_MONGODB_URI=mongodb://127.0.0.1:27017/bgx_plan06 /home/agent/workspace/.venv/bin/python serve_tables.py`. In the browser MCP: `browser_navigate` to `http://127.0.0.1:5057<results path>`, `browser_wait_for` the text `a2`, `browser_snapshot` (rows `a2`, `a1`, `c1`, `c2`; value cells non-empty), `browser_console_messages` with level `error` (expect none), and click a label in the budget plot to see the "Only the N of M source terms" note appear. Stop the server and delete `serve_tables.py` afterwards. The other tasks reuse this procedure with their own URLs.

- [ ] **Step 9: Run the touched tests, then commit**

One pytest session each, in turn: `tests/test_table_data.py`, `tests/test_budget.py -k table_html`, `tests/test_plotting.py -k test_pages`, `tests/test_unitcheck.py -k test_page_reports_mismatch`, `tests/test_app.py -k "Smoke or smoke"` only if cheap (see `tests/test_app.py` for the class names; the smoke test must not hit the removed `results_table`). Commit: `git add -A && git commit -m "Serve the contributions table as typed data rendered by bgtables.js"`.

## Task 3: Bill of materials

The BOM page already loads its rows with `fetch` into a DataTable that reads the DOM, so the move is small: the JSON replaces the HTML and `bgtables.fill` builds the same `<tr>`s. The model, `bom(obj)`, is unchanged.

**Files:**
- Modify: `application/tables.py`, `application/table_api.py`, `application/blueprints.py` (delete `billofmaterials_rows`, lines ~632-640), `templates/view_billofmaterials.html`, `tests/test_table_data.py`, `tests/test_bom.py`, `tests/test_browser.py`
- Delete: `application/templates/bom_rows.html`

**Interfaces:**
- Produces: `tables.bom_cell(value, fmt)`, `tables.bom_table(obj, fmt)`; table `billofmaterials` for kind `component`: columns from `bom_columns(version)` (`key`, `title`, `visible`, `group`, `units`), row id `'<placement ids>.<component id>'`, row class `bom-assembly` when the row has children.
- Consumes: `models.budget.bom`, `Link`; Task 2's `bgtables.fetchJson`/`fill`.

- [ ] **Step 1: Write the failing tests**

Append to `tests/test_table_data.py` (imports: `from bgexplorer.application import tables`, `from bgexplorer.models.budget import Link`; `json` and `unittest` are already imported):

```python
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
        self.assertEqual(self.table(self.assay, 'billofmaterials').status_code,
                         404)
```
(add `from bgexplorer.models.budget import bom` too). 
Run `.../python -m pytest tests/test_table_data.py -k "Bom" -v`: expect failures (`tables.bom_cell` missing, 404).

- [ ] **Step 2: Add the BOM builders to `tables.py`**

Imports to add: `import numpy as np` and `from ..models.budget import bom, bom_columns`. Append:

```python
def link_part(link):
    """ A bom ``Link`` as a part: a page of ours, an external page (http/https
    only, whatever the model holds), or plain text """
    if link.endpoint:
        href = flask.url_for(f'{link.endpoint}.{link.view}', objid=link.id,
                             relativeto=link.relativeto)
        return td.part(link.text, href)
    if link.url and link.url.startswith(('http://', 'https://')):
        return td.part(link.text, link.url, external=True)
    return td.part(link.text, css='text-secondary')


def bom_cell(value, fmt):
    """ A bill-of-materials cell: None, text, a number, a Quantity or a tuple
    of Links, as in the old bom_rows.html """
    if value is None or (isinstance(value, tuple) and not value):
        return td.cell(None, '')
    if isinstance(value, str):
        return td.cell(value, value, sort=value.lower(), css='bom-text',
                       title=value)
    if isinstance(value, (int, float, np.integer, np.floating)):
        x = td.finite(value)
        return td.cell(x, '' if x is None else f'{x:.4g}', css='bom-number')
    if hasattr(value, 'm'):
        return td.cell(td.mode_of(value), td.magnitude_text(value.m, fmt),
                       sort=td.sort_value(value), css='bom-number')
    text = '; '.join(link.text for link in value)
    return td.parts_cell([link_part(link) for link in value], 'lines', text,
                         css='bom-text', title=text)


def bom_table(obj, fmt):
    result = bom(obj)
    columns = [td.column(c.key, f'{c.label} [{c.units}]' if c.units else c.label,
                         sortable=False, visible=c.visible, group=c.group,
                         units=c.units)
               for c in result.columns]
    rows = []
    for entry in result.rows:
        cells = [td.cell(entry.outline, entry.outline) if c.key == 'outline'
                 else bom_cell(entry.cells[c.key], fmt)
                 for c in result.columns]
        rows.append(td.row('.'.join((*entry.key.placement_ids,
                                      entry.key.component)),
                           cells, css='bom-assembly' if entry.has_children
                           else None))
    return td.envelope(fmt, columns, rows)
```
(`bom_columns` is not needed here; drop it from the import if nothing else uses it.)

- [ ] **Step 3: Register the table**

In `table_api.py`, above `register`:

```python
@object_table('billofmaterials', ('component',))
def billofmaterials_table(obj, fmt, version):
    return tables.bom_table(obj, fmt)
```
Run Step 1's tests again: expect them to pass.

- [ ] **Step 4: Move the page to the endpoint**

`templates/view_billofmaterials.html`:

1. Line 7: `data-rows-url="{{ object_table_url(g.object, 'billofmaterials', relativeto=None) }}"`.
2. In `pagescripts`, after the `buttons.colVis.min.js` tag add `<script src="{{ url_for('static', filename='bgtables.js') }}"></script>` (Task 4 moves this tag into `datatable.scripts()` and removes it here).
3. Replace the `fetch(...)` chain's first two links, i.e. everything from `fetch(table.dataset.rowsUrl)` through `table.tBodies[0].innerHTML = html;`, with:

```js
    bgtables.fetchJson(table.dataset.rowsUrl, {format: 'plain'}).then(function (data) {
        bgtables.fill(table.tBodies[0], data.data);
```
The `status.remove()`, hidden-column logic, `new DataTable(...)`, export options and the `.catch` stay as they are (`fetchJson` rejects with the API's error message, which the `.catch` shows).

Delete `templates/bom_rows.html` and the `billofmaterials_rows` handler in `blueprints.py` (the `billofmaterials` page handler stays). The `bom` import in `blueprints.py` is still needed only if something else uses it; `grep -n "\bbom(" src/bgexplorer/application/blueprints.py` and remove the name from the import if not (Task 7 sweeps what is left).

- [ ] **Step 5: Convert `tests/test_bom.py`**

Replace the helper `page` (lines ~331-335) and the four row tests with:

```python
    # the page and its rows
    def page(self, obj, **kwargs):
        return self.client.get(self.url(
            'component.billofmaterials', objid=str(obj.original_id), **kwargs))

    def rows(self, obj):
        return self.client.get(
            f'/api/v1/versions/main/tables/component/{obj.original_id}'
            '/billofmaterials')
```
`test_page`: add, after the existing assertions, `self.assertIn(f'/tables/component/{self.a2.original_id}/billofmaterials', html)`.

```python
    def test_rows(self):
        response = self.rows(self.a2)
        self.assertEqual(response.status_code, 200)
        data = response.get_json()
        self.assertEqual(len(data['data']), 6)
        self.assertEqual(
            [r['class'] for r in data['data']].count('bom-assembly'), 2)
        hrefs = {p['href'] for r in data['data'] for c in r['cells']
                 for p in c.get('parts', []) if 'href' in p}
        texts = {c['text'] for r in data['data'] for c in r['cells']}
        for obj in (self.a1, self.c1, self.c3):
            self.assertIn(self.url('component.view',
                                   objid=str(obj.original_id)), hrefs)
        self.assertIn(self.url('emissionspec.view',
                               objid=str(self.assay.original_id)), hrefs)
        self.assertIn(
            self.url('component.sourceterms', objid=str(self.c1.original_id),
                     relativeto=str(self.a2.original_id)), hrefs)
        self.assertIn('3 (0 w/o hiteff)', texts)
        self.assertIn('https://example.com/x1', hrefs)
        self.assertIn('copper assay (Smith 2020)', texts)

    def test_unsafe_link(self):
        # the model rejects these, but the endpoint doesn't rely on that
        self.c3.purchaseinfo = PurchaseInfo(vendor='Evil')
        self.c3.save()
        Component._get_collection().update_one(
            {'_id': self.c3.id},
            {'$set': {'purchaseinfo.link': 'javascript:alert(1)'}})
        text = self.rows(self.a2).get_data(as_text=True)
        self.assertIn('Evil', text)
        self.assertNotIn('javascript:', text)

    def test_text_is_data(self):
        # markup in a description is sent as text, never as part of a
        # document; the browser test checks that it is shown as text too
        self.c3.description = '<script>alert(1)</script>'
        self.c3.save()
        response = self.rows(self.a2)
        self.assertEqual(response.mimetype, 'application/json')

    def test_unknown_component(self):
        unknown = Component(name='x', original_id=ObjectId())
        self.assertEqual(self.page(unknown).status_code, 404)
        self.assertEqual(self.rows(unknown).status_code, 404)
```
and delete the old `rows=True` branches.

- [ ] **Step 6: Browser test**

Add to `TestTablesInBrowser` (Task 2):

```python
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
```

- [ ] **Step 7: Run and commit**

One session at a time: `tests/test_table_data.py`, `tests/test_bom.py`, then `tests/test_browser.py -k test_bom` (manual fallback of Task 2, Step 8, at `component.billofmaterials` of `fixture.a2`: wait for text `Outline`, snapshot shows six rows, no console errors). Commit: `git add -A && git commit -m "Serve the bill of materials as typed data"`.

## Task 4: Overview tables

Moves `overview_data` (the four overview pages) to `GET /api/v1/versions/<v>/tables/<kind>` and replaces the checkbox-plus-`c: [[html, sort]]` DataTables setup in `datatable.html` with `bgtables.dataTable`. The reference picker (`?embedded=1`) keeps its in-page rows until Task 5, so `overview_rows.html`, `overview_queryset` and `OVERVIEW_FIELDS` stay for now.

**Files:**
- Modify: `application/tables.py`, `application/table_api.py`, `application/blueprints.py` (delete `overview_data`), `static/bgtables.js`, `templates/datatable.html`, `templates/view_billofmaterials.html`, the four `templates/overview_*.html`, `tests/test_table_data.py`, `tests/test_app_components.py`, `tests/test_admin.py`, `tests/test_caching.py`, `tests/test_app_activatedmaterial.py`, `tests/test_browser.py`

**Produces:** `GET /api/v1/versions/<v>/tables/<kind>[?owned=1][&format=]` with `kind` in `component | emissionspec | hitefficiency | activatedmaterial`; envelope `{format, columns, data}` where each row is `{id: <original_id>, class, cells}`. Template globals `overview_table_url(clsname, **query)` (Task 1) and `overview_headings(clsname)`. JS `bgtables.dataTable(table, url, serverSide)` and `bgtables.state` (`{table, selected, rowTexts}`).

- [ ] **Step 1: Write the failing tests**

Add to `tests/test_table_data.py`:

```python
class TestOverviewTables(TableFixture):
    def overview(self, kind, **query):
        response = self.get(f'/tables/{kind}', **query)
        self.assertEqual(response.status_code, 200)
        return response.get_json()

    def cells(self, data, name, column=0):
        return [r['cells'] for r in data['data']
                if r['cells'][column]['text'] == name][0]

    def test_component(self):
        data = self.overview('component')
        self.assertEqual([c['title'] for c in data['columns']],
                         ['Name', 'Hierarchy', 'Description', 'Material',
                          'Mass (kg)', 'Confidence', 'Part', 'Modified'])
        self.assertEqual(len(data['data']), 5)
        row = [r for r in data['data'] if r['cells'][0]['text'] == 'c1'][0]
        self.assertEqual(row['id'], str(self.c1.original_id))
        self.assertEqual(row['class'], 'component')
        cells = row['cells']
        self.assertEqual(cells[0]['href'], self.url(
            'component.view', objid=str(self.c1.original_id)))
        self.assertEqual(cells[2]['text'], 'a copper part')
        self.assertEqual(cells[3]['text'], 'copper')
        self.assertEqual(cells[4]['text'], '2')
        self.assertEqual(cells[4]['sort'], 2.0)
        self.assertEqual(cells[6]['text'], 'Acme X-1')
        self.assertIsInstance(cells[7]['sort'], float)
        a2 = [r for r in data['data'] if r['cells'][0]['text'] == 'a2'][0]
        self.assertEqual(a2['class'], 'component assembly')

    def test_mass_sort_is_in_kg(self):
        self.c2.mass = '500 g'
        self.c2.save()
        cells = self.cells(self.overview('component'), 'c2')
        self.assertEqual(cells[4]['sort'], 0.5)

    def test_emissionspec(self):
        data = self.overview('emissionspec')
        titles = [c['title'] for c in data['columns']]
        self.assertEqual(titles[:2], ['Name', 'Sample'])
        self.assertEqual(titles[-3:], ['Measurement', 'Reference', 'Modified'])
        self.assertEqual(sorted(titles[2:-3]), ['Co60', 'K40', 'Th232'])
        self.assertEqual(
            [c['key'] for c in data['columns'] if c['key'].startswith('source:')],
            [f'source:{t}' for t in titles[2:-3]])
        th = 2 + titles[2:-3].index('Th232')
        cells = self.cells(data, 'copper assay')
        self.assertEqual(cells[th]['sort'], 0.01)
        self.assertEqual(cells[th]['class'], 'emissionrate')
        self.assertIn('10', cells[th]['text'])
        self.assertEqual(cells[-2]['text'], 'Smith 2020')
        self.assertEqual(cells[2 + titles[2:-3].index('K40')]['sort'] is not None,
                         True)
        e2 = self.cells(data, 'e2')
        self.assertEqual(e2[2 + titles[2:-3].index('Co60')]['text'], '')

    def test_owned_specs(self):
        self.c1.add_owned_spec(EmissionSpec(name='c1 own', sources=[
            EmissionSource(name='Th232', rate='1 mBq/kg')]))
        names = [r['cells'][0]['text']
                 for r in self.overview('emissionspec')['data']]
        self.assertNotIn('c1 own', names)
        cells = self.cells(self.overview('emissionspec', owned=1), 'c1 own')
        self.assertEqual(cells[0]['badge'], 'c1')
        self.assertEqual(cells[0]['badge_title'], 'Belongs to c1')

    def test_hitefficiency(self):
        data = self.overview('hitefficiency')
        titles = [c['title'] for c in data['columns']]
        self.assertEqual(titles[:5], ['Source', 'Location', 'Nprimaries',
                                      'Primary', 'Multiplier'])
        self.assertEqual(len(data['data']), 6)
        cells = [r['cells'] for r in data['data']
                 if r['cells'][0]['text'] == 'K40'][0]
        self.assertEqual(cells[1]['text'], 'c1')
        self.assertEqual(cells[2]['text'], 'N/A')

    def test_activatedmaterial(self):
        data = self.overview('activatedmaterial')
        self.assertEqual([c['title'] for c in data['columns']],
                         ['Name', 'Material', 'Isotopes', 'Reference',
                          'Modified'])
        cells = self.cells(data, 'Cu')
        self.assertEqual(cells[1]['text'], 'copper')
        self.assertEqual(cells[2]['text'], 'Co60')

    def test_text_is_data(self):
        self.c1.description = '<b>x</b> & "y"'
        self.c1.save()
        text = self.cells(self.overview('component'), 'c1')[2]['text']
        self.assertEqual(text, '<b>x</b> & "y"')

    def test_format_and_errors(self):
        self.assertEqual(self.overview('component', format='latex')['format'],
                         'latex')
        self.assertEqual(self.get('/tables/component', format='html')
                         .status_code, 400)
        self.assertEqual(self.get('/tables/nonsense').status_code, 404)
        self.assertEqual(self.get('/tables/component', version='nope')
                         .status_code, 404)

    def test_etag(self):
        response = self.get('/tables/component')
        etag = response.headers['ETag']
        again = self.client.get(f'{API}/versions/main/tables/component',
                                headers={'If-None-Match': etag})
        self.assertEqual(again.status_code, 304)
        self.c1.description = 'changed'
        self.c1.save()
        self.assertEqual(self.get('/tables/component').status_code, 200)
        self.assertNotEqual(self.get('/tables/component').headers['ETag'], etag)
```

Run `tests/test_table_data.py -k TestOverviewTables`: expect 404 failures.

- [ ] **Step 2: Add the overview builders to `tables.py`**

Imports to add: `from ..models.settings import get_settings`, `from ..models.roles import Role, deferred_fields, fields_with`, `from .common import pretty_date`. Append:

```python
def overview_queryset(cls, version, owned=False):
    """ The documents of an overview table: the listing fields only, and the
    specs that belong to one component only on request """
    docs = cls.select_version(version).exclude(*deferred_fields(cls))
    if kind_of(cls) == 'emissionspec' and not owned:
        docs = docs(owner=None)
    fields = fields_with(cls, Role.OVERVIEW)
    return docs.only(*fields) if fields else docs


def overview_columns(kind, version):
    """ ``[column]`` of an overview table; a column per source name for specs
    and a column per extra column of the settings for hit efficiencies """
    def make(*pairs, sortable=True):
        return [td.column(key, title, sortable=sortable) for key, title in pairs]

    if kind == 'component':
        return make(('name', 'Name'), ('hierarchy_level', 'Hierarchy'),
                    ('description', 'Description'), ('material', 'Material'),
                    ('mass', 'Mass (kg)'), ('confidence_rating', 'Confidence'),
                    ('purchaseinfo', 'Part'), ('modified', 'Modified'))
    if kind == 'emissionspec':
        names = sorted(EmissionSpec.select_version(version)
                       .distinct('sources.name'))
        return (make(('name', 'Name'), ('sample', 'Sample'))
                + [td.column(f'source:{name}', name) for name in names]
                + make(('measurement', 'Measurement'),
                       ('publication', 'Reference'), ('modified', 'Modified')))
    if kind == 'hitefficiency':
        extra = get_settings(version, create=True).hiteffdbconfig.extra_columns
        return (make(('source', 'Source'), ('location', 'Location'),
                     ('nprimaries', 'Nprimaries'), ('primary', 'Primary'),
                     ('multiplier', 'Multiplier'))
                + [td.column(f'extra:{name}', name) for name in extra])
    if kind == 'activatedmaterial':
        return make(('name', 'Name'), ('material', 'Material'),
                    ('isotopes', 'Isotopes'), ('publication', 'Reference'),
                    ('modified', 'Modified'))
    raise KeyError(kind)


def _join(*items):
    return ' '.join(str(item) for item in items if item)


def _modified_cell(modified):
    return td.cell(modified.isoformat(), pretty_date(modified),
                   sort=modified.timestamp(),
                   title=modified.strftime('%Y-%m-%d %H:%M:%S'))


def _reference_cell(publication):
    """ Organisation, linked label and details of a ``PublicationInfo``, the
    full reference as the tooltip """
    if not publication:
        return td.cell(None, '')
    parts = []
    if publication.org:
        parts.append(td.part(publication.org))
    label = publication.shortlabel or publication.url
    if label:
        url = publication.url
        safe = url and url.startswith(('http://', 'https://'))
        parts.append(td.part(label, url if safe else None, external=bool(safe)))
    if publication.details:
        parts.append(td.part(f'({publication.details})'))
    if not parts:
        return td.cell(None, '')
    return td.parts_cell(parts, 'inline', ' '.join(p['text'] for p in parts),
                         title=publication.reference)


def _name_cell(doc, kind, fmt):
    extra = {}
    if getattr(doc, 'description', None):
        extra['note'] = doc.description
    owner = getattr(doc, 'owner', None)
    if owner:
        extra['badge'] = owner.name
        extra['badge_title'] = f'Belongs to {owner.name}'
    return td.link_cell(doc.name, view_url(kind, doc), **extra)


def component_row(c, fmt, names=()):
    purchase = c.purchaseinfo
    mass = c.mass.to('kg').m if c.mass is not None else None
    cells = [
        td.link_cell(c.name, view_url('component', c)),
        td.format_cell(c.hierarchy_level, fmt),
        td.format_cell(c.description or '', fmt),
        td.format_cell(c.material or '', fmt),
        td.cell(td.finite(mass), '' if mass is None else f'{mass:.3g}'),
        td.format_cell(c.confidence_rating, fmt),
        td.cell(None, _join(purchase.vendor, purchase.partnum,
                            purchase.batch and f'batch {purchase.batch}')
                if purchase else ''),
        _modified_cell(c.modified)]
    css = 'component assembly' if (c.hierarchy_level or 0) > 1 else 'component'
    return td.row(str(c.original_id), cells, css=css)


def _rate_cell(source, fmt):
    if source is None:
        return td.cell(None, '')
    text = get_fromstr(source.rate) or td.quantity_text(source.rate, fmt)
    css = 'emissionrate autosource' if source.generated_from else 'emissionrate'
    return td.cell(td.mode_of(source.rate), text,
                   sort=td.source_sort_value(source.rate), css=css)


def _sample_text(spec):
    sample = getattr(spec, 'sample', None)
    if not sample:
        return ''
    text = _join(sample.material, sample.vendor, sample.partnum)
    return f'{text} (batch {sample.batch})' if sample.batch else text


def emissionspec_row(spec, fmt, names=()):
    measurement = getattr(spec, 'measurement', None)
    cells = [_name_cell(spec, 'emissionspec', fmt),
             td.cell(None, _sample_text(spec))]
    cells += [_rate_cell(spec.sourcemap.get(name), fmt) for name in names]
    cells += [td.cell(None, _join(measurement.institution, measurement.technique)
                      if measurement else ''),
              _reference_cell(spec.publication),
              _modified_cell(spec.modified)]
    css = 'spec assay' if 'sample' in spec._fields else 'spec'
    return td.row(str(spec.original_id), cells, css=css)


def hitefficiency_row(h, fmt, names=()):
    nprimaries = str(h.nprimaries) if h.nprimaries else 'N/A'
    if h.biasweight:
        nprimaries += f' biasweight={h.biasweight:.2g}'
    cells = [td.link_cell(h.source, view_url('hitefficiency', h)),
             td.format_cell(h.location, fmt),
             td.cell(None, nprimaries),
             td.cell(None, _join(h.primary_particle, h.primary_spectrum)),
             td.cell(None, h.norm.name if h.norm else '')]
    cells += [td.format_cell(getattr(h, name, None), fmt) for name in names]
    return td.row(str(h.original_id), cells, css='hiteff')


def activatedmaterial_row(m, fmt, names=()):
    publication = m.publication
    cells = [_name_cell(m, 'activatedmaterial', fmt),
             td.format_cell(m.material or '', fmt),
             td.cell(None, ', '.join(i.isotope for i in m.isotopes)),
             _reference_cell(publication),
             _modified_cell(m.modified)]
    return td.row(str(m.original_id), cells, css='activatedmaterial')


OVERVIEW_ROWS = {'component': component_row, 'emissionspec': emissionspec_row,
                 'hitefficiency': hitefficiency_row,
                 'activatedmaterial': activatedmaterial_row}


def overview_table(kind, version, fmt, owned=False):
    columns = overview_columns(kind, version)
    names = [c['key'].partition(':')[2] for c in columns if ':' in c['key']]
    build = OVERVIEW_ROWS[kind]
    rows = [build(doc, fmt, names)
            for doc in overview_queryset(TABLE_CLASSES[kind], version, owned)]
    return td.envelope(fmt, columns, rows)
```
Also add `from ..models.fields import get_fromstr` to the imports. Notes for the implementer: `Component.modified`/`original_id`/`version_tags` are in the OVERVIEW set (plan 02), so `.only()` covers every attribute read above; the Recorder test of Task 5, Step 1 enforces that. `sourcemap`, `generated_from`, `Publication.reference` and `Component.purchaseinfo.batch` are the names the old `overview_rows.html` used; if a name differs in the model, the template is the authority: `grep -n "sourcemap\|generated_from\|batch" src/bgexplorer/application/templates/overview_rows.html`. An `EmissionSpec` row reads `spec.owner`, which loads the owner (one query per owned spec); that is the old cost, and only `?owned=1` has such rows.

- [ ] **Step 3: Register the route and the heading global**

In `table_api.py`, inside `register(api)`, next to the other route:

```python
    @api.get('/versions/<active_version>/tables/<kind>')
    @api_errors
    def table_overview(kind):
        if kind not in tables.TABLE_CLASSES:
            raise APIError(f'No table data for {kind!r}', 404)
        return flask.jsonify(tables.overview_table(
            kind, flask.g.active_version, requested_format(),
            owned=bool(flask.request.args.get('owned'))))

    @api.app_template_global()
    def overview_headings(clsname):
        return [c['title'] for c in
                tables.overview_columns(clsname, flask.g.active_version)]
```
Run Step 1's tests: expect them to pass.

(The module `tests/test_table_data.py` needs `EmissionSource` and `EmissionSpec` at module level for `test_owned_specs`: change its import to `from bgexplorer.models.emissionspec import EmissionSource, EmissionSpec, SourceCategory`.)

- [ ] **Step 4: `bgtables.dataTable` and the shared selection state**

In `static/bgtables.js`, add before the `return {...}` of the module:

```js
    /* What the bulk bar of datatable.html works on: the table, the ids of the
     * selected rows and their cell text (for the CSV export), however far the
     * table is scrolled */
    const state = {table: null, selected: new Set(), rowTexts: new Map()};

    function updateBar(){
        const bar = document.getElementById('bulk-bar');
        if(!bar)
            return;
        bar.style.visibility = state.selected.size ? 'visible' : 'hidden';
        document.getElementById('bulk-count').textContent =
            state.selected.size + ' selected';
    }

    function tableError(table, xhr, status, error){
        const body = xhr.responseJSON;
        const message = (body && body.error && body.error.message)
            || (xhr.status + ' ' + (error || status));
        const alert = node('div', 'alert alert-danger',
                           'Could not load the table: ' + message);
        table.before(alert);
    }

    /* The request of a server-side table. The response has no checkbox
     * column, so the column of an order is one less than DataTables thinks;
     * the list of columns is not sent */
    function serverParams(params){
        const request = {draw: params.draw, start: params.start,
                         length: params.length,
                         'search[value]': params.search.value};
        (params.order || []).forEach((order, i) => {
            request[`order[${i}][column]`] = order.column - 1;
            request[`order[${i}][dir]`] = order.dir;
        });
        return request;
    }

    /* The DataTables columns of `table`: the selection checkbox, then one
     * column per heading whose rows are the `cells` of the response */
    function dataColumns(table){
        const columns = [{data: null, defaultContent: '', orderable: false,
                          searchable: false, className: 'select-checkbox'}];
        const heads = table.tHead.rows[0].cells;
        for(let i = 1; i < heads.length; i++){
            columns.push({
                data: null,
                orderable: heads[i].dataset.orderable !== 'false',
                render: function(data, type, row){
                    const cell = row.cells[i - 1];
                    if(type === 'sort' || type === 'type')
                        return cell.sort === null || cell.sort === undefined
                            ? '' : cell.sort;
                    if(type === 'filter')
                        return cellText(cell);
                    return esc(cell.text);
                },
                createdCell: function(td, data, row){
                    const cell = row.cells[i - 1];
                    styleCell(td, cell);
                    td.replaceChildren(cellNode(cell));
                }
            });
        }
        return columns;
    }

    /* Turn `table` (headings only, the first one the select-all checkbox)
     * into a DataTable that gets its rows from the table endpoint `url`.
     * Client-side, all rows are fetched and ordered and searched by their
     * typed `sort` and `text`; server-side the endpoint pages, orders and
     * searches. Rows are selected with Select. */
    function dataTable(table, url, serverSide){
        const dt = state.table = new DataTable(table, {
            ajax: {url: url, dataSrc: 'data',
                   data: serverSide ? serverParams : undefined,
                   error: (xhr, status, error) =>
                       tableError(table, xhr, status, error)},
            serverSide: serverSide, processing: true,
            columns: dataColumns(table), rowId: 'id',
            createdRow: function(tr, row){
                if(row.class)
                    tr.classList.add(...row.class.split(' '));
                tr.dataset.original_id = row.id;
            },
            scroller: true, deferRender: true, scrollCollapse: false,
            paging: true, scrollY: 'calc(100vh - 245px)',
            select: {style: 'multi', selector: 'td:first-child', info: false}
        });
        // Select only restores the selection of rows still drawn
        dt.on('draw', function(){
            document.querySelectorAll('.select-all')
                .forEach(box => { box.checked = false; });
            dt.rows().every(function(){
                if(state.selected.has(this.id()))
                    this.select();
            });
        });
        dt.on('select', function(e, api, type, indexes){
            if(type !== 'row')
                return;
            api.rows(indexes).every(function(){
                state.selected.add(this.id());
                state.rowTexts.set(this.id(), this.data().cells.map(cellText));
            });
            updateBar();
        });
        dt.on('deselect', function(e, api, type, indexes){
            if(type !== 'row')
                return;
            api.rows(indexes).ids().each(function(id){
                state.selected.delete(id);
                state.rowTexts.delete(id);
            });
            updateBar();
        });
        return dt;
    }
```
and add `dataTable: dataTable, state: state` to the returned object. A server-side table's `columns[i].orderable` follows the heading's `data-orderable`, set by `datatable.render(..., unsortable=...)`.

- [ ] **Step 5: Templates**

`templates/datatable.html`:

1. In `scripts()`, after the `datatables.select.min.js` tag add `<script src="{{ url_for('static', filename='bgtables.js') }}"></script>`. Remove the explicit `bgtables.js` tag that Task 3 put in `view_billofmaterials.html` (it loads `datatable.scripts(...)`; check with `grep -n "datatable.scripts" src/bgexplorer/application/templates/view_billofmaterials.html`; if it calls `scripts(initialize=false)` the tag is still loaded, as it is outside the `initialize` block).
2. Replace the whole `{%- if initialize %} ... {% endif -%}` block (lines 27-130) with:

```html
{%- if initialize %}
<script>
    // a table with `data-ajax-url` gets its rows as typed json from a table
    // endpoint (bgtables.dataTable); with `data-server-side` the endpoint also
    // pages, sorts and searches them. Other tables are plain DataTables.
    if (typeof DataTable !== 'undefined') {
        document.querySelectorAll("table.datatable").forEach(function(table) {
            if (table.dataset.ajaxUrl) {
                bgtables.dataTable(table, table.dataset.ajaxUrl, table.dataset.serverSide === '1');
            } else {
                new DataTable(table, {columnDefs: [{targets: 0, orderable: false, searchable: false}]});
            }
        });
    }
    var _bulkBar = document.getElementById('bulk-bar');
    if (_bulkBar) {
        var _csrf = "{{ csrf_token() }}";
        var _base = window.location.pathname.replace(/\/$/, '');
        document.addEventListener('change', function(e) {
            if (e.target.classList.contains('select-all') && bgtables.state.table) {
                var checked = e.target.checked;
                document.querySelectorAll('.select-all').forEach(function(cb) { cb.checked = checked; });
                var rows = bgtables.state.table.rows({search: 'applied'});
                checked ? rows.select() : rows.deselect();
            }
        });
        var _deleteModal = new bootstrap.Modal(document.getElementById('bulk-delete-modal'));
        document.getElementById('bulk-delete').addEventListener('click', function() {
            document.getElementById('bulk-delete-count').textContent = bgtables.state.selected.size;
            _deleteModal.show();
        });
        document.getElementById('bulk-delete-confirm').addEventListener('click', async function() {
            _deleteModal.hide();
            await fetch(_base + '/bulk/delete', {method: 'POST', headers: {'Content-Type': 'application/json', 'X-CSRFToken': _csrf}, body: JSON.stringify({ids: [...bgtables.state.selected]})});
            location.reload();
        });
        document.getElementById('bulk-clone').addEventListener('click', async function() {
            await fetch(_base + '/bulk/clone', {method: 'POST', headers: {'Content-Type': 'application/json', 'X-CSRFToken': _csrf}, body: JSON.stringify({ids: [...bgtables.state.selected]})});
            location.reload();
        });
        document.getElementById('bulk-export').addEventListener('click', function() {
            var quote = function(text) { return '"' + text.replace(/"/g, '""') + '"'; };
            var headers = Array.from(document.querySelectorAll('table.datatable thead th')).slice(1).map(function(th) { return quote(th.textContent.trim()); }).join(',');
            var rows = Array.from(bgtables.state.selected).map(function(id) { return bgtables.state.rowTexts.get(id).map(quote).join(','); });
            var a = document.createElement('a');
            a.href = URL.createObjectURL(new Blob([[headers].concat(rows).join('\n')], {type: 'text/csv'}));
            a.download = 'export.csv';
            a.click();
        });
    }
</script>
{% endif -%}
```
3. The comment above `render` becomes `{#- with `ajax_url`, the rows are the typed json of that table endpoint. `unsortable` are the indexes of the headings that can't be sorted -#}`.
4. Replace the `overview` macro with:

```html
{#- an overview table. In a reference picker (`embedded`) its rows are in the
    page, otherwise they come from the `overview` table endpoint -#}
{% macro overview(headings, rows, clsname) %}
{%- if request.args.get('embedded') %}
{%- call render(headings, bulk=true) %}{{ rows }}{% endcall %}
{%- else %}
{%- call render(headings, bulk=true, ajax_url=overview_table_url(clsname, owned=request.args.get('owned'), format='plain')) %}{% endcall %}
{%- endif %}
{% endmacro %}
```

The four overview templates build their headings from the endpoint's column list (one source of truth) and pass their class name:

- `overview_component.html`: replace the `{% set headers = [...] %}` and the `datatable.overview` line with `{{ datatable.overview(overview_headings('component'), rows.component(data), 'component') }}`.
- `overview_emissionspec.html`: `{{ datatable.overview(overview_headings('emissionspec'), rows.emissionspec(data), 'emissionspec') }}` (the `all_source_names()` set goes).
- `overview_hitefficiency.html`: `{{ datatable.overview(overview_headings('hitefficiency'), rows.hitefficiency(data), 'hitefficiency') }}` (the `settings.hiteffdbconfig.extra_columns` expression goes).
- `overview_activatedmaterial.html`: `{{ datatable.overview(overview_headings('activatedmaterial'), rows.activatedmaterial(data), 'activatedmaterial') }}`.

`blueprints.py`: delete the `overview_data` handler (lines ~340-348) and update the comment of `overview` to say "the table loads its rows from the `overview` table endpoint, unless it is embedded in a form's reference picker". `table_rows` stays for now (`sourceterm_data` uses it until Task 6).

- [ ] **Step 6: Convert the tests that pin `overview_data`**

`tests/test_app_components.py::test_overview_data`: replace the JSON part. The loop body becomes:

```python
                url = self.url(f'{clsname}.overview')
                html = self.html(self.client.get(url))
                self.assertIn(f'/tables/{clsname}?format=plain', html)
                self.assertNotIn('<tr class=', html)
                response = self.client.get(
                    f'/api/v1/versions/main/tables/{clsname}')
                self.assertEqual(response.status_code, 200)
                rows = response.get_json()['data']
                self.assertTrue(rows[0]['id'])
                self.assertTrue(any(row['cells'][0]['text'] == name
                                    for row in rows))
                picker = self.html(self.client.get(url + '?embedded=1'))
                self.assertIn('<tr class=', picker)
                self.assertNotIn('data-ajax-url="', picker)
```
and the sort-value block after it:

```python
        # the sort value of a mass is in kg, a spec has a column per source
        mass = self.client.get('/api/v1/versions/main/tables/component')
        c1 = [row for row in mass.get_json()['data']
              if row['cells'][0]['text'] == 'c1'][0]
        self.assertEqual(c1['cells'][4]['sort'], 1.0)
        spec = self.client.get(
            '/api/v1/versions/main/tables/emissionspec').get_json()['data'][0]
        self.assertEqual(spec['cells'][2]['sort'], 0.001)
```
The embedded assertions stay until Task 5. In the owned-specs test (`~line 371`):

```python
        # owned specs are only listed on request, and not in the picker
        overview = '/api/v1/versions/b/tables/emissionspec'

        def listed(**query):
            data = self.client.get(overview, query_string=query).get_json()
            return [row['cells'][0]['text'] for row in data['data']]
        self.assertNotIn('c1 own', listed())
        self.assertNotIn('>c1 own</a>', self.html(self.client.get(
            self.url('emissionspec.overview', 'b', embedded=1))))
        self.assertIn('c1 own', listed(owned=1))
```
`tests/test_admin.py::test_version_named_admin`: replace the two lines starting `data = self.client.get(self.url('component.overview_data'...` with

```python
        data = self.client.get('/api/v1/versions/admin/tables/component')
        self.assertIn('c1', [row['cells'][0]['text']
                             for row in data.get_json()['data']])
```
`tests/test_caching.py::test_table_data`: the first URL of the tuple becomes `'/api/v1/versions/main/tables/component'`.

`tests/test_app_activatedmaterial.py::test_overview_and_view`: replace the `data = ...overview_data...` block with

```python
        self.assertIn('/tables/activatedmaterial?format=plain', html)
        rows = self.client.get('/api/v1/versions/b/tables/activatedmaterial'
                              ).get_json()['data']
        texts = [cell['text'] for row in rows for cell in row['cells']]
        self.assertIn('Co60, Mn54', texts)
        self.assertIn('Cu ref', texts)
```
`tests/test_app.py` smoke test: `EXPECTED_STATUS` / `SKIP_ENDPOINTS` entries for `overview_data` (grep `overview_data` in `tests/`) are removed with the endpoint.

Run: `tests/test_table_data.py -k TestOverviewTables`, then `tests/test_app_components.py -k "overview or owned"`, `tests/test_admin.py -k admin`, `tests/test_caching.py -k table_data`, `tests/test_app_activatedmaterial.py -k overview`, one at a time.

- [ ] **Step 7: Browser test**

Add to `TestTablesInBrowser`:

```python
    def test_overview(self):
        self.c1.description = '<img src=x onerror="window.injected=1">'
        self.c1.save()
        page = self.open(self.url('component.overview'))
        link = '#dtable tbody td:nth-child(2) a'
        page.wait_for_selector(link)
        self.assertIn('c1', page.locator(link).all_inner_texts())
        self.assertEqual(page.locator('#dtable tbody img').count(), 0)
        self.assertIsNone(page.evaluate('window.injected'))
        # numbers sort as numbers
        page.locator('#dtable thead th', has_text='Mass (kg)').click()
        masses = [float(text) for text in page.locator(
            '#dtable tbody td:nth-child(6)').all_inner_texts() if text]
        self.assertEqual(masses, sorted(masses))
        # the search finds text of the cells, rows can be selected
        page.fill('#dtable_filter input', 'img')
        page.wait_for_function(
            "document.querySelectorAll('#dtable tbody tr').length === 1")
        page.locator('#dtable tbody td.select-checkbox').first.click()
        self.assertEqual(page.locator('#bulk-count').inner_text(),
                         '1 selected')
```
*Manual fallback.* With `serve_tables.py` of Task 2: `browser_navigate` to the component overview of the fixture, `browser_wait_for` text `c1`, `browser_snapshot` (rows present, headings as in the test), `browser_click` the first row's checkbox cell and check that the bar shows "1 selected", click "Export CSV" (no error), `browser_console_messages` level `error`: none. Repeat for the emissionspec overview (source columns), the hit efficiency overview and `activatedmaterial`.

- [ ] **Step 8: Run and commit**

One session at a time: `tests/test_table_data.py`, then the targeted runs of Step 6, `tests/test_roles.py -k Overview` (plan 02's test reads `overview_rows.html`, which still exists), `tests/test_browser.py -k "test_overview or test_results_table or test_bom"`. Commit: `git add -A && git commit -m "Serve the overview tables as typed data"`.

## Task 5: Reference picker

The picker (`forms.html` `loadReferenceSelector`) fetched the whole overview page with `?embedded=1` and put it in a modal. It now fetches the overview table endpoint of Task 4 and builds a plain table from the typed rows. With its last consumer gone, the `embedded` branch of every overview page, `overview_rows.html`, `overview_queryset` and `OVERVIEW_FIELDS` are deleted.

**Files:**
- Modify: `static/bgtables.js`, `templates/forms.html`, `templates/datatable.html` (`overview` macro), the four `templates/overview_*.html`, `application/blueprints.py`, `tests/test_table_data.py`, `tests/test_app_components.py`, `tests/test_app_activatedmaterial.py`, `tests/test_browser.py`, `tests/test_roles.py` (plan 02's `TestOverview`)
- Delete: `templates/overview_rows.html`

**Produces:** `bgtables.pickerTable(url) -> Promise<HTMLTableElement>`; picker buttons carry `data-url="<overview table endpoint>"`.

- [ ] **Step 1: Write the failing tests**

Add to `tests/test_table_data.py` (add `from bgexplorer.application import tables` and `from bgexplorer.models.roles import Role, fields_with` to its imports):

```python
class Recorder:
    """ A document that records the names of the attributes read from it """
    def __init__(self, doc, seen):
        self._doc = doc
        self._seen = seen

    def __getattr__(self, name):
        self._seen.add(name)
        return getattr(self._doc, name)


class TestOverviewFields(TableFixture):
    def test_component_row_reads_only_overview_fields(self):
        """ the overview loads components with `.only(OVERVIEW fields)`; a
        field read outside them would silently be None """
        from bgexplorer.models.component import Component
        seen = set()
        with self.app.test_request_context():
            flask.g.active_version = 'main'
            tables.component_row(Recorder(self.c1, seen), 'plain')
        self.assertTrue(seen)
        self.assertLessEqual(seen, set(fields_with(Component, Role.OVERVIEW)))

    def test_overview_rows_have_values_with_only(self):
        """ end to end: the endpoint's rows carry the fields it loads """
        cells = [r['cells'] for r in self.get('/tables/component')
                 .get_json()['data'] if r['cells'][0]['text'] == 'c1'][0]
        self.assertEqual(cells[3]['text'], 'copper')
        self.assertEqual(cells[6]['text'], 'Acme X-1')


class TestReferenceEndpoints(TableFixture):
    def test_reference_endpoints_have_tables(self):
        """ every `endpoint=` of a reference field is a table kind, so every
        reference picker has data to show """
        import pathlib
        import re
        models = pathlib.Path(tables.__file__).parents[1] / 'models'
        endpoints = set()
        for path in models.rglob('*.py'):
            endpoints |= set(re.findall(r"endpoint='(\w+)'", path.read_text()))
        self.assertTrue(endpoints)
        self.assertLessEqual(endpoints, set(tables.TABLE_CLASSES))
```
Run `tests/test_table_data.py -k "TestOverviewFields or TestReferenceEndpoints"`. The first two should already pass if Task 4's builders read only OVERVIEW fields; if `test_component_row_reads_only_overview_fields` fails, the failure names the extra attribute: add it to `Component`'s OVERVIEW role (plan 02) or stop reading it, then rerun.

- [ ] **Step 2: The picker table builder**

Add to `bgtables.js` before the `return`, and `pickerTable: pickerTable` to the returned object:

```js
    /* The table of a table endpoint as a plain, unattached table (headings
     * from `columns`, rows from `data`) for the reference picker; the caller
     * attaches it and makes it a DataTable. Rejects with the API's message. */
    function pickerTable(url){
        return fetchJson(url, {format: 'plain'}).then(data => {
            const table = node('table', 'table table-hover table-sm nowrap');
            const headings = node('tr');
            for(const column of data.columns)
                headings.appendChild(node('th', undefined, column.title));
            table.appendChild(node('thead', 'table-light'))
                .appendChild(headings);
            fill(table.appendChild(node('tbody')), data.data);
            return table;
        });
    }
```

- [ ] **Step 3: `forms.html`**

1. At the top of `formscripts()`, before the first `<script>`, add `<script src="{{ url_for('static', filename='bgtables.js') }}"></script>` (the module builds itself once, so pages that also load `datatable.scripts()` are fine).
2. Both picker buttons (lines ~150 and ~175): `data-url="{{ url_for(field.endpoint~'.overview',embedded=1) }}"` becomes `data-url="{{ overview_table_url(field.endpoint) }}"` (the second one has `url_for(field.endpoint~'.overview', embedded=1)` with a space; same replacement).
3. Replace the body of `loadReferenceSelector` after `modal.show();` (through the closing `});` of the `.then`) with:

```js
        var modalBody = document.getElementById("selectReferenceModalBody");
        modalBody.replaceChildren();
        bgtables.pickerTable(caller.dataset.url).then(table => {
            modalBody.replaceChildren(table);
            var dtable = new DataTable(table);
            // column headers aren't being set right, so brute-force it
            setTimeout(function(){
                dtable.columns.adjust().draw();
                modal.handleUpdate();
                }, 50);
            // update all the first-child links to set the value
            var cell = caller.parentNode;
            var input = cell.querySelector("input");
            // the name link is the first link in each row
            var links = Array.from(table.querySelectorAll("tbody tr")).map(row => row.querySelector("td a")).filter(Boolean);
            links.forEach(link => {
                link.onclick = function(){
                    event.preventDefault();
                    event.stopPropagation();
                    input.value = link.closest("tr").dataset.original_id;
                    if(caller.dataset.picker){
                        // referencepicker keeps its buttons to change or clear
                        cell.querySelector(".referencename").replaceChildren(link.cloneNode(true));
                    } else {
                        caller.remove();
                        cell.appendChild(link.cloneNode(true));
                    }
                    modal.hide();
                };
            });
        }).catch(error => {
            modalBody.textContent = 'Could not load the choices: ' + error.message;
        });
```

- [ ] **Step 4: Remove the embedded branches**

1. `templates/datatable.html`, macro `overview`: replace with

```html
{#- an overview table; its rows come from the `overview` table endpoint -#}
{% macro overview(headings, clsname) %}
{%- call render(headings, bulk=true, ajax_url=overview_table_url(clsname, owned=request.args.get('owned'), format='plain')) %}{% endcall %}
{% endmacro %}
```
2. Each `templates/overview_<kind>.html`: delete the `{%- import "overview_rows.html" as rows with context -%}` line, the `{%- set embedded = ... -%}` line, the `{%- if not embedded -%}` line and its matching `{%- endif -%}` (the one after the `{% endblock %}` of the last head block, just before `{% block pagecontent %}`), keeping the `{% extends %}` and the blocks between them. `pagecontent` becomes `{{ datatable.overview(overview_headings('<kind>'), '<kind>') }}` (the `rows.<kind>(data)` argument is gone).
3. `blueprints.py`: delete `overview_queryset()` (inside `_create_endpoints`), the class attribute `OVERVIEW_FIELDS` and the `data=` argument; the handler becomes

```python
        @self.get('/')
        def overview():
            # the table loads its rows from the `overview` table endpoint
            return flask.render_template(f'overview_{self.clsname}.html',
                                         cls=self.doc_cls)
```
Plan 02's edit of `overview_queryset` (the `FieldRole` alias) is superseded by `tables.overview_queryset`.
4. `git rm src/bgexplorer/application/templates/overview_rows.html`.
5. Plan 02's `tests/test_roles.py::TestOverview.test_overview_template_reads_only_loaded_fields` reads the deleted template: delete that test (`TestOverviewFields` of Step 1 is its replacement). Its other tests stay.

- [ ] **Step 5: Convert the tests that pin the embedded pages**

`tests/test_app_components.py::test_overview_data`: delete the three lines after `rows = ...`, i.e. `picker = ...`, `self.assertIn('<tr class=', picker)` and `self.assertNotIn('data-ajax-url="', picker)`; update the docstring to "the overview tables load their rows from the table endpoint". In the owned-specs test of Task 4 delete the `self.assertNotIn('>c1 own</a>', self.html(...embedded=1...))` statement (the endpoint is now the only source and `listed()` covers it).

`tests/test_app_activatedmaterial.py`: in `test_new` the assertion `self.assertIn(self.url('activatedmaterial.overview', 'b', embedded=1), html)` becomes `self.assertIn('/api/v1/versions/b/tables/activatedmaterial', html)`; delete `test_embedded_overview` (the picker is covered by the browser test).

Run, one at a time: `tests/test_table_data.py`, `tests/test_app_components.py -k "overview or owned"`, `tests/test_app_activatedmaterial.py`, `tests/test_roles.py`, `tests/test_app.py` (smoke test of every page; the overview pages must render without `data`).

- [ ] **Step 6: Browser test**

Add to `TestTablesInBrowser`:

```python
    def test_reference_picker(self):
        from bgexplorer.models.cosmogenic import ActivatedMaterial
        cu = ActivatedMaterial(name='Cu', material='copper').save()
        page = self.open(self.url('emissionspec.edit',
                                  type='cosmogenicactivation'))
        page.click('button.referenceSelector')
        link = '#selectReferenceModalBody tbody td a'
        page.wait_for_selector(link)
        self.assertEqual(page.locator(link).all_inner_texts(), ['Cu'])
        page.click(link)
        page.wait_for_selector('#selectReferenceModal', state='hidden')
        self.assertEqual(page.input_value('#material'), str(cu.original_id))

    def test_reference_picker_error(self):
        page = self.open(self.url('emissionspec.edit',
                                  type='cosmogenicactivation'))
        page.evaluate("document.querySelector('button.referenceSelector')"
                      ".dataset.url = '/api/v1/versions/main/tables/nonsense'")
        page.click('button.referenceSelector')
        page.wait_for_selector('#selectReferenceModalBody:has-text("Could not load")')
```
*Manual fallback.* With `serve_tables.py`: open `/explore/main/emissionspec/edit?type=cosmogenicactivation` (use `self.url` in the script to print it), `browser_click` "choose", `browser_snapshot` (a table of materials in the modal), click a name (modal closes, the name is shown, the hidden input holds the id: `browser_evaluate` `document.getElementById('material').value`), `browser_console_messages` level `error`: none. Repeat for a component's spec picker on `component.edit`.

- [ ] **Step 7: Run and commit**

`tests/test_browser.py -k "reference_picker or test_overview"`, one session. Commit: `git add -A && git commit -m "Fill the reference picker from the table endpoint"`.

## Task 6: Source terms (server-side)

The one table that pages, sorts and searches on the server (a component can have thousands of source terms). The old `sourceterm_data` rendered the rows with a Jinja macro and cut them apart again with BeautifulSoup (`table_rows`); the new endpoint builds typed rows from the same `listed_sourceterms` objects and answers the DataTables server-side contract itself.

**Files:**
- Modify: `application/tables.py`, `application/table_api.py`, `application/blueprints.py` (delete `sourceterm_data`, `table_rows`, `_SOURCETERM_SORT`, `_MAX_PAGE`), `application/relativeto.py`, `templates/utils.html`, `templates/view_sourceterms.html`, `tests/test_table_data.py`, `tests/test_app_components.py`, `tests/test_caching.py`, `tests/test_browser.py`

**Produces:** `GET /api/v1/versions/<v>/tables/<kind>/<objid>/sourceterms[?relativeto=<id>&draw=&start=&length=&search[value]=&order[0][column]=&order[0][dir]=&format=]` for `kind` in `component | emissionspec | hitefficiency`. The envelope is `{format, columns, data, draw, recordsTotal, recordsFiltered}`; `order[0][column]` is an index into `columns` (the checkbox column is not counted; `bgtables.serverParams` subtracts it). Sortable: `path`, `source`, `location`. Searchable: the same three. A non-sortable or out-of-range column, a non-integer `draw/start/length/order` or an unknown `relativeto` is an error body (400/404).

- [ ] **Step 1: Write the failing tests**

Add to `tests/test_table_data.py`:

```python
class TestSourceTerms(TableFixture):
    def page(self, obj, **query):
        response = self.table(obj, 'sourceterms', **query)
        self.assertEqual(response.status_code, 200)
        return response.get_json()

    def test_cells(self):
        data = self.page(self.c1)
        self.assertEqual([c['title'] for c in data['columns']],
                         ['Assembly Path', 'Emission spec', 'Source',
                          'Emission rate', 'Location', 'Hit Efficiencies'])
        self.assertEqual([c['sortable'] for c in data['columns']],
                         [True, False, True, False, True, False])
        self.assertEqual((data['draw'], data['recordsTotal'],
                          data['recordsFiltered'], len(data['data'])),
                         (0, 3, 3, 3))
        row = [r for r in data['data']
               if r['cells'][2]['text'].startswith('Th232: ')][0]
        self.assertEqual(row['class'], 'sourceterm')
        self.assertTrue(row['id'])
        path, spec, source, rate, location, hits = row['cells']
        self.assertEqual(path['layout'], 'breadcrumb')
        self.assertEqual([(p['text'], p.get('active')) for p in path['parts']],
                         [('c1', True)])
        self.assertEqual(path['parts'][0]['href'], self.url(
            'component.view', objid=str(self.c1.original_id)))
        self.assertEqual(spec['text'], 'copper assay')
        self.assertEqual(spec['href'], self.url(
            'emissionspec.view', objid=str(self.assay.original_id)))
        self.assertIn('mBq/kg', source['text'])
        self.assertIn('mBq', rate['text'])
        self.assertIsInstance(rate['sort'], float)
        self.assertEqual(location['text'], 'c1')
        self.assertNotIn('class', location)
        self.assertEqual(hits['layout'], 'semicolon')
        self.assertEqual([p['text'] for p in hits['parts']], ['Th232, c1'])
        self.assertEqual(hits['parts'][0]['href'], self.url(
            'hitefficiency.view',
            objid=str(self.hits[('Th232', 'c1')].original_id)))

    def test_breadcrumbs_relative_to_an_assembly(self):
        data = self.page(self.c1, relativeto=str(self.a2.original_id))
        self.assertEqual(data['recordsTotal'], 6)
        paths = sorted(tuple(p['text'] for p in r['cells'][0]['parts'])
                       for r in data['data'])
        self.assertEqual(paths, [('a2', 'a1', 'c1')] * 3 + [('a2', 'c1')] * 3)
        for r in data['data']:
            parts = r['cells'][0]['parts']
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
        texts = [r['cells'][5]['text'] for r in data['data']]
        self.assertIn('no match for K40 at c2', texts)
        labels = {p['text'] for r in data['data']
                  for p in r['cells'][0]['parts']}
        self.assertEqual(labels, {'a1', 'c1', 'c2 label'})

    def test_other_kinds(self):
        by_spec = self.page(self.assay)
        self.assertGreaterEqual(by_spec['recordsTotal'], 6)
        hit = self.hits[('Th232', 'c1')]
        by_hit = self.page(hit)
        self.assertTrue(by_hit['data'])
        for r in by_hit['data']:
            self.assertIn('Th232, c1', r['cells'][5]['text'])
        response = self.table(self.cu, 'sourceterms')
        self.assertEqual(response.status_code, 404)
        self.assertIn('error', response.get_json())

    def test_text_is_data(self):
        self.c1.name = '<i>c1</i>'
        self.c1.save()
        data = self.page(self.c1)
        self.assertEqual(data['data'][0]['cells'][0]['parts'][0]['text'],
                         '<i>c1</i>')

    def test_errors(self):
        for query, status in (({'relativeto': 'nonsense'}, 404),
                              ({'relativeto': str(self.c3.original_id) * 2},
                               404),
                              ({'format': 'html'}, 400),
                              ({'draw': 'x'}, 400), ({'start': 'x'}, 400),
                              ({'length': 'x'}, 400),
                              ({'order[0][column]': 'x'}, 400),
                              ({'order[0][column]': 1}, 400),
                              ({'order[0][column]': 99}, 400)):
            with self.subTest(query=query):
                response = self.table(self.c1, 'sourceterms', **query)
                self.assertEqual(response.status_code, status)
                self.assertIn('message', response.get_json()['error'])

    def test_etag(self):
        path = (f'{API}/versions/main/tables/component/{self.c1.original_id}'
                '/sourceterms')
        query = dict(draw=1, start=0, length=10)
        etag = self.client.get(path, query_string=query).headers['ETag']
        again = self.client.get(path, query_string=query,
                                headers={'If-None-Match': etag})
        self.assertEqual(again.status_code, 304)
```
(`test_errors` row 2: an id of the wrong length is not a valid ObjectId, so it must be a 404 as well, like `nonsense`. Paging, search and ordering are tested by the converted `test_sourceterm_data` of Step 5.) Run `tests/test_table_data.py -k TestSourceTerms`: expect 404 failures on the endpoint.

- [ ] **Step 2: Add the builders to `tables.py`**

Add `import mongoengine as me` and `from ..models.sourceterm import find_sourceterms, listed_sourceterms` to the imports, then append:

```python
MAX_PAGE = 1000
# the columns of the source terms table that are sorted by the database
SOURCETERM_SORT = {'path': 'assemblyPathStr', 'source': 'source.name',
                   'location': 'location'}


def sourceterm_columns():
    return [td.column('path', 'Assembly Path'),
            td.column('spec', 'Emission spec', sortable=False,
                      searchable=False),
            td.column('source', 'Source'),
            td.column('rate', 'Emission rate', sortable=False,
                      searchable=False),
            td.column('location', 'Location'),
            td.column('hiteffs', 'Hit Efficiencies', sortable=False,
                      searchable=False)]


def sourceterm_row(st, fmt, active_id):
    """ A row for a term of ``listed_sourceterms``; the components that are
    the page's own object (``active_id``, an original_id) are marked active """
    root = st.assemblyRoot
    path = [td.part(root.name, view_url('component', root),
                    active=root.original_id == active_id)]
    for placement in st.assemblyPath:
        weight = placement.weight
        path.append(td.part(
            placement.name, view_url('component', placement.component),
            note=f' ({weight:g})' if weight != 1 else None,
            active=placement.component.original_id == active_id))
    livetimes = list(st.livetimes or [])
    hit_parts = []
    for i, hit in enumerate(st.hiteffs):
        livetime = livetimes[i] if i < len(livetimes) else None
        hit_parts.append(td.part(
            f'{hit.source}, {hit.location}', view_url('hitefficiency', hit),
            note=(': ' + td.quantity_text(livetime, fmt, unit='year')
                  if livetime else None)))
    if not hit_parts:
        hit_parts = [td.part(f'no match for {st.source.name} at {st.location}',
                             css='text-secondary')]
    location = st.location or ''
    cells = [
        td.parts_cell(path, 'breadcrumb', ' / '.join(p['text'] for p in path)),
        td.link_cell(st.spec.name, view_url('emissionspec', st.spec)),
        td.cell(st.source.name,
                f'{st.source.name}: {td.quantity_text(st.source.rate, fmt)}',
                sort=st.source.name.lower()),
        td.format_cell(st.emissionrate, fmt),
        td.cell(location, location, sort=location.lower(),
                css='manual' if st.location_overridden else None,
                title=st.location_origin or None),
        td.parts_cell(hit_parts, 'semicolon',
                      '; '.join(p['text'] + p.get('note', '')
                                for p in hit_parts),
                      css=None if st.hiteffs_auto else 'manual')]
    return td.row(str(st.original_id), cells, css='sourceterm')


def sourceterms(obj, relativeto, fmt, draw=0, start=0, length=100, search='',
                order=None):
    """ One page of the source terms of ``obj`` (optionally relative to an
    assembly) in the shape of DataTables' server-side processing. ``order`` is
    ``(column index, 'asc' | 'desc')``; raises ValueError for a column that
    can't be sorted """
    columns = sourceterm_columns()
    sort = 'id'
    if order is not None:
        index, direction = order
        if not 0 <= index < len(columns) or not columns[index]['sortable']:
            raise ValueError(f'Source terms cannot be ordered by column '
                             f'{index}')
        sort = ('-' if direction == 'desc' else '') \
            + SOURCETERM_SORT[columns[index]['key']]
    terms = find_sourceterms(obj, relativeto)
    total = terms.count()
    if search:
        terms = terms.filter(
            me.Q(assemblyPathStr__icontains=search) |
            me.Q(source__name__icontains=search) |
            me.Q(location__icontains=search))
    filtered = terms.count() if search else total
    terms = terms.order_by(sort, 'id') if sort != 'id' else terms.order_by('id')
    length = MAX_PAGE if length < 0 else min(length, MAX_PAGE)
    # a limit of 0 means no limit to the database
    page = (listed_sourceterms(terms.skip(max(start, 0)).limit(length))
            if length else [])
    active_id = getattr(obj, 'original_id', None)
    rows = [sourceterm_row(st, fmt, active_id) for st in page]
    return td.envelope(fmt, columns, rows, draw=draw, recordsTotal=total,
                       recordsFiltered=filtered)
```

- [ ] **Step 3: Register the table and the heading global**

In `table_api.py`, below `contributions_table`:

```python
def _integer(name, default):
    try:
        return int(flask.request.args.get(name, default))
    except ValueError:
        raise APIError(f'{name} must be an integer', status=400) from None


@object_table('sourceterms', RESULT_KINDS)
def sourceterms_table(obj, fmt, version):
    args = flask.request.args
    order = None
    if 'order[0][column]' in args:
        order = (_integer('order[0][column]', 0),
                 args.get('order[0][dir]', 'asc'))
    return tables.sourceterms(
        obj, relativeto(version), fmt, draw=_integer('draw', 0),
        start=_integer('start', 0), length=_integer('length', 100),
        search=args.get('search[value]', '').strip(), order=order)
```
and inside `register(api)`:

```python
    @api.app_template_global()
    def sourceterm_columns():
        return tables.sourceterm_columns()
```
Run `tests/test_table_data.py -k TestSourceTerms`: expect pass. `test_breadcrumbs_relative_to_an_assembly` counts (6 = three assay sources via `a1` and three directly) follow from the fixture; if the count differs, print `[r['cells'][0]['text'] for r in data['data']]` before changing the expectation.

- [ ] **Step 4: Move the page to the endpoint and delete the old code**

1. `templates/view_sourceterms.html`: `{{ utils.print_sourceterms(url_for('.sourceterm_data', object=g.object)) }}` becomes `{{ utils.print_sourceterms(object_table_url(g.object, 'sourceterms', format='plain')) }}` (the page's `relativeto` is carried by `object_table_url`).
2. `templates/utils.html`: replace the comment and the `print_sourceterms` macro with

```html
{#- the rows come from the `sourceterms` table endpoint, which also pages,
    sorts and searches them -#}
{%- macro print_sourceterms(data_url) -%}
{% set columns = sourceterm_columns() %}
{% set unsortable = namespace(indexes=[]) %}
{% for column in columns %}{% if not column.sortable %}{% set unsortable.indexes = unsortable.indexes + [loop.index0] %}{% endif %}{% endfor %}
{% call datatable.render(columns | map(attribute='title') | list, bulk=true, ajax_url=data_url, server_side=true, unsortable=unsortable.indexes) %}{% endcall %}
{%- endmacro -%}
```
The column definitions (titles and which are sortable) now live only in `tables.sourceterm_columns`; the indexes count the headings without the checkbox column, as `datatable.render` expects. Delete the macros `print_sourceterm_rows`, `print_sourceterm`, `print_hiteffs` and `print_assemblypath` after `grep -rn "print_sourceterm\|print_hiteffs\|print_assemblypath" src/bgexplorer/application/templates` shows no other user than each other.
3. `blueprints.py`: delete the `sourceterm_data` handler, `_SOURCETERM_SORT`, `_MAX_PAGE`, the whole function `table_rows`, and then the imports that `grep -n "math\.\|BeautifulSoup\|markupsafe" blueprints.py` shows unused (`markupsafe.escape` is still used at line ~147; `math` and `from bs4 import BeautifulSoup` go). If `bs4` is then unused anywhere (`grep -rn "bs4" src tests pyproject.toml`), drop it from the dependencies too.
4. `relativeto.py`: remove `'sourceterm_rows'` from `STICKY` (the endpoint it names does not exist).

- [ ] **Step 5: Convert the tests that pin `sourceterm_data`**

`tests/test_app_components.py::test_sourceterm_data` becomes (the checks are the same, on the typed rows; the sort column is 2, the checkbox column not counted):

```python
    def test_sourceterm_data(self):
        """ the table is paged, searched and sorted by the server, with no
        row missed or repeated
        """
        spec = EmissionSpec(name='e3', sources=[
            EmissionSource(name=f'S{i}', rate='1 mBq/kg')
            for i in range(5)]).save()
        c3 = Component(name='c3', mass='1 kg', specs=[spec]).save()
        url = self.url('api.table_object', kind='component',
                       objid=str(c3.original_id), table='sourceterms')

        def data(**query):
            response = self.client.get(url, query_string=query)
            self.assertEqual(response.status_code, 200)
            return response.get_json()

        def ids(page):
            return [row['id'] for row in page['data']]
        everything = data()
        self.assertEqual(len(everything['data']), 5)
        page = data(draw=3, start=0, length=2)
        self.assertEqual((page['draw'], page['recordsTotal'],
                          page['recordsFiltered']), (3, 5, 5))
        chunks = [ids(data(start=start, length=2)) for start in (0, 2, 4)]
        self.assertEqual([len(chunk) for chunk in chunks], [2, 2, 1])
        self.assertEqual(sum(chunks, []), ids(everything))
        self.assertEqual(ids(data(start=5, length=2)), [])
        self.assertEqual(ids(data(length=-1)), ids(everything))
        self.assertEqual(data(length=0)['data'], [])

        # the cells are typed, without the checkbox column
        cells = everything['data'][0]['cells']
        self.assertEqual(len(cells), 6)
        self.assertEqual(cells[0]['parts'][0]['text'], 'c3')

        found = data(**{'search[value]': 's3'})
        self.assertEqual((found['recordsTotal'], found['recordsFiltered']),
                         (5, 1))
        self.assertTrue(found['data'][0]['cells'][2]['text'].startswith('S3:'))
        names = [row['cells'][2]['text'].split(':')[0] for row in data(
            **{'order[0][column]': 2, 'order[0][dir]': 'desc'})['data']]
        self.assertEqual(names, ['S4', 'S3', 'S2', 'S1', 'S0'])

        for query in ({'start': 'x'}, {'draw': 'x'}, {'length': 'x'},
                      {'order[0][column]': 'x'}, {'order[0][column]': 1}):
            with self.subTest(query=query):
                self.assertEqual(self.client.get(url, query_string=query)
                                 .status_code, 400)
```
In the bulk test (~line 248): `rows = json.loads(self.client.get(self.url('component.sourceterm_data', object=c3)).get_data())['data']` becomes `rows = self.client.get(self.url('api.table_object', kind='component', objid=str(c3.original_id), table='sourceterms')).get_json()['data']` and `ids = [row['DT_RowId'] for row in rows]` becomes `ids = [row['id'] for row in rows]`. In `test_spec_entries` (~line 295): the request becomes the same call with `'b'` and `c1`, and the assertion becomes `self.assertEqual(rows[0]['cells'][4]['title'], 'override on c1')`.

`tests/test_caching.py::test_table_data`: the second URL becomes `self.url('api.table_object', kind='component', objid=str(self.c1.original_id), table='sourceterms') + '?draw=1&start=0&length=10'`.

Run, one at a time: `tests/test_app_components.py -k "sourceterm or bulk or spec_entries"`, `tests/test_caching.py`, `tests/test_table_data.py`.

- [ ] **Step 6: Browser test**

Add to `TestTablesInBrowser` (its fixture: `a1` places `c1` and `c2`, which share spec `e1` with two sources, so `a1` has four source terms):

```python
    def test_sourceterms(self):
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
        page.locator('#dtable thead th', has_text='Source').click()
        page.wait_for_function(
            "document.querySelector('#dtable tbody tr.sourceterm td:nth-child(4)')"
            ".textContent.startsWith('K40')")
        # selecting a row
        page.locator('#dtable tbody td.select-checkbox').first.click()
        self.assertEqual(page.locator('#bulk-count').inner_text(),
                         '1 selected')
```
*Manual fallback.* With `serve_tables.py`: open `fixture.url('component.sourceterms', object=fixture.a2)` and, with `?relativeto=<c1>`-style links, the Change/Clear banner links; `browser_snapshot` (breadcrumb lists, links to the hit efficiencies, "no match for ..." in grey), type `Th232` in the search box (rows shrink), click the "Location" heading (rows reorder), scroll to the end of a long table (the Scroller loads further pages: `browser_network_requests` shows one request per page with `start=` and `length=`), `browser_console_messages` level `error`: none.

- [ ] **Step 7: Run and commit**

One session at a time: `tests/test_table_data.py`, the Step 5 runs, `tests/test_browser.py -k "sourceterms or test_overview"`, `tests/test_app.py` (every page still renders). Commit: `git add -A && git commit -m "Serve the source terms table as typed, server-paged data"`.

## Task 7: Remove what is left and verify the whole

Every consumer has moved; this task finds what nothing uses any more and runs the full verification. It changes no behaviour.

**Files:** whatever the greps below find.

- [ ] **Step 1: Search for leftovers**

Run each from the repo root; every line of output is either deleted or explained in the commit message:

```
grep -rn "embedded" src/bgexplorer/application
grep -rn "table_rows\|overview_data\|sourceterm_data\|billofmaterials_rows\|results_table\|sourceterm_rows\|overview_rows\|filteredTable" src tests docs/superpowers/plans/2026-11-21-api-first-0[0-5]*.md
grep -rn "BeautifulSoup\|bs4" src tests pyproject.toml
grep -rn "print_sourceterm\|print_hiteffs\|print_assemblypath\|print_overview\|print_bom" src/bgexplorer/application/templates
```
Expected: nothing in `src` or `tests` for the second command; `embedded` may remain only where it is an unrelated word (an `EmbeddedDocument` is not a match, since the search is case-sensitive). A hit in an earlier plan's text (`docs/superpowers/plans/...-0[0-5]*`) means that plan describes a deleted endpoint: do not edit it, but list it in the commit message so its owner can adapt. In `static/bgplots.js`, `filteredTable` and its template-side callers must be gone (Task 3); if a `<table>` is still built by string concatenation of HTML anywhere in `static/*.js`, `grep -n "innerHTML" src/bgexplorer/application/static/*.js` shows it: values must go through `bgtables.node`/`textContent`.

- [ ] **Step 2: Check the layering and the stickiness lists**

```
grep -n "blueprints\|flask_login" src/bgexplorer/application/tables.py src/bgexplorer/application/table_api.py src/bgexplorer/application/table_data.py
```
Expected: no output (plan 03's rule: the table modules import nothing from `blueprints`; the plan 03 layering test, if it exists, covers this). Open `relativeto.py`: `STICKY` must hold only endpoints that exist (`python -c "import re,sys; ..."` is not needed: `tests/test_relativeto.py`, if present, asserts it; otherwise add this test to `tests/test_table_data.py`):

```python
class TestStickyEndpoints(TableFixture):
    def test_sticky_endpoints_exist(self):
        from bgexplorer.application import relativeto
        endpoints = {rule.endpoint for rule in self.app.url_map.iter_rules()}
        for name in relativeto.STICKY:
            with self.subTest(name=name):
                self.assertTrue(
                    any(endpoint.rsplit('.', 1)[-1] == name
                        for endpoint in endpoints), name)
```
(If `STICKY` holds `blueprint.endpoint` names rather than bare function names, compare with `endpoint in endpoints` instead; read the tuple first.)

- [ ] **Step 3: The full automated run**

One pytest at a time (the tests share one MongoDB), in this order, stopping at the first failure:

```
PYTHONPATH=src .venv/bin/python -m pytest tests/test_table_data.py -q
PYTHONPATH=src .venv/bin/python -m pytest tests/test_roles.py tests/test_api_versions.py tests/test_caching.py -q
PYTHONPATH=src .venv/bin/python -m pytest tests/test_app.py tests/test_app_components.py tests/test_app_activatedmaterial.py -q
PYTHONPATH=src .venv/bin/python -m pytest tests -q -x --ignore=tests/test_browser.py
PYTHONPATH=src .venv/bin/python -m pytest tests/test_browser.py -q
```
The last needs Playwright's browser (`playwright install chromium`). If the sandbox cannot run it, use the manual fallback of Task 2, Step 8 for each of the six tables (results, bill of materials, overview, reference picker, source terms, plots' table) and record which of them were run by hand in the commit message.

- [ ] **Step 4: Measure that the pages did not get slower**

The point of the rework is that no handler pays for HTML it does not need. With the fixture of `tests/test_table_data.py` extended by the scratch script of Task 1, Step 6 (not committed), time `overview` and `results` for 500 components and compare with the handler costs measured in `docs/superpowers/notes/2026-11-19-prebeta-review.md`: the table endpoints should be at most as slow as the old fragment handlers, usually faster because `listed_sourceterms` and `only(*fields_with(Role.OVERVIEW))` replace templates that loaded whole documents. A regression of more than 25 % is a reason to stop and look, not to commit.

- [ ] **Step 5: Commit**

`git status` first: only deletions of dead code and the test above should be staged. `git add -A && git commit -m "Remove the HTML fragment endpoints and helpers the table endpoints replaced"`.

## Verification checklist (end of plan)

- [ ] No endpoint under `/explore/` returns an HTML fragment for a table: `grep -rn "render_template" src/bgexplorer/application/blueprints.py` shows only whole pages.
- [ ] Every table on every page is filled by `bgtables.js` from `/api/v1/versions/<v>/tables/...`; the page works with the network tab showing exactly one table request per table (two for the first draw of the source terms table is a bug: DataTables must not request twice).
- [ ] `format=latex` pages re-typeset (`MathJax.typesetPromise`) after each `fill`; `format=plain` pages never load MathJax.
- [ ] Hostile names (`<img src=x onerror=...>`) render as text in every table (`test_text_is_data` here and the per-table variants of Tasks 1-5).
- [ ] 304 on repeat requests of every table endpoint (the `test_etag` tests), and the page state (`?relativeto=`, `?owned=1`) is carried by `object_table_url`.
- [ ] No remaining import of `bs4` in `src`.

## Self-review

The text above was checked against the directive and the overview:

- **Coverage.** Every inventory item has a task: `overview_data` (Tasks 4-5), `billofmaterials_rows` (Task 3), the results table (Task 2), `sourceterm_data` (Task 6), the reference-picker fetch (Task 5), `table_rows()` (Task 6) and `bgplots.js` `filteredTable` (Task 3). `format_cell` and `table_data.py` are Task 1. Server-side DataTables is only in Task 6. Each task moves its consumer and deletes the old endpoint in the same commit, so every commit leaves the pages working.
- **Names.** `td.cell`, `td.part`, `td.parts_cell`, `td.column`, `td.row`, `td.envelope`, `td.quantity_text` are defined in Task 1 and used with those signatures in Tasks 2-6; `object_table_url`, `overview_table_url`, `overview_headings`, `sourceterm_columns` are template globals registered in `table_api.register` (Tasks 2, 4, 6). The JS names `fetchJson`, `fill`, `dataTable`, `serverParams`, `pickerTable`, `cellNode` are the ones used by `datatable.html` and `forms.html`.
- **No placeholders.** Every code step shows the code. Where the plan says "read the tuple first" or "if present" (the `STICKY` format, `tests/test_relativeto.py`), the file was not on hand at planning time; the instruction names the check and what to do with either answer.

### Deviations from the overview's contract

1. A cell carries extra keys beyond `v/text/sort/href`: `css`, `title`, `note`, `active`, `layout`, `parts`. `v`, `text`, `sort`, `href` keep their meaning, so a client that reads only those still works.
2. `format_cell(value, fmt, href=None)` takes an optional `href`; `fmt` is only `latex` or `plain`.
3. New modules: `tables.py` (what to show), `table_api.py` (routes) and `static/bgtables.js` (render). `table_data.py` stays free of Flask and the models.
4. The routes are `/tables/<kind>` and `/tables/<kind>/<objid>/<table>`; `format` defaults to `plain` and anything else than `plain|latex` is a 400.
5. A DataTables `order` on a non-sortable or unknown column is now a 400 (the old handler ignored it silently).
6. The breadcrumb "you are here" highlight compares `original_id`, not the stored id, so it survives edits of the other versions' copies.
7. Placement weights print with `:g` (`2` and `2.5`), not `{}` (`2.0`).
8. `activatedmaterial` pages never offered a Source Terms tab; if its URL is typed by hand, the page now shows the table's 404 message instead of an empty table.

### Open assumptions to confirm

- Plan 03's `load_document` raises `LookupError`/`InvalidId` for a missing or malformed id and returns the `Assay` class for the `emissionspec` kind; Task 1's `load` maps both to 404. If it raises something else, change only `load`.
- `table()['columns']` items are `dict(key, name, units)` (plan 02 / the existing `table()`); `quantity_text` and the results builders read those three keys.
- Plan 05's `/versions/<v>/<collection>` route and this plan's static `/versions/<v>/tables/...` could clash in werkzeug if `collection` accepts the word `tables`; werkzeug prefers static segments, so it should work, but run `tests/test_table_data.py` after merging plan 05 and rename `tables` if it does not.
- MathJax is not reachable in the sandbox, so the tests assert the `\(...\)` text and the browser tests stay on `format=plain`; the latex pages must be checked once by a person with network access.
- The `?owned=1` badges look up each row's owner separately (N+1); fine for a few hundred rows, to be batched if the overview of a big version gets slow.
- The overview's `<thead>` is built on the server and the rows arrive later: if the specs change between page load and the data request, the column count could differ; the client reads `columns` from the response and shows `tableError` in that case rather than a wrong table.
- The component description is now small grey text after the name link (`note`), a small visual change from the old tooltip-less cell.
- `quantity_text` uses `to_reduced_units` and `{:.2g~P}` as the existing `printquantity` filter; the old results table used `{:.2g~C}`, so a few units print with a centred dot instead of `·`.
- The expected counts of `TestSourceTerms` (3, 6, 6) were derived by hand from the fixture, not run; check the first failing count against a printout before changing it.
- The Recorder test of Task 5 sets `flask.g.active_version` inside `app.test_request_context()`; if plan 03 changes how the version reaches `select_version`, adapt that one line.

