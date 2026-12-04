# Activity Requirements Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Given an ROI and a target rate, report the specific activity each leaf component (of one requested component) would need, per configured source, to hit that rate.

**Architecture:** A pure model function `activity_requirements()` in `models/budget/requirements.py` computes virtual (in-memory) source terms: location resolution, HitEfficiency matching, placement copies, and plain-value division. A new `requirement_sources` list in `VersionSettings` configures the sources. An object table `activityrequirements` serves the rows, and a page calls it.

**Tech Stack:** Python, mongoengine, pint, Flask, Jinja2, unittest/pytest. Tests need MongoDB.

**Spec:** `docs/superpowers/specs/2026-12-04-activity-requirements-design.md`

## Global Constraints

- Run tests serially, one pytest at a time, from the worktree root, as one plain command:
  `PYTHONPATH=src BGEXPLORER_TEST_MONGODB_URI=mongodb://127.0.0.1:27017 /home/agent/workspace/.venv/bin/python -m pytest <args> -q`
  (below written as `PYTEST <args>`). No `-n`, no `BGEXPLORER_TEST_DBURI_APPENDWORKER`.
- Commit after every task. Never push. Branch is `worktree-activity-requirements`.
- No `AsymmetricUncertainty` is ever divided. Every uncertain input is reduced to `float * unit` first: a limit (`isupperlimit()`) becomes `get_upper_limit(0.9)`, otherwise `nominal_value`. A limit never falls through to its nominal value (zero).
- Only leaf (non-`Assembly`) components are evaluated. Sources are virtual: no persistence, no terms cache, no `find_sourceterms`.
- The report is for one component; no multi-component selection, no bulk button.
- Naming: report "Activity requirements", settings entries "requirement sources", result "required specific activity". Do not use `SourceCategory.target`.
- Unit checks are strict pint checks; a mismatch is a `ValueError` (becomes HTTP 400 through `api_errors`).
- The page holds no calculation logic: it calls the `activityrequirements` object table.
- Models import downwards only (`tests/test_layering.py`): `models/*` must not import `application`.
- Default to no comments; one short line at most when the WHY is non-obvious.

## Review Focus

- A leaf placed several times under `relativeto`, where some paths avoid the requested component: only paths through it count (Task 4 test `test_copies_only_through_requested`).
- A hit efficiency that is an upper limit, whose nominal value is 0: no divide-by-zero, `is_limit` set (Task 4 `test_limit_hiteff`).
- Component whose multiplier is zero or unset (`mass` defaults to 0 kg): a row with no value and a note, not an exception (Task 4 `test_zero_multiplier`).
- `relativeto` that does not contain the requested component, a rate with the wrong dimensions or unparsable text, an unknown ROI: HTTP 400 with a message (Tasks 4 and 5).
- HitEfficiency with the right source and location but a different `material`: no match (Task 4 `test_material_must_match`).
- An empty Assembly: no rows, no error (Task 4 `test_empty_assembly`).

## File Structure

- Create `src/bgexplorer/models/multiplier.py`: `Multiplier` and `NormMultiplier` (leaf module, moved from `emissionspec.py` and `hiteff.py`).
- Modify `src/bgexplorer/models/settings.py`: `LocationMode`, `apply_location`, `RequirementSource`, `VersionSettings.requirement_sources`.
- Modify `src/bgexplorer/models/component.py`: use `LocationMode` and `apply_location` from settings.
- Modify `src/bgexplorer/models/sourceterm.py`: module-level `inherited_location(root, path)`.
- Create `src/bgexplorer/models/budget/requirements.py`: the calculation. Export from `models/budget/__init__.py`.
- Modify `src/bgexplorer/application/{versions.py,api.py}` and `templates/edit_settings.html`: settings wiring.
- Modify `src/bgexplorer/application/{tables.py,table_api.py}`: table.
- Modify `src/bgexplorer/application/blueprints.py`, `templates/viewbase.html`; create `templates/view_activityrequirements.html`: page.
- Modify `docs/settings.md`, `docs/uncertainties.md`; create `docs/activity-requirements.md`.
- Tests: `tests/test_requirements.py` (new), plus additions to `tests/test_app.py`, `tests/test_api_versions.py`.

---

### Task 1: Break the import cycle with a leaf module

`settings.py` has to know `Multiplier` (for `RequirementSource`) but `component → emissionspec → settings` and `hiteff → settings` already import it. `Multiplier` and `NormMultiplier` move to a leaf module, and `LocationMode` moves into `settings.py`.

**Files:**
- Create: `src/bgexplorer/models/multiplier.py`
- Modify: `src/bgexplorer/models/emissionspec.py`, `src/bgexplorer/models/hiteff.py`, `src/bgexplorer/models/component.py`, `src/bgexplorer/models/settings.py`
- Test: existing suites (pure refactor)

**Interfaces:**
- Produces: `bgexplorer.models.multiplier.Multiplier`, `.NormMultiplier` (unchanged behaviour); `bgexplorer.models.settings.LocationMode` (same members `replace`, `prefix`, `suffix`) and `apply_location(mode: LocationMode, location: Optional[str], base: str) -> str`. Old import paths (`from .emissionspec import Multiplier`, `from .hiteff import NormMultiplier`, `from .component import LocationMode`) keep working because those modules import the names.

- [ ] **Step 1: Baseline**

Run: `PYTEST tests/test_emissionspec.py tests/test_hiteff.py tests/test_component.py tests/test_layering.py`
Expected: PASS.

- [ ] **Step 2: Create `models/multiplier.py`**

Move, verbatim, `NormMultiplier` and `_NORM_UNITS` from `hiteff.py` (lines ~42-62), and `Multiplier`, `_VALID_UNITS`, `_UNIT_MULTIPLIERS`, `_MASS_TO_RATE` from `emissionspec.py` (lines ~18-117). Read both first for the exact text and the imports they use. The header of the new file:

```python
""" What a source's rate is multiplied by (`Multiplier`) and what a hit
efficiency is multiplied by (`NormMultiplier`). A leaf module, so that the
settings can use them.
"""
from enum import Enum
from typing import Union
from mongoengine import ValidationError
from .common import units
```

Keep whichever of these imports the moved code uses and add any it needs. In `NormMultiplier`, `unitreg` becomes `units` (`from .common import units as unitreg` keeps the moved text unchanged, which is fine).

- [ ] **Step 3: Import them where they were defined**

In `hiteff.py` delete the moved block and add `from .multiplier import NormMultiplier`. In `emissionspec.py` delete the moved block, delete `from .hiteff import NormMultiplier` if it is only used by `Multiplier`, and add `from .multiplier import Multiplier`.

Run: `grep -rn "NormMultiplier\|_VALID_UNITS\|_UNIT_MULTIPLIERS\|_MASS_TO_RATE" src tests`
Expected: no remaining reference to a moved private name outside `multiplier.py`; fix any (import from `.multiplier`).

- [ ] **Step 4: Move `LocationMode` into settings**

In `settings.py`, after `RatioType`, add:

```python
class LocationMode(Enum):
    replace = 'replace'
    prefix = 'prefix'
    suffix = 'suffix'


def apply_location(mode: 'LocationMode', location: Optional[str],
                   base: str) -> str:
    """ `base` with the override `location` applied by `mode` """
    if not location:
        return base
    if mode is LocationMode.prefix:
        return location + base
    if mode is LocationMode.suffix:
        return base + location
    return location
```

In `component.py`: delete `class LocationMode` (:37), add `from .settings import LocationMode, apply_location`, and make the body of `ComponentSpec.apply` (:66-76) `return apply_location(self.location_mode, self.location, base)`. Read the existing body first and keep any difference in behaviour (for example how an empty `location` or a `None` mode is treated) inside `apply_location`.

- [ ] **Step 5: Run the suites**

Run: `PYTEST tests/test_emissionspec.py tests/test_hiteff.py tests/test_component.py tests/test_bom.py tests/test_layering.py tests/test_owned_specs.py`
Expected: PASS (same as Step 1).

- [ ] **Step 6: Commit**

```bash
git add src/bgexplorer/models
git commit -m "refactor: move Multiplier and NormMultiplier to a leaf module, LocationMode to settings"
```

---

### Task 2: `inherited_location` as a function

The calculation has no SourceTerm, only a root and a placement path, so the location walk in `SourceTerm.inherited_location` becomes a module-level function.

**Files:**
- Modify: `src/bgexplorer/models/sourceterm.py` (`inherited_location` method, :136-153)
- Test: `tests/test_requirements.py` (created here)

**Interfaces:**
- Produces: `bgexplorer.models.sourceterm.inherited_location(root: Component, path: Sequence[Placement]) -> Tuple[str, str]`, returning `(location, origin description)`. With an empty `path` the leaf is `root`.

- [ ] **Step 1: Write the failing test**

Create `tests/test_requirements.py`:

```python
""" Activity requirements: the specific activity each leaf component would
need to give a target rate """
from bgexplorer.models.component import Component, Assembly, Placement
from bgexplorer.models.sourceterm import inherited_location
from bgexplorer.versioning import control as vc
from tests.test_app_components import AppTestCase


class TestInheritedLocation(AppTestCase):
    def setUp(self):
        super().setUp()
        vc.create_version('main')

    def test_function(self):
        c1 = Component(name='c1', location='loc1').save()
        c2 = Component(name='c2').save()
        a1 = Assembly(name='a1', location='locA', children=[
            Placement(component=c1), Placement(component=c2),
            Placement(component=c2, location='placed')]).save()
        p1, p2, p3 = a1.children
        self.assertEqual(inherited_location(a1, (p1,))[0], 'loc1')
        # no component location: the placement's, then the root's
        self.assertEqual(inherited_location(a1, (p3,))[0], 'placed')
        self.assertEqual(inherited_location(a1, (p2,))[0], 'locA')
        # a leaf on its own
        self.assertEqual(inherited_location(c1, ())[0], 'loc1')
        # nothing set: the leaf's name
        self.assertEqual(inherited_location(c2, ()), ('c2', 'component name'))
```

- [ ] **Step 2: Run to verify it fails**

Run: `PYTEST tests/test_requirements.py -k InheritedLocation`
Expected: FAIL with `ImportError: cannot import name 'inherited_location'`.

- [ ] **Step 3: Implement**

Read `SourceTerm.inherited_location` (:136-153). Above the `SourceTerm` class (after the imports) add the module function, using the same body with `root` for `self.assemblyRoot`, `path` for `self.assemblyPath` and the leaf for the final fallback:

```python
def inherited_location(root: Component, path: Sequence[Placement]
                       ) -> Tuple[str, str]:
    """ The location from the component or placement closest to the leaf at
    the end of `path` (a leaf `root` if empty) that sets one, and a
    description of where it came from. Falls back to the root's location,
    then to the leaf's name.
    """
    parents = [root] + [p.component for p in path[:-1]]
    for placement, parent in zip(reversed(path), reversed(parents)):
        component = placement.component
        if component.location:
            return component.location, f"component {component.name}"
        if placement.location:
            return (placement.location,
                    f"placement {parent.name}/{placement.name}")
    if root.location:
        return root.location, f"component {root.name}"
    leaf = path[-1].component if path else root
    return leaf.name, "component name"
```

Replace the method body with `return inherited_location(self.assemblyRoot, self.assemblyPath)`. Add `Sequence` to the `typing` import if missing. Keep the exact strings of the original, copied from the method.

- [ ] **Step 4: Run tests**

Run: `PYTEST tests/test_requirements.py tests/test_budget.py tests/test_bom.py -k "InheritedLocation or location or Location"` and then `PYTEST tests/test_emissionspec.py`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/bgexplorer/models/sourceterm.py tests/test_requirements.py
git commit -m "refactor: make inherited_location a function of a root and a placement path"
```

---

### Task 3: `requirement_sources` setting

**Files:**
- Modify: `src/bgexplorer/models/settings.py`, `src/bgexplorer/application/versions.py:174`, `src/bgexplorer/application/api.py:38,44,205-212`, `src/bgexplorer/application/templates/edit_settings.html:~154`, `docs/settings.md`
- Test: `tests/test_requirements.py`, `tests/test_app.py` (`test_settings`), `tests/test_api_versions.py` (`test_patch`)

**Interfaces:**
- Produces: `bgexplorer.models.settings.RequirementSource(EmbeddedDocument)` with `name: str` (required), `multiplier: Multiplier` (default `Multiplier.mass`), `location_mode: LocationMode` (default `replace`), `location: Optional[str]`. `VersionSettings.requirement_sources: list[RequirementSource]` (default `[]`).

- [ ] **Step 1: Write the failing tests**

Append to `tests/test_requirements.py`:

```python
from bgexplorer.models.emissionspec import Multiplier
from bgexplorer.models.settings import (get_settings, LocationMode,
                                        RequirementSource)


class TestRequirementSettings(AppTestCase):
    def setUp(self):
        super().setUp()
        vc.create_version('main')

    def test_default_and_round_trip(self):
        self.assertEqual(list(get_settings('main').requirement_sources), [])
        settings = get_settings('main')
        settings.requirement_sources = [
            RequirementSource(name='Th232'),
            RequirementSource(name='Th232', multiplier=Multiplier.outer_surface,
                              location_mode=LocationMode.suffix,
                              location=' surface')]
        settings.save()
        entries = get_settings('main').requirement_sources
        self.assertEqual([e.name for e in entries], ['Th232', 'Th232'])
        self.assertIs(entries[0].multiplier, Multiplier.mass)
        self.assertIs(entries[0].location_mode, LocationMode.replace)
        self.assertIs(entries[1].multiplier, Multiplier.outer_surface)
        self.assertEqual(entries[1].location, ' surface')
```

In `tests/test_app.py::test_settings` add to the posted `data` dict (and extend `'_listfields'` with `'requirement_sources'`):

```python
            'requirement_sources.name': ['Th232'],
            'requirement_sources.multiplier': ['mass'],
            'requirement_sources.location_mode': ['suffix'],
            'requirement_sources.location': [' surface'],
```
and the assertions after `self.assertEqual(len(settings.addsources), 1)`:
```python
        self.assertEqual(len(settings.requirement_sources), 1)
        self.assertEqual(settings.requirement_sources[0].location, ' surface')
```
Also add `self.assertIn('name="requirement_sources.name"', html)` next to the `addsources.source` assertion.

In `tests/test_api_versions.py::test_patch` add to `body`:
```python
            'requirement_sources': [{'name': 'Th232', 'multiplier': 'mass'}],
```
and after the `addsources` assertions:
```python
        self.assertEqual(settings.requirement_sources[0].name, 'Th232')
        self.assertEqual(data['requirement_sources'][0]['multiplier'], 'mass')
```
(`data` is the JSON of the PATCH response; if it is built from `SETTINGS_RESULT_FIELDS` it contains the new key once Step 3 is done.)

- [ ] **Step 2: Run to verify they fail**

Run: `PYTEST tests/test_requirements.py tests/test_app.py::TestApp::test_settings tests/test_api_versions.py -k "requirement or settings or patch"`
(Use the real class names; list with `grep -n "def test_settings\|def test_patch" tests/test_app.py tests/test_api_versions.py`.)
Expected: FAIL (`ImportError: RequirementSource`, unknown form field).

- [ ] **Step 3: Implement the model**

In `settings.py` add `from .multiplier import Multiplier` to the imports, and after `AddSource`:

```python
class RequirementSource(EmbeddedDocument):
    """ A source that the activity requirements report calculates a
    required specific activity for. `name` is matched against a hit
    efficiency's source, `multiplier` fixes the activity's units and the
    norm of the hit efficiencies, and the optional location override works
    like that of a `ComponentSpec` (replace, prefix or suffix the
    component's location)
    """
    name = StringField(required=True)
    multiplier = EnumField(Multiplier, default=Multiplier.mass)
    location_mode = EnumField(LocationMode, default=LocationMode.replace)
    location = StringField()
```

On `VersionSettings` add:

```python
    requirement_sources = EmbeddedDocumentListField(RequirementSource,
                                                    default=list)
```

- [ ] **Step 4: Wire the form and API**

- `versions.py:174`: `SETTINGS_FORM_FIELDS = ('description', 'addsources', 'requirement_sources', 'hiteffdbconfig')`.
- `api.py:38` and `:44`: add `'requirement_sources'` to `SETTINGS_FIELDS` and `SETTINGS_RESULT_FIELDS`.
- `api.py` `update_settings` (~:205): change the condition to `if 'addsources' in body or 'requirement_sources' in body or 'hiteffdbconfig' in body:` and after the `addsources` block add:

```python
    if 'requirement_sources' in body:
        settings.requirement_sources = parse_field(
            VersionSettings, 'requirement_sources',
            body['requirement_sources'])
```
- `edit_settings.html`: after the "Automatic sources" fieldset add

```html
    <fieldset class="mb-4">
        <legend>Requirement sources</legend>
        <p class="form-text">Sources that the activity requirements report calculates a required specific activity for. The multiplier chooses the units and whether it is bulk or surface; a location override is replaced, prefixed or suffixed to the component's location when looking for hit efficiencies.</p>
        {{ listtable('requirement_sources', settings._fields['requirement_sources'].field.document_type,
                     ['name', 'multiplier', 'location_mode', 'location'],
                     'requirement_sources', settings.requirement_sources) }}
    </fieldset>
```

- [ ] **Step 5: Docs**

In `docs/settings.md` add a `## Requirement sources` section after "Generated sources", with the field table (Name, Multiplier, Location mode, Location) and one sentence pointing to `activity-requirements.md` (written in Task 7).

- [ ] **Step 6: Run tests**

Run: `PYTEST tests/test_requirements.py tests/test_app.py tests/test_api_versions.py tests/test_importexport.py tests/test_merge.py`
Expected: PASS. If a test enumerates settings fields or a JSON schema, update it for the new field.

- [ ] **Step 7: Commit**

```bash
git add src docs tests
git commit -m "feat: add requirement_sources to the version settings"
```

---

### Task 4: The calculation

**Files:**
- Create: `src/bgexplorer/models/budget/requirements.py`
- Modify: `src/bgexplorer/models/budget/__init__.py`
- Test: `tests/test_requirements.py`

**Interfaces:**
- Consumes: `inherited_location` (Task 2), `apply_location`, `RequirementSource` (Tasks 1, 3), `Link` from `budget/bom.py`.
- Produces (all in `bgexplorer.models.budget.requirements`, the first three also exported from `bgexplorer.models.budget`):
  - `activity_requirements(component, roi: str, rate: Quantity, relativeto: Optional[Component] = None, hit_basis: str = 'nominal', version: Optional[str] = None) -> Requirements`
  - `requirement_rois(version: str) -> List[Tuple[str, str]]`: `(key, display unit text)` for each scalar or ROI that has a display unit.
  - `containing_components(component) -> List[Component]`: the assemblies that contain `component` at any depth, by name.
  - `parse_rate(text: str) -> Quantity` (raises `ValueError`).
  - `Requirements(roi, target, hit_basis, relativeto: Optional[Link], rows)` and `RequirementRow(component: Link, source, multiplier: Multiplier, location, hiteff: Optional[Link], copies: float, required: Optional[Quantity], is_limit: bool, note: str)`, frozen dataclasses.
  - `HIT_BASES = ('nominal', 'upper90')`.

- [ ] **Step 1: Confirm the library signatures**

Run: `grep -n "def isupperlimit\|def get_upper_limit\|def nominal_value\|def ppf" src/bgexplorer/models/asymmetric.py` and `grep -n "def find_parents" -A8 src/bgexplorer/models/component.py` and `grep -n "^class UnitMismatchError" -B1 -A3 src/bgexplorer/models/common.py`.
Expected: `isupperlimit(strict=True)`, `get_upper_limit(quantile=0.9)`, a `nominal_value` property; `find_parents()` returns the Assemblies directly containing the component; `UnitMismatchError` is (or is not) a `ValueError`. If any differs, adapt the code below and say so in the commit message.

- [ ] **Step 2: Write the failing tests**

Append to `tests/test_requirements.py` (merge the imports at the top of the file):

```python
import logging
from bgexplorer.models.asymmetric import AsymmetricUncertainty
from bgexplorer.models.budget.requirements import (
    activity_requirements, containing_components, parse_rate, requirement_rois)
from bgexplorer.models.common import units as unitreg
from bgexplorer.models.hiteff import HitEfficiency
from bgexplorer.models.settings import HitEffConfig


class TestActivityRequirements(AppTestCase):
    def setUp(self):
        super().setUp()
        vc.create_version('main')
        settings = get_settings('main')
        settings.hiteffdbconfig.display_scalars = dict(
            v1=HitEffConfig(display_name='Value', display_unit='mdru'))
        settings.requirement_sources = [
            RequirementSource(name='Th232', multiplier=Multiplier.mass)]
        settings.save()
        for location, value in [('c1', 0.1), ('c2', 0.3), ('c1_surf', 0.02)]:
            HitEfficiency(source='Th232', location=location, scalars=dict(
                v1=f'{value} +- 0.01 dru/mBq')).save()
        self.c1 = Component(name='c1', mass='2 kg', location='c1',
                            material='copper', surface_area='5 cm**2').save()
        self.c2 = Component(name='c2', mass='1 kg', location='c2',
                            material='steel').save()
        self.a1 = Assembly(name='a1', children=[
            Placement(component=self.c1, weight=2),
            Placement(component=self.c2)]).save()
        self.a2 = Assembly(name='a2', children=[
            Placement(component=self.a1, weight=3),
            Placement(component=self.c1, weight=4)]).save()
        self.rate = unitreg.Quantity(5, 'mdru')

    def sources(self, *entries):
        settings = get_settings('main')
        settings.requirement_sources = list(entries)
        settings.save()

    def run_(self, component, **kwargs):
        return activity_requirements(component, 'v1', self.rate, **kwargs)

    def required(self, row, unit='mBq/kg'):
        return row.required.to(unit).m

    # 5 mdru / (0.1 dru/mBq) = 0.05 mBq, over 2 kg
    def test_leaf_bulk(self):
        result = self.run_(self.c1)
        self.assertEqual(len(result.rows), 1)
        row = result.rows[0]
        self.assertEqual((row.component.text, row.source, row.location,
                          row.copies, row.is_limit, row.note),
                         ('c1', 'Th232', 'c1', 1, False, ''))
        self.assertAlmostEqual(self.required(row), 0.025, places=7)
        self.assertEqual(result.roi, 'v1')

    def test_bulk_and_surface(self):
        self.sources(
            RequirementSource(name='Th232'),
            RequirementSource(name='Th232', multiplier=Multiplier.outer_surface,
                              location_mode=LocationMode.suffix,
                              location='_surf'))
        rows = self.run_(self.c1).rows
        self.assertEqual([r.location for r in rows], ['c1', 'c1_surf'])
        self.assertAlmostEqual(self.required(rows[0]), 0.025, places=7)
        # 0.005 / 0.02 = 0.25 mBq over 5 cm**2
        self.assertAlmostEqual(self.required(rows[1], 'mBq/cm**2'), 0.05,
                               places=7)

    def test_component_without_assays(self):
        # the report ignores specs: this part has none at all
        self.assertEqual(self.c1.specs, [])
        self.assertAlmostEqual(self.required(self.run_(self.c1).rows[0]),
                               0.025, places=7)

    def test_assembly_gives_leaves_only(self):
        result = self.run_(self.a1)
        self.assertEqual([r.component.text for r in result.rows], ['c1', 'c2'])
        self.assertEqual([r.copies for r in result.rows], [2, 1])
        # activity per piece falls as there are more of them
        self.assertAlmostEqual(self.required(result.rows[0]), 0.025 / 2,
                               places=7)
        self.assertAlmostEqual(self.required(result.rows[1]),
                               0.005 / 0.3, places=7)

    def test_copies_relative_to(self):
        # c1 is placed directly (4) and in a1 (3 * 2): 10 in a2
        row = self.run_(self.c1, relativeto=self.a2).rows[0]
        self.assertEqual(row.copies, 10)
        self.assertAlmostEqual(self.required(row), 0.025 / 10, places=7)
        self.assertEqual(self.run_(self.c1, relativeto=self.a2)
                         .relativeto.text, 'a2')

    def test_copies_only_through_requested(self):
        # the 4 direct placements of c1 in a2 are not in a1
        rows = {r.component.text: r
                for r in self.run_(self.a1, relativeto=self.a2).rows}
        self.assertEqual(rows['c1'].copies, 6)
        self.assertEqual(rows['c2'].copies, 3)

    def test_not_inside_relativeto(self):
        with self.assertRaisesRegex(ValueError, 'not inside'):
            self.run_(self.a2, relativeto=self.a1)

    def test_empty_assembly(self):
        empty = Assembly(name='empty').save()
        self.assertEqual(self.run_(empty).rows, ())

    def test_no_hiteff(self):
        self.sources(RequirementSource(name='Nope'))
        row = self.run_(self.c1).rows[0]
        self.assertIsNone(row.required)
        self.assertIsNone(row.hiteff)
        self.assertIn('no hit efficiency', row.note)

    def test_material_must_match(self):
        HitEfficiency(source='Co60', location='c1', material='steel',
                      scalars=dict(v1='0.4 dru/mBq')).save()
        self.sources(RequirementSource(name='Co60'))
        self.assertIsNone(self.run_(self.c1).rows[0].hiteff)
        HitEfficiency(source='Co60', location='c1', material='copper',
                      scalars=dict(v1='0.4 dru/mBq')).save()
        self.assertIsNotNone(self.run_(self.c1).rows[0].hiteff)

    def test_zero_multiplier(self):
        bare = Component(name='bare', location='c1').save()
        row = self.run_(bare).rows[0]
        self.assertIsNone(row.required)
        self.assertIn('no mass', row.note)

    def test_limit_hiteff(self):
        he = HitEfficiency(source='Th232', location='c3', scalars=dict(
            v1='<0.2 dru/mBq')).save()
        c3 = Component(name='c3', mass='1 kg', location='c3').save()
        row = self.run_(c3).rows[0]
        self.assertTrue(row.is_limit)
        upper = he.scalars['v1'].m.get_upper_limit(0.9)
        self.assertAlmostEqual(self.required(row), 0.005 / upper, places=7)

    def test_hit_basis(self):
        nominal = self.required(self.run_(self.c1).rows[0])
        upper = self.required(
            self.run_(self.c1, hit_basis='upper90').rows[0])
        # a larger hit efficiency needs less activity
        self.assertLess(upper, nominal)
        self.assertFalse(self.run_(self.c1, hit_basis='upper90')
                         .rows[0].is_limit)
        with self.assertRaisesRegex(ValueError, 'hit_basis'):
            self.run_(self.c1, hit_basis='best')

    def test_no_uncertainty_arithmetic(self):
        with self.assertNoLogs(level='WARNING'):
            row = self.run_(self.a2, relativeto=self.a2).rows[0]
        self.assertNotIsInstance(row.required.m, AsymmetricUncertainty)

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
per configured source, to give exactly that rate on its own.

The source terms are virtual: they are made here for every leaf from the
version's `requirement_sources`, ignoring any assay or SourceTerm. No
AsymmetricUncertainty is divided (see docs/uncertainties.md): every uncertain
input is first reduced to a plain number, so the results are plain
Quantities.
"""
from dataclasses import dataclass
from typing import List, Optional, Tuple
from pint.errors import PintError
from ..asymmetric import AsymmetricUncertainty
from ..common import Quantity, units as unitreg
from ..component import Assembly, Component
from ..emissionspec import Multiplier
from ..hiteff import HitEfficiency
from ..settings import apply_location, get_settings
from ..sourceterm import inherited_location
from .bom import Link

HIT_BASES = ('nominal', 'upper90')


@dataclass(frozen=True)
class RequirementRow:
    """ `required` is None when it can't be calculated, and `note` says why.
    If `is_limit`, the hit efficiency was an upper limit, so `required` is a
    bound rather than an estimate
    """
    component: Link
    source: str
    multiplier: Multiplier
    location: str
    hiteff: Optional[Link]
    copies: float
    required: Optional[Quantity]
    is_limit: bool
    note: str


@dataclass(frozen=True)
class Requirements:
    roi: str
    target: Quantity
    hit_basis: str
    relativeto: Optional[Link]
    rows: Tuple[RequirementRow, ...]


def parse_rate(text: str) -> Quantity:
    """ A rate such as '5 mdru', raising ValueError if it can't be read """
    try:
        rate = unitreg.Quantity(text)
    except (PintError, ValueError, AttributeError, TypeError) as e:
        raise ValueError(f"Can't read the rate {text!r}: {e}") from e
    if not isinstance(rate, Quantity) or isinstance(rate.m, str):
        raise ValueError(f"The rate {text!r} needs a number and a unit")
    return rate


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
    """ (placement path, leaf, product of the weights) for every path from
    `root` to a leaf that goes through `requested` (or is it)
    """
    wanted = requested.original_id
    found = False
    result = []

    def walk(node, path, weight, through, stack):
        nonlocal found
        through = through or node.original_id == wanted
        found = found or through
        if not isinstance(node, Assembly):
            if through:
                result.append((path, node, weight))
            return
        if node.original_id in stack:
            raise ValueError(f"{node.name} contains itself")
        for placement in node.children:
            walk(placement.component, path + (placement,),
                 weight * placement.weight, through,
                 stack | {node.original_id})

    walk(root, (), 1.0, False, frozenset())
    if not found:
        raise ValueError(f"{requested.name} is not inside {root.name}")
    return result


def _link(component: Component, relativeto: Optional[Component]) -> Link:
    return Link(component.name, 'component', str(component.original_id),
                relativeto=(None if relativeto is None
                            else str(relativeto.original_id)))


def activity_requirements(component: Component, roi: str, rate: Quantity,
                          relativeto: Optional[Component] = None,
                          hit_basis: str = 'nominal',
                          version: Optional[str] = None) -> Requirements:
    """ The specific activity that each leaf of `component` (itself, if it is
    not an assembly) needs for each of the version's requirement sources, to
    give `rate` in the scalar or ROI `roi` by itself. Placements are counted
    from `relativeto` (default `component`) down, through `component`.
    `hit_basis` is 'nominal', or 'upper90' to use the 90 % upper limit of
    every hit efficiency. Raises ValueError for anything the caller must fix.
    """
    if hit_basis not in HIT_BASES:
        raise ValueError(f"hit_basis must be one of {', '.join(HIT_BASES)}, "
                         f"not {hit_basis!r}")
    version = version or component.active_version
    settings = get_settings(version, create=False)
    display = settings.hiteffdbconfig.scalar_unit(roi)
    if display is None:
        raise ValueError(f"{roi!r} is not a scalar or ROI with a display "
                         "unit in the settings")
    try:
        target = rate.to(display)
    except PintError as e:
        raise ValueError(f"The units of the rate, {rate.u}, don't match "
                         f"{roi} ({display})") from e
    target = unitreg.Quantity(_magnitude(target), display)

    root = relativeto or component
    copies = {}
    for path, leaf, weight in _leaf_paths(root, component):
        key = (leaf.original_id, inherited_location(root, path)[0])
        entry = copies.setdefault(key, [leaf, 0.0])
        entry[1] += weight
    merged = {}
    for (_, base), (leaf, count) in copies.items():
        for index, entry in enumerate(settings.requirement_sources):
            location = apply_location(entry.location_mode, entry.location,
                                      base)
            item = merged.setdefault((leaf.original_id, index, location),
                                     [leaf, entry, location, 0.0])
            item[3] += count

    found = {}
    rows = []
    for leaf, entry, location, count in merged.values():
        key = (entry.name, location)
        if key not in found:
            found[key] = sorted(
                HitEfficiency.select_version(version)(
                    source=entry.name, location=location),
                key=lambda h: str(h.original_id))
        norm = entry.multiplier.norm
        matches = [h for h in found[key] if h.norm == norm
                   and h.material in (None, leaf.material)]
        link = _link(leaf, relativeto)
        if not matches:
            rows.append(RequirementRow(
                link, entry.name, entry.multiplier, location, None, count,
                None, False, f"no hit efficiency for {entry.name} at "
                f"{location}"))
        for hiteff in matches:
            rows.append(_row(link, leaf, entry, location, hiteff, count,
                             roi, target, hit_basis == 'upper90'))
    return Requirements(
        roi, target, hit_basis,
        None if relativeto is None else _link(relativeto, None),
        tuple(rows))


def _row(link, leaf, entry, location, hiteff, count, roi, target,
         upper) -> RequirementRow:
    multiplier = entry.multiplier
    hit_link = Link(f"{hiteff.source} at {hiteff.location}", 'hitefficiency',
                    str(hiteff.original_id))

    def row(required=None, is_limit=False, note=''):
        return RequirementRow(link, entry.name, multiplier, location,
                              hit_link, count, required, is_limit, note)

    value = hiteff.all_scalars.get(roi)
    if value is None:
        return row(note=f"the hit efficiency has no {roi}")
    hit, is_limit = _plain(value, upper)
    value = multiplier.getvalue(leaf)
    if value is None or _magnitude(_plain(value)[0]) == 0:
        return row(is_limit=is_limit,
                   note=f"{leaf.name} has no {multiplier.value}")
    if _magnitude(hit) == 0:
        return row(is_limit=is_limit, note="the hit efficiency is zero")
    mult = _plain(value)[0]
    try:
        rate = (target / (hit * count)).to(hiteff.norm.units)
        required = (rate / mult).to(multiplier.valid_units)
    except PintError as e:
        raise ValueError(
            f"The hit efficiency {hiteff.id} of {hiteff.source} at "
            f"{hiteff.location} has units that don't fit {roi}, or "
            f"{multiplier.value}: {e}") from e
    if is_limit:
        return row(required, True, "upper limit of the hit efficiency")
    return row(required)
```

Notes for the implementer: `_plain` returns the Quantity as `unitreg.Quantity(float, unit)`; `1` from `getvalue` is a bare int and `_plain(1)` gives `1.0`. If `hiteff.norm` is stored as a string in a loaded document, compare against `entry.multiplier.norm` with the enum (`Multiplier.norm` is a `NormMultiplier`; see how `HitEffIndex.match` compares them, which is the model to follow).

In `budget/__init__.py` add `from .requirements import activity_requirements, containing_components, requirement_rois` and the three names to `__all__`.

- [ ] **Step 5: Run the tests**

Run: `PYTEST tests/test_requirements.py`
Expected: PASS. Fix the code, not the expected numbers (they are hand-computed in the comments). If `test_no_uncertainty_arithmetic` logs a warning, find the AU operation and remove it.

- [ ] **Step 6: Layering and neighbours**

Run: `PYTEST tests/test_layering.py tests/test_bom.py tests/test_budget.py`
Expected: PASS.

- [ ] **Step 7: Commit**

```bash
git add src tests
git commit -m "feat: calculate required specific activity per leaf component and source"
```

---

### Task 5: The `activityrequirements` table

**Files:**
- Modify: `src/bgexplorer/application/tables.py` (after `bom_table`), `src/bgexplorer/application/table_api.py` (after `billofmaterials_table`)
- Test: `tests/test_requirements.py`

**Interfaces:**
- Consumes: `activity_requirements`, `parse_rate`, `Requirements` (Task 4); `td` helpers, `link_part`.
- Produces: `tables.requirements_table(result: Requirements, fmt: str) -> dict` (envelope with extra keys `roi`, `target`); object table `activityrequirements` for `component`, GET `/api/v1/versions/<v>/component/<id>/tabledata/activityrequirements?roi=&rate=&relativeto=&hit_basis=&format=`.

- [ ] **Step 1: Write the failing tests**

Append to `tests/test_requirements.py`:

```python
class TestRequirementsTable(TestActivityRequirements):
    def table(self, obj, **query):
        return self.client.get(
            f'/api/v1/versions/main/component/{obj.original_id}'
            '/tabledata/activityrequirements', query_string=query)

    def test_rows(self):
        response = self.table(self.a1, roi='v1', rate='5 mdru',
                              format='plain')
        self.assertEqual(response.status_code, 200, response.get_json())
        data = response.get_json()
        self.assertEqual([c['key'] for c in data['columns']],
                         ['component', 'source', 'location', 'hiteff',
                          'copies', 'required', 'note'])
        self.assertEqual(len(data['data']), 2)
        cells = dict(zip((c['key'] for c in data['columns']),
                         data['data'][0]['cells']))
        self.assertEqual(cells['component']['text'], 'c1')
        self.assertEqual(cells['copies']['v'], 2)
        self.assertAlmostEqual(cells['required']['v'], 0.0125, places=6)
        self.assertEqual(cells['required']['unit'], 'mBq/kg')
        self.assertTrue(cells['hiteff']['parts'][0]['href'])
        self.assertEqual(data['roi'], 'v1')

    def test_relativeto(self):
        response = self.table(self.c1, roi='v1', rate='5 mdru',
                              relativeto=str(self.a2.original_id),
                              format='plain')
        cells = dict(zip((c['key'] for c in response.get_json()['columns']),
                         response.get_json()['data'][0]['cells']))
        self.assertEqual(cells['copies']['v'], 10)

    def test_bad_requests(self):
        for query in ({}, {'roi': 'v1'}, {'rate': '5 mdru'},
                      {'roi': 'nope', 'rate': '5 mdru'},
                      {'roi': 'v1', 'rate': '5 kg'},
                      {'roi': 'v1', 'rate': 'abc'},
                      {'roi': 'v1', 'rate': '5 mdru', 'hit_basis': 'best'},
                      {'roi': 'v1', 'rate': '5 mdru',
                       'relativeto': str(self.a1.original_id)}):
            query = dict(query, format='plain')
            response = self.table(self.a2, **query)
            self.assertEqual(response.status_code, 400, query)
            self.assertTrue(response.get_json()['error']['message'])

    def test_only_components(self):
        assay_url = ('/api/v1/versions/main/emission/'
                     f'{self.c1.original_id}/tabledata/activityrequirements')
        self.assertIn(self.client.get(assay_url).status_code, (404, 400))
```

(`TestRequirementsTable` subclasses the fixture class; unittest will rerun its inherited tests, which is acceptable and cheap. If that is unwanted, move the fixture into a shared base class `RequirementsCase(AppTestCase)` and derive both.)

- [ ] **Step 2: Run to verify they fail**

Run: `PYTEST tests/test_requirements.py -k Table`
Expected: FAIL (404: no such table).

- [ ] **Step 3: Implement the table**

In `tables.py` after `bom_table` (imports: `from ..models.budget.requirements import Requirements`):

```python
REQUIREMENT_COLUMNS = (('component', 'Component'), ('source', 'Source'),
                       ('location', 'Location'), ('hiteff', 'Hit efficiency'),
                       ('copies', 'Copies'),
                       ('required', 'Required specific activity'),
                       ('note', 'Note'))


def _required_cell(row, fmt):
    if row.required is None:
        return td.cell(None, '', css='bom-number')
    text = td.quantity_text(row.required, fmt, unit=row.required.units)
    return td.cell(td.mode_of(row.required),
                   f'> {text}' if row.is_limit else text,
                   css='bom-number', unit=f'{row.required.units:~P}',
                   title='the hit efficiency is an upper limit, so this is a '
                   'bound' if row.is_limit else None)


def requirements_table(result: Requirements, fmt):
    columns = [td.column(key, title, sortable=False)
               for key, title in REQUIREMENT_COLUMNS]
    rows = []
    for i, r in enumerate(result.rows):
        hiteff = ([link_part(r.hiteff)] if r.hiteff is not None else [])
        cells = [
            td.parts_cell([link_part(r.component)], 'lines', r.component.text),
            td.format_cell(r.source, fmt),
            td.format_cell(r.location, fmt),
            td.parts_cell(hiteff, 'lines',
                          r.hiteff.text if r.hiteff is not None else ''),
            td.format_cell(r.copies, fmt),
            _required_cell(r, fmt),
            td.format_cell(r.note, fmt)]
        rows.append(td.row(str(i), cells))
    return td.envelope(fmt, columns, rows, roi=result.roi,
                       target=td.quantity_text(result.target, fmt))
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
        args.get('hit_basis') or 'nominal', version)
    return tables.requirements_table(result, fmt)
```

If `format='plain'` returns text where `td.format_cell(0.0125...)` is used for copies, the `v` is a float; the test expects `2` and `10`; `2.0 == 2` holds.

- [ ] **Step 4: Run tests**

Run: `PYTEST tests/test_requirements.py tests/test_table_data.py tests/test_layering.py`
Expected: PASS. If a test in `test_table_data.py` enumerates the registered tables, add `activityrequirements`.

- [ ] **Step 5: Commit**

```bash
git add src tests
git commit -m "feat: add the activityrequirements object table"
```

---

### Task 6: The page

**Files:**
- Modify: `src/bgexplorer/application/blueprints.py` (after the `billofmaterials` route, ~:489), `src/bgexplorer/application/templates/viewbase.html` (:13-15)
- Create: `src/bgexplorer/application/templates/view_activityrequirements.html`
- Modify: `docs/superpowers/specs/2026-12-04-activity-requirements-design.md` (picker note)
- Test: `tests/test_requirements.py`

**Interfaces:**
- Consumes: `requirement_rois`, `containing_components` (Task 4), table URL (Task 5).
- Produces: endpoint `component.activityrequirements` at `/component/<objid>/activityrequirements?roi=&rate=&relativeto=&hit_basis=`.

Spec amendment: instead of a separate picker page and a `TARGETS` entry, the page's form has a `relativeto` select of `containing_components`, since the existing picker lists components by SourceTerm count, which this report deliberately ignores.

- [ ] **Step 1: Write the failing tests**

Append to `tests/test_requirements.py`:

```python
class TestRequirementsPage(TestActivityRequirements):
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
        # the containing assemblies can be chosen
        self.assertIn(f'value="{self.a2.original_id}"', html)
        # nothing to load until a target is given
        self.assertNotIn('/tabledata/activityrequirements', html)

    def test_loads_the_table(self):
        html = self.html(self.page(self.c1, roi='v1', rate='5 mdru',
                                   relativeto=str(self.a2.original_id)))
        self.assertIn(f'/component/{self.c1.original_id}/tabledata/'
                      'activityrequirements', html)
        self.assertIn('roi=v1', html)

    def test_no_sources_configured(self):
        self.sources()
        self.assertIn('Edit settings', self.html(self.page(self.c1)))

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

In `blueprints.py` after `billofmaterials` (imports: `requirement_rois`, `containing_components` from `..models.budget`, `get_settings` if not imported):

```python
            @self.get('/<objid>/activityrequirements')
            def activityrequirements():
                version = flask.g.active_version
                args = flask.request.args
                return flask.render_template(
                    'view_activityrequirements.html',
                    rois=requirement_rois(version),
                    scopes=containing_components(flask.g.object),
                    roi=args.get('roi'), rate=args.get('rate'),
                    hit_basis=args.get('hit_basis') or 'nominal',
                    configured=bool(get_settings(
                        version, create=False).requirement_sources))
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
<p>The specific activity that each part of {{ g.object.name }} would need, by itself, to give a target rate. Existing assays and source terms are ignored.</p>
{% if not configured %}
<div class="alert alert-warning">No requirement sources are configured for this version.
    <a href="{{ url_for('edit_settings') }}">Edit settings</a> to add some.</div>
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
        <button class="btn btn-primary" type="submit">Calculate</button>
    </div>
</form>
{% if roi and rate %}
<div id="requirements-error" class="alert alert-danger d-none"></div>
<table id="requirements" class="table table-hover table-bordered table-sm nowrap"
       width="100%" data-rows-url="{{ object_table_url(g.object, 'activityrequirements', roi=roi, rate=rate, hit_basis=hit_basis) }}">
    <thead class="table-light">
        <tr>
            <th>Component</th><th>Source</th><th>Location</th><th>Hit efficiency</th>
            <th>Copies</th><th>Required specific activity</th><th>Note</th>
        </tr>
    </thead>
    <tbody></tbody>
</table>
{% endif %}
{% endblock %}

{% block pagestyle %}
{{ datatable.styles() }}
<style>
    #requirements td.bom-number { text-align: right; }
</style>
{% endblock %}

{% block pagescripts %}
{% if roi and rate %}
{{ datatable.scripts(initialize=false) }}
<script>
(function () {
    var table = document.getElementById('requirements');
    var error = document.getElementById('requirements-error');
    bgtables.fetchJson(table.dataset.rowsUrl, {format: 'plain'}).then(function (data) {
        bgtables.fill(table.tBodies[0], data.data);
        new DataTable(table, {dom: 'Bfrt', ordering: false,
            buttons: [{extend: 'copyHtml5'}, {extend: 'csvHtml5', title: 'activity_requirements'}]});
    }).catch(function (e) {
        error.textContent = e.message;
        error.classList.remove('d-none');
        table.classList.add('d-none');
    });
})();
</script>
{% endif %}
{% endblock %}
{# The relativeto select sends relativeto= (empty) for "alone"; object_table_url carries a chosen one from g.relativeto #}
```

This follows `view_billofmaterials.html`: `bgtables.fetchJson` keeps the URL's existing query and rejects with the server's `error.message` on a 400, which the page shows in the red alert.

The "Calculate" form posts an empty `relativeto=`; `before_request` ignores an empty value, and the table URL gets the chosen one from `g.relativeto` (via `object_table_url`).

- [ ] **Step 5: Spec note**

In the spec's "Report, API and UI" section, replace the sentence about the relativeto picker and `TARGETS` with: "The form has a select of the components that contain this one (`containing_components`), instead of the existing picker page, which lists components by their SourceTerms."

- [ ] **Step 6: Run tests**

Run: `PYTEST tests/test_requirements.py tests/test_bom.py tests/test_app_components.py`
Expected: PASS.

- [ ] **Step 7: Check in a browser**

Start the dev server as the repo's AGENTS.md describes, open a component, set a target, and check: the tab shows, the form works, rows load, a bad rate shows the red alert, and an assembly with `relativeto` set shows copies. If the browser cannot be used, say so in the final report rather than claiming it works.

- [ ] **Step 8: Commit**

```bash
git add src docs tests
git commit -m "feat: add the activity requirements page"
```

---

### Task 7: Docs and the final run

**Files:**
- Create: `docs/activity-requirements.md`
- Modify: `docs/uncertainties.md`, `docs/settings.md` (link)

- [ ] **Step 1: Write the docs**

`docs/activity-requirements.md` (same front matter style as `docs/settings.md`; read its first lines): what the report answers; how to configure requirement sources (link to the settings section); the formula `required = target / (hit efficiency x multiplier x copies)`; leaf-only; `relativeto`/copies; the nominal and 90 % upper limit basis; what the "> " bound prefix and the notes mean; the API call `GET /api/v1/versions/<v>/component/<id>/tabledata/activityrequirements?roi=&rate=&relativeto=&hit_basis=`.

In `docs/uncertainties.md` add a short paragraph: the report never divides uncertain values; hit efficiencies and multipliers are reduced to a plain number (the nominal value, or the 90 % upper limit for a limit, or always for `hit_basis=upper90`) before dividing, so its results have no uncertainty.

In `docs/settings.md`, make the Requirement sources section link to the new page. Check how other docs pages are indexed (`grep -rn "settings.md" docs mkdocs.yml 2>/dev/null`) and add the new page the same way.

- [ ] **Step 2: Full run**

Run, one at a time: `PYTEST tests --ignore=tests/test_browser.py`
Expected: PASS (about 13 minutes). Rerun any failure alone before blaming the change (tests share one Mongo database).

- [ ] **Step 3: Commit**

```bash
git add docs
git commit -m "docs: describe the activity requirements report"
```
