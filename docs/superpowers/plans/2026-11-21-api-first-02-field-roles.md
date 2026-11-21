# API-first 02: Declare Field Roles Once on the Model

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Which fields of a model are derived, hidden, shown in the overview, listed, or bulky is declared once, on the model class, and the code that treats fields by role reads it from there; the four hand-kept lists of the review (and the three more that grew like them) are gone.

**Architecture:** Each model class that has fields in a role carries a class attribute `FIELD_ROLES = {Role.X: ('field', ...)}`. `fields_with(cls, role)` merges the declarations along the class's MRO, so `Assembly` and `Assay` inherit from `Component` and `EmissionSpec`. The code lives in `bgexplorer/versioning/roles.py`, which imports nothing from the package, because `versioning` is importable without `models` and version comparison and merge consume the BULKY role; `bgexplorer/models/roles.py` re-exports it under the path of the overview contract. Every consumer is migrated with unchanged behaviour, pinned by tests that hold the old literals as frozen oracles.

**Tech Stack:** Python 3.13, mongoengine, Flask/Jinja, `unittest`.

**Spec:** `docs/superpowers/notes/2026-11-19-prebeta-review.md`, section 2 ("Field roles live in four hand-kept lists"); contract in `docs/superpowers/plans/2026-11-21-api-first-00-overview.md` (rows for `bgexplorer/models/roles.py`).

## Global Constraints

- Run tests with `PYTHONPATH=src BGEXPLORER_TEST_MONGODB_URI=mongodb://127.0.0.1:27017/<db> /home/agent/workspace/.venv/bin/python -m pytest <path> -v` from the repository root of the worktree. The server at 127.0.0.1:27017 is the user's to use. Never run two pytest sessions at once; they share the database named in the URI and drop it. The full suite takes about 14 minutes; run it once at the end of the plan (Task 7, Step 6), not per task.
- Tests are `unittest.TestCase` classes using `tests/dbutil.py` (`connect_test_db()` in `setUpClass`, `disconnect()` in `tearDownClass`) and, for pages, `AppTestCase` from `tests/test_app_components.py` (`self.client`, `self.url(endpoint, version, **values)`, `self.html(response)`).
- Existing tests are the regression oracle; this plan changes no existing test. Behaviour is unchanged except the one listed under "Deliberate differences".
- Layering: `models` and `versioning` import nothing from `application`; `versioning` imports nothing from `models` (`bgexplorer.versioning` must stay importable alone, Task 1 pins it).
- No storage ids (`_id`, collection names) in any API response; `original_id` is the public identity. (Task 6 pins that nested `_id` / `_cls` stay out of the JSON.)
- Work on a feature branch off `develop` (`git switch -c api-first-02-field-roles develop`), commit after each task, never push.
- Python 3.13, line length as the surrounding file, no new dependencies, default to no comments (one short line where the reason is not obvious).

## Review Focus

Failure modes the spec implies but the tasks' mechanical tests would not catch, most likely first. Each has a named test.

1. **A subclass forgets its parent's roles.** An `Assembly` must not be loaded with attachment data, and an `Assay` must not leak into the API with it. `fields_with(Assembly, ...)` equals `fields_with(Component, ...)` (`test_subclasses_inherit`, `test_deferred_matches_old_rule` over every subclass).
2. **A new versioned class with `attachments` or `spectra` that forgets to declare the role.** Today that silently loads megabytes per request and per comparison. `test_large_fields_are_declared` fails for any class with an `attachments` field not declared BULKY, or a `spectra` field not declared DEFERRED.
3. **A renamed field leaves a stale role name.** A role naming a field that no longer exists would silently stop excluding it. `test_declared_names_exist` resolves every declared name (dotted ones through the embedded document) against `_fields`.
4. **Foreign JSON carrying stale derived values.** An imported `HitEfficiency` with its own `scalars_keys`, `spectra_keys` or `rois` must end up with the values rebuilt from its content, not the stored ones (`test_stale_derived_keys_are_rebuilt`).
5. **A template reads a field outside OVERVIEW.** The overview loads only the OVERVIEW fields; a template that renders another one makes mongoengine reload the whole document per row, a silent N+1. `test_overview_template_reads_only_loaded_fields` reads the template and fails on it.

Also pinned: nested `_id` / `_cls` do not reach the API output (`TestHiddenKeys`), and version comparison still skips attachment data but still loads spectra (`TestVersionComparison`).

## Contract notes (deviations from the overview, to be merged into it by the coordinator)

The overview table lists `Role` {DERIVED, HIDDEN, OVERVIEW, LISTED, BULKY}, `fields_with`, `deferred_fields` in `bgexplorer/models/roles.py`. This plan keeps those names and signatures and changes four things:

1. **`Role.DEFERRED` is added** (value `'deferred'`). BULKY cannot express `HitEfficiency.spectra`: it is left out of endpoint queries, but version comparison and merge must still load it (a diff that cannot see spectra would report two different spectra as equal; measured: `compare_document` on a `HitEfficiency` has `spectra` loaded). So BULKY means "too large to load when comparing, merging, or in endpoints", DEFERRED means "left out of endpoint and job queries unless asked for". `deferred_fields(cls)` is `BULKY ∪ DEFERRED`, dotted names written with `__`, which is what `CollectionViews.DEFERRED_FIELDS` produced (`'attachments__data'`).
2. **The implementation is in `bgexplorer/versioning/roles.py`; `bgexplorer/models/roles.py` re-exports** `Role, fields_with, deferred_fields` and the extras below. Reason: `versioning/diff.py` and `versioning/control.py` need BULKY, and `versioning` must not import `models`.
3. **Extra names**: `STORAGE_KEYS = ('_id', '_cls')`, `hidden_keys(*classes) -> tuple[str, ...]` (`STORAGE_KEYS` plus the union of the HIDDEN fields of the classes), and the class attribute `FIELD_ROLES`. Plan 05's `document_json` should use `hidden_keys(cls)` and `fields_with(cls, Role.DERIVED)` rather than redeclaring lists.
4. **Two dead entries are dropped**: `calc_token` (no model has such a field; `CalcToken` has `token`) from the hidden list, and `cache_token` / `calc_token` from the import's derived list (`cache_token` is a `VersionRecord` field, and `VersionRecord` is never imported; `calc_token` exists nowhere). See "Deliberate differences".

The name `Role` also exists in `application/auth.py` (user roles `Role.editor`). `blueprints.py` imports both; this plan imports the field role as `FieldRole` there.

## Deliberate differences from today (one, small)

- Import used to pop `cache_token` and `calc_token` from every foreign document. Neither is a field of any importable class, so only a dynamic document (`HitEfficiency`) could carry them as stray data. After this plan a stray `cache_token` / `calc_token` key in imported `HitEfficiency` JSON is kept as a dynamic attribute. If that matters, declare them DERIVED on `HitEfficiency` (one line); not done, because nothing writes such keys.
- `hierarchy_level` is rebuilt by `Component.clean`, but import never stripped it, so it is **not** declared DERIVED here (behaviour unchanged). Open question for the user: should it be?

## Inventory of declaration sites (all verified against the tree at `a4d2ebe`)

| Role | Today | Used at | After |
|---|---|---|---|
| BULKY / DEFERRED | `blueprints.py:200` `CollectionViews.DEFERRED_FIELDS = ('attachments__data', 'spectra')` | `:216` per-class filter; `:241` queryset exclusion; `:351`, `:522` `@self.loads(*self.deferred_fields)` | Task 3 |
| | `job_kinds.py:81-84` `_load` skip list (imports `CollectionViews` only for it, `:23`) | | Task 3 |
| | `relativeto.py:32` hard-coded `.exclude('attachments__data')` | | Task 3 |
| | `sourceterm.py:344` `.exclude('attachments__data')`; `:622` `query.exclude('spectra')`; `:698` `.exclude('spectra')` | | Task 3 |
| BULKY | `VERSION_BULKY_FIELDS = ('attachments.data',)` at `component.py:86`, `emissionspec.py:198`, `cosmogenic.py:57`; default `()` at `verdoc.py:365` | `diff.py:148`, `diff.py:244`, `control.py:381` | Task 4 |
| DERIVED | `importexport.py:18` `DERIVED_FIELDS = ('scalars_keys','spectra_keys','rois','cache_token','calc_token')` | `:99` | Task 5 |
| | `view_hitefficiency.html:12` `reject('in', ['scalars','spectra','rois','extra_metadata','scalars_keys','spectra_keys'])` | | Task 5 |
| HIDDEN | `api.py:41` `HIDDEN_FIELDS = ('_id','_cls','cache_token','calc_token')` | `:57-68` `jsonable`, recursive by key | Task 6 |
| OVERVIEW | `blueprints.py:204` `OVERVIEW_FIELDS = {'component': (...10 names...)}` | `:326` `overview_queryset`; template `overview_rows.html:5-25` | Task 7 |
| LISTED | `sourceterm.py:267` `_LISTED_FIELDS` (14 names) | `:280` `listed_sourceterms` | Task 7 |

**Reviewed and deliberately left alone** (not field roles, or bookkeeping with one definition): `verdoc.py:362` `VERSION_DERIVED` (a whole-class flag); `VERSION_LABEL_FIELDS` (naming); `IDENTITY_FIELDS` (`verdoc.py:576`), `archive.py COPY_FIELDS`, `diff.py IGNORED_FIELDS` (versioning bookkeeping); `emissionspec.py:295` `OVERRIDE_FIELDS` (belongs to the embedded `EmissionSource`); `budget/terms.py:72` `_exclude_large` (a SourceTerm query shape); `forms.py:58` `field_kind` skip (structural); the `spectra_keys` / `scalars_keys` that `budget/spectra.py:19`, `budget/terms.py:41` and `hiteff.py:126` query as index fields.

## File Structure

| File | Change |
|---|---|
| `src/bgexplorer/versioning/roles.py` | Create: `Role`, `STORAGE_KEYS`, `fields_with`, `deferred_fields`, `hidden_keys` |
| `src/bgexplorer/models/roles.py` | Create: re-exports of the above (the contract path) |
| `src/bgexplorer/models/component.py`, `emissionspec.py`, `cosmogenic.py`, `hiteff.py`, `sourceterm.py`, `src/bgexplorer/versioning/record.py` | Add `FIELD_ROLES` |
| `src/bgexplorer/application/blueprints.py`, `job_kinds.py`, `relativeto.py`, `api.py`, `app.py`, `templates/view_hitefficiency.html` | Migrate consumers |
| `src/bgexplorer/models/sourceterm.py`, `importexport.py` | Migrate consumers |
| `src/bgexplorer/versioning/diff.py`, `control.py`, `verdoc.py` | Migrate consumers, drop `VERSION_BULKY_FIELDS` |
| `docs/development.md` | Replace the `VERSION_BULKY_FIELDS` mention |
| `tests/test_roles.py` | Create: mechanics, declarations, oracles, behaviour pins |

---

### Task 1: The role mechanism

**Files:**
- Create: `src/bgexplorer/versioning/roles.py`
- Create: `src/bgexplorer/models/roles.py`
- Test: `tests/test_roles.py` (create)

**Interfaces:**
- Consumes: nothing.
- Produces (all importable from `bgexplorer.models.roles` and from `bgexplorer.versioning.roles`):
  - `class Role(enum.Enum)`: `DERIVED='derived'`, `HIDDEN='hidden'`, `OVERVIEW='overview'`, `LISTED='listed'`, `BULKY='bulky'`, `DEFERRED='deferred'`
  - `STORAGE_KEYS: tuple[str, ...] = ('_id', '_cls')`
  - `fields_with(cls: type, role: Role) -> tuple[str, ...]`: names declared for `role` in `cls.FIELD_ROLES` and its bases' `FIELD_ROLES`, base classes first, no duplicates; dotted names allowed; an unknown key in any `FIELD_ROLES` raises `ValueError`
  - `deferred_fields(cls: type) -> tuple[str, ...]`: BULKY then DEFERRED names, `.` replaced by `__`, no duplicates
  - `hidden_keys(*classes: type) -> tuple[str, ...]`: `STORAGE_KEYS` then the HIDDEN names of all `classes`, no duplicates
  - Declaration form: a class attribute `FIELD_ROLES: dict[Role, tuple[str, ...]]`; a class's own dict is read with `vars(klass)`, so a subclass adds to its parents' lists and never replaces them.

- [ ] **Step 1: Create the feature branch**

```bash
git switch -c api-first-02-field-roles develop
```

- [ ] **Step 2: Write the failing tests**

Create `tests/test_roles.py`:

```python
""" Field roles: the mechanism, what the models declare, and that every
consumer gets the fields it got from the lists these replaced
"""
import os
import subprocess
import sys
import unittest

import bgexplorer
from bgexplorer.models import roles as public
from bgexplorer.versioning import roles as core
from bgexplorer.versioning.roles import (Role, STORAGE_KEYS, fields_with,
                                         deferred_fields, hidden_keys)


class Base:
    FIELD_ROLES = {Role.BULKY: ('a.data',), Role.OVERVIEW: ('x', 'y')}


class Child(Base):
    FIELD_ROLES = {Role.BULKY: ('b',), Role.OVERVIEW: ('y', 'z'),
                   Role.DEFERRED: ('spectra',)}


class Grandchild(Child):
    pass


class Plain:
    pass


class TestRoleMechanics(unittest.TestCase):
    def test_undeclared_is_empty(self):
        for role in Role:
            self.assertEqual(fields_with(Plain, role), ())

    def test_subclasses_inherit(self):
        self.assertEqual(fields_with(Grandchild, Role.BULKY),
                         fields_with(Child, Role.BULKY))
        self.assertEqual(fields_with(Grandchild, Role.OVERVIEW),
                         ('x', 'y', 'z'))

    def test_base_first_without_duplicates(self):
        self.assertEqual(fields_with(Child, Role.BULKY), ('a.data', 'b'))
        self.assertEqual(fields_with(Child, Role.OVERVIEW), ('x', 'y', 'z'))

    def test_base_is_not_changed_by_subclass(self):
        self.assertEqual(fields_with(Base, Role.BULKY), ('a.data',))
        self.assertEqual(fields_with(Base, Role.DEFERRED), ())

    def test_unknown_role_is_an_error(self):
        class Bad:
            FIELD_ROLES = {'nonsense': ('a',)}
        with self.assertRaises(ValueError):
            fields_with(Bad, Role.BULKY)

    def test_deferred_fields(self):
        self.assertEqual(deferred_fields(Base), ('a__data',))
        self.assertEqual(deferred_fields(Child), ('a__data', 'b', 'spectra'))
        self.assertEqual(deferred_fields(Plain), ())

    def test_deferred_fields_without_duplicates(self):
        class Both:
            FIELD_ROLES = {Role.BULKY: ('spectra',),
                           Role.DEFERRED: ('spectra',)}
        self.assertEqual(deferred_fields(Both), ('spectra',))

    def test_hidden_keys(self):
        class One:
            FIELD_ROLES = {Role.HIDDEN: ('token',)}

        class Two:
            FIELD_ROLES = {Role.HIDDEN: ('token', 'other')}
        self.assertEqual(hidden_keys(), STORAGE_KEYS)
        self.assertEqual(STORAGE_KEYS, ('_id', '_cls'))
        self.assertEqual(hidden_keys(One, Two),
                         ('_id', '_cls', 'token', 'other'))

    def test_models_roles_reexports(self):
        for name in ('Role', 'STORAGE_KEYS', 'fields_with', 'deferred_fields',
                     'hidden_keys'):
            self.assertIs(getattr(public, name), getattr(core, name))

    def test_versioning_does_not_import_models(self):
        src = os.path.dirname(os.path.dirname(bgexplorer.__file__))
        code = ("import sys, bgexplorer.versioning.roles; print([m for m in "
                "sys.modules if m.startswith('bgexplorer.models')])")
        out = subprocess.run([sys.executable, '-c', code], check=True,
                             capture_output=True, text=True,
                             env={**os.environ, 'PYTHONPATH': src}).stdout
        self.assertEqual(out.strip(), '[]')
```

- [ ] **Step 3: Run the tests to verify they fail**

Run: `PYTHONPATH=src BGEXPLORER_TEST_MONGODB_URI=mongodb://127.0.0.1:27017/bgx_roles /home/agent/workspace/.venv/bin/python -m pytest tests/test_roles.py -v`
Expected: collection error, `ModuleNotFoundError: No module named 'bgexplorer.models.roles'`.

- [ ] **Step 4: Write the implementation**

Create `src/bgexplorer/versioning/roles.py`:

```python
""" The roles fields play, declared once on the model class.

A class lists the fields in each role in a class attribute,
`FIELD_ROLES = {Role.BULKY: ('attachments.data',)}`. Subclasses add to the
lists of their bases. This module imports nothing from the package so that
version control can use it without the models.
"""
import enum
from typing import Tuple


class Role(enum.Enum):
    # computed from other fields; rebuilt on import, not trusted from files
    DERIVED = 'derived'
    # never returned by the API
    HIDDEN = 'hidden'
    # loaded for the overview table, and nothing else is
    OVERVIEW = 'overview'
    # loaded when listing, and nothing else is
    LISTED = 'listed'
    # too large to load when comparing or merging versions or in endpoints
    BULKY = 'bulky'
    # left out of endpoint and job queries unless asked for, but compared
    DEFERRED = 'deferred'


# the keys the database adds to every document
STORAGE_KEYS = ('_id', '_cls')


def fields_with(cls: type, role: Role) -> Tuple[str, ...]:
    """ The fields `cls` and its bases declare for `role`, bases first.
    Names may be dotted paths into embedded documents.
    """
    names = []
    for klass in reversed(cls.__mro__):
        for key, fields in vars(klass).get('FIELD_ROLES', {}).items():
            if Role(key) is not role:
                continue
            for name in fields:
                if name not in names:
                    names.append(name)
    return tuple(names)


def deferred_fields(cls: type) -> Tuple[str, ...]:
    """ The fields to leave out of queries unless needed, in the form
    queryset `exclude` takes: `attachments.data` is `attachments__data`
    """
    names = []
    for role in (Role.BULKY, Role.DEFERRED):
        for name in fields_with(cls, role):
            name = name.replace('.', '__')
            if name not in names:
                names.append(name)
    return tuple(names)


def hidden_keys(*classes: type) -> Tuple[str, ...]:
    """ The keys to drop from the JSON of documents of `classes`: the
    storage keys and their HIDDEN fields
    """
    names = list(STORAGE_KEYS)
    for cls in classes:
        for name in fields_with(cls, Role.HIDDEN):
            if name not in names:
                names.append(name)
    return tuple(names)
```

Create `src/bgexplorer/models/roles.py`:

```python
""" Field roles, see `bgexplorer.versioning.roles`, which has the code so
that version control can use it without importing the models
"""
from ..versioning.roles import (Role, STORAGE_KEYS, fields_with,
                                deferred_fields, hidden_keys)

__all__ = ['Role', 'STORAGE_KEYS', 'fields_with', 'deferred_fields',
           'hidden_keys']
```

- [ ] **Step 5: Run the tests to verify they pass**

Run: the command of Step 3.
Expected: 10 passed.

- [ ] **Step 6: Commit**

```bash
git add src/bgexplorer/versioning/roles.py src/bgexplorer/models/roles.py tests/test_roles.py
git commit -m "Add field roles: Role, fields_with, deferred_fields, hidden_keys"
```

---

### Task 2: Declare the roles on the models, pinned by oracles

**Files:**
- Modify: `src/bgexplorer/models/component.py` (import near `:12`; class `Component`, below `VERSION_BULKY_FIELDS` at `:86`)
- Modify: `src/bgexplorer/models/emissionspec.py` (import near `:11`; class `EmissionSpec`, below `VERSION_BULKY_FIELDS` at `:198`)
- Modify: `src/bgexplorer/models/cosmogenic.py` (import near `:8`; class `ActivatedMaterial`, below `VERSION_BULKY_FIELDS` at `:57`)
- Modify: `src/bgexplorer/models/hiteff.py` (import near `:12`; class `HitEfficiency`, below `VERSION_LABEL_FIELDS` at `:91`)
- Modify: `src/bgexplorer/models/sourceterm.py` (import near `:29`; class `SourceTerm`, below `VERSION_TOUCH_TERMS_ONLY` at `:63`)
- Modify: `src/bgexplorer/versioning/record.py` (class `VersionRecord`)
- Test: `tests/test_roles.py`

**Interfaces:**
- Consumes: `Role` (Task 1).
- Produces, as `FIELD_ROLES` of:
  - `Component`: `BULKY ('attachments.data',)`; `OVERVIEW ('name','hierarchy_level','description','material','mass','confidence_rating','purchaseinfo','modified','original_id','version_tags')`
  - `EmissionSpec`, `ActivatedMaterial`: `BULKY ('attachments.data',)`
  - `HitEfficiency`: `DERIVED ('scalars_keys','spectra_keys','rois')`; `DEFERRED ('spectra',)`
  - `SourceTerm`: `LISTED ('original_id','version_tags','assemblyRoot','assemblyPath','spec','source','weight','rate_multiplier','location','location_auto','location_origin','hiteffs','hiteffs_auto','livetimes')`
  - `VersionRecord`: `HIDDEN ('cache_token',)`
  The old `VERSION_BULKY_FIELDS` attributes stay until Task 4, so the tests can compare the two.

- [ ] **Step 1: Write the failing tests**

Append to `tests/test_roles.py` (and add the imports to the import block at its top):

```python
from mongoengine.base import get_document
from bgexplorer.models.component import Component, Assembly
from bgexplorer.models.emissionspec import EmissionSpec
from bgexplorer.models.cosmogenic import ActivatedMaterial
from bgexplorer.models.hiteff import HitEfficiency
from bgexplorer.models.settings import VersionSettings
from bgexplorer.models.sourceterm import SourceTerm
from bgexplorer.versioning.record import VersionRecord
from bgexplorer.versioning.verdoc import versioned_classes

# the lists these roles replaced, frozen: they are the oracle
OLD_DEFERRED = ('attachments__data', 'spectra')
OLD_DERIVED = ('scalars_keys', 'spectra_keys', 'rois')
OLD_HIDDEN = ('_id', '_cls', 'cache_token')
OLD_OVERVIEW_COMPONENT = (
    'name', 'hierarchy_level', 'description', 'material', 'mass',
    'confidence_rating', 'purchaseinfo', 'modified', 'original_id',
    'version_tags')
OLD_LISTED = (
    'original_id', 'version_tags', 'assemblyRoot', 'assemblyPath', 'spec',
    'source', 'weight', 'rate_multiplier', 'location', 'location_auto',
    'location_origin', 'hiteffs', 'hiteffs_auto', 'livetimes')


def all_classes() -> list:
    """ Every versioned class and subclass, and VersionRecord """
    classes = {VersionRecord, VersionSettings}
    for cls in versioned_classes():
        for name in cls._subclasses:
            classes.add(get_document(name))
    return sorted(classes, key=lambda cls: cls.__name__)


def resolves(cls, dotted: str) -> bool:
    """ Whether `dotted` names a field of `cls`, following embedded
    documents """
    fields = cls._fields
    parts = dotted.split('.')
    for index, part in enumerate(parts):
        field = fields.get(part)
        if field is None:
            return False
        if index == len(parts) - 1:
            return True
        inner = getattr(field, 'field', field)
        document_type = getattr(inner, 'document_type', None)
        if document_type is None:
            return False
        fields = document_type._fields
    return False


class TestDeclaredRoles(unittest.TestCase):
    def test_all_classes_are_found(self):
        names = {cls.__name__ for cls in all_classes()}
        self.assertTrue({'Component', 'Assembly', 'EmissionSpec', 'Assay',
                         'ActivatedMaterial', 'HitEfficiency', 'SourceTerm',
                         'VersionRecord'} <= names, names)

    def test_declared_names_exist(self):
        """ a renamed field must not leave a role naming nothing """
        for cls in all_classes():
            for role in Role:
                for name in fields_with(cls, role):
                    with self.subTest(cls=cls.__name__, role=role, name=name):
                        self.assertTrue(resolves(cls, name))

    def test_large_fields_are_declared(self):
        """ a class with an attachments or spectra field must say so """
        for cls in all_classes():
            with self.subTest(cls=cls.__name__):
                if 'attachments' in cls._fields:
                    self.assertIn('attachments.data',
                                  fields_with(cls, Role.BULKY))
                if 'spectra' in cls._fields:
                    self.assertIn('spectra', deferred_fields(cls))

    def test_subclasses_inherit(self):
        for parent, child in ((Component, Assembly),
                              (EmissionSpec, get_document('EmissionSpec.Assay'))):
            for role in Role:
                with self.subTest(child=child.__name__, role=role):
                    self.assertEqual(fields_with(child, role),
                                     fields_with(parent, role))

    def test_deferred_matches_old_rule(self):
        """ the fields CollectionViews left out for each class """
        for cls in all_classes():
            old = tuple(f for f in OLD_DEFERRED
                        if f.split('__')[0] in cls._fields)
            with self.subTest(cls=cls.__name__):
                self.assertEqual(deferred_fields(cls), old)

    def test_bulky_matches_old_attribute(self):
        for cls in all_classes():
            if hasattr(cls, 'VERSION_BULKY_FIELDS'):
                with self.subTest(cls=cls.__name__):
                    self.assertEqual(fields_with(cls, Role.BULKY),
                                     tuple(cls.VERSION_BULKY_FIELDS))

    def test_derived_matches_old_list(self):
        for cls in all_classes():
            old = tuple(f for f in OLD_DERIVED if f in cls._fields)
            with self.subTest(cls=cls.__name__):
                self.assertEqual(fields_with(cls, Role.DERIVED), old)

    def test_hidden_matches_old_list(self):
        self.assertEqual(hidden_keys(VersionRecord), OLD_HIDDEN)

    def test_overview_matches_old_list(self):
        self.assertEqual(fields_with(Component, Role.OVERVIEW),
                         OLD_OVERVIEW_COMPONENT)
        for cls in all_classes():
            if not issubclass(cls, Component):
                with self.subTest(cls=cls.__name__):
                    self.assertEqual(fields_with(cls, Role.OVERVIEW), ())

    def test_listed_matches_old_list(self):
        self.assertEqual(fields_with(SourceTerm, Role.LISTED), OLD_LISTED)
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `PYTHONPATH=src BGEXPLORER_TEST_MONGODB_URI=mongodb://127.0.0.1:27017/bgx_roles /home/agent/workspace/.venv/bin/python -m pytest tests/test_roles.py::TestDeclaredRoles -v`
Expected: `test_all_classes_are_found` and `test_declared_names_exist` pass (nothing declared yet); the others FAIL (empty tuples vs the old lists).

- [ ] **Step 3: Declare the roles**

`models/component.py`: add `from .roles import Role` after the `from .fields import ...` line, and in `Component` directly below `VERSION_BULKY_FIELDS = ('attachments.data',)`:

```python
    FIELD_ROLES = {
        Role.BULKY: ('attachments.data',),
        Role.OVERVIEW: (
            'name', 'hierarchy_level', 'description', 'material', 'mass',
            'confidence_rating', 'purchaseinfo', 'modified', 'original_id',
            'version_tags',
        ),
    }
```

`models/emissionspec.py` (`from .roles import Role` after `from .fields import ...`) and `models/cosmogenic.py` (same, after its `from .fields import ...`), directly below each `VERSION_BULKY_FIELDS` line:

```python
    FIELD_ROLES = {Role.BULKY: ('attachments.data',)}
```

`models/hiteff.py`: add `from .roles import Role` after `from .histogram import Histogram`, and below the `VERSION_LABEL_FIELDS` line of `HitEfficiency`:

```python
    FIELD_ROLES = {
        # `clean` and the ROI evaluation rebuild these from the content
        Role.DERIVED: ('scalars_keys', 'spectra_keys', 'rois'),
        Role.DEFERRED: ('spectra',),
    }
```

`models/sourceterm.py`: add `from .roles import Role` after `from .hiteff import HitEfficiency`, and below `VERSION_TOUCH_TERMS_ONLY = True` of `SourceTerm`:

```python
    FIELD_ROLES = {
        Role.LISTED: (
            'original_id', 'version_tags', 'assemblyRoot', 'assemblyPath',
            'spec', 'source', 'weight', 'rate_multiplier', 'location',
            'location_auto', 'location_origin', 'hiteffs', 'hiteffs_auto',
            'livetimes',
        ),
    }
```

`versioning/record.py`: add `from .roles import Role` after `from .verdoc import VersionedDocument, check_writable`, and in `VersionRecord` directly above `meta = {`:

```python
    FIELD_ROLES = {Role.HIDDEN: ('cache_token',)}
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: the command of Step 2.
Expected: all pass. If `test_declared_names_exist` fails for a name, the name is wrong (check it against the field list of that class), not the test.

- [ ] **Step 5: Run the model tests that import these modules**

Run: `PYTHONPATH=src BGEXPLORER_TEST_MONGODB_URI=mongodb://127.0.0.1:27017/bgx_roles /home/agent/workspace/.venv/bin/python -m pytest tests/test_roles.py tests/test_version_control.py -v`
Expected: PASS (declarations are inert so far).

- [ ] **Step 6: Commit**

```bash
git add src/bgexplorer tests/test_roles.py
git commit -m "Declare field roles on the models, pinned against the old lists"
```

---

### Task 3: Migrate the deferred-field consumers

**Files:**
- Modify: `src/bgexplorer/application/blueprints.py` (`DEFERRED_FIELDS` at `:197-200`, `__init__` at `:216`, `loads` docstring at `:226`)
- Modify: `src/bgexplorer/application/job_kinds.py` (`:23`, `_load` at `:81-84`)
- Modify: `src/bgexplorer/application/relativeto.py` (`:32`)
- Modify: `src/bgexplorer/models/sourceterm.py` (`:344`, `:622`, `:698`)
- Test: existing `tests/test_app.py::test4_deferred_fields`, `tests/test_jobs_edits.py`, `tests/test_sourceterm.py`, `tests/test_app_components.py`

**Interfaces:**
- Consumes: `deferred_fields(cls)` (Task 1), declarations (Task 2).
- Produces: `CollectionViews.DEFERRED_FIELDS` no longer exists; `CollectionViews.deferred_fields` stays a `list` of `__` names (`@self.loads(*self.deferred_fields)` and `_endpoint_fields` are unchanged).

The behaviour is pinned by `test_deferred_matches_old_rule` (Task 2) for the field sets, and by the existing page and job tests for the queries. No new test: the three `.exclude(...)` calls in `sourceterm.py` and `relativeto.py` name the same fields as before, so the existing tests are the pin.

- [ ] **Step 1: Run the pins before changing anything**

Run: `PYTHONPATH=src BGEXPLORER_TEST_MONGODB_URI=mongodb://127.0.0.1:27017/bgx_roles /home/agent/workspace/.venv/bin/python -m pytest tests/test_app.py tests/test_jobs_edits.py tests/test_sourceterm.py tests/test_app_components.py tests/test_app_hiteff.py -v`
Expected: PASS. Note the count.

- [ ] **Step 2: `blueprints.py`**

Add to the imports, after `from ..models.importexport import ...`:

```python
from ..models.roles import deferred_fields
```

Delete the constant and its comment (`# large fields that are left out of queries unless an endpoint asks for` / `# them with `loads`` / `DEFERRED_FIELDS = (...)`, `:197-200`) and the blank line after it. In `__init__` replace

```python
        self.deferred_fields = [f for f in self.DEFERRED_FIELDS
                                if f.split('__')[0] in doc_cls._fields]
```

with

```python
        # large fields that are left out of queries unless an endpoint asks
        # for them with `loads`
        self.deferred_fields = list(deferred_fields(doc_cls))
```

In the docstring of `loads`, replace "the endpoint needs the given DEFERRED_FIELDS" with "the endpoint needs the given deferred fields".

- [ ] **Step 3: `job_kinds.py`**

Change line 23 to (`CollectionViews` is used only in `_load`):

```python
from .blueprints import REFERENCED_CLASSES, subclass_named
```

and add below the `from ..versioning...` imports:

```python
from ..models.roles import deferred_fields
```

Replace in `_load`

```python
    if not whole:
        skip = [f for f in CollectionViews.DEFERRED_FIELDS
                if f.split('__')[0] in cls._fields]
        if skip:
            queryset = queryset.exclude(*skip)
```

with

```python
    if not whole and (skip := deferred_fields(cls)):
        queryset = queryset.exclude(*skip)
```

- [ ] **Step 4: `relativeto.py`**

Add `from ..models.roles import deferred_fields` after `from ..models.component import Component`, and replace

```python
            flask.g.relativeto = Component.select_version(tag).exclude(
                'attachments__data').get(original_id=ObjectId(relativeto))
```

with

```python
            flask.g.relativeto = Component.select_version(tag).exclude(
                *deferred_fields(Component)).get(
                    original_id=ObjectId(relativeto))
```

- [ ] **Step 5: `sourceterm.py`**

Change the import added in Task 2 to `from .roles import Role, deferred_fields`. Then:

`:344` `original_id__in=list(counts)).exclude('attachments__data')` becomes

```python
        original_id__in=list(counts)).exclude(*deferred_fields(Component))
```

`:622` `query = query.exclude('spectra')` becomes

```python
            query = query.exclude(*deferred_fields(HitEfficiency))
```

(The `elif spectra is not True:` branch, which excludes `spectra.<key>` for the other spectra, stays as it is.)

`:698` becomes

```python
        query = HitEfficiency.select_version(self.version).exclude(
            *deferred_fields(HitEfficiency))
```

- [ ] **Step 6: Verify no old reference is left, and run the pins**

Run: `grep -rn "DEFERRED_FIELDS\|attachments__data\|exclude('spectra')" src`
Expected: no output.

Run: the command of Step 1.
Expected: PASS with the same count.

- [ ] **Step 7: Commit**

```bash
git add src
git commit -m "Take the deferred fields of endpoints, jobs and queries from the field roles"
```

---

### Task 4: Migrate the BULKY consumers, drop `VERSION_BULKY_FIELDS`

**Files:**
- Modify: `src/bgexplorer/versioning/diff.py` (import at `:5`; `:148`, `:244`)
- Modify: `src/bgexplorer/versioning/control.py` (import near `:8`; `:381`)
- Modify: `src/bgexplorer/versioning/verdoc.py` (`:363-365`)
- Modify: `src/bgexplorer/models/component.py` (`:86`), `emissionspec.py` (`:198`), `cosmogenic.py` (`:57`)
- Modify: `docs/development.md` (`:56`)
- Test: `tests/test_roles.py`

**Interfaces:**
- Consumes: `fields_with`, `Role` from `bgexplorer.versioning.roles` (Task 1); declarations (Task 2).
- Produces: `VersionedDocument.VERSION_BULKY_FIELDS` is removed; nothing reads it.

- [ ] **Step 1: Write the behaviour tests (they pass before the change; they pin it)**

Append to `tests/test_roles.py` (imports at the top of the file):

```python
import numpy as np
from mongoengine import disconnect
from bgexplorer.models.asymmetric import AsymmetricUncertainty
from bgexplorer.models.common import units
from bgexplorer.models.fields import InlineAttachment
from bgexplorer.models.histogram import Histogram
from bgexplorer.versioning import control as vc
from bgexplorer.versioning.diff import compare_document
from bgexplorer.versioning.history import VersionEvent
from tests.dbutil import connect_test_db


class TestVersionComparison(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        connect_test_db()

    @classmethod
    def tearDownClass(cls):
        disconnect()

    def setUp(self):
        for cls in [VersionRecord, VersionEvent] + versioned_classes():
            cls.drop_collection()
        vc.create_version('main')

    def test_attachment_data_is_not_loaded_when_comparing(self):
        att = InlineAttachment(data=b'xyz', filename='f.txt',
                               mimetype='text/plain', description='d')
        att.clean()
        c = Component(name='c1').save()
        c.modify(push__attachments=att)
        vc.create_branch('b', 'main')
        other = Component.select_version('b').get(name='c1')
        other.comment = 'changed'
        other.save()
        result = compare_document(Component, c.original_id, 'main', 'b')
        self.assertIsNone(result.left.attachments[0].data)
        self.assertEqual(result.left.attachments[0].filename, 'f.txt')
        whole = Component.select_version('main').get(name='c1')
        self.assertEqual(bytes(whole.attachments[0].data), b'xyz')

    def test_spectra_are_compared(self):
        """ spectra are deferred in endpoints but part of the content """
        h = HitEfficiency(source='K40', location='c1', spectra=dict(
            s1=Histogram(AsymmetricUncertainty(np.ones(10), np.zeros(10))
                         * units('dru/mBq/keV'),
                         np.arange(11) * units.keV))).save()
        vc.create_branch('b', 'main')
        other = HitEfficiency.select_version('b').get(source='K40')
        other.location = 'c2'
        other.save()
        result = compare_document(HitEfficiency, h.original_id, 'main', 'b')
        self.assertTrue(result.left.is_loaded('spectra'))
        self.assertEqual(list(result.left.spectra), ['s1'])
        self.assertIn(['location'], [e.path for e in result.entries])
```

- [ ] **Step 2: Run them**

Run: `PYTHONPATH=src BGEXPLORER_TEST_MONGODB_URI=mongodb://127.0.0.1:27017/bgx_roles /home/agent/workspace/.venv/bin/python -m pytest tests/test_roles.py::TestVersionComparison -v`
Expected: PASS (they pin today's behaviour). If `result.entries` is not a list of objects with `.path`, read `DiffEntry` in `versioning/diff.py` and adjust the last assertion to its fields (`DiffEntry(path=['location'], kind='changed', ...)` was seen when this plan was written).

- [ ] **Step 3: Migrate**

`versioning/diff.py`: change `:5` to add the import below it:

```python
from .roles import Role, fields_with
```

`:148` becomes

```python
    skip = [f.replace('.', '__') for f in fields_with(cls, Role.BULKY)]
```

`:244` becomes

```python
        bulky = {key: 0 for key in fields_with(cls, Role.BULKY)}
```

`versioning/control.py`: add `from .roles import Role, fields_with` after the `from .diff import ...` import block, and `:381` becomes

```python
        bulky = {key: 0 for key in fields_with(cls, Role.BULKY)}
```

`versioning/verdoc.py`: delete

```python
    # Fields (dotted paths) that are too large to load when comparing or
    # merging versions
    VERSION_BULKY_FIELDS = ()
```

`models/component.py`, `emissionspec.py`, `cosmogenic.py`: delete the line `VERSION_BULKY_FIELDS = ('attachments.data',)` in each.

`docs/development.md:56`: replace "`VERSION_BULKY_FIELDS`," with "`FIELD_ROLES` (the fields of each role, see `versioning/roles.py`; the BULKY ones are too large to load when comparing and merging versions),".

In `tests/test_roles.py`, delete `test_bulky_matches_old_attribute` (the attribute is gone); the remaining BULKY pin is `test_large_fields_are_declared` plus `test_deferred_matches_old_rule`.

- [ ] **Step 4: Verify, and run the versioning tests**

Run: `grep -rn "VERSION_BULKY_FIELDS" src tests docs/development.md`
Expected: no output.

Run: `PYTHONPATH=src BGEXPLORER_TEST_MONGODB_URI=mongodb://127.0.0.1:27017/bgx_roles /home/agent/workspace/.venv/bin/python -m pytest tests/test_roles.py tests/test_merge.py tests/test_version_control.py tests/test_import_document.py tests/test_api_versions.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src docs/development.md tests/test_roles.py
git commit -m "Version comparison and merge read the BULKY role; drop VERSION_BULKY_FIELDS"
```

---

### Task 5: Migrate the DERIVED consumers

**Files:**
- Modify: `src/bgexplorer/models/importexport.py` (`:14` imports, `:18`, `:99`)
- Modify: `src/bgexplorer/application/app.py` (template globals near `:301`)
- Modify: `src/bgexplorer/application/templates/view_hitefficiency.html` (`:12`)
- Test: `tests/test_roles.py`

**Interfaces:**
- Consumes: `fields_with`, `Role` (`bgexplorer.models.roles`); `HitEfficiency.FIELD_ROLES` (Task 2).
- Produces: template global `derived_fields(document) -> list[str]` (the DERIVED field names of the document's class). `importexport.DERIVED_FIELDS` no longer exists. Plan 05's `document_json` reads `fields_with(cls, Role.DERIVED)` the same way.

- [ ] **Step 1: Write the tests**

Append to `tests/test_roles.py` (imports at the top):

```python
from bgexplorer.models.importexport import import_documents
from tests.test_app_components import AppTestCase
from tests.test_importexport import export


class TestImportRebuildsDerived(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        connect_test_db()

    @classmethod
    def tearDownClass(cls):
        disconnect()

    def setUp(self):
        for cls in (Component, EmissionSpec, HitEfficiency, SourceTerm,
                    VersionSettings, VersionRecord):
            cls.drop_collection()
        vc.create_version('main')
        self.h = HitEfficiency(source='K40', location='c1',
                               scalars=dict(v1='0.1 dru/mBq')).save()
        vc.create_version('b')

    def test_stale_derived_keys_are_rebuilt(self):
        docs = export(self.h)
        docs[0].update(scalars_keys=['stale'], spectra_keys=['stale'],
                       rois={'stale': 1})
        report = import_documents(HitEfficiency, docs, 'b')
        self.assertEqual(report.errors, [])
        got = HitEfficiency.select_version('b').get(source='K40')
        self.assertEqual(got.scalars_keys, ['v1'])
        self.assertEqual(got.spectra_keys, [])
        self.assertNotIn('stale', got.rois)

    def test_other_classes_are_untouched(self):
        c = Component(name='c1', mass='1 kg').save()
        report = import_documents(Component, export(c), 'b')
        self.assertEqual(report.errors, [])
        self.assertEqual(
            Component.select_version('b').get(name='c1').mass, c.mass)


class TestDerivedInTemplates(AppTestCase):
    def setUp(self):
        super().setUp()
        vc.create_version('main')
        self.h = HitEfficiency(source='K40', location='c1',
                               scalars=dict(v1='0.1 dru/mBq')).save()

    def test_derived_fields_global(self):
        derived = self.app.jinja_env.globals['derived_fields']
        self.assertEqual(sorted(derived(self.h)),
                         ['rois', 'scalars_keys', 'spectra_keys'])
        self.assertEqual(derived(Component(name='x')), [])

    def test_view_page_hides_derived_fields(self):
        response = self.client.get(
            self.url('hitefficiency.view', 'main', object=self.h))
        self.assertEqual(response.status_code, 200)
        html = self.html(response)
        self.assertIn('<dt class="col-4">Source</dt>', html)
        for label in ('Scalars Keys', 'Spectra Keys', 'Rois'):
            self.assertNotIn(f'<dt class="col-4">{label}</dt>', html)
```

`export(*docs)` is the helper of `tests/test_importexport.py` and returns the list of JSON documents to import.

- [ ] **Step 2: Run the tests**

Run: `PYTHONPATH=src BGEXPLORER_TEST_MONGODB_URI=mongodb://127.0.0.1:27017/bgx_roles /home/agent/workspace/.venv/bin/python -m pytest tests/test_roles.py::TestImportRebuildsDerived tests/test_roles.py::TestDerivedInTemplates -v`
Expected: `test_stale_derived_keys_are_rebuilt`, `test_other_classes_are_untouched`, `test_view_page_hides_derived_fields` PASS (they pin today's behaviour); `test_derived_fields_global` FAILS with `KeyError: 'derived_fields'`.

- [ ] **Step 3: `importexport.py`**

Add `from .roles import Role, fields_with` with the other relative imports. Delete

```python
DERIVED_FIELDS = ('scalars_keys', 'spectra_keys', 'rois', 'cache_token',
                  'calc_token')
```

(with the comment above it if it only describes that tuple) and in `import_documents` replace

```python
        for key in DERIVED_FIELDS:
            son.pop(key, None)
```

with

```python
        for key in fields_with(get_document(cls_name), Role.DERIVED):
            son.pop(key, None)
```

`cls_name` is set a few lines above and is checked to be a subclass of `doc_cls`, so `get_document(cls_name)` (already imported) finds it.

- [ ] **Step 4: The template and its global**

In `application/app.py` add the import `from ..models.roles import Role, fields_with` and, directly below `has_diff_page`:

```python
    @app.template_global()
    def derived_fields(document) -> list:
        return list(fields_with(type(document), Role.DERIVED))
```

In `templates/view_hitefficiency.html:12` replace the `reject` with

```jinja
{{ utils.print_document(g.object, g.object._fields_ordered | reject('in', ['scalars', 'spectra', 'extra_metadata'] + derived_fields(g.object))) }}
```

(`scalars`, `spectra` and `extra_metadata` are shown elsewhere on the page; the three derived fields now come from the model.)

- [ ] **Step 5: Run the tests and the neighbours**

Run: `PYTHONPATH=src BGEXPLORER_TEST_MONGODB_URI=mongodb://127.0.0.1:27017/bgx_roles /home/agent/workspace/.venv/bin/python -m pytest tests/test_roles.py tests/test_importexport.py tests/test_app_hiteff.py -v`
Expected: PASS.

- [ ] **Step 6: Commit**

```bash
git add src tests/test_roles.py
git commit -m "Import and the hit efficiency page read the DERIVED role"
```

---

### Task 6: Migrate the HIDDEN consumer

**Files:**
- Modify: `src/bgexplorer/application/api.py` (`:18` import, `:40-41`)
- Test: `tests/test_roles.py`

**Interfaces:**
- Consumes: `hidden_keys` (Task 1), `VersionRecord.FIELD_ROLES` (Task 2).
- Produces: `api.HIDDEN_FIELDS` stays a module constant, now `hidden_keys(VersionRecord)` = `('_id', '_cls', 'cache_token')`. `api.py` imports `Role` from `.auth` (user roles); do not import the field `Role` there.

- [ ] **Step 1: Write the tests**

Append to `tests/test_roles.py`:

```python
from bgexplorer.application.api import HIDDEN_FIELDS, jsonable


class TestHiddenKeys(unittest.TestCase):
    def test_hidden_set(self):
        self.assertEqual(set(HIDDEN_FIELDS), {'_id', '_cls', 'cache_token'})

    def test_nested_keys_are_dropped(self):
        data = {'_id': 1, 'a': [{'_cls': 'X', 'cache_token': 't', 'keep': 1,
                                 'b': {'_id': 2, 'v': 3}}]}
        self.assertEqual(jsonable(data), {'a': [{'keep': 1, 'b': {'v': 3}}]})
```

- [ ] **Step 2: Run to verify `test_hidden_set` fails**

Run: `PYTHONPATH=src BGEXPLORER_TEST_MONGODB_URI=mongodb://127.0.0.1:27017/bgx_roles /home/agent/workspace/.venv/bin/python -m pytest tests/test_roles.py::TestHiddenKeys -v`
Expected: `test_hidden_set` FAILS (`calc_token` is still in the set), `test_nested_keys_are_dropped` passes.

- [ ] **Step 3: Migrate**

In `api.py` add after the `from ..versioning.record import ...` line:

```python
from ..models.roles import hidden_keys
```

Replace

```python
# fields that are never returned
HIDDEN_FIELDS = ('_id', '_cls', 'cache_token', 'calc_token')
```

with

```python
# the keys that are never returned, at any depth
HIDDEN_FIELDS = hidden_keys(VersionRecord)
```

- [ ] **Step 4: Run the tests and the API tests**

Run: `PYTHONPATH=src BGEXPLORER_TEST_MONGODB_URI=mongodb://127.0.0.1:27017/bgx_roles /home/agent/workspace/.venv/bin/python -m pytest tests/test_roles.py tests/test_api_versions.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/bgexplorer/application/api.py tests/test_roles.py
git commit -m "The API's hidden keys come from the HIDDEN role"
```

---

### Task 7: Migrate OVERVIEW and LISTED, and run the whole suite

**Files:**
- Modify: `src/bgexplorer/application/blueprints.py` (`OVERVIEW_FIELDS` at `:202-210`, `overview_queryset` at `:326`; imports)
- Modify: `src/bgexplorer/models/sourceterm.py` (`_LISTED_FIELDS` at `:267-270`, use at `:280`)
- Test: `tests/test_roles.py`

**Interfaces:**
- Consumes: `fields_with`, `Role` (Tasks 1, 2).
- Produces: `CollectionViews.OVERVIEW_FIELDS` and `sourceterm._LISTED_FIELDS` no longer exist.

- [ ] **Step 1: Write the template pin**

Append to `tests/test_roles.py` (imports `re` and `os` at the top of the file):

```python
import re

TEMPLATES = os.path.join(os.path.dirname(bgexplorer.__file__),
                         'application', 'templates')


class TestOverview(unittest.TestCase):
    def test_overview_template_reads_only_loaded_fields(self):
        """ a field the overview loads `.only()` without is reloaded for
        every row, whole, when the template reads it """
        with open(os.path.join(TEMPLATES, 'overview_rows.html')) as handle:
            text = handle.read()
        start = text.index('{%- macro component(data) -%}')
        macro = text[start:text.index('{%- endmacro -%}', start)]
        used = set(re.findall(r"(?<![\w'\"])component\.(\w+)", macro))
        self.assertTrue({'name', 'purchaseinfo', 'mass'} <= used, used)
        loaded = set(fields_with(Component, Role.OVERVIEW)) | {'id'}
        self.assertEqual(used - loaded, set())
```

- [ ] **Step 2: Run it**

Run: `PYTHONPATH=src BGEXPLORER_TEST_MONGODB_URI=mongodb://127.0.0.1:27017/bgx_roles /home/agent/workspace/.venv/bin/python -m pytest tests/test_roles.py::TestOverview -v`
Expected: PASS (it pins the current template against the declared list). To see that it bites, temporarily add `{{ component.comment }}` inside the component macro: it must FAIL naming `comment`; remove the line again.

- [ ] **Step 3: Migrate `blueprints.py`**

Change the import added in Task 3 to

```python
from ..models.roles import Role as FieldRole, deferred_fields, fields_with
```

Delete `OVERVIEW_FIELDS` and the comment above it (`:202-210`). In `overview_queryset` replace

```python
            fields = self.OVERVIEW_FIELDS.get(self.clsname)
            if fields:
                data = data.only(*fields)
```

with

```python
            if fields := fields_with(self.doc_cls, FieldRole.OVERVIEW):
                data = data.only(*fields)
```

(It is imported as `FieldRole` because this module also imports the user `Role` from `.auth`.)

- [ ] **Step 4: Migrate `sourceterm.py`**

Delete the `_LISTED_FIELDS` tuple (`:267-270`). In `listed_sourceterms` replace `terms = list(query.only(*_LISTED_FIELDS))` with

```python
    terms = list(query.only(*fields_with(SourceTerm, Role.LISTED)))
```

and change the import of Task 3 to `from .roles import Role, deferred_fields, fields_with`.

- [ ] **Step 5: Verify no old reference is left**

Run: `grep -rn "OVERVIEW_FIELDS\|_LISTED_FIELDS\|DERIVED_FIELDS\|DEFERRED_FIELDS\|VERSION_BULKY_FIELDS" src tests docs/development.md`
Expected: no output. (`HIDDEN_FIELDS` in `api.py` stays; it is now derived.)

- [ ] **Step 6: Run the whole suite once**

Run: `PYTHONPATH=src BGEXPLORER_TEST_MONGODB_URI=mongodb://127.0.0.1:27017/bgx_roles /home/agent/workspace/.venv/bin/python -m pytest tests -x -q`
Expected: PASS, about 14 minutes. Nothing else may use that database meanwhile.

- [ ] **Step 7: Commit**

```bash
git add src tests/test_roles.py
git commit -m "Overview and sourceterm listings read the OVERVIEW and LISTED roles"
```

---

## Self-Review

**Spec coverage.** Review item 4 names four lists (`api.py HIDDEN_FIELDS`, `importexport.py DERIVED_FIELDS`, `blueprints.py OVERVIEW_FIELDS/DEFERRED_FIELDS`, `sourceterm.py _LISTED_FIELDS`): Tasks 6, 5, 3 + 7, 7. The three more of the same kind found while inventorying (`VERSION_BULKY_FIELDS` x4, the hit efficiency template's reject list, the hard-coded `.exclude(...)` calls in `relativeto.py` and `sourceterm.py`): Tasks 4, 5, 3. Everything checked and left alone is listed with the reason. The overview contract's `Role`, `fields_with`, `deferred_fields` exist at `bgexplorer.models.roles`, with the four noted deviations.

**Placeholder scan.** No TBD or "similar to". Every code step shows its code; line numbers refer to the tree at `a4d2ebe` and each edit also names the text to find, since earlier tasks shift lines.

**Type and name consistency.** `Role` members are the same in Tasks 1, 2 and the oracles; `fields_with` returns tuples and `deferred_fields` returns a tuple of `__` names, which Task 3 passes to `exclude(*...)` and wraps in `list()` for `CollectionViews.deferred_fields`; `hidden_keys(*classes)` returns a tuple like `HIDDEN_FIELDS` was; `derived_fields` (template global) returns a list because the template concatenates it with a list; `FieldRole` alias only in `blueprints.py`, where `Role` is already the user role. Declaration order in `HitEfficiency` DERIVED equals the frozen oracle order, so the tuple comparison holds.

**Review Focus.** 1 `test_subclasses_inherit`; 2 `test_large_fields_are_declared`; 3 `test_declared_names_exist`; 4 `test_stale_derived_keys_are_rebuilt`; 5 `test_overview_template_reads_only_loaded_fields`. All in `tests/test_roles.py`, Tasks 2, 5 and 7.

**Known limits.** `test_large_fields_are_declared` knows only the field names `attachments` and `spectra`; a new large field with another name must be declared by hand. `test_overview_template_reads_only_loaded_fields` covers the component macro only, because `OVERVIEW` is declared only for `Component` (the other classes' overview rows load everything today).
