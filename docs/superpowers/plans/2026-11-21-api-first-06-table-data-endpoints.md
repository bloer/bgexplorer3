# API-first 06: Table Data Endpoints Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking. Overview and shared contracts: `2026-11-21-api-first-00-overview.md`.

**Goal:** No endpoint returns HTML fragments for tables any more. Every table (overview, results/contributions, bill of materials, source terms, reference picker) is fetched from a typed data endpoint under the collection it belongs to, `/api/v1/versions/<version>/<collection>/tabledata` and `/api/v1/versions/<version>/<collection>/<objid>/tabledata/<table>`, and rendered by JavaScript. Cells carry a typed value, a display text, a sort key and an optional link; LaTeX cells are typeset by MathJax on the client. The template says how a table looks: each `<th>` names the fields it needs and the renderer that draws them (`data-field`, `data-fields`, `data-render`, `data-sort`); no Python code lists the columns of an overview table.

**Architecture:** Three small Python modules and one JS module.
`application/table_data.py` is pure: `format_cell(value, fmt, href=None)`, the cell, row and JSON envelope helpers. `application/tables.py` holds the field-path cell builder `field_cell(doc, path, fmt)` and builds the tables whose rows are not just documents of a collection (contributions, bill of materials, source terms), plus the two helpers they share, `collection_of(doc)` and `view_url(collection, doc)` (with the `VIEW_ENDPOINTS` map); it imports `models`, plan 05's `COLLECTIONS` and `flask.url_for`, never `blueprints`. `application/table_api.py` registers the two route families on the `api` blueprint: the generic `fields`-driven `tabledata` endpoint of a collection (built on plan 05's `COLLECTIONS` and `fields_query`) and the per-object tables (results, bill of materials, source terms). `static/bgtables.js` reads the headers (`th.dataset`) to build the DataTables `columns`, keeps the registry of named renderers, turns a response into DataTables rows, builds cell nodes (never HTML strings, so text is escaped by construction) and re-typesets MathJax. Tasks go one table at a time; the fragment endpoint of a table is deleted in the task that moves its consumer.

**Tech Stack:** Flask blueprints, MongoEngine models, DataTables 1.13.8 (bs5, Scroller, Select), MathJax 3 (CDN), unittest + Playwright (`tests/test_browser.py`).

**Spec:** `docs/superpowers/notes/2026-11-19-prebeta-review.md` section 7 (decision 4 of the overview: table-row fragment endpoints become data endpoints with a `format` parameter).

**Depends on:** plan 05 (`documents_api.COLLECTIONS`, `documents_api.fields_query`, `api.APIError`, the `api` blueprint with the collection routes `/versions/<version>/<collection>/<objid>`) and plan 03 (`documents.load_document`, `DOCUMENT_CLASSES`, the layering test). Plan 02 (no field roles; default exclusion by `queryset_manager`; `derived=True` kwarg) shapes what `fields_query` does, but this plan imports nothing from it. There is no `Role`, `fields_with` or `deferred_fields` anywhere in this plan.

## Global Constraints

- Test command: `PYTHONPATH=src BGEXPLORER_TEST_MONGODB_URI=mongodb://127.0.0.1:27017/<db> /home/agent/workspace/.venv/bin/python -m pytest <path> -v`, from the worktree root, one pytest session at a time, never the full suite inside a task (the final task lists the targeted files).
- Layering (checked by `tests/test_layering.py` from plan 03): `table_api.py`, `tables.py`, `table_data.py` import nothing from `blueprints`. `tables.py` uses `flask.url_for` only.
- No storage ids in any response. Row ids and link targets use `original_id` as a string.
- Every JSON body must survive `json.dumps(..., allow_nan=False)`: non-finite floats become `None`.
- Text reaches the DOM through `textContent` / text nodes or an `esc()`-escaped string only. The old fragments put server-escaped HTML into JSON; the new renderer never builds HTML from data. Every renderer in the registry escapes (it returns text or DOM nodes, never markup built from a cell).
- Collection names are the UI's: `component` (assemblies included), `emission`, `hiteff`, `activation`. The Flask blueprint endpoint names differ (`component`, `emissionspec`, `hitefficiency`, `activatedmaterial`); `tables.VIEW_ENDPOINTS` is the one place that maps them (collection name to the blueprint whose `view` route shows a document).
- Each task ends with the pages it touched working in a browser (procedure in Task 2, Step 8) and a commit on the feature branch. Never push.

## Endpoints added by this plan

All are `GET` on the `api` blueprint (`/api/v1`), synchronous (no job) and read-only (no `If-Match`). Because they sit under `/versions/<version>/`, `page_state()` gives them a weak ETag and `304` (pinned by the `test_etag` tests of Tasks 2 and 4). `<collection>` is one of `component`, `emission`, `hiteff`, `activation`.

| Method | Path | Query parameters | Validation (400 unless noted) | Task |
|---|---|---|---|---|
| GET | `/versions/<v>/<collection>/tabledata` | `fields` (comma list, required, at most `MAX_FIELDS` = 40 paths), `format` (`plain` default, `latex`), `owned` (`1`/`true`, emission only: also list component-owned specs), `type` (subtype name, e.g. `assembly`), `draw`, `start`, `length`, `search[value]`, `order[0][field]`, `order[0][dir]` | unknown `<collection>`: 404; `fields` missing, empty or too long; a path that is not a stored field of the class (dotted paths are walked through embedded fields); `format` not `plain`/`latex`; `start`/`length` not integers or `length` above `MAX_PAGE`; `order[0][field]` not one of `fields` or not a sortable stored type (Task 4's `SORTABLE`); `dir` not `asc`/`desc` | 4 |
| GET | `/versions/<v>/<collection>/<objid>/tabledata/<table>` | `format`, `relativeto` (the existing relative-to parameter), plus for `sourceterms` only: `fields`, `draw`, `start`, `length`, `search[value]`, `order[0][field]`, `order[0][dir]` | unknown `<table>` or `<table>` not applicable to `<collection>` (`contributions`: component, emission, hiteff; `billofmaterials`: component; `sourceterms`: component, emission, hiteff): 404; `objid` not found: 404; `sourceterms`: `fields` missing or naming a cell the table lacks, `draw`/`start`/`length` not integers, `length` outside 1 to `MAX_PAGE` (default 100), `order[0][field]` not one of `assemblyPathStr`, `source.name`, `location`, `dir` not `asc`/`desc`, `relativeto` malformed: 400; `relativeto` not found: 404 | 1-6 |

`<table>` values: `contributions` (Task 2), `billofmaterials` (Task 3), `sourceterms` (Task 6). The overview, picker and any future list-of-documents table need no new route: they use the first row of the table. There is no top-level `/tables/...` path and no `kind` parameter. Plan 05's `<objid>` variable and the static segment `tabledata` do not collide: `/<collection>/tabledata` has one segment after `<collection>`, and the `<objid>` routes of plan 05 are `/<collection>/<objid>` and `/<collection>/<objid>/...`. Tests pin both shapes: Task 1 (`GET /<collection>/<objid>` still serves a document) and Task 4 (`GET /<collection>/tabledata` is the table, not an object lookup of the id `tabledata`).

## How a table says what it shows

Two kinds of table, one JSON envelope (`{'version', 'format', 'draw', 'recordsTotal', 'recordsFiltered', 'data': [...]}`):

1. **Field tables** (the overview and picker tables of a collection, and the source terms table of an object): the *page* declares the columns in the `<thead>`; the response has no `columns`. Each row is `{'id', 'url', 'class', <path>: cell, ...}` with one typed cell per requested field path (cells of embedded documents and lists of them carry `fields` / `items`, see Task 4). A header is `<th data-field="mass" data-render="quantity" data-sort="yes">Mass</th>` for one field, or `<th data-fields="purchaseinfo.vendor,purchaseinfo.partnum" data-href="purchaseinfo.link" data-render="link" data-sort="yes">Part</th>` for a combined column (`data: null`, the renderer gets the whole row). `data-render` names an entry of `bgtables.renderers` (`text` default, `link`, `quantity`, `date`, `latex`, `list`, `sourcerate`, `badge`, `confidence`, ...). `data-sort="yes"` makes the column orderable (client-side by the cell's `sort`, server-side by the stored field); any other value or no attribute means not orderable.
2. **Computed tables** (contributions, bill of materials): the server decides the columns (they depend on the version's settings and data) and answers `{'columns': [...], 'data': [{'id','class','cells': [cell, ...]}]}`; the header is built by JS from `columns`.

## Contract deviations from the overview (to be folded into the table by the overview owner)

| Item | Overview says | This plan |
|---|---|---|
| `format_cell` | `(value, fmt: str) -> dict` | `(value, fmt, href=None) -> dict`; same four keys, plus optional extra keys on cells built by `tables.py` and `field_cell`. `fmt` is validated by `check_format` (ValueError, mapped to 400). |
| New modules | only `table_data.py` | also `application/tables.py` (computed tables), `application/table_api.py`, `static/bgtables.js` |
| Endpoints | "under `/api/v1/versions/<v>/...` with a `format` parameter" | the two route families in the table above; `format` defaults to `plain` |
| Table columns | `Role.OVERVIEW` / `Role.LISTED` lists on the classes | gone: column fields live in the template headers and travel as the `fields` parameter |

## Review Focus

1. **Contract.** `format_cell` returns `{'v','text','sort','href'}`; the extra optional keys (`class`, `title`, `note`, `badge`, `badge_title`, `unit`, `parts`, `layout`, `items`, `fields`) are the minimum the existing tables need (breadcrumbs, multi-link cells, owner badge, override tooltips, list and embedded-document values). Is that acceptable, or should the multi-part cells be a separate type?
2. **Sort keys.** Quantity cells sort by the mode (upper limits by the 90 % quantile), as `source_sort_val` does today. Check that DataTables client-side ordering uses `sort` (the `render` function's `sort`/`type` branch) and not the display text. For server-side tables only stored scalar fields are orderable (Task 4's `SORTABLE`).
3. **MathJax lifecycle.** `bgtables.typeset(root)` must be safe when MathJax is absent (pages without it), still loading (its startup typesets the page once it is ready), or has typeset the old rows (`typesetClear` before replacing rows). Tests assert text only; the CDN may be unreachable in the sandbox.
4. **Escaping.** Look for any `innerHTML` with data in `bgtables.js`, and for any renderer in the registry that returns markup. The DataTables `display` render escapes, then `createdCell` swaps in real nodes. A `data-href` value (e.g. `purchaseinfo.link`) is checked client-side by `isSafeHref` (`http(s)://`, or a relative `/`, `#`, `?` link) before it becomes an `href`.
5. **Behaviour changes** (all deliberate): non-sortable `order[0][field]` on source terms is now a 400 (it was ignored); the breadcrumb highlight in source terms compares `original_id` (it compared the version-specific `id`); the overview `<thead>` is written in the template (per-source columns come from `all_source_names()`), so a row can disagree with the head only if specs change between page load and data fetch; the overview columns follow the headers instead of a Python column list, so a header naming an unknown field is a 400, visible in the browser console and caught by the smoke tests.
6. **Version/ETag.** The new GET endpoints sit under `/versions/<version>/` so `page_state()` gives them ETag/304 for free; the `test_etag` tests of Tasks 2 and 4 pin this.
7. **Route clash.** The static segment `tabledata` against plan 05's `<objid>` variable: werkzeug prefers static segments, and Tasks 1 and 4 have tests that pin both shapes. Recheck after plan 05 changes its routes.
8. **Header-declared fields.** `fields_query` (plan 05) is the only place that turns requested paths into a projection, and a path never reaches `fields_query` without being validated against the class by `table_data.resolve_path` (Task 4), which also drives the cell builder. Heavy fields excluded by default (attachment data, spectra) load only on an explicit request (a header asking for `spectra` would get them through `fields_query`'s `.all_fields().only(...)`); no overview header does.

## File Structure

| File | Change | Task |
|---|---|---|
| `src/bgexplorer/application/table_data.py` | create: cells, rows, columns, envelope, quantity text (pure) | 1 |
| `src/bgexplorer/application/table_api.py` | create: routes, dispatch, template global; one `@object_table` per computed table; the generic `collection_tabledata` | 1-6 |
| `src/bgexplorer/application/tables.py` | create: `VIEW_ENDPOINTS`, `collection_of`, `view_url`; field-path cells (`resolve_path`, `field_cell`, `field_row`); `ENDPOINT_COLLECTIONS`; builders for contributions, billofmaterials and sourceterms (`SOURCETERM_CELLS`) | 1-6 |
| `src/bgexplorer/application/api.py` | register `table_api` before `return api` | 1 |
| `src/bgexplorer/application/static/bgtables.js` | create: renderer registry, header glue, tables | 2-6 |
| `src/bgexplorer/application/static/bgplots.js` | `filteredTable` uses `bgtables` | 2 |
| `src/bgexplorer/application/blueprints.py` | delete `results_table`, `billofmaterials_rows`, `overview_data`, `table_rows`, `sourceterm_data`, `_SOURCETERM_SORT`, `_MAX_PAGE`, `overview_queryset`, then-unused imports (`math`, `bs4`); plan 02 already removed `OVERVIEW_FIELDS` | 2-6 |
| `src/bgexplorer/application/relativeto.py` | drop `results_table`, `sourceterm_rows` from `STICKY` | 2, 6 |
| `src/bgexplorer/application/templates/` | create `overview_heads.html` (the `<th>` of the four collections, Task 4); `results_table.html` (skeleton), `results.html`, `view_billofmaterials.html`, `datatable.html`, `overview_*.html`, `forms.html` (picker templates, buttons, `loadReferenceSelector`), `utils.html`, `view_sourceterms.html`; delete `bom_rows.html`, `overview_rows.html` | 2-6 |
| `tests/test_table_data.py` | create | 1-7 |
| `tests/test_browser.py`, `test_budget.py`, `test_plotting.py`, `test_unitcheck.py`, `test_overview_data` and others | convert tests that pin the old endpoints | 2-6 |

---

## Task 1: Typed cells and the API skeleton

**Files:**
- Create: `src/bgexplorer/application/table_data.py`, `src/bgexplorer/application/table_api.py`, `tests/test_table_data.py`
- Modify: `src/bgexplorer/application/api.py` (before `return api` in `create_api`), `tests/test_app.py` (smoke-test skip list)

**Interfaces:**
- Produces: `table_data.format_cell`, `check_format`, `quantity_text`, `magnitude_text`, `mode_of`, `sort_value`, `source_sort_value`, `cell`, `link_cell`, `part`, `parts_cell`, `column`, `row`, `envelope`; `tables.VIEW_ENDPOINTS`, `tables.collection_of`, `tables.view_url`; `table_api.register(api)`, `table_api.object_table(name, collections)` decorator, `table_api.OBJECT_TABLES`, `table_api.collection_class`; the route `api.object_tabledata` and the template globals `object_table_url(obj, table, **query)` and `collection_table_url(collection, **query)` (Task 4 adds the `api.collection_tabledata` route behind the second, the global is defined now).
- Consumes: `models.fields.get_fromstr`; `documents.load_document` (plan 03); `documents_api.COLLECTIONS` (plan 05); `api.APIError`.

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
        response = self.get('/nonsense/abc/tabledata/sourceterms')
        self.assertEqual(response.status_code, 404)
        self.assertTrue(response.get_json()['error']['message'])

    def test_collection_without_tables(self):
        response = self.get('/sourceterm/abc/tabledata/sourceterms')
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
```

`test_objid_route_unaffected` assumes plan 05 serves `{'name': ...}` at the top level of the body; if plan 05's envelope differs when this lands, adjust the assertion (only the status matters to this plan).

`TableFixture` is a copy of the `TestBom` fixture (`tests/test_bom.py:28-72`) plus an `ActivatedMaterial`. Do not subclass or import `TestBom`: unittest would re-run all its tests under the new class.

- [ ] **Step 6: Confirm the fixture is a faithful copy**

Run: `diff <(sed -n 30,72p tests/test_bom.py) <(sed -n '/super().setUp()/,/self.cu = /p' tests/test_table_data.py)` is not required to be empty (imports are local), but the object definitions must match. Check by eye that the six `HitEfficiency` rows, the assay, `e2`, `c1`-`c3`, `a1`, `a2` are identical.

- [ ] **Step 7: Write `table_api.py`**

```python
""" Table data endpoints, under the collection they belong to:
``/versions/<v>/<collection>/tabledata`` (Task 4) and
``/versions/<v>/<collection>/<objid>/tabledata/<table>`` (see tables.py) """
import functools
import bson.errors
import flask
from ..models.component import Component
from . import tables
from .api import APIError
from .documents import load_document
from .documents_api import COLLECTIONS
from .table_data import check_format

# table name -> (handler(doc, fmt, version), collections it applies to)
OBJECT_TABLES = {}


def object_table(name, collections):
    def decorator(handler):
        OBJECT_TABLES[name] = (handler, tuple(collections))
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


def collection_class(collection):
    """ The document class of a collection that has tables, else a 404 """
    if collection not in tables.TABLE_COLLECTIONS:
        raise APIError(f'Unknown collection {collection!r} (tables exist for '
                       f"{', '.join(tables.TABLE_COLLECTIONS)})", status=404)
    return COLLECTIONS[collection]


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
    @api.get('/versions/<active_version>/<collection>/<objid:objid>/tabledata/'
             '<table>')
    @api_errors
    def object_tabledata(collection, objid, table):
        cls = collection_class(collection)
        handler, collections = OBJECT_TABLES.get(table, (None, ()))
        if handler is None or collection not in collections:
            raise APIError(f'There is no {table!r} table for {collection!r}',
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
            'api.object_tabledata', active_version=flask.g.active_version,
            collection=tables.collection_of(obj), objid=str(obj.original_id),
            table=table, **query)

    @api.app_template_global()
    def collection_table_url(collection, **query):
        """ URL of the table of a whole collection (Task 4 adds the route) """
        return flask.url_for(
            'api.collection_tabledata', active_version=flask.g.active_version,
            collection=collection, **query)
```

`flask.g.relativeto` is a `Component` document set by `relativeto.load_relativeto` for the pages of the `component`, `emissionspec` and `hitefficiency` blueprints (`relativeto.py:24-35`); the API accepts only its string `original_id`, hence the conversion. `object_table_url(obj, table, relativeto=None)` drops it (a `None` query value is omitted by `url_for`). `collection_class` is called before the table lookup, so an unknown collection is a 404 even for an unknown table, and `load` happens last, so an unknown table never costs a query. The routes sit under `/versions/<active_version>/`, so `page_state()` (`app.py:129-147`) serves the weak ETag and 304.

- [ ] **Step 8: `tables.py` with the collection helpers**

Create `src/bgexplorer/application/tables.py` (Tasks 2, 3 and 6 add the computed tables below these helpers):

```python
""" Computed tables (contributions, bill of materials, source terms), built
from the models (no blueprints), and the helpers they share """
import flask
from .documents_api import COLLECTIONS

# the collections that have table data (a SourceTerm collection, if plan 05
# lists one in COLLECTIONS, is not a table of documents)
TABLE_COLLECTIONS = ('component', 'emission', 'hiteff', 'activation')

# collection (the UI's url prefix) -> endpoint (blueprint name) of its pages
VIEW_ENDPOINTS = {'component': 'component', 'emission': 'emissionspec',
                  'hiteff': 'hitefficiency', 'activation': 'activatedmaterial'}


def collection_of(doc_or_cls):
    """ ``'component'`` for a Component or Assembly, ``'emission'`` for any
    EmissionSpec, etc. """
    cls = doc_or_cls if isinstance(doc_or_cls, type) else type(doc_or_cls)
    for collection in TABLE_COLLECTIONS:
        if issubclass(cls, COLLECTIONS[collection]):
            return collection
    raise ValueError(f'{cls.__name__} has no tables')


def view_url(collection, doc, **query):
    """ The UI page of ``doc``; ``collection`` is ``collection_of(doc)`` """
    return flask.url_for(f'{VIEW_ENDPOINTS[collection]}.view',
                         objid=str(doc.original_id), **query)
```

Add to `TestTableApi` (and `from bgexplorer.application import tables` to the imports of the test file), pinning the map against the app's real routes:

```python
    def test_view_endpoints_follow_the_collection_prefix(self):
        for collection, endpoint in tables.VIEW_ENDPOINTS.items():
            self.assertTrue(
                self.url(f'{endpoint}.view', objid='x')
                .startswith(f'/explore/main/{collection}/'), collection)
```

- [ ] **Step 9: Register in `create_api` and skip the smoke test**

In `api.py`, immediately before the final `return api` of `create_api` (line 530 today):

```python
    from . import table_api
    table_api.register(api)
    return api
```
In `tests/test_app.py` find `SKIP_ENDPOINTS` and add `'api.collection_tabledata'` and `'api.object_tabledata'` (data endpoints with their own tests; Task 4 adds the first route, the name is harmless before).

- [ ] **Step 10: Run, then commit**

Run: `PYTHONPATH=src BGEXPLORER_TEST_MONGODB_URI=mongodb://127.0.0.1:27017/bgx_plan06 /home/agent/workspace/.venv/bin/python -m pytest tests/test_table_data.py -v`
Expected: all pass. Then `.../python -m pytest tests/test_layering.py -v` (if present). Commit: `git add -A && git commit -m "Add typed table cells and the table data API skeleton"`.

## Task 2: Results (contributions) table

The first real table, and the one that introduces `bgtables.js`. The page keeps its server-rendered headings; the rows come from `contributions`, and MathJax typesets the `\(..\)` cells.

**Files:**
- Create: `src/bgexplorer/application/static/bgtables.js`
- Modify: `application/tables.py`, `application/table_api.py`, `application/blueprints.py` (delete `results_table`, lines ~866-882), `application/relativeto.py` (`STICKY`), `templates/results_table.html`, `templates/results.html`, `templates/utils.html` (`plotscripts`), `static/bgplots.js` (`filteredTable`), `tests/test_table_data.py`, `tests/test_budget.py`, `tests/test_plotting.py`, `tests/test_unitcheck.py`, `tests/test_app.py`, `tests/test_browser.py`

**Interfaces:**
- Produces: `tables.contribution_columns(columns)`, `tables.contributions(obj, filters, relativeto, fmt)`; table `contributions` (`GET /versions/<v>/<collection>/<objid>/tabledata/contributions`) for the collections `component`, `emission`, `hiteff`: `{format, columns, data, count, ntotal, filtered}`, each row `{id: None, class: 'component depth<N>', cells: [label, value...]}`; JS `bgtables.esc`, `fetchJson`, `fill`, `typeset`, `cellNode`, `showContributions`, `contributionsError`.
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
RESULT_COLLECTIONS = ('component', 'emission', 'hiteff')


@object_table('contributions', RESULT_COLLECTIONS)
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
        self.assertIn(f'/component/{self.a2.original_id}/tabledata/contributions',
                      page)
        url = (f'/api/v1/versions/main/component/'
               f'{self.a2.original_id}/tabledata/contributions')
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
            f'/api/v1/versions/main/component/'
            f'{self.a1.original_id}/tabledata/contributions',
            query_string=dict(relativeto=str(self.a2.original_id))).get_json()
        labels = [r['cells'][0]['text'] for r in data['data']]
        self.assertIn('c2 label', labels)
        self.assertNotIn('c3', labels)
```
5. `tests/test_plotting.py::test_pages` (lines 212-214): replace the three lines with

```python
        data = self.client.get(f'/api/v1/versions/main/component/'
                               f'{self.a1.original_id}/tabledata/contributions'
                               ).get_json()
        self.assertIn('component depth1', [r['class'] for r in data['data']])
```
6. `tests/test_unitcheck.py::test_page_reports_mismatch` (lines 426-429): replace with

```python
        response = self.client.get(f'/api/v1/versions/main/component/'
                                   f'{self.comp.original_id}'
                                   '/tabledata/contributions')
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
- Produces: `tables.bom_cell(value, fmt)`, `tables.bom_table(obj, fmt)`; table `billofmaterials` of the `component` collection (`GET /api/v1/versions/<v>/component/<objid>/tabledata/billofmaterials`): columns from `bom_columns(version)` (`key`, `title`, `visible`, `group`, `units`), row id `'<placement ids>.<component id>'`, row class `bom-assembly` when the row has children.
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
        # the assay is an emission spec: the table is 404 under its collection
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
            f'/api/v1/versions/main/component/{obj.original_id}'
            '/tabledata/billofmaterials')
```
`test_page`: add, after the existing assertions, `self.assertIn(f'/component/{self.a2.original_id}/tabledata/billofmaterials', html)`.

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

Adds the generic `GET /api/v1/versions/<v>/<collection>/tabledata` endpoint, moves the four overview pages to it, and replaces the checkbox-plus-`c: [[html, sort]]` DataTables setup of `datatable.html` with `bgtables.dataTable`, which builds its columns from the `<th>` attributes. The reference picker (`?embedded=1`) keeps its in-page rows until Task 5, so `overview_rows.html` and `overview_queryset` stay for now.

**Files:**
- Create: `templates/overview_heads.html`
- Modify: `application/tables.py`, `application/table_api.py`, `application/blueprints.py` (delete `overview_data`), `static/bgtables.js`, `templates/datatable.html`, `templates/view_billofmaterials.html`, the four `templates/overview_*.html`, `tests/test_table_data.py`, `tests/test_app_components.py`, `tests/test_admin.py`, `tests/test_caching.py`, `tests/test_app_activatedmaterial.py`, `tests/test_browser.py`

**Interfaces:**
- Produces: `GET /api/v1/versions/<v>/<collection>/tabledata?fields=...` (the parameters and errors are in the table at the top of this plan); envelope `{version, format, draw, recordsTotal, recordsFiltered, data}`, each row `{id: <original_id>, url, class, cells: {<path>: cell}}`; a cell of a list (`sources.rate`) or of a list of embedded documents carries `items`, one cell per element, parallel to the other paths of the same list. `tables.resolve_path(cls, path)`, `tables.field_cell(doc, path, fmt)`, `tables.field_row(collection, doc, paths, fmt)`; `table_api.parse_fields`, `MAX_FIELDS`, `MAX_PAGE`, `SORTABLE`; the route `api.collection_tabledata` behind the `collection_table_url` global of Task 1. Template macros `datatable.render(heads, ...)` and `datatable.overview(collection, heads, rows)`. JS `bgtables.renderers`, `bgtables.dataTable(table, url, serverSide)` and `bgtables.state` (`{table, selected, rowTexts}`).
- Consumes: `documents_api.COLLECTIONS`, `documents_api.fields_query(qs, fields)` (plan 05), `documents.subclass_named` (plan 03), Task 1's `collection_class`, `api_errors`, `requested_format`, `TABLE_COLLECTIONS`, `view_url`, `collection_of`.

- [ ] **Step 1: Write the failing tests**

Add `import re` to the imports of `tests/test_table_data.py` and change its model import to `from bgexplorer.models.emissionspec import EmissionSource, EmissionSpec, SourceCategory` (`test_owned_and_type` needs the first two). Append:

```python
HEAD = re.compile(r'<th\b[^>]*>')
HEAD_FIELDS = re.compile(r'data-(field|fields|href|note|badge)="([^"]*)"')


def header_fields(html):
    """ The field paths the ``<th>`` of a page ask for, as the browser sends them """
    paths = []
    for head in HEAD.findall(html):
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
        from bgexplorer.models.hiteff import HitEfficiency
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
        from bgexplorer.models.settings import get_settings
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
        bad = [{'length': 'abc'}, {'length': 0}, {'length': table_api.MAX_PAGE + 1},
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
```
Add `from bgexplorer.application import table_api, tables` to the imports of the test file (Task 1 already imports `collection_of` from `tables`; keep it). `test_overview_pages_ask_for_valid_fields` fails until Step 5 puts the attributes into the headers; run it again then.

Run `tests/test_table_data.py -k TestCollectionTabledata`: expect 404/405 failures (no route yet).

- [ ] **Step 2: Field-path cells in `tables.py`**

Add to the imports of `tables.py`: `import pint`, `from mongoengine import fields as mf`, `from mongoengine.base import BaseField`, `from mongoengine.errors import LookUpError`, `from ..models.fields import RawDictField`, `from . import table_data as td` (`flask` is already imported). Add after `view_url`:

```python
# values a table cannot show: maps and binary data
UNSUPPORTED = (mf.DictField, mf.MapField, mf.BinaryField, RawDictField)


def resolve_path(cls, path):
    """ The chain of fields a dotted ``path`` leads through in ``cls`` (for
    ``sources.rate``: the list of sources, then its rate). A ValueError if the
    path leads nowhere a table can show a value. Fields that only a subclass
    has (``sample`` of an Assay) resolve on the base class; a document that
    lacks them has an empty cell. """
    names = path.split('.')
    if not all(names) or any(name.startswith('_') for name in names):
        raise ValueError(f'Bad field name {path!r}')
    try:
        chain = cls._lookup_field(names)
    except (LookUpError, KeyError, AttributeError) as error:
        raise ValueError(f'{cls.__name__} has no field {path!r}') from error
    # a dynamic embedded document (a source) answers any name with a string
    if not all(isinstance(field, BaseField) for field in chain):
        raise ValueError(f'{cls.__name__} has no field {path!r}')
    if any(isinstance(field, UNSUPPORTED) for field in chain):
        raise ValueError(f'{path!r} is a map or binary value; tables show '
                         'scalars, quantities and lists of them')
    last = chain[-1]
    if (isinstance(last, mf.EmbeddedDocumentField)
            or isinstance(getattr(last, 'field', None),
                          mf.EmbeddedDocumentField)):
        raise ValueError(f'{path!r} is an embedded document; ask for its '
                         f'fields ({path}.<name>)')
    return chain


def _path_value(value, names):
    """ What ``names`` lead to below ``value``; lists are mapped over, a
    missing value is None, so lists of paths stay parallel """
    if isinstance(value, list):
        return [_path_value(item, names) for item in value]
    if not names or value is None:
        return value
    return _path_value(getattr(value, names[0], None), names[1:])


def _value_cell(value, fmt):
    if isinstance(value, list):
        items = [_value_cell(item, fmt) for item in value]
        text = ', '.join(item['text'] for item in items if item['text'])
        return td.cell(text, text, sort=text.lower(), items=items)
    if hasattr(value, 'original_id'):          # a referenced document
        text = getattr(value, 'name', None) or str(value.original_id)
        try:
            href = view_url(collection_of(value), value)
        except ValueError:                     # a class without pages
            href = None
        return td.link_cell(text, href)
    result = td.format_cell(value, fmt)
    if hasattr(value, 'm') and hasattr(value, 'units'):
        # sort keys in base units, so 10 mBq/kg and 1 Bq/kg compare
        try:
            result['sort'] = td.sort_value(value.to_base_units())
        except (AttributeError, ValueError, pint.errors.PintError):
            pass
    return result


def field_cell(doc, path, fmt):
    """ The typed cell of the value at the dotted ``path`` of ``doc`` """
    return _value_cell(_path_value(doc, path.split('.')), fmt)


def field_row(collection, doc, paths, fmt):
    return {'id': str(doc.original_id), 'url': view_url(collection, doc),
            'class': type(doc).__name__.lower(),
            'cells': {path: field_cell(doc, path, fmt) for path in paths}}
```

`cls._lookup_field` is mongoengine API (underscore-prefixed), but it is what `order_by` and `only` use to resolve the same paths; `tests/test_table_data.py::test_bad_fields` pins what it rejects. Checked against the models: it resolves paths through lists (`sources.rate` gives `[EmbeddedDocumentListField, UncertainQuantityField]`), `sample.vendor` on the base class `EmissionSpec`, answers `DynamicField` for any name of the dynamic `HitEfficiency` (so its extra columns are accepted, with empty cells where a document lacks them), and raises `LookUpError` for unknown names of non-dynamic documents and for `_id`. `sources.nonsense` is not an error: `EmissionSource` is dynamic, so the chain ends in the plain string `'nonsense'`; hence the `BaseField` check.

Nothing moves out of `blueprints.py` here: `overview_queryset` (which the picker's in-page rows still use) and `overview_rows.html` stay until Task 5.

- [ ] **Step 3: The endpoint in `table_api.py`**

Add to the imports `import operator`, `from mongoengine import Q`, `from mongoengine import fields as mf`, and change two of the existing ones: `from .documents import load_document, subclass_named`, `from .documents_api import COLLECTIONS, fields_query`. Add after `relativeto`:

```python
MAX_FIELDS = 40
MAX_PAGE = 1000

# stored fields the database can order by (quantities are not among them:
# they are text in the database)
SORTABLE = (mf.StringField, mf.IntField, mf.FloatField, mf.DateTimeField,
            mf.DateField, mf.BooleanField, mf.EnumField)


def int_arg(name, default, low=0, high=None):
    raw = flask.request.args.get(name)
    if raw is None:
        return default
    try:
        value = int(raw)
    except ValueError:
        raise ValueError(f'{name} must be an integer, not {raw!r}') from None
    if value < low:
        raise ValueError(f'{name} must be at least {low}')
    if high is not None and value > high:
        raise ValueError(f'{name} must be at most {high}')
    return value


def split_fields(raw):
    """ The distinct paths of a ``fields`` parameter """
    paths = list(dict.fromkeys(
        path.strip() for path in (raw or '').split(',') if path.strip()))
    if not paths:
        raise ValueError('fields is required: a comma-separated list of '
                         'field paths, e.g. fields=name,mass')
    if len(paths) > MAX_FIELDS:
        raise ValueError(f'at most {MAX_FIELDS} fields per request, not '
                         f'{len(paths)}')
    return paths


def parse_fields(cls, raw):
    """ ``(paths, {path: field chain})`` of a ``fields`` parameter """
    paths = split_fields(raw)
    return paths, {path: tables.resolve_path(cls, path) for path in paths}


def in_list(chain):
    return any(isinstance(field, mf.ListField) for field in chain)


def search_filter(paths, resolved, term):
    """ Case-insensitive text search over the text fields of ``fields`` """
    clauses = [Q(**{path.replace('.', '__') + '__icontains': term})
               for path in paths
               if isinstance(resolved[path][-1], mf.StringField)
               and not in_list(resolved[path])]
    if not clauses:
        raise ValueError('search needs at least one single-valued text '
                         'field in fields')
    return functools.reduce(operator.or_, clauses)
```
and, inside `register(api)` before `object_tabledata`:

```python
    @api.get('/versions/<active_version>/<collection>/tabledata')
    @api_errors
    def collection_tabledata(collection):
        cls = collection_class(collection)
        fmt = requested_format()
        paths, resolved = parse_fields(cls, flask.request.args.get('fields'))
        name = flask.request.args.get('type')
        if name:
            try:
                cls = subclass_named(cls, name)
            except LookupError as error:
                raise ValueError(f'{collection} has no type {name!r}') \
                    from error
        docs = cls.select_version(flask.g.active_version)
        if (collection == 'emission' and
                flask.request.args.get('owned') not in ('1', 'true')):
            docs = docs(owner=None)
        total = docs.count()
        term = flask.request.args.get('search[value]', '')
        if term:
            docs = docs.filter(search_filter(paths, resolved, term))
        filtered = docs.count() if term else total
        keys = ['original_id']
        field = flask.request.args.get('order[0][field]')
        if field:
            direction = flask.request.args.get('order[0][dir]', 'asc')
            if direction not in ('asc', 'desc'):
                raise ValueError("order[0][dir] must be 'asc' or 'desc'")
            chain = resolved.get(field)
            if chain is None:
                raise ValueError(f'cannot order by {field!r}: it is not in '
                                 'fields')
            if in_list(chain) or not isinstance(chain[-1], SORTABLE):
                raise ValueError(
                    f'cannot order by {field!r}: the server orders only '
                    'single-valued text, number, date and boolean fields')
            keys.insert(0, ('-' if direction == 'desc' else '')
                        + field.replace('.', '__'))
        docs = docs.order_by(*keys)
        start = int_arg('start', 0)
        length = int_arg('length', None, 1, MAX_PAGE)
        draw = int_arg('draw', 0)
        docs = docs.skip(start)
        if length:
            docs = docs.limit(length)
        docs = fields_query(docs, ['original_id', *paths])
        return flask.jsonify({
            'version': flask.g.active_version, 'format': fmt, 'draw': draw,
            'recordsTotal': total, 'recordsFiltered': filtered,
            'data': [tables.field_row(collection, doc, paths, fmt)
                     for doc in docs]})
```
`draw`, `recordsTotal` and `recordsFiltered` are the names DataTables expects of a server-side response; a client-side table ignores them. `fields_query` is plan 05's helper: `.only(...)` of the validated paths, switching to `.all_fields().only(...)` when a requested path is a field the class excludes by default (`spectra`, `attachments`), so it receives only paths `resolve_path` accepted. If plan 05 settles on another signature, this is the one call to adapt. The search is a substring match on the text fields among `fields` (no quantities, no lists); `?search[value]=` is data, never a pattern (`icontains` escapes it).

Run `tests/test_table_data.py -k "TestCollectionTabledata and not overview"`. Expect pass; if `test_hitefficiency_extra_columns` fails with an empty `geometry`, `fields_query` is not projecting dynamic names (check `only('geometry')` against a `HitEfficiency`), and if a dotted path such as `sources.rate` comes back whole, check that it passes the dotted paths through unchanged.

- [ ] **Step 4: `bgtables.dataTable`, the header glue and the renderers**

In `static/bgtables.js`, add before the `return {...}` of the module:

```js
    /* ---- columns declared by the headings ----
     * A heading says which fields of the endpoint it shows and how:
     *   data-field / data-fields  the field paths (comma-separated)
     *   data-render               a renderer of `renderers` (default: text)
     *   data-href, data-note, data-badge   a field for the link / a small note
     *                             / a badge of the name (renderer `link`)
     *   data-sort="yes"           the column can be ordered
     *   data-sort-field           the field a server-side order uses
     *                             (default: the heading's only field)
     * The cells of a row are by field path; a renderer turns the cells of its
     * fields into one cell of the same shape as a server cell, which cellNode
     * draws (so everything is escaped the same way). */
    const NO_CELL = {v: null, text: '', sort: null, href: null};

    function cellOf(row, path){
        return (row.cells && row.cells[path]) || NO_CELL;
    }

    function itemsOf(row, path){
        return cellOf(row, path).items || [];
    }

    function headerSpec(th){
        const data = th.dataset;
        const fields = (data.fields || data.field || '').split(',')
            .map(path => path.trim()).filter(Boolean);
        const spec = {
            fields: fields, render: data.render || 'text',
            href: data.href || null, note: data.note || null,
            badge: data.badge || null, badgeTitle: data.badgeTitle || '',
            sourceName: data.sourceName || null, sortable: data.sort === 'yes',
            sortField: data.sortField
                || (fields.length === 1 ? fields[0] : null)};
        spec.paths = Array.from(new Set(fields.concat(
            [spec.href, spec.note, spec.badge].filter(Boolean))));
        return spec;
    }

    /* One spec per heading of `table`; null for the select-all column */
    function headerSpecs(table){
        return Array.from(table.tHead.rows[0].cells).map(th =>
            th.querySelector('.select-all') ? null : headerSpec(th));
    }

    /* The `fields` a table asks the endpoint for: the union of its headings */
    function tableFields(specs){
        const paths = new Set();
        specs.filter(Boolean).forEach(spec =>
            spec.paths.forEach(path => paths.add(path)));
        return Array.from(paths);
    }

    /* A page can register more: bgtables.renderers.mine = (row, spec) => cell */
    const renderers = {
        /* the texts of the fields joined by a space; one field keeps its own
         * cell (quantity sort keys, links); data-href gives the link */
        text: function(row, spec){
            const cells = spec.fields.map(path => cellOf(row, path));
            const href = spec.href ? cellOf(row, spec.href).text || null : null;
            if(cells.length === 1)
                return Object.assign({}, cells[0],
                                     {href: href || cells[0].href});
            const text = cells.map(cell => cell.text).filter(Boolean).join(' ');
            return {v: text, text: text, sort: text.toLowerCase(), href: href};
        },
        /* the name of a document: linked to its page, with a note and a badge */
        link: function(row, spec){
            const cell = renderers.text(row, spec);
            if(!spec.href)
                cell.href = row.url;
            if(spec.note)
                cell.note = cellOf(row, spec.note).text;
            const badge = spec.badge ? cellOf(row, spec.badge).text : '';
            if(badge){
                cell.badge = badge;
                cell.badge_title = spec.badgeTitle + badge;
            }
            return cell;
        },
        quantity: function(row, spec){ return renderers.text(row, spec); },
        number: function(row, spec){ return renderers.text(row, spec); },
        /* the day of a timestamp, the full time as the tooltip */
        date: function(row, spec){
            const cell = renderers.text(row, spec);
            return Object.assign({}, cell,
                                 {text: cell.text.slice(0, 10), title: cell.text});
        },
        /* the elements of one list field, comma-separated */
        list: function(row, spec){
            const text = itemsOf(row, spec.fields[0])
                .map(item => item.text).filter(Boolean).join(', ');
            return {v: text, text: text, sort: text.toLowerCase(), href: null};
        },
        /* the rate of the source `data-source-name` out of the parallel lists
         * sources.name, sources.rate, sources.generated_from */
        sourcerate: function(row, spec){
            const [namePath, ratePath, generatedPath] = spec.fields;
            const index = itemsOf(row, namePath)
                .findIndex(item => item.text === spec.sourceName);
            if(index < 0)
                return NO_CELL;
            const generated = (itemsOf(row, generatedPath)[index] || NO_CELL).text;
            return Object.assign({}, itemsOf(row, ratePath)[index] || NO_CELL,
                {class: generated ? 'emissionrate autosource' : 'emissionrate'});
        },
        /* a publication: its organisation, its label linked to its url, its
         * details; the full reference as the tooltip. Fields, in this order:
         * org, shortlabel, url, details, reference */
        reference: function(row, spec){
            const [org, label, url, details, full] =
                spec.fields.map(path => cellOf(row, path).text);
            const parts = [];
            if(org)
                parts.push({text: org});
            if(label || url)
                parts.push({text: label || url, href: url || null,
                            external: /^https?:/i.test(url || '')});
            if(details)
                parts.push({text: '(' + details + ')'});
            const text = parts.map(part => part.text).join(' ');
            return {v: text, text: text, sort: text.toLowerCase(), href: null,
                    parts: parts, layout: 'inline', title: full || null};
        }
    };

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

    /* The request of a table: the fields its headings show, the format of its
     * `data-format` (plain unless it is latex) and, server-side, the paging,
     * search and order (by field, as the endpoint wants; only the first order
     * is sent) */
    function requestParams(table, specs, serverSide){
        const fields = tableFields(specs).join(',');
        const format = table.dataset.format || 'plain';
        return function(params){
            const request = {fields: fields, format: format};
            if(!serverSide)
                return request;
            request.draw = params.draw;
            request.start = params.start;
            request.length = params.length;
            request['search[value]'] = params.search.value;
            const order = (params.order || [])[0];
            if(order){
                request['order[0][field]'] = specs[order.column].sortField;
                request['order[0][dir]'] = order.dir;
            }
            return request;
        };
    }

    /* The DataTables columns of `table`: the selection checkbox, then one
     * column per heading, drawn from the cells of its fields */
    function dataColumns(specs, serverSide){
        return specs.map(spec => {
            if(!spec)
                return {data: null, defaultContent: '', orderable: false,
                        searchable: false, className: 'select-checkbox'};
            const renderer = renderers[spec.render];
            if(!renderer)
                throw new Error(`Unknown renderer "${spec.render}"`);
            if(serverSide && spec.sortable && !spec.sortField)
                throw new Error('A server-side column with several fields '
                                + 'needs data-sort-field');
            return {
                data: null, orderable: spec.sortable,
                render: function(data, type, row){
                    const cell = renderer(row, spec);
                    if(type === 'sort' || type === 'type')
                        return cell.sort === null || cell.sort === undefined
                            ? '' : cell.sort;
                    if(type === 'filter')
                        return cellText(cell);
                    return esc(cell.text);
                },
                createdCell: function(td, data, row){
                    const cell = renderer(row, spec);
                    styleCell(td, cell);
                    td.replaceChildren(cellNode(cell));
                }
            };
        });
    }

    /* Turn `table` (headings only, the first one the select-all checkbox)
     * into a DataTable that gets its rows from the table endpoint `url`.
     * Client-side, all rows are fetched and ordered and searched by their
     * typed `sort` and `text`; server-side the endpoint pages, orders and
     * searches. Rows are selected with Select. */
    function dataTable(table, url, serverSide){
        const specs = headerSpecs(table);
        const rowTexts = row => specs.filter(Boolean).map(spec =>
            cellText(renderers[spec.render](row, spec)));
        const dt = state.table = new DataTable(table, {
            ajax: {url: url, dataSrc: 'data',
                   data: requestParams(table, specs, serverSide),
                   error: (xhr, status, error) =>
                       tableError(table, xhr, status, error)},
            serverSide: serverSide, processing: true,
            columns: dataColumns(specs, serverSide), rowId: 'id',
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
            if(table.dataset.format === 'latex')
                typeset(table);
        });
        dt.on('select', function(e, api, type, indexes){
            if(type !== 'row')
                return;
            api.rows(indexes).every(function(){
                state.selected.add(this.id());
                state.rowTexts.set(this.id(), rowTexts(this.data()));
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
and add `dataTable: dataTable, state: state, renderers: renderers` to the returned object. The renderers return a cell, never HTML, so `cellNode` escapes everything the same way as for a server cell; the DataTables `display` render (`esc(cell.text)`) is only what the search box and the no-JS fallback see. A heading's `data-sort="yes"` is what makes a column orderable; a column with several fields sorts on the joined text, client-side.

- [ ] **Step 5: Templates**

`templates/datatable.html`:

1. In `scripts()`, after the `datatables.select.min.js` tag add `<script src="{{ url_for('static', filename='bgtables.js') }}"></script>`. Remove the explicit `bgtables.js` tag that Task 3 put in `view_billofmaterials.html` (it loads `datatable.scripts(...)`; check with `grep -n "datatable.scripts" src/bgexplorer/application/templates/view_billofmaterials.html`; if it calls `scripts(initialize=false)` the tag is still loaded, as it is outside the `initialize` block).
2. Replace the whole `{%- if initialize %} ... {% endif -%}` block (lines 27-130) with:

```html
{%- if initialize %}
<script>
    // a table with `data-ajax-url` gets its rows as typed json from a table
    // endpoint (bgtables.dataTable), its columns from its headings; with
    // `data-server-side` the endpoint also pages, sorts and searches them.
    // Other tables are plain DataTables.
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
(The bulk `fetch` calls are the page's existing bulk endpoints; plan 04 moves them to jobs, not this plan.)

3. Replace the comment and the first lines of the `render` macro: the headings are no longer a list of titles but the markup of the `<th>` elements, which carry what the column shows (see the header glue of Step 4):

```html
{#- `heads` is the markup of the `<th>` elements (data-field, data-render, ...).
    With `ajax_url`, the rows are the typed json of that table endpoint and
    the columns are built from `heads`; `data_format` ('latex') is the format
    it is asked for. Otherwise the rows are `caller()` -#}
{% macro render(heads, tableid="dtable", bulk=false, ajax_url=none, server_side=false, data_format=none) %}
```
and the `<table ...>` and `<thead>` of the macro become:

```html
<table id="{{ tableid }}" class="table table-hover table-bordered table-sm  nowrap datatable" width="100%"
    {%- if ajax_url %} data-ajax-url="{{ ajax_url }}"{% if server_side %} data-server-side="1"{% endif %}{% endif %}
    {%- if data_format %} data-format="{{ data_format }}"{% endif %}>
    <thead class="table-light">
        <tr>
            {%- if bulk %}<th style="width:1px"><input type="checkbox" class="select-all"></th>{% endif %}
            {{ heads }}
        </tr>
    </thead>
```
The `unsortable` parameter and `data-orderable` are gone: a column is orderable if its `<th>` says `data-sort="yes"`. (`heads` is built with `{% set heads %}...{% endset %}`, which is markup the template already trusts; titles that come from data, such as the source names below, go through `{{ }}` inside it and are escaped.)

4. Replace the `overview` macro with:

```html
{#- an overview table of `collection`. In a reference picker (`embedded`) its
    rows are in the page, otherwise they come from the collection's
    `tabledata` endpoint -#}
{% macro overview(collection, heads, rows) %}
{%- if request.args.get('embedded') %}
{%- call render(heads, bulk=true) %}{{ rows }}{% endcall %}
{%- else %}
{%- call render(heads, bulk=true, ajax_url=collection_table_url(collection, owned=request.args.get('owned'))) %}{% endcall %}
{%- endif %}
{% endmacro %}
```
(`fields` and `format` are added by `bgtables.dataTable` from the headings, not put into the url.)

The headings of the four collections are declared once, in a new `templates/overview_heads.html` (the reference picker of Task 5 shows the same columns, so they are macros):

```html
{#- The `<th>` of the overview tables, one macro per collection. A `<th>`
    says which fields of `.../<collection>/tabledata` its column shows
    (`data-field`/`data-fields`), how (`data-render`, a renderer of
    bgtables.js) and whether it can be ordered (`data-sort="yes"`) -#}
{% macro component() -%}
<th data-field="name" data-render="link" data-sort="yes">Name</th>
<th data-field="hierarchy_level" data-sort="yes">Hierarchy</th>
<th data-field="description" data-sort="yes">Description</th>
<th data-field="material" data-sort="yes">Material</th>
<th data-field="mass" data-render="quantity" data-sort="yes">Mass</th>
<th data-field="confidence_rating" data-sort="yes">Confidence</th>
<th data-fields="purchaseinfo.vendor,purchaseinfo.partnum,purchaseinfo.batch" data-href="purchaseinfo.link" data-sort="yes">Part</th>
<th data-field="modified" data-render="date" data-sort="yes">Modified</th>
{%- endmacro %}

{% macro emission() -%}
<th data-field="name" data-render="link" data-note="description" data-badge="owner" data-badge-title="Belongs to " data-sort="yes">Name</th>
<th data-fields="sample.material,sample.vendor,sample.partnum,sample.batch" data-sort="yes">Sample</th>
{%- for name in all_source_names() %}
<th data-fields="sources.name,sources.rate,sources.generated_from" data-render="sourcerate" data-source-name="{{ name }}" data-sort="yes">{{ name }}</th>
{%- endfor %}
<th data-fields="measurement.institution,measurement.technique" data-sort="yes">Measurement</th>
<th data-fields="publication.org,publication.shortlabel,publication.url,publication.details,publication.reference" data-render="reference" data-sort="yes">Reference</th>
<th data-field="modified" data-render="date" data-sort="yes">Modified</th>
{%- endmacro %}

{% macro hiteff() -%}
<th data-field="source" data-render="link" data-sort="yes">Source</th>
<th data-field="location" data-sort="yes">Location</th>
<th data-field="nprimaries" data-sort="yes">Nprimaries</th>
<th data-fields="primary_particle,primary_spectrum" data-sort="yes">Primary</th>
<th data-field="norm" data-sort="yes">Multiplier</th>
{%- for name in settings.hiteffdbconfig.extra_columns %}
<th data-field="{{ name }}" data-sort="yes">{{ name }}</th>
{%- endfor %}
{%- endmacro %}

{% macro activation() -%}
<th data-field="name" data-render="link" data-sort="yes">Name</th>
<th data-field="material" data-sort="yes">Material</th>
<th data-field="isotopes.isotope" data-render="list" data-sort="yes">Isotopes</th>
<th data-fields="publication.org,publication.shortlabel,publication.url,publication.details,publication.reference" data-render="reference" data-sort="yes">Reference</th>
<th data-field="modified" data-render="date" data-sort="yes">Modified</th>
{%- endmacro %}
```
(A macro's result is markup, so `datatable.render` prints it unescaped; the source and column names inside are escaped by `{{ }}`.) Each of the four overview templates gets `{%- import "overview_heads.html" as heads with context -%}` next to its other imports (before the `{% extends %}` line or the `{%- if not embedded -%}` of the pages that have one; the macros read `settings` and `all_source_names()`), and its `pagecontent` block becomes the one line below, replacing the `{% set headers = ... %}` and the `datatable.overview` lines:

- `overview_component.html`: `{{ datatable.overview('component', heads.component(), rows.component(data)) }}`
- `overview_emissionspec.html`: `{{ datatable.overview('emission', heads.emission(), rows.emissionspec(data)) }}`
- `overview_hitefficiency.html`: `{{ datatable.overview('hiteff', heads.hiteff(), rows.hitefficiency(data)) }}`
- `overview_activatedmaterial.html`: `{{ datatable.overview('activation', heads.activation(), rows.activatedmaterial(data)) }}`

Each page has the same number of columns as before (the picker's in-page rows still have those columns). The extra hit efficiency columns are the `settings.hiteffdbconfig.extra_columns` of the version, now a field name each, resolved on the dynamic `HitEfficiency` (a name no document has gives empty cells).

`blueprints.py`: delete the `overview_data` handler (lines ~340-348) and update the comment of `overview` to say "the table loads its rows from the collection's `tabledata` endpoint, unless it is embedded in a form's reference picker". `table_rows` stays for now (`sourceterm_data` uses it until Task 6).

Run `tests/test_table_data.py -k TestCollectionTabledata`: all pass now, including `test_overview_pages_ask_for_valid_fields`.

- [ ] **Step 6: Convert the tests that pin `overview_data`**

Import `header_fields` where needed: `from tests.test_table_data import header_fields` (the function only, so the test classes of that module are not collected twice). The endpoint of a page is `{endpoint: collection}` by `tables.VIEW_ENDPOINTS` inverted.

`tests/test_app_components.py::test_overview_data`: replace the JSON part. The loop body becomes:

```python
                collection = {v: k for k, v in
                              tables.VIEW_ENDPOINTS.items()}[clsname]
                url = self.url(f'{clsname}.overview')
                html = self.html(self.client.get(url))
                self.assertIn(f'/api/v1/versions/main/{collection}/tabledata',
                              html)
                self.assertNotIn('<tr class=', html)
                response = self.client.get(
                    f'/api/v1/versions/main/{collection}/tabledata',
                    query_string={'fields': ','.join(header_fields(html))})
                self.assertEqual(response.status_code, 200)
                rows = response.get_json()['data']
                self.assertTrue(rows[0]['id'])
                self.assertTrue(any(
                    name in [cell['text'] for cell in row['cells'].values()]
                    for row in rows))
                picker = self.html(self.client.get(url + '?embedded=1'))
                self.assertIn('<tr class=', picker)
                self.assertNotIn('data-ajax-url="', picker)
```
(`from bgexplorer.application import tables` joins the test's imports.) The sort-value block after it:

```python
        # the sort value of a mass is in kg, of a rate in base units
        mass = self.client.get('/api/v1/versions/main/component/tabledata',
                               query_string={'fields': 'name,mass'})
        c1 = [row for row in mass.get_json()['data']
              if row['cells']['name']['text'] == 'c1'][0]
        self.assertEqual(c1['cells']['mass']['sort'], 1.0)
        specs = self.client.get(
            '/api/v1/versions/main/emission/tabledata',
            query_string={'fields': 'name,sources.rate'}).get_json()['data']
        e1 = [row for row in specs if row['cells']['name']['text'] == 'e1'][0]
        self.assertEqual(e1['cells']['sources.rate']['items'][0]['sort'],
                         0.001)
```
The embedded assertions stay until Task 5. In the owned-specs test (`~line 371`):

```python
        # owned specs are only listed on request, and not in the picker
        overview = '/api/v1/versions/b/emission/tabledata'

        def listed(**query):
            data = self.client.get(overview, query_string={
                'fields': 'name', **query}).get_json()
            return [row['cells']['name']['text'] for row in data['data']]
        self.assertNotIn('c1 own', listed())
        self.assertNotIn('>c1 own</a>', self.html(self.client.get(
            self.url('emissionspec.overview', 'b', embedded=1))))
        self.assertIn('c1 own', listed(owned=1))
```
`tests/test_admin.py::test_version_named_admin`: replace the two lines starting `data = self.client.get(self.url('component.overview_data'...` with

```python
        data = self.client.get('/api/v1/versions/admin/component/tabledata',
                               query_string={'fields': 'name'})
        self.assertIn('c1', [row['cells']['name']['text']
                             for row in data.get_json()['data']])
```
`tests/test_caching.py::test_table_data`: the first URL of the tuple becomes `'/api/v1/versions/main/component/tabledata?fields=name'`.

`tests/test_app_activatedmaterial.py::test_overview_and_view`: replace the `data = ...overview_data...` block with

```python
        self.assertIn('/activation/tabledata', html)
        rows = self.client.get(
            '/api/v1/versions/b/activation/tabledata',
            query_string={'fields': ','.join(header_fields(html))}
        ).get_json()['data']
        texts = [cell['text'] for row in rows for cell in row['cells'].values()]
        self.assertIn('Co60, Mn54', texts)
        self.assertIn('Cu ref', texts)
```
(`'Co60, Mn54'` is the joined text of the `isotopes.isotope` list cell; `'Cu ref'` is the `publication.shortlabel` cell.) After the edits `grep -rn overview_data tests/ src/` finds only the comment of `overview_rows.html`, which Task 5 deletes.

Run, one at a time: `tests/test_table_data.py -k TestCollectionTabledata`, then `tests/test_app_components.py -k "overview or owned"`, `tests/test_admin.py -k admin`, `tests/test_caching.py -k table_data`, `tests/test_app_activatedmaterial.py -k overview`.

- [ ] **Step 7: Browser test**

Add to `TestTablesInBrowser` (with `from bgexplorer.models.common import units` in its imports):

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
        # numbers sort as numbers, whatever the unit the text shows
        page.locator('#dtable thead th', has_text='Mass').click()
        masses = [units(text).to('kg').magnitude for text in page.locator(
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
*Manual fallback.* With `serve_tables.py` of Task 2: `browser_navigate` to the component overview of the fixture, `browser_wait_for` text `c1`, `browser_snapshot` (rows present, headings as in the test), `browser_click` the first row's checkbox cell and check that the bar shows "1 selected", click "Export CSV" (no error), `browser_console_messages` level `error`: none. Repeat for the emission overview (a column per source, the Reference column links its label), the hit efficiency overview and `activation`.

- [ ] **Step 8: Run and commit**

One session at a time: `tests/test_table_data.py`, then the targeted runs of Step 6, `tests/test_browser.py -k "test_overview or test_results_table or test_bom"`. Commit: `git add -A && git commit -m "Serve the overview tables from the generic tabledata endpoint"`.

*Deliberate differences from the old overview pages* (the contract the overview reconciles): the Modified column shows the date (`YYYY-MM-DD`, full time as tooltip) instead of `pretty_date`; the mass heading is "Mass" and shows the text with its unit ('500 g'), sorting in kg; the Part column is `vendor partnum batch` without the word "batch" and links to the part's link; the Sample column drops the "(batch)" decoration; Nprimaries shows an empty cell instead of "N/A" and the bias weight is no longer in the table; the Multiplier shows the enum's value; each row's `class` is the lowercase class name (`assembly`, `component`); the Reference column is the same on the emission and activation pages; sort keys of quantities are in base units, so they compare across units of one dimension; the sort key of an empty cell is empty.

## Task 5: Reference picker

The picker (`forms.html` `loadReferenceSelector`) fetched the whole overview page with `?embedded=1` and put it in a modal. It now reads the headings of the picked collection from a `<template>` in the page (the same `overview_heads.html` macros as the overview pages), fetches the collection's `tabledata` with the fields those headings ask for, and builds a plain table from the rows with the same renderers. With its last consumer gone, the `embedded` branch of every overview page, `overview_rows.html` and `overview_queryset` are deleted.

**Files:**
- Modify: `application/tables.py`, `application/table_api.py`, `application/blueprints.py`, `static/bgtables.js`, `templates/forms.html`, `templates/datatable.html` (`overview` macro), the four `templates/overview_*.html`, `tests/test_table_data.py`, `tests/test_app_components.py`, `tests/test_app_activatedmaterial.py`, `tests/test_browser.py`
- Delete: `templates/overview_rows.html`

**Interfaces:**
- Produces: `tables.ENDPOINT_COLLECTIONS` (`{'component': 'component', 'emissionspec': 'emission', 'hitefficiency': 'hiteff', 'activatedmaterial': 'activation'}`, the inverse of `VIEW_ENDPOINTS`), the template global `picker_collection(endpoint)`, `bgtables.pickerTable(collection, url) -> Promise<HTMLTableElement>`; picker buttons carry `data-collection` and `data-url` (the collection's `tabledata` url); `forms.modal()` carries one `<template id="pickerheads-<collection>">` of headings per collection.
- Consumes: Task 4's `overview_heads.html`, `headerSpecs`, `tableFields`, `renderers`, `collection_table_url`; Task 1's `fetchJson`, `node`, `cellNode`, `styleCell`.

- [ ] **Step 1: Write the failing tests**

Add to `tests/test_table_data.py` (`re`, `tables` and `header_fields` are already there from Task 4):

```python
class TestReferencePicker(TableFixture):
    def test_reference_endpoints_are_collections(self):
        """ every `endpoint=` of a reference field is a collection with table
        data, so every reference picker has data to show """
        import pathlib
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
```
Run `tests/test_table_data.py -k TestReferencePicker`. The first test passes already (it only needs `ENDPOINT_COLLECTIONS`, so it fails with an `AttributeError` until Step 2); the others fail until Steps 4 and 5.

- [ ] **Step 2: Collection of an endpoint, as a template global**

`tables.py`, after `VIEW_ENDPOINTS`:

```python
# endpoint (blueprint name) -> collection: what a reference field's `endpoint=` shows
ENDPOINT_COLLECTIONS = {endpoint: collection
                        for collection, endpoint in VIEW_ENDPOINTS.items()}
```
`table_api.register`, after `collection_table_url`:

```python
    @api.app_template_global()
    def picker_collection(endpoint):
        """ The collection a reference field's `endpoint=` lists """
        return tables.ENDPOINT_COLLECTIONS[endpoint]
```

- [ ] **Step 3: The picker table builder**

Add to `bgtables.js` before the `return`, and `pickerTable: pickerTable` to the returned object:

```js
    /* The table of a collection as a plain, unattached table for the
     * reference picker: its headings are the `<th>` of the page's
     * `<template id="pickerheads-<collection>">`, its rows come from the
     * collection's table endpoint `url`, drawn with the renderers (so a cell
     * is text, never markup). Each row carries its id as `data-original_id`
     * and each cell its sort key as `data-order`. The caller attaches the
     * table and makes it a DataTable. Rejects with the API's message. */
    function pickerTable(collection, url){
        const heads = document.getElementById('pickerheads-' + collection);
        if(!heads)
            return Promise.reject(new Error(`no headings for ${collection}`));
        const table = heads.content.querySelector('table').cloneNode(true);
        table.className = 'table table-hover table-sm nowrap';
        const specs = headerSpecs(table);
        return fetchJson(url, {fields: tableFields(specs).join(','),
                               format: 'plain'}).then(data => {
            const body = table.appendChild(node('tbody'));
            for(const row of data.data){
                const tr = body.appendChild(node('tr'));
                tr.dataset.original_id = row.id;
                for(const spec of specs){
                    const cell = renderers[spec.render](row, spec);
                    const td = tr.appendChild(node('td'));
                    styleCell(td, cell);
                    if(cell.sort !== null && cell.sort !== undefined)
                        td.dataset.order = cell.sort;
                    td.appendChild(cellNode(cell));
                }
            }
            return table;
        });
    }
```
(`headerSpecs` skips nothing here: the picker headings have no select-all column. DataTables takes a cell's order key from `data-order`.)

- [ ] **Step 4: `forms.html`**

1. First line of the file, before `{% macro formscripts() %}`: `{%- import "overview_heads.html" as heads with context -%}` (the `modal` macro below uses it; a page that imports `forms.html` without context and never calls `modal` is not affected).
2. At the top of `formscripts()`, before the first `<script>`, add `<script src="{{ url_for('static', filename='bgtables.js') }}"></script>` (the module builds itself once, so pages that also load `datatable.scripts()` are fine).
3. In `modal()`, after the closing `</div>` of the modal, add the headings the picker shows:

```html
{%- for collection, columns in (('component', heads.component), ('emission', heads.emission), ('hiteff', heads.hiteff), ('activation', heads.activation)) %}
<template id="pickerheads-{{ collection }}"><table><thead><tr>{{ columns() }}</tr></thead></table></template>
{%- endfor %}
```
4. Both picker buttons (lines ~150 and ~175): replace `data-url="{{ url_for(field.endpoint~'.overview',embedded=1) }}"` (the second has a space after the comma) with `data-collection="{{ picker_collection(field.endpoint) }}" data-url="{{ collection_table_url(picker_collection(field.endpoint)) }}"`.
5. Replace the body of `loadReferenceSelector` after `modal.show();` (through the closing `});` of the `.then`) with:

```js
        var modalBody = document.getElementById("selectReferenceModalBody");
        modalBody.textContent = 'Loading...';
        bgtables.pickerTable(caller.dataset.collection, caller.dataset.url).then(table => {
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
(`dtable` is built after the rows are attached, so DataTables reads the `data-order` keys; with more than a screenful of rows it pages, and the `onclick` handlers set before it redraws stay on the row nodes it keeps.)

- [ ] **Step 5: Remove the embedded branches**

1. `templates/datatable.html`, macro `overview`: replace with

```html
{#- an overview table; its rows come from the collection's `tabledata` endpoint -#}
{% macro overview(collection, heads) %}
{%- call render(heads, bulk=true, ajax_url=collection_table_url(collection, owned=request.args.get('owned'))) %}{% endcall %}
{% endmacro %}
```
2. Each `templates/overview_<kind>.html`: delete the `{%- import "overview_rows.html" as rows with context -%}` line and, in the three pages that have one, the `{%- set embedded = ... -%}` line, the `{%- if not embedded -%}` line and its matching `{%- endif -%}` (the one after the `{% endblock %}` of the last head block, just before `{% block pagecontent %}`), keeping the `{% extends %}` and the blocks between them. `pagecontent` loses the `rows.<kind>(data)` argument: `{{ datatable.overview('<collection>', heads.<collection>()) }}`.
3. `blueprints.py`: delete `overview_queryset()` (inside `_create_endpoints`; plan 02 left it with a local `.only(...)` for components) and its `data=` argument; the handler becomes

```python
        @self.get('/')
        def overview():
            # the table loads its rows from the collection's `tabledata` endpoint
            return flask.render_template(f'overview_{self.clsname}.html',
                                         cls=self.doc_cls)
```
4. `git rm src/bgexplorer/application/templates/overview_rows.html`.

- [ ] **Step 6: Convert the tests that pin the embedded pages**

`tests/test_app_components.py::test_overview_data`: delete the three lines after the JSON assertions that are about the picker, i.e. `picker = ...`, `self.assertIn('<tr class=', picker)` and `self.assertNotIn('data-ajax-url="', picker)`; update the docstring to "the overview tables load their rows from the collection's table endpoint". In the owned-specs test delete the `self.assertNotIn('>c1 own</a>', self.html(...embedded=1...))` statement (`listed()` covers the endpoint, and `test_overview_pages_ignore_embedded` covers the page).

`tests/test_app_activatedmaterial.py`: in `test_new` the assertion `self.assertIn(self.url('activatedmaterial.overview', 'b', embedded=1), html)` becomes `self.assertIn('data-collection="activation" data-url="/api/v1/versions/b/activation/tabledata"', html)`; delete `test_embedded_overview`.

Run, one at a time: `tests/test_table_data.py`, `tests/test_app_components.py -k "overview or owned"`, `tests/test_app_activatedmaterial.py`, `tests/test_app.py` (smoke test of every page: the overview and edit pages render with the new templates).

- [ ] **Step 7: Browser test**

`tests/test_browser.py` already drives the picker (`button.referenceSelector`, `#selectReferenceModalBody a:text-is(...)`, lines ~540-610); those tests now run through the new path unchanged. Add to `TestTablesInBrowser`:

```python
    def test_reference_picker_table(self):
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
                      ".dataset.url = '/api/v1/versions/main/nonsense/tabledata'")
        page.click('button.referenceSelector')
        page.wait_for_selector('#selectReferenceModalBody:has-text("Could not load")')
```
*Manual fallback.* With `serve_tables.py`: open `/explore/main/emissionspec/edit?type=cosmogenicactivation` (use `self.url` in the script to print it), `browser_click` "choose", `browser_snapshot` (a table of materials in the modal, headings Name/Material/Isotopes/Reference/Modified), click a name (modal closes, the name is shown, the hidden input holds the id: `browser_evaluate` `document.getElementById('material').value`), `browser_console_messages` level `error`: none. Repeat for a component's spec picker on `component.edit` (clicking the column heading sorts by the cell's `data-order`).

- [ ] **Step 8: Run and commit**

`tests/test_browser.py -k "reference_picker or test_overview"`, one session, then the picker tests at lines ~540-610. Commit: `git add -A && git commit -m "Fill the reference picker from the collection tabledata endpoint"`.
## Task 6: Source terms (server-side)

The one table that pages, sorts and searches on the server (a component can have thousands of source terms). The old `sourceterm_data` rendered the rows with a Jinja macro and cut them apart again with BeautifulSoup (`table_rows`). The new table is a field table like the overview tables (the page's `<th>` say what each column shows) with its own handler, because its rows are not documents of a collection: they come from `find_sourceterms` / `listed_sourceterms`, which resolve the components, specs and hit efficiencies a term refers to in bulk. The "listed" fields of a term are not a role: the cell builders below name them (`SOURCETERM_CELLS`), `listed_sourceterms` keeps its projection `_LISTED_FIELDS`, and the headings choose which cells a table gets.

**Files:**
- Modify: `application/tables.py`, `application/table_api.py`, `application/blueprints.py` (delete `sourceterm_data`, `table_rows`, `_SOURCETERM_SORT`, `_MAX_PAGE`), `application/relativeto.py`, `templates/utils.html`, `templates/view_sourceterms.html`, `tests/test_table_data.py`, `tests/test_app_components.py`, `tests/test_caching.py`, `tests/test_browser.py`

**Produces:** `GET /api/v1/versions/<v>/<collection>/<objid>/tabledata/sourceterms?fields=<paths>[&relativeto=<id>&format=&draw=&start=&length=&search[value]=&order[0][field]=&order[0][dir]=]` for `<collection>` in `component | emission | hiteff`. The body is `{version, format, draw, recordsTotal, recordsFiltered, data}` with rows `{id, class: 'sourceterm', cells: {<path>: cell}}` (no `columns`; the page declares them). `fields` (required, from `tables.SOURCETERM_CELLS`): `assemblyPath` (a breadcrumb), `spec`, `source`, `emissionrate`, `location`, `hiteffs`; each answers one cell. `order[0][field]` is one of `tables.SOURCETERM_ORDER` (`assemblyPathStr`, `source.name`, `location`, the stored fields the database can order by), and `search[value]` searches the same three. `length` is 1 to `MAX_PAGE` (default 100). A field outside `SOURCETERM_CELLS`, another order field, a non-integer `draw/start/length`, `length` out of range, `dir` not `asc`/`desc`, an unknown `format` or a malformed `relativeto` is an error body (400, or 404 for `relativeto` and `objid` that do not exist).

- [ ] **Step 1: Write the failing tests**

Add to `tests/test_table_data.py`:

```python
SOURCETERM_FIELDS = 'assemblyPath,spec,source,emissionrate,location,hiteffs'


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
        self.assertIn('mBq', cells['emissionrate']['text'])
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
        self.c1.name = '<i>c1</i>'
        self.c1.save()
        data = self.page(self.c1)
        self.assertEqual(
            data['data'][0]['cells']['assemblyPath']['parts'][0]['text'],
            '<i>c1</i>')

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
```
(`test_errors` row 2: an id of the wrong length is not a valid ObjectId, so it is a 404 like `nonsense`. Paging beyond the search and order tests is covered by the converted `test_sourceterm_data` of Step 5. `header_fields` is the helper of Task 4.) Run `tests/test_table_data.py -k TestSourceTerms`: expect 404 failures on the endpoint.

- [ ] **Step 2: Add the builders to `tables.py`**

Add `import mongoengine as me` and `from ..models.sourceterm import find_sourceterms, listed_sourceterms` to the imports, then append:

```python
# the stored fields of a source term the database can order and search by
SOURCETERM_ORDER = ('assemblyPathStr', 'source.name', 'location')


def _path_cell(st, fmt, active_id):
    root = st.assemblyRoot
    parts = [td.part(root.name, view_url('component', root),
                     active=root.original_id == active_id)]
    for placement in st.assemblyPath:
        weight = placement.weight
        parts.append(td.part(
            placement.name, view_url('component', placement.component),
            note=f' ({weight:g})' if weight != 1 else None,
            active=placement.component.original_id == active_id))
    return td.parts_cell(parts, 'breadcrumb',
                         ' / '.join(part['text'] for part in parts))


def _source_cell(st, fmt, active_id):
    name = st.source.name
    return td.cell(name, f'{name}: {td.quantity_text(st.source.rate, fmt)}',
                   sort=name.lower())


def _location_cell(st, fmt, active_id):
    location = st.location or ''
    return td.cell(location, location, sort=location.lower(),
                   css='manual' if st.location_overridden else None,
                   title=st.location_origin or None)


def _hiteffs_cell(st, fmt, active_id):
    livetimes = list(st.livetimes or [])
    parts = []
    for i, hit in enumerate(st.hiteffs):
        livetime = livetimes[i] if i < len(livetimes) else None
        parts.append(td.part(
            f'{hit.source}, {hit.location}', view_url('hiteff', hit),
            note=(': ' + td.quantity_text(livetime, fmt, unit='year')
                  if livetime else None)))
    if not parts:
        parts = [td.part(f'no match for {st.source.name} at {st.location}',
                         css='text-secondary')]
    return td.parts_cell(parts, 'semicolon',
                         '; '.join(p['text'] + p.get('note', '')
                                   for p in parts),
                         css=None if st.hiteffs_auto else 'manual')


# what a heading's `data-field` can ask of a source term:
# path -> builder(listed term, fmt, original_id of the page's object) -> cell
SOURCETERM_CELLS = {
    'assemblyPath': _path_cell,
    'spec': lambda st, fmt, active_id: td.link_cell(
        st.spec.name, view_url('emission', st.spec)),
    'source': _source_cell,
    'emissionrate': lambda st, fmt, active_id: td.format_cell(
        st.emissionrate, fmt),
    'location': _location_cell,
    'hiteffs': _hiteffs_cell}


def sourceterms(obj, relativeto, version, fmt, paths, draw=0, start=0,
                length=100, search='', order=None):
    """ One page of the source terms of ``obj`` (optionally relative to an
    assembly), the cells ``paths`` of each, in the shape of DataTables'
    server-side processing. ``order`` is ``(field, 'asc' | 'desc')``; raises
    ValueError for a path or an order field the table does not have """
    for path in paths:
        if path not in SOURCETERM_CELLS:
            raise ValueError(f'Source terms have no field {path!r} (they have '
                             f"{', '.join(SOURCETERM_CELLS)})")
    keys = ['id']
    if order is not None:
        field, direction = order
        if field not in SOURCETERM_ORDER:
            raise ValueError(f'Source terms cannot be ordered by {field!r} '
                             f"(only by {', '.join(SOURCETERM_ORDER)})")
        if direction not in ('asc', 'desc'):
            raise ValueError("order[0][dir] must be 'asc' or 'desc'")
        keys.insert(0, ('-' if direction == 'desc' else '')
                    + field.replace('.', '__'))
    terms = find_sourceterms(obj, relativeto, version)
    total = terms.count()
    if search:
        terms = terms.filter(
            me.Q(assemblyPathStr__icontains=search) |
            me.Q(source__name__icontains=search) |
            me.Q(location__icontains=search))
    filtered = terms.count() if search else total
    page = listed_sourceterms(terms.order_by(*keys).skip(start).limit(length))
    active_id = getattr(obj, 'original_id', None)
    rows = [td.row(str(st.original_id),
                   {path: SOURCETERM_CELLS[path](st, fmt, active_id)
                    for path in paths}, css='sourceterm')
            for st in page]
    return {'version': version, 'format': fmt, 'draw': draw,
            'recordsTotal': total, 'recordsFiltered': filtered, 'data': rows}
```
(`td.row(rowid, cells, css)` takes any `cells`, here a dict by path, as `field_row` does. `find_sourceterms` ignores `relativeto=None`. A cell builder returns a cell of the same shape as every other, so the client draws it with the default `text` renderer, which keeps all keys of a one-field cell: `parts`, `layout`, `class`, `title`.)

- [ ] **Step 3: Register the table**

In `table_api.py` (`split_fields` is Task 4's: the distinct, counted paths of `fields`, without resolving them on a document class), after the last `@object_table`:

```python
@object_table('sourceterms', RESULT_COLLECTIONS)
def sourceterms_table(obj, fmt, version):
    args = flask.request.args
    field = args.get('order[0][field]')
    return tables.sourceterms(
        obj, relativeto(version), version, fmt,
        split_fields(args.get('fields')), draw=int_arg('draw', 0),
        start=int_arg('start', 0), length=int_arg('length', 100, 1, MAX_PAGE),
        search=args.get('search[value]', '').strip(),
        order=(field, args.get('order[0][dir]', 'asc')) if field else None)
```
Run `tests/test_table_data.py -k TestSourceTerms and not headings`: expect pass (the heading test needs Step 4). `test_breadcrumbs_relative_to_an_assembly` counts (6 = three assay sources via `a1` and three directly) follow from the fixture; if the count differs, print `[r['cells']['assemblyPath']['text'] for r in data['data']]` before changing the expectation.

- [ ] **Step 4: Move the page to the endpoint and delete the old code**

1. `templates/view_sourceterms.html`: `{{ utils.print_sourceterms(url_for('.sourceterm_data', object=g.object)) }}` becomes `{{ utils.print_sourceterms(object_table_url(g.object, 'sourceterms')) }}` (the page's `relativeto` is carried by `object_table_url`; the headings supply `fields`).
2. `templates/utils.html`: replace the comment and the `print_sourceterms` macro with

```html
{#- the rows come from the `sourceterms` table endpoint, which also pages,
    sorts and searches them; each heading says which cell it shows and, for
    the columns the server can order, the stored field it orders by -#}
{%- macro print_sourceterms(data_url) -%}
{% set heads %}
<th data-field="assemblyPath" data-sort="yes" data-sort-field="assemblyPathStr">Assembly Path</th>
<th data-field="spec">Emission spec</th>
<th data-field="source" data-sort="yes" data-sort-field="source.name">Source</th>
<th data-field="emissionrate">Emission rate</th>
<th data-field="location" data-sort="yes">Location</th>
<th data-field="hiteffs">Hit Efficiencies</th>
{% endset %}
{% call datatable.render(heads, bulk=true, ajax_url=data_url, server_side=true) %}{% endcall %}
{%- endmacro -%}
```
Delete the macros `print_sourceterm_rows`, `print_sourceterm`, `print_hiteffs` and `print_assemblypath` after `grep -rn "print_sourceterm\|print_hiteffs\|print_assemblypath" src/bgexplorer/application/templates` shows no other user than each other.
3. `blueprints.py`: delete the `sourceterm_data` handler, `_SOURCETERM_SORT`, `_MAX_PAGE`, the whole function `table_rows`, and then the imports that `grep -n "math\.\|BeautifulSoup\|markupsafe" blueprints.py` shows unused (`markupsafe.escape` is still used at line ~147; `math` and `from bs4 import BeautifulSoup` go). If `bs4` is then unused anywhere (`grep -rn "bs4" src tests pyproject.toml`), drop it from the dependencies too.
4. `relativeto.py`: remove `'sourceterm_rows'` from `STICKY` (the endpoint it names does not exist).

- [ ] **Step 5: Convert the tests that pin `sourceterm_data`**

`tests/test_app_components.py::test_sourceterm_data` becomes (the checks are the same, on the typed rows; `length` is now 1 to 1000, so the "all rows" and "no rows" requests of the old test are 400s):

```python
    def test_sourceterm_data(self):
        """ the table is paged, searched and sorted by the server, with no
        row missed or repeated
        """
        spec = EmissionSpec(name='e3', sources=[
            EmissionSource(name=f'S{i}', rate='1 mBq/kg')
            for i in range(5)]).save()
        c3 = Component(name='c3', mass='1 kg', specs=[spec]).save()
        url = (f'/api/v1/versions/main/component/{c3.original_id}'
               '/tabledata/sourceterms')

        def data(**query):
            query.setdefault('fields', SOURCETERM_FIELDS)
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

        # the cells are typed, by field
        cells = everything['data'][0]['cells']
        self.assertEqual(len(cells), 6)
        self.assertEqual(cells['assemblyPath']['parts'][0]['text'], 'c3')

        found = data(**{'search[value]': 's3'})
        self.assertEqual((found['recordsTotal'], found['recordsFiltered']),
                         (5, 1))
        self.assertTrue(
            found['data'][0]['cells']['source']['text'].startswith('S3:'))
        names = [row['cells']['source']['text'].split(':')[0] for row in data(
            **{'order[0][field]': 'source.name',
               'order[0][dir]': 'desc'})['data']]
        self.assertEqual(names, ['S4', 'S3', 'S2', 'S1', 'S0'])

        for query in ({'start': 'x'}, {'draw': 'x'}, {'length': 'x'},
                      {'length': 0}, {'order[0][field]': 'spec'}):
            with self.subTest(query=query):
                self.assertEqual(
                    self.client.get(url, query_string={
                        'fields': SOURCETERM_FIELDS, **query}).status_code,
                    400)
```
with `SOURCETERM_FIELDS = 'assemblyPath,spec,source,emissionrate,location,hiteffs'` added at the top of the test module. (`main` is the version the old test's `self.url` calls defaulted to; use the version that test actually uses.) In the bulk test (~line 248): `rows = json.loads(self.client.get(self.url('component.sourceterm_data', object=c3)).get_data())['data']` becomes `rows = self.client.get(f'/api/v1/versions/main/component/{c3.original_id}/tabledata/sourceterms', query_string={'fields': SOURCETERM_FIELDS}).get_json()['data']` and `ids = [row['DT_RowId'] for row in rows]` becomes `ids = [row['id'] for row in rows]`. In `test_spec_entries` (~line 295): the request becomes the same call with version `b` and `c1`, and the assertion becomes `self.assertEqual(rows[0]['cells']['location']['title'], 'override on c1')`.

`tests/test_caching.py::test_table_data`: the second URL becomes `f'/api/v1/versions/main/component/{self.c1.original_id}/tabledata/sourceterms?fields={SOURCETERM_FIELDS}&draw=1&start=0&length=10'` (read the version the test uses for its first URL).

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
*Manual fallback.* With `serve_tables.py`: open `fixture.url('component.sourceterms', object=fixture.a2)` and, with `?relativeto=<c1>`-style links, the Change/Clear banner links; `browser_snapshot` (breadcrumb lists, links to the hit efficiencies, "no match for ..." in grey), type `Th232` in the search box (rows shrink), click the "Location" heading (rows reorder: `browser_network_requests` shows `order[0][field]=location`), scroll to the end of a long table (the Scroller loads further pages: one request per page with `start=` and `length=`), `browser_console_messages` level `error`: none.

- [ ] **Step 7: Run and commit**

One session at a time: `tests/test_table_data.py`, the Step 5 runs, `tests/test_browser.py -k "sourceterms or test_overview"`, `tests/test_app.py` (every page still renders). Commit: `git add -A && git commit -m "Serve the source terms table as typed, server-paged data"`.

## Task 7: Remove what is left and verify the whole

Every consumer has moved; this task finds what nothing uses any more and runs the full verification. It changes no behaviour.

**Files:** whatever the greps below find.

- [ ] **Step 1: Search for leftovers**

Run each from the repo root; every line of output is either deleted or explained in the commit message:

```
grep -rn "embedded" src/bgexplorer/application
grep -rn "table_rows\|overview_data\|overview_queryset\|sourceterm_data\|billofmaterials_rows\|results_table\|sourceterm_rows\|overview_rows\|filteredTable" src tests docs/superpowers/plans/2026-11-21-api-first-0[0-5]*.md
grep -rn "api.table_object\|/tables/\|overview_table_url\|overview_headings\|TABLE_CLASSES" src tests docs/superpowers/plans/2026-11-21-api-first-0[0-5]*.md
grep -rn "fields_with\|deferred_fields\|OVERVIEW_FIELDS\|Role\.\|roles import" src/bgexplorer/application tests/test_table_data.py
grep -rn "BeautifulSoup\|bs4" src tests pyproject.toml
grep -rn "print_sourceterm\|print_hiteffs\|print_assemblypath\|print_overview\|print_bom" src/bgexplorer/application/templates
```
Expected: nothing in `src` or `tests` for the second, third and fifth commands; `embedded` may remain only where it is an unrelated word (an `EmbeddedDocument` is not a match, since the search is case-sensitive); the fourth finds nothing this plan wrote (plan 02 removes the roles; a hit elsewhere belongs to plan 02). A hit in an earlier plan's text (`docs/superpowers/plans/...-0[0-5]*`) means that plan describes a deleted endpoint: do not edit it, but list it in the commit message so its owner can adapt. In `static/bgplots.js`, `filteredTable` and its template-side callers must be gone (Task 3); if a `<table>` is still built by string concatenation of HTML anywhere in `static/*.js`, `grep -n "innerHTML" src/bgexplorer/application/static/*.js` shows it: values must go through `bgtables.node`/`textContent`.

- [ ] **Step 2: Check the layering and the stickiness lists**

```
grep -n "blueprints\|flask_login" src/bgexplorer/application/tables.py src/bgexplorer/application/table_api.py src/bgexplorer/application/table_data.py
```
Expected: no output (plan 03's rule: the table modules import nothing from `blueprints`; `tests/test_layering.py` covers this). Open `relativeto.py`: `STICKY` must hold only endpoints that exist (`tests/test_relativeto.py`, if present, asserts it; otherwise add this test to `tests/test_table_data.py`):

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
PYTHONPATH=src .venv/bin/python -m pytest tests/test_layering.py tests/test_caching.py -q
PYTHONPATH=src .venv/bin/python -m pytest tests/test_app.py tests/test_app_components.py tests/test_app_activatedmaterial.py -q
PYTHONPATH=src .venv/bin/python -m pytest tests -q -x --ignore=tests/test_browser.py
PYTHONPATH=src .venv/bin/python -m pytest tests/test_browser.py -q
```
(`tests/test_layering.py` is plan 03's; the API tests of plan 05 run in the fourth command.) The last needs Playwright's browser (`playwright install chromium`). If the sandbox cannot run it, use the manual fallback of Task 2, Step 8 for each of the six tables (results, bill of materials, overview, reference picker, source terms, plots' table) and record which of them were run by hand in the commit message.

- [ ] **Step 4: Measure that the pages did not get slower**

The point of the rework is that no handler pays for HTML it does not need. With the fixture of `tests/test_table_data.py` extended by the scratch script of Task 1, Step 6 (not committed), time `overview` and `results` for 500 components and compare with the handler costs measured in `docs/superpowers/notes/2026-11-19-prebeta-review.md`: the table endpoints should be at most as slow as the old fragment handlers, usually faster because the `fields_query` projection of the headings and `listed_sourceterms` replace templates that loaded whole documents. A regression of more than 25 % is a reason to stop and look, not to commit.

- [ ] **Step 5: Commit**

`git status` first: only deletions of dead code and the test above should be staged. `git add -A && git commit -m "Remove the HTML fragment endpoints and helpers the table endpoints replaced"`.

## Verification checklist (end of plan)

- [ ] No endpoint under `/explore/` returns an HTML fragment for a table: `grep -rn "render_template" src/bgexplorer/application/blueprints.py` shows only whole pages.
- [ ] Every table on every page is filled by `bgtables.js` from `/api/v1/versions/<v>/<collection>/tabledata` or `/api/v1/versions/<v>/<collection>/<objid>/tabledata/<table>`; the page works with the network tab showing exactly one table request per table (two for the first draw of the source terms table is a bug: DataTables must not request twice).
- [ ] No Python code lists the columns of an overview or picker table: they are the `<th>` of `templates/overview_heads.html` (`grep -rn "OVERVIEW_FIELDS\|overview_headings\|fields_with" src` is empty).
- [ ] The paths are the UI's collection names (`component`, `emission`, `hiteff`, `activation`); there is no `/tables/` route and no `kind` parameter.
- [ ] `format=latex` pages re-typeset (`MathJax.typesetPromise`) after each `fill`; `format=plain` pages never load MathJax.
- [ ] Hostile names (`<img src=x onerror=...>`) render as text in every table (`test_text_is_data` here and the per-table variants of Tasks 1-6).
- [ ] 304 on repeat requests of every table endpoint (the `test_etag` tests), and the page state (`?relativeto=`, `?owned=1`) is carried by `object_table_url` / `collection_table_url`.
- [ ] A heading that names an unknown field is a 400 that shows in the table's error banner (`test_picker_headings_are_valid_fields`, `test_overview_headings_are_valid_fields`, `test_page_headings_are_valid`).
- [ ] No remaining import of `bs4` in `src`.

## Self-review

The text above was checked against the directive and the overview:

- **Coverage.** Every inventory item has a task: `overview_data` (Task 4), `billofmaterials_rows` (Task 3), the results table (Task 2), `sourceterm_data` (Task 6), the reference-picker fetch (Task 5), `table_rows()` (Task 6) and `bgplots.js` `filteredTable` (Task 3). `format_cell` and `table_data.py` are Task 1 (the field-path cell builder is Task 4). Server-side DataTables is in Tasks 4 (generic) and 6 (source terms). Each task moves its consumer and deletes the old endpoint in the same commit, so every commit leaves the pages working.
- **Names.** `td.cell`, `td.part`, `td.parts_cell`, `td.column`, `td.row`, `td.envelope`, `td.quantity_text` are defined in Task 1 and used with those signatures in Tasks 2-6 (`td.row` takes a list of cells for computed tables and a dict by path for field tables). `object_table_url`, `collection_table_url` (Task 1) and `picker_collection` (Task 5) are template globals registered in `table_api.register`. `tables.VIEW_ENDPOINTS`, `TABLE_COLLECTIONS`, `collection_of`, `view_url` are Task 1; `resolve_path`, `field_cell`, `field_row` Task 4; `ENDPOINT_COLLECTIONS` Task 5; `SOURCETERM_CELLS`, `SOURCETERM_ORDER`, `sourceterms` Task 6. The JS names `fetchJson`, `fill`, `dataTable`, `renderers`, `headerSpecs`, `tableFields`, `pickerTable`, `cellNode` are the ones used by `datatable.html` and `forms.html`.
- **No placeholders.** Every code step shows the code. Where the plan says "read the tuple first" or "if present" (the `STICKY` format, `tests/test_relativeto.py`, `tests/test_layering.py`), the file was not on hand at planning time; the instruction names the check and what to do with either answer.

### Deviations from the overview's contract

1. A cell carries extra keys beyond `v/text/sort/href`: `class`, `title`, `note`, `badge`, `badge_title`, `unit`, `parts`, `layout`, `items`, `fields`. `v`, `text`, `sort`, `href` keep their meaning, so a client that reads only those still works.
2. `format_cell(value, fmt, href=None)` takes an optional `href`; `fmt` is only `latex` or `plain`.
3. New modules: `tables.py` (computed tables, field-path cells), `table_api.py` (routes) and `static/bgtables.js` (header glue, renderers, tables). `table_data.py` stays free of Flask and the models.
4. The routes are `/versions/<v>/<collection>/tabledata` and `/versions/<v>/<collection>/<objid>/tabledata/<table>` under `/api/v1`, with the UI's collection names; `format` defaults to `plain` and anything else than `plain|latex` is a 400.
5. There are no `Role.OVERVIEW` / `Role.LISTED` column lists: the template headers declare the columns (`data-field(s)`, `data-render`, `data-sort`) and the client sends them as `fields`; field tables answer `cells` by path and no `columns`. Computed tables (contributions, bill of materials) keep `columns` in the response.
6. A server-side order is `order[0][field]` (a field name), not DataTables' `order[0][column]` (an index); `bgtables` translates. An order on an unsortable or unknown field, and a `length` outside 1 to 1000, are now a 400 (the old handler ignored the first and mapped `-1`/`0` to "all"/"none").
7. The breadcrumb "you are here" highlight compares `original_id`, not the stored id, so it survives edits of the other versions' copies.
8. Placement weights print with `:g` (`2` and `2.5`), not `{}` (`2.0`).
9. `activatedmaterial` pages never offered a Source Terms tab; if its URL is typed by hand, the page now shows the table's 404 message instead of an empty table.
10. The overview tables show the display differences listed in Task 4, Step 8 (date-only Modified, the Mass heading, the Part column without "batch", empty instead of "N/A", no bias weight column, ...), and `?embedded=1` is ignored by the overview pages.

### Open assumptions to confirm

- Nothing in this plan has been run: plans 01, 02 and 05 change what it builds on (queryset managers, `COLLECTIONS`, `fields_query`). Run Task 1's tests first after those land; every assumption below has a test that fails loudly if it is wrong.
- Plan 03's `load_document` raises `LookupError`/`InvalidId` for a missing or malformed id and returns the `Assay` class for the `emission` collection; Task 1's `load` maps both to 404. `subclass_named` raises `LookupError` for an unknown name (Task 4's `type=`). If either raises something else, change only `load` / the one `except`.
- Plan 05's `fields_query(qs, fields)` projects dotted paths (`sources.rate`) and the dynamic `HitEfficiency` names unchanged, and uses `.all_fields()` when a requested path is excluded by default. `test_hitefficiency_extra_columns` and the dotted-path tests of Task 4 pin this; if plan 05 changes the signature, adapt the one call in `collection_tabledata`.
- Plan 05's `document_json` shape for quantities is not used by this plan (cells are built by `field_cell`), but `test_objid_route_unaffected` reads the top level of its body (`{'name': ...}`); adjust that assertion if plan 05's envelope differs.
- Plan 05's `/versions/<v>/<collection>/<objid>` route and this plan's static `tabledata` segment: werkzeug prefers static segments, so `/<collection>/tabledata` should win; `test_objid_route_unaffected` and `test_tabledata_is_not_an_objid` pin both. Rename the segment if they fail after merging plan 05.
- The `HasAttachments` mixin (plan 02) must put its `queryset_manager` first in the base order for the default exclusion to apply to `Component`; Task 4's `test_excluded_fields_need_an_explicit_request` is the check.
- `table()['columns']` items are `dict(key, name, units)` (the existing `table()`); `quantity_text` and the results builders read those three keys.
- MathJax is not reachable in the sandbox, so the tests assert the `\(...\)` text and the browser tests stay on `format=plain`; the latex pages must be checked once by a person with network access.
- `{% import "overview_heads.html" as heads with context %}` at the top of `forms.html` works when a page imports `forms.html` without context, and DataTables honours `td data-order` for the picker's sort keys (the browser test covers the first page of results, not the order of a click on a heading); check both once in a browser.
- `to_base_units()` on an uncertain quantity (Task 4's quantity sort keys) falls back to the mode in the displayed unit if it raises.
- The `?owned=1` badges look up each row's owner separately (N+1); fine for a few hundred rows, to be batched if the overview of a big version gets slow.
- The overview's `<thead>` is written in the template and the rows arrive later: if the specs change between page load and the data request, a source column can be empty; a header naming an unknown field is a 400 with the message in the table's banner, rather than a wrong table.
- The component description is now small grey text after the name link (`note`), a small visual change from the old tooltip-less cell.
- `quantity_text` uses `to_reduced_units` and `{:.2g~P}` as the existing `printquantity` filter; the old results table used `{:.2g~C}`, so a few units print with a centred dot instead of `·`.
- The expected counts of `TestSourceTerms` (3, 6, 6, 2) were derived by hand from the fixture, not run; check the first failing count against a printout before changing it.
