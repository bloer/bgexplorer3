# Activity Requirements Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Given an ROI and a target rate, report the specific activity (mBq/kg) each leaf component of one requested component would need, per source, to hit that rate on its own: one row per leaf, one column per source.

**Architecture:** A model function `activity_requirements()` in `models/budget/requirements.py` makes one in-memory `EmissionSource` per rate-norm `HitEfficiency.source`, using the `per_piece` multiplier and a rate of 1 Bq. It derives unsaved `SourceTerm`s for every leaf placement path and calculates their ROI with the existing `HitEffIndex` and `TermCalculator`. Required activity per piece is `target / total`, and specific activity is that over the leaf's mass. An object table `activityrequirements` serves the pivot, and a page calls it.

**Tech Stack:** Python, mongoengine, pint, Flask, Jinja2, DataTables (colvis), unittest/pytest. Tests need MongoDB.

**Spec:** `docs/superpowers/specs/2026-12-04-activity-requirements-design.md`

## Global Constraints

- Run tests serially, one pytest at a time, from the worktree root, as one plain command:
  `PYTHONPATH=src BGEXPLORER_TEST_MONGODB_URI=mongodb://127.0.0.1:27017 /home/agent/workspace/.venv/bin/python -m pytest <args> -q`
  (below written as `PYTEST <args>`). No `-n`, no `BGEXPLORER_TEST_DBURI_APPENDWORKER`.
- Commit after every task. Never push. Branch is `worktree-activity-requirements`. Never `git add` the untracked `*.orig` files, `v1/` or `examples/lazyfield.py`: add files by name.
- No `AsymmetricUncertainty` is ever divided. Every uncertain value is reduced to a plain float first: a limit (`isupperlimit()`) becomes `get_upper_limit(0.9)`, otherwise `nominal_value` (or `get_upper_limit(0.9)` for `hit_basis=upper90`). A limit never falls through to its nominal value (zero).
- Only leaf (non-`Assembly`) components are evaluated. The `SourceTerm`s are in memory only: never `clean()`, `save()`, `find_sourceterms` or the terms cache. No `VersionSettings` change.
- The transient sources use `Multiplier.per_piece` with `unitreg.Quantity(1, 'Bq')`. The only output for now is specific activity in `Multiplier.mass.valid_units` (mBq/kg).
- The report is for one component; no multi-component selection, no bulk button.
- Naming: report "Activity requirements", result "required specific activity". Do not use `SourceCategory.target` or call the sources "targets".
- Unit and input problems are `ValueError` (HTTP 400 through `api_errors`). Do not catch `UnitMismatchError` (bad saved data stays a 500).
- The page holds no calculation logic: it calls the `activityrequirements` object table.
- Models import downwards only (`tests/test_layering.py`): `models/*` must not import `application`.
- Default to no comments; one short line at most when the WHY is non-obvious.

## Review Focus

- A hit efficiency that is an upper limit has nominal value 0: no divide-by-zero, `is_limit` set (Task 1 `test_limit`), also when mixed with a measurement (`test_limit_mixed`).
- The same leaf reached by paths that resolve to different locations, only some with a hit efficiency: value from the covered copies plus a note (Task 1 `test_partial_coverage`).
- A leaf placed several times under `relativeto`, where some paths avoid the requested component: only paths through it count (Task 1 `test_copies_only_through_requested`).
- A source that has only flux or absolute hit efficiencies is not offered, and asking for it is a 400 (Task 1 `test_rate_sources`, `test_sources_filter`; Task 2 `test_bad_requests`).
- A component with no mass (the default 0 kg): a note, not an exception (Task 1 `test_no_mass`).
- `relativeto` that does not contain the requested component, a rate with the wrong dimensions or unparsable text, an unknown ROI: HTTP 400 with a message (Tasks 1 and 2).
- A hit efficiency with the right source and location but a different `material`: no match (Task 1 `test_material_must_match`).
- An empty Assembly, and a version with no hit efficiencies at all: no rows or empty cells, no error (Task 1).

## File Structure

- Create `src/bgexplorer/models/budget/requirements.py`: the calculation. Export from `models/budget/__init__.py`.
- Modify `src/bgexplorer/application/{tables.py,table_api.py}`: pivot table and handler.
- Modify `src/bgexplorer/application/blueprints.py`, `templates/viewbase.html`; create `templates/view_activityrequirements.html`: page and tab.
- Create `docs/activity-requirements.md`; modify `docs/uncertainties.md` (and the API docs if they list tables).
- Tests: `tests/test_requirements.py` (new).

---

### Task 1: The calculation

**Files:**
- Create: `src/bgexplorer/models/budget/requirements.py`
- Modify: `src/bgexplorer/models/budget/__init__.py`
- Test: `tests/test_requirements.py`

**Interfaces:**
- Consumes: `HitEffIndex`, `SourceTerm` (`models/sourceterm.py`), `TermCalculator` (`models/termcalc.py`), `EmissionSource`, `Multiplier` (`models/emissionspec.py`), `Link` (`budget/bom.py`).
- Produces (all in `bgexplorer.models.budget.requirements`; the first four also exported from `bgexplorer.models.budget`):
  - `activity_requirements(component, roi: str, rate: Quantity, relativeto: Optional[Component] = None, hit_basis: str = 'nominal', sources: Optional[Sequence[str]] = None, version: Optional[str] = None) -> Requirements`
  - `rate_sources(version: str) -> List[str]`: sorted names of the sources with a rate-norm hit efficiency.
  - `requirement_rois(version: str) -> List[Tuple[str, str]]`: `(key, display unit text)` for each scalar or ROI that has a display unit.
  - `containing_components(component) -> List[Component]`: the assemblies that contain `component` at any depth, by name.
  - `parse_rate(text: str) -> Quantity` (raises `ValueError`).
  - Frozen dataclasses `Requirement(required: Optional[Quantity], is_limit: bool, note: str)`, `RequirementRow(component: Link, copies: float, cells: Dict[str, Requirement])` (cells keyed by source name) and `Requirements(roi, target: Quantity, hit_basis, relativeto: Optional[Link], sources: Tuple[str, ...], rows: Tuple[RequirementRow, ...])`.
  - `HIT_BASES = ('nominal', 'upper90')`.
  - `required` is a plain `Quantity` in mBq/kg, or `None` with the reason in `note`. With `is_limit` it is a lower bound.

- [ ] **Step 1: Confirm the library signatures**

Run: `grep -n "def isupperlimit\|def get_upper_limit\|def nominal_value" src/bgexplorer/models/asymmetric.py`, `grep -n "def find_parents" -A8 src/bgexplorer/models/component.py`, `grep -n "def scalar_unit" -A8 src/bgexplorer/models/settings.py` and `grep -n "def standardized_rate" -B2 -A8 src/bgexplorer/models/emissionspec.py`.
Expected: `isupperlimit(strict=True)`, `get_upper_limit(quantile=0.9)`, a `nominal_value` property; `find_parents()` returns the Assemblies directly containing the component; `scalar_unit(key)` returns None for a key with no display unit; `standardized_rate` exists on `EmissionSource`. If any differs, adapt the code below and say so in the commit message.

- [ ] **Step 2: Write the failing tests**

Create `tests/test_requirements.py`:

```python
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
        self.assertEqual(self.c1.specs, [])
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
        for text in ('abc', '5 notaunit', ''):
            with self.assertRaises(ValueError):
                parse_rate(text)
        self.assertEqual(parse_rate('5 mdru'), self.rate)

    def test_helpers(self):
        self.assertEqual(requirement_rois('main'), [('v1', 'mdru')])
        self.assertEqual([c.name for c in containing_components(self.c1)],
                         ['a1', 'a2'])
        self.assertEqual(containing_components(self.a2), [])
```

- [ ] **Step 3: Run to verify they fail**

Run: `PYTEST tests/test_requirements.py`
Expected: FAIL with `ModuleNotFoundError: bgexplorer.models.budget.requirements`.

- [ ] **Step 4: Implement**

Create `src/bgexplorer/models/budget/requirements.py`:

```python
""" Activity requirements: the inverse of the bill of materials. Given a
target rate for an ROI, the specific activity each leaf component would need,
for each source, to give exactly that rate on its own.

The sources are one in-memory EmissionSource per source name of the version's
rate-normalized hit efficiencies, each a rate of 1 Bq per piece. They are
placed in unsaved SourceTerms that go through the usual hit efficiency matching
and rate calculation, ignoring every assay and saved SourceTerm. The activity of
each piece is the target over the ROI per Bq, summed over all copies.

No AsymmetricUncertainty is divided (see docs/uncertainties.md): the ROI of
each hit efficiency is first reduced to a plain number, so the results are
plain Quantities.
"""
from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence, Tuple
from pint.errors import PintError
from ..asymmetric import AsymmetricUncertainty
from ..common import Quantity, units as unitreg
from ..component import Assembly, Component
from ..emissionspec import EmissionSource, Multiplier
from ..hiteff import HitEfficiency, NormMultiplier
from ..settings import get_settings
from ..sourceterm import HitEffIndex, SourceTerm
from ..termcalc import TermCalculator
from .bom import Link

HIT_BASES = ('nominal', 'upper90')


@dataclass(frozen=True)
class Requirement:
    """ The specific activity one source needs in one component. `required`
    is None when it can't be calculated, and `note` says why. If `is_limit`,
    a hit efficiency was an upper limit, so `required` is a lower bound
    """
    required: Optional[Quantity] = None
    is_limit: bool = False
    note: str = ''


@dataclass(frozen=True)
class RequirementRow:
    """ A leaf component, its copies, and a Requirement per source name """
    component: Link
    copies: float
    cells: Dict[str, Requirement]


@dataclass(frozen=True)
class Requirements:
    roi: str
    target: Quantity
    hit_basis: str
    relativeto: Optional[Link]
    sources: Tuple[str, ...]
    rows: Tuple[RequirementRow, ...]


class _Hits:
    """ What the hit efficiencies of one source add up to in one leaf: the
    ROI per Bq of activity in each piece, over all its copies, in display
    units
    """
    def __init__(self):
        self.total = 0.0
        self.covered = 0.0
        self.lacking = False
        self.limit = False


def parse_rate(text: str) -> Quantity:
    """ A rate such as '5 mdru', raising ValueError if it can't be read """
    if not text.strip():
        raise ValueError("Enter a target rate with its unit")
    try:
        rate = unitreg.Quantity(text)
    except (PintError, ValueError, AttributeError, TypeError) as e:
        raise ValueError(f"Can't read the rate {text!r}: {e}") from e
    if not isinstance(rate, Quantity) or isinstance(rate.m, str):
        raise ValueError(f"The rate {text!r} needs a number and a unit")
    return rate


def rate_sources(version: str) -> List[str]:
    """ The names of the sources with a hit efficiency normalized to a rate """
    return sorted(HitEfficiency.select_version(version)(
        norm=NormMultiplier.rate).distinct('source'))


def requirement_rois(version: str) -> List[Tuple[str, str]]:
    """ (key, display unit) of the scalars and ROIs a target can be set for """
    config = get_settings(version, create=False).hiteffdbconfig
    keys = dict.fromkeys([roi.key for roi in config.rois]
                         + list(config.display_scalars))
    return [(key, f'{config.scalar_unit(key):~P}') for key in keys
            if config.scalar_unit(key) is not None]


def containing_components(component: Component) -> List[Component]:
    """ The assemblies that contain `component` at any depth, by name """
    found = {}
    todo = [component]
    while todo:
        for parent in todo.pop().find_parents():
            if parent.original_id not in found:
                found[parent.original_id] = parent
                todo.append(parent)
    return sorted(found.values(), key=lambda c: c.name)


def _plain(value, upper: bool = False):
    """ `value` as a plain number or float * unit, and whether it was an
    upper limit. A limit, or any value if `upper`, becomes its 90 % upper
    limit and otherwise the nominal value, so a limit never becomes zero
    """
    unit = value.u if isinstance(value, Quantity) else None
    magnitude = value.m if unit is not None else value
    limit = False
    if isinstance(magnitude, AsymmetricUncertainty):
        limit = bool(magnitude.isupperlimit())
        magnitude = float(magnitude.get_upper_limit(0.9)
                          if limit or upper else magnitude.nominal_value)
    else:
        magnitude = float(magnitude)
    return (magnitude if unit is None
            else unitreg.Quantity(magnitude, unit)), limit


def _magnitude(value) -> float:
    return float(getattr(value, 'm', value))


def _leaf_paths(root: Component, requested: Component) -> list:
    """ (placement path, leaf) for every path from `root` to a leaf that goes
    through `requested` (or is it)
    """
    wanted = requested.original_id
    found = False
    result = []

    def walk(node, path, through, stack):
        nonlocal found
        through = through or node.original_id == wanted
        found = found or through
        if not isinstance(node, Assembly):
            if through:
                result.append((path, node))
            return
        if node.original_id in stack:
            raise ValueError(f"{node.name} contains itself")
        for placement in node.children:
            walk(placement.component, path + (placement,), through,
                 stack | {node.original_id})

    walk(root, (), False, frozenset())
    if not found:
        raise ValueError(f"{requested.name} is not inside {root.name}")
    return result


def _link(component: Component, relativeto: Optional[Component]) -> Link:
    return Link(component.name, 'component', str(component.original_id),
                relativeto=(None if relativeto is None
                            else str(relativeto.original_id)))


def _unit_source(name: str) -> EmissionSource:
    """ A source of 1 Bq in each piece, which matches the hit efficiencies of
    any rate multiplier
    """
    return EmissionSource(name=name, multiplier=Multiplier.per_piece,
                          rate=unitreg.Quantity(1, 'Bq'))


def _source_names(version: str, sources: Optional[Sequence[str]]
                  ) -> List[str]:
    available = rate_sources(version)
    if not sources:
        return available
    wanted = sorted(set(sources))
    unknown = [name for name in wanted if name not in available]
    if unknown:
        raise ValueError("No hit efficiencies normalized to a rate for "
                         + ', '.join(unknown))
    return wanted


def _add_hits(hits: _Hits, matches, term, calc, roi: str, upper: bool):
    """ Add the ROI of each of `matches` for the unsaved `term` to `hits` """
    counted = False
    for hiteff in matches:
        term.hiteffs = [hiteff]
        value = calc.scalars(term).get(roi)
        if value is None:
            hits.lacking = True
            continue
        hit, limit = _plain(value, upper)
        hits.total += hit
        hits.limit = hits.limit or limit
        counted = True
    if counted:
        hits.covered += term.weight


def _specific_activity(leaf: Component, activity: Quantity):
    """ `activity`, of each piece of `leaf`, per mass, or None and why not.
    The final step: other outputs replace it
    """
    mass = Multiplier.mass.getvalue(leaf)
    if mass is not None:
        mass = _plain(mass)[0]
    if mass is None or _magnitude(mass) <= 0:
        return None, 'no mass'
    try:
        return (activity / mass).to(Multiplier.mass.valid_units), ''
    except PintError as e:
        raise ValueError(f"The mass of {leaf.name}, {mass}, doesn't have "
                         f"units of mass: {e}") from e


def _requirement(leaf: Component, hits: _Hits, copies: float, roi: str,
                 target: float) -> Requirement:
    if hits.covered == 0:
        return Requirement(note=(f'no {roi}' if hits.lacking
                                 else 'no hit efficiency'))
    if hits.total <= 0:
        return Requirement(note='hit efficiency is not positive')
    activity = unitreg.Quantity(target / hits.total, 'Bq')
    required, note = _specific_activity(leaf, activity)
    if required is None:
        return Requirement(note=note)
    notes = []
    if hits.limit:
        notes.append('upper limit of the hit efficiency')
    if copies - hits.covered > 1e-9 * copies:
        notes.append(f'hit efficiency for {hits.covered:g} of {copies:g} '
                     'copies')
    return Requirement(required, hits.limit, '; '.join(notes))


def activity_requirements(component: Component, roi: str, rate: Quantity,
                          relativeto: Optional[Component] = None,
                          hit_basis: str = 'nominal',
                          sources: Optional[Sequence[str]] = None,
                          version: Optional[str] = None) -> Requirements:
    """ The specific activity that each leaf of `component` (itself, if it is
    not an assembly) needs, for each source, to give `rate` in the scalar or
    ROI `roi` by itself. The sources are those with rate-normalized hit
    efficiencies, or only the names in `sources`. Placements are counted from
    `relativeto` (default `component`) down, through `component`. `hit_basis`
    is 'nominal', or 'upper90' to use the 90 % upper limit of every hit
    efficiency. Raises ValueError for anything the caller must fix.
    """
    if hit_basis not in HIT_BASES:
        raise ValueError(f"hit_basis must be one of {', '.join(HIT_BASES)}, "
                         f"not {hit_basis!r}")
    version = version or component.active_version
    config = get_settings(version, create=False).hiteffdbconfig
    display = config.scalar_unit(roi)
    if display is None:
        raise ValueError(f"{roi!r} is not a scalar or ROI with a display "
                         "unit in the settings")
    try:
        target = rate.to(display)
    except PintError as e:
        raise ValueError(f"The units of the rate, {rate.u}, don't match "
                         f"{roi} ({display})") from e
    names = _source_names(version, sources)
    unit_sources = {name: _unit_source(name) for name in names}

    root = relativeto or component
    terms = []
    for path, leaf in _leaf_paths(root, component):
        term = SourceTerm(version_tag=version, assemblyRoot=root,
                          assemblyPath=list(path),
                          source=_unit_source('requirement'), spec=None)
        term.derive()
        terms.append((leaf, term))
    index = HitEffIndex(version)
    index.load({(name, term.location) for _, term in terms for name in names})
    calc = TermCalculator(config)
    upper = hit_basis == 'upper90'

    leaves = {}
    for leaf, term in terms:
        entry = leaves.setdefault(
            leaf.original_id, [leaf, 0.0, {name: _Hits() for name in names}])
        entry[1] += term.weight
        for name in names:
            term.source = unit_sources[name]
            _add_hits(entry[2][name], index.match(term), term, calc, roi,
                      upper)
    rows = tuple(
        RequirementRow(_link(leaf, relativeto), copies,
                       {name: _requirement(leaf, hits[name], copies, roi,
                                           _magnitude(target))
                        for name in names})
        for leaf, copies, hits in sorted(leaves.values(),
                                         key=lambda e: e[0].name))
    return Requirements(
        roi, unitreg.Quantity(_magnitude(target), display), hit_basis,
        None if relativeto is None else _link(relativeto, None),
        tuple(names), rows)
```

In `budget/__init__.py` add `from .requirements import (activity_requirements, containing_components, rate_sources, requirement_rois)` and the four names to `__all__`.

- [ ] **Step 5: Run the tests**

Run: `PYTEST tests/test_requirements.py`
Expected: PASS. Fix the code, not the expected numbers (they are hand-computed in the comments). If `test_no_uncertainty_arithmetic` logs a warning, find the AU operation and remove it. If assigning `term.source` per source or `term.hiteffs` per hit efficiency fails in mongoengine, make one term per (path, source) instead and keep everything else.

- [ ] **Step 6: Measure the cost**

The cost of leaves times sources is unmeasured. Write a throwaway script in `/home/agent/.claude/jobs/2a1cdad7/tmp` (not the repo) or a temporary test that builds an Assembly of 300 distinct leaf components (each with a location that has hit efficiencies for 20 sources) and times one `activity_requirements` call with `time.perf_counter`. Report the figure in the task's commit message. If it takes more than about 5 seconds, stop and tell the user before continuing.

- [ ] **Step 7: Layering and neighbours**

Run: `PYTEST tests/test_layering.py tests/test_bom.py tests/test_budget.py`
Expected: PASS.

- [ ] **Step 8: Commit**

```bash
git add src/bgexplorer/models/budget/requirements.py src/bgexplorer/models/budget/__init__.py tests/test_requirements.py
git commit -m "feat: calculate required specific activity per leaf component and source"
```

---

### Task 2: The `activityrequirements` table

**Files:**
- Modify: `src/bgexplorer/application/tables.py` (after `bom_table`), `src/bgexplorer/application/table_api.py` (after `billofmaterials_table`)
- Test: `tests/test_requirements.py`

**Interfaces:**
- Consumes: `activity_requirements`, `parse_rate`, `Requirements` (Task 1); `td` helpers, `link_part`.
- Produces: `tables.requirements_table(result: Requirements, fmt: str) -> dict`, an envelope with extra keys `roi`, `target` and `sources`; columns `component`, `copies`, then `source:<name>` for each source (title `<name> [mBq/kg]`). Object table `activityrequirements` for `component`: GET `/api/v1/versions/<v>/component/<id>/tabledata/activityrequirements?roi=&rate=&relativeto=&hit_basis=&sources=&format=`, where `sources` may repeat.

- [ ] **Step 1: Write the failing tests**

Append to `tests/test_requirements.py`:

```python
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
```

- [ ] **Step 2: Run to verify they fail**

Run: `PYTEST tests/test_requirements.py -k Table`
Expected: FAIL (404: no such table).

- [ ] **Step 3: Implement the table**

In `tables.py` after `bom_table` (imports: `from ..models.budget.requirements import Requirements` and `from ..models.emissionspec import Multiplier` if not present):

```python
REQUIREMENT_UNIT = f'{Multiplier.mass.valid_units:~P}'


def _requirement_cell(requirement, fmt):
    if requirement.required is None:
        return td.cell(None, requirement.note, css='text-muted')
    text = td.magnitude_text(requirement.required.m, fmt)
    return td.cell(td.mode_of(requirement.required),
                   f'> {text}' if requirement.is_limit else text,
                   css='bom-number', title=requirement.note or None)


def requirements_table(result: Requirements, fmt):
    columns = [td.column('component', 'Component', sortable=False),
               td.column('copies', 'Copies', sortable=False)]
    columns += [td.column(f'source:{name}', f'{name} [{REQUIREMENT_UNIT}]',
                          sortable=False) for name in result.sources]
    rows = []
    for i, r in enumerate(result.rows):
        cells = [td.parts_cell([link_part(r.component)], 'lines',
                               r.component.text),
                 td.format_cell(r.copies, fmt)]
        cells += [_requirement_cell(r.cells[name], fmt)
                  for name in result.sources]
        rows.append(td.row(str(i), cells))
    return td.envelope(fmt, columns, rows, roi=result.roi,
                       target=td.quantity_text(result.target, fmt),
                       sources=list(result.sources))
```

In `table_api.py` after `billofmaterials_table` (imports: `from ..models.budget.requirements import activity_requirements, parse_rate`):

```python
@object_table('activityrequirements', ('component',))
def activityrequirements_table(obj, fmt, version):
    args = flask.request.args
    roi, rate = args.get('roi'), args.get('rate')
    if not roi or not rate:
        raise APIError('Choose an ROI and enter a target rate', status=400)
    result = activity_requirements(
        obj, roi, parse_rate(rate), relativeto(version),
        args.get('hit_basis') or 'nominal',
        [s for s in args.getlist('sources') if s], version)
    return tables.requirements_table(result, fmt)
```

If `format_cell(2.0, 'plain')` returns a float cell, `2.0 == 2` holds in the test.

- [ ] **Step 4: Run tests**

Run: `PYTEST tests/test_requirements.py tests/test_table_data.py tests/test_layering.py`
Expected: PASS. If a test in `test_table_data.py` enumerates the registered tables, add `activityrequirements`.

- [ ] **Step 5: Commit**

```bash
git add src/bgexplorer/application/tables.py src/bgexplorer/application/table_api.py tests/test_requirements.py
git commit -m "feat: add the activityrequirements object table"
```

---

### Task 3: The page

**Files:**
- Modify: `src/bgexplorer/application/blueprints.py` (after the `billofmaterials` route, ~:489), `src/bgexplorer/application/templates/viewbase.html` (:13-15)
- Create: `src/bgexplorer/application/templates/view_activityrequirements.html`
- Test: `tests/test_requirements.py`

**Interfaces:**
- Consumes: `requirement_rois`, `containing_components`, `rate_sources` (Task 1), the table URL (Task 2).
- Produces: endpoint `component.activityrequirements` at `/component/<objid>/activityrequirements?roi=&rate=&relativeto=&hit_basis=&sources=`.

- [ ] **Step 1: Write the failing tests**

Append to `tests/test_requirements.py`:

```python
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
```

- [ ] **Step 2: Run to verify they fail**

Run: `PYTEST tests/test_requirements.py -k Page`
Expected: FAIL (`BuildError` for `component.activityrequirements`).

- [ ] **Step 3: Route and tab**

In `blueprints.py` extend the `..models.budget` import with `containing_components, rate_sources, requirement_rois`, and after `billofmaterials` add:

```python
            @self.get('/<objid>/activityrequirements')
            def activityrequirements():
                version = flask.g.active_version
                args = flask.request.args
                return flask.render_template(
                    'view_activityrequirements.html',
                    rois=requirement_rois(version),
                    scopes=containing_components(flask.g.object),
                    source_names=rate_sources(version),
                    roi=args.get('roi'), rate=args.get('rate'),
                    hit_basis=args.get('hit_basis') or 'nominal',
                    selected=[s for s in args.getlist('sources') if s])
```

In `viewbase.html`, after the Bill of Materials link (inside the `clsname == 'component'` block):

```html
        <a class="nav-link {% if activepage == 'activityrequirements' %}active{% endif %}" href="{{ url_for('.activityrequirements', object=g.object) }}">Activity Requirements</a>
```

- [ ] **Step 4: Template**

Create `view_activityrequirements.html`:

```html
{% extends "view_component.html" %}
{% set activepage = "activityrequirements" %}
{% import "datatable.html" as datatable %}

{% block title %}Activity requirements - Background Explorer{% endblock %}

{% block pagecontent %}
<h4>Activity requirements</h4>
<p>The specific activity of each source that each part of {{ g.object.name }} would need, by itself, to give a target rate. Existing assays and source terms are ignored.</p>
{% if not source_names %}
<div class="alert alert-warning">This version has no hit efficiencies normalized to a rate, so there are no sources to calculate.</div>
{% endif %}
<form method="GET" class="row g-2 align-items-end mb-3" id="requirements-form">
    <div class="col-auto">
        <label class="form-label" for="roi">ROI</label>
        <select class="form-select" name="roi" id="roi" required>
            {%- for key, unit in rois %}
            <option value="{{ key }}" {%- if key == roi %} selected{% endif %}>{{ key }} [{{ unit }}]</option>
            {%- endfor %}
        </select>
    </div>
    <div class="col-auto">
        <label class="form-label" for="rate">Target rate</label>
        <input class="form-control" type="text" name="rate" id="rate" value="{{ rate or '' }}" placeholder="e.g. 5 mdru" required>
    </div>
    <div class="col-auto">
        <label class="form-label" for="hit_basis">Hit efficiency</label>
        <select class="form-select" name="hit_basis" id="hit_basis">
            <option value="nominal" {%- if hit_basis == 'nominal' %} selected{% endif %}>Nominal value</option>
            <option value="upper90" {%- if hit_basis == 'upper90' %} selected{% endif %}>90% upper limit</option>
        </select>
    </div>
    <div class="col-auto">
        <label class="form-label" for="relativeto">Count copies in</label>
        <select class="form-select" name="relativeto" id="relativeto">
            <option value="">{{ g.object.name }} alone</option>
            {%- for scope in scopes %}
            <option value="{{ scope.original_id }}" {%- if g.get('relativeto') and g.relativeto.original_id == scope.original_id %} selected{% endif %}>{{ scope.name }}</option>
            {%- endfor %}
        </select>
    </div>
    <div class="col-auto">
        <label class="form-label" for="sources">Sources (none selected: all)</label>
        <select class="form-select" name="sources" id="sources" multiple size="4">
            {%- for name in source_names %}
            <option value="{{ name }}" {%- if name in selected %} selected{% endif %}>{{ name }}</option>
            {%- endfor %}
        </select>
    </div>
    <div class="col-auto">
        <button class="btn btn-primary" type="submit">Calculate</button>
    </div>
</form>
{% if roi and rate %}
<div id="requirements-error" class="alert alert-danger d-none"></div>
<table id="requirements" class="table table-hover table-bordered table-sm nowrap"
       width="100%" data-rows-url="{{ object_table_url(g.object, 'activityrequirements', roi=roi, rate=rate, hit_basis=hit_basis, sources=selected) }}">
    <thead class="table-light"><tr></tr></thead>
    <tbody></tbody>
</table>
{% endif %}
{% endblock %}

{% block pagestyle %}
{{ datatable.styles() }}
<style>
    #requirements td.bom-number { text-align: right; }
    #requirements td.text-muted { font-style: italic; }
    #requirements_wrapper div.dt-buttons { margin-left: 1rem; }
</style>
{% endblock %}

{% block pagescripts %}
{% if roi and rate %}
{{ datatable.scripts(initialize=false) }}
<script src="{{ url_for('static', filename='buttons.colVis.min.js') }}"></script>
<script>
(function () {
    var table = document.getElementById('requirements');
    var error = document.getElementById('requirements-error');
    bgtables.fetchJson(table.dataset.rowsUrl, {format: 'plain'}).then(function (data) {
        var head = table.tHead.rows[0];
        data.columns.forEach(function (column) {
            var th = document.createElement('th');
            th.textContent = column.title;
            head.appendChild(th);
        });
        bgtables.fill(table.tBodies[0], data.data);
        new DataTable(table, {
            dom: 'Bifrt',
            ordering: false,
            scrollX: true,
            buttons: [
                {extend: 'colvis', text: 'Columns', postfixButtons: ['colvisRestore']},
                {extend: 'copyHtml5'},
                {extend: 'csvHtml5', title: 'activity_requirements'}
            ]
        });
    }).catch(function (e) {
        error.textContent = e.message;
        error.classList.remove('d-none');
        table.classList.add('d-none');
    });
})();
</script>
{% endif %}
{% endblock %}
```

This follows `view_billofmaterials.html`: `bgtables.fetchJson` keeps the URL's existing query (the repeated `sources`) and rejects with the server's `error.message` on a 400, which the page shows in the red alert. The form posts an empty `relativeto=` for "alone", which `load_relativeto` ignores, and a chosen one reaches the table URL through `g.relativeto` (`object_table_url`).

- [ ] **Step 5: Run tests**

Run: `PYTEST tests/test_requirements.py tests/test_bom.py tests/test_app_components.py`
Expected: PASS.

- [ ] **Step 6: Check in a browser**

Start the dev server as the repo's AGENTS.md describes, open a component, and check: the tab shows, the form works, the table has one column per source, the Columns button hides and restores a source column, copy and CSV export work, a bad rate shows the red alert, and an assembly with `relativeto` set shows copies. With many sources the table must scroll horizontally. If the browser cannot be used, say so in the final report rather than claiming it works.

- [ ] **Step 7: Commit**

```bash
git add src/bgexplorer/application/blueprints.py src/bgexplorer/application/templates/viewbase.html src/bgexplorer/application/templates/view_activityrequirements.html tests/test_requirements.py
git commit -m "feat: add the activity requirements page"
```

---

### Task 4: Docs and the final run

**Files:**
- Create: `docs/activity-requirements.md`
- Modify: `docs/uncertainties.md`, the page that indexes the docs, `docs/api.md` if it lists tables

- [ ] **Step 1: Write the docs**

`docs/activity-requirements.md` (same front matter style as `docs/settings.md`; read its first lines): what the report answers; that it needs no configuration and ignores assays; how the sources are found (every source with a hit efficiency normalized to a rate; flux and absolute ones are skipped, and chains such as U238 to Ra226 are not applied, so each source is evaluated on its own hit efficiencies); the formula `required activity per piece = target / (ROI per Bq summed over all copies)`, and `specific activity = that / mass` in mBq/kg; leaf-only; `relativeto` and copies (only paths through the requested component); the nominal and 90 % upper limit basis; what the "> " bound prefix and the notes mean (no hit efficiency, no mass, copies not covered); the `sources` filter and the Columns button; the API call `GET /api/v1/versions/<v>/component/<id>/tabledata/activityrequirements?roi=&rate=&relativeto=&hit_basis=&sources=`; that a location override and other outputs are not available yet.

In `docs/uncertainties.md` add a short paragraph: the report never divides uncertain values; each hit efficiency's ROI is reduced to a plain number (the nominal value, or the 90 % upper limit for a limit, or always for `hit_basis=upper90`) before dividing, so its results have no uncertainty, and a result from a limit is a bound.

Run: `grep -rn "billofmaterials\|settings.md" docs README.md 2>/dev/null | grep -v superpowers` to see how pages and tables are indexed, and add the new page and table the same way.

- [ ] **Step 2: Full run**

Run, one at a time: `PYTEST tests --ignore=tests/test_browser.py`
Expected: PASS (about 13 minutes). Rerun any failure alone before blaming the change (tests share one Mongo database).

- [ ] **Step 3: Commit**

```bash
git add docs/activity-requirements.md docs/uncertainties.md
git status
git commit -m "docs: describe the activity requirements report"
```

(Add the other docs files you changed by name before committing.)

---

## Self-review

- **Spec coverage:** discovered rate-norm sources and the `sources` filter (Task 1 `rate_sources`, `_source_names`; Task 2); `per_piece` unit sources with the existing `SourceTerm`, `HitEffIndex` and `TermCalculator` machinery (Task 1); leaf only, copies through the requested component, `relativeto` (Task 1 `_leaf_paths`); mBq/kg only, one column per source (Task 1 `_specific_activity`, Task 2 pivot); AU reduction, `is_limit`, mixed limit and measurement (Task 1 `_plain`, `test_limit*`); no-value cases and partial coverage (Task 1); API-first table and page with colvis and no calculation logic (Tasks 2 and 3); docs (Task 4); known limit on width and the performance check (Task 1 Step 6, Task 3 Step 6); the round trip (Task 1 `test_round_trip`). Deferrals (location override, surface and exposure outputs) are documented in the spec and Task 4 docs and have the extension point `_specific_activity`.
- **Placeholders:** none; every code step has the code.
- **Type consistency:** `activity_requirements(..., sources=...)`, `Requirements.sources: Tuple[str, ...]`, `RequirementRow.cells: Dict[str, Requirement]`, the `source:<name>` column keys and `rate_sources` are used identically in Tasks 1 to 3.
