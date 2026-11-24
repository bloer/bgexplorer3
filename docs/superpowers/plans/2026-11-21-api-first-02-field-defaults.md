# Explicit default queries, derived fields and spectra digest — Plan 02 of 06

> **For agentic workers:** REQUIRED SUB-SKILL: use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task by task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make the "heavy" fields (attachment data, HitEfficiency spectra) invisible to every query that does not ask for them, using one plain, explicit `queryset_manager` at each place a heavy field is declared; mark the fields that are recomputed rather than stored/imported with a `derived=True` keyword; and add a stored `spectra_digest` so versions can be compared without loading spectra.

**Architecture:**

- **Derived fields.** `derived=True` is a keyword on the field constructor (MongoEngine passes unknown keywords through to `BaseField`, so no field subclass is needed). `derived_fields(cls)` in `versioning/verdoc.py` returns the names. It replaces `importexport.DERIVED_FIELDS` and feeds the one template that hides derived fields. The marked fields are `HitEfficiency.scalars_keys`, `spectra_keys`, `rois` (and, from Task 4, `spectra_digest`) and `Component.hierarchy_level` (recomputed by `Assembly.clean()`, always 1 for a plain component; an imported value is dropped and rebuilt, and plan 05 makes it read-only in the API).
- **Default queries.** There is no registry, no `Role` enum and no `roles.py`. `HitEfficiency` declares its own `objects` manager excluding `spectra`. A plain mixin class `HasAttachments` (in `models/fields.py`, below `AttachmentsField`) declares `attachments` and an `objects` manager excluding `attachments__data`; `Component`, `ActivatedMaterial` and `EmissionSpec` list it before `VersionedDocument` in their bases (the subclasses `Assembly`, `CosmogenicActivation`, `Assay` and `RadonExposure` inherit it). Opt-in is `.all_fields()` at the call site (or `doc.reload()`); there is no wrapper.
- **One spectrum at a time (`with_spectra`).** `.fields(spectra__s1=1)` alone cannot be used: on a `HitEfficiency` it is inclusion-only, so it loads that spectrum and *nothing else* (verified; `source`, `scalars` and `rois` come back unloaded). The working form is `.all_fields().only(<every declared field but spectra>, 'spectra.s1')`, which loads everything plus just that spectrum (verified, also against the default `exclude('spectra')`). It is wrapped once, as `with_spectra(queryset, names)` in `models/hiteff.py`, because three readers need it and the spectrum-name edge cases below must be handled in one place. This is the single deliberate exception to "no wrapper helpers". The audit (Inventory) found three paths that read only some spectra: `load_hiteffs(spectra='name')` (the per-spectrum budget plot), `_check_rois` and `store_rois` (an ROI reads exactly one spectrum, `link_spectrum`, but both used to load every spectrum of every hit efficiency of the version). Every *write* path (add, rename, delete and import of a spectrum) stays on `.all_fields()` on purpose: `clean()` rebuilds `spectra_keys`, `spectra_digest` and every ROI from a fully loaded map and skips all three on a partial document, and assigning a whole `spectra` map to a partial document would drop the spectra that were not loaded (verified). Two edge cases: a name containing `.` or `__`, starting with `$`, or empty cannot be written as a projection path (verified: MongoEngine silently loads *nothing*; the old `exclude(f'spectra.{key}')` had the same latent bug) so `with_spectra` falls back to loading all spectra for such a name; and `only()` does not load *undeclared* attributes, and `HitEfficiency` is a dynamic document, so `with_spectra` documents must not be used to read dynamic attributes (none of the three readers does).
- **Spectra digest.** `HitEfficiency.spectra_digest` is a derived `MapField(StringField())` of `name -> "<units> <binsunit> <sha1>"`, computed in `clean()` while spectra are loaded. Version comparison and merge read the default projection, which now includes the digest and not the spectra, so a changed spectrum shows up as a changed digest entry. Why a map keyed by name and not the flat list of hashes in the brief:
  - the diff is per name (`spectra_digest.s1` changed, `spectra_digest.s2` added) with no extra code, because `diff.py` already walks dicts;
  - nothing has to be sorted or kept aligned with `spectra_keys`: a list would have to be ordered by name, and an insertion in the middle would show as many changed entries;
  - the units and the bin unit are in the string, so a unit change is visible in the diff as such and not as an unexplained hash change.

  Known limit: `diff._is_leaf` treats any dict with a `units` or `str` key as one quantity, so a spectrum literally *named* `units` or `str` makes the whole digest compare as a single value (still a correct "changed", just not per name). A test pins this (Task 4).
- **Schema.** The new stored field is the first real data migration (`SCHEMA_VERSION` 1 → 2, registered with plan 01's `@migration` decorator). Archive import raw-inserts, so a new `rebuild_spectra_digests` runs first in `after_import`.

**Tech Stack:** Flask 3, MongoEngine 0.29.3, PyMongo, pytest, Jinja2.

**Spec:** `docs/superpowers/notes/2026-11-19-prebeta-review.md` (sections 3.1 and 4) and the decisions recorded in `2026-11-21-api-first-00-overview.md`. Plan 01 provides `bgexplorer/models/schema.py` (`SCHEMA_VERSION`, `@migration`); plan 02 is the first user of it. Plans run strictly 1 → 6 (D6); this plan assumes plan 01 is merged.

**How this plan was checked.** The final state of Tasks 1–5 (all source edits and all test code below) was applied to a scratch copy of the tree and run against a scratch database `bgx_p2` (dropped afterwards): the test file assembled mechanically from the code blocks of this plan passes (45 tests; pyflakes clean), and the whole existing suite was run once (885 tests, ~12 min) to find the tests that need `.all_fields()` (Task 3 Step 7: 17 real failures, listed there). After applying those fixes only the affected files were re-run (97 passed); the *entire* suite was not re-run after the fixes (unverified, Task 3 Step 8 does it). Plan 01's real `schema.py` is not in that tree; a stand-in with `SCHEMA_VERSION`, a `migration` decorator and the migration function was used, so the registry, the command and `create_app` behaviour are **unverified** (listed in Known limits). Each task's *intermediate* state was not run on its own: "fails before / passes after" statements for Tasks 1–2 follow from reading the code.

**Added after that run (not part of it; unverified as a whole).** `Component.hierarchy_level` as a derived field; `with_spectra` and its use in `load_hiteffs`, `_check_rois` and `store_rois`; `HitEfficiency._check_spectrum_loaded` and the rewritten ROI/termcalc guards (with their tests, `TestWithSpectra`, `TestRoiLoads`, the extra `TestRoiGuards` cases and the hierarchy tests). What *was* verified by experiment against the real `HitEfficiency`/`HistogramField` and a default `exclude('spectra')`: the projection forms in the "One spectrum at a time" note, the partial-save behaviour, `is_loaded`, the unsafe-name behaviour and that `only()` skips dynamic attributes. The first execution of Tasks 1–2 and 5 must run the new tests and fix them if a detail (a fixture name, a constructor argument) is off.

---

## Global Constraints

Everything in the repo's `CLAUDE.md` and the overview applies. In particular:

- **Run tests** from the worktree root, one pytest at a time (they share one MongoDB), with a scratch database:
  `PYTHONPATH=src BGEXPLORER_TEST_MONGODB_URI=mongodb://127.0.0.1:27017/bgx_p2 /home/agent/workspace/.venv/bin/python -m pytest <path> -v`
  The full suite takes about 14 minutes. Never point tests at a database with real data; drop the scratch database afterwards.
- **Branch:** `git switch -c api-first-02-field-defaults develop` (plan 01's branch must be merged into `develop` first). One commit per task, never push.
- **Behaviour neutral until Task 3.** Tasks 1 and 2 must leave the suite green with no change to what any page or endpoint shows. Task 3 is the flip; Task 3's own suite run is the proof.
- **No new dependencies.** No Role/registry/helper layers: if a call site needs a heavy field it writes `.all_fields()`; if it does not, it writes nothing. The one exception is `with_spectra` (see "One spectrum at a time" above), for the loads that need only some spectra.
- A line only changes if the plan says so. Reviewed-and-left-alone sites are listed in the Inventory.
- **Test file.** Everything lives in the new `tests/test_field_defaults.py`. The code blocks of Tasks 1–5 are appended to it in order; each task lists the imports it adds (put them at the top). The fixtures follow the existing tests: a plain `unittest.TestCase` with `connect_test_db()` and a `setUp` that drops the versioned collections and calls `vc.create_version('main')` (as `tests/test_import_document.py`), and `AppTestCase` from `tests/test_app_components.py` (app, client, `url()`, `html()` and the per-test database reset) for page tests.

## Review Focus (what to check first when reading the diff)

1. **Dereferenced references become partial documents.** `Component.specs`/`spec_entries[i].spec`, `ActivatedMaterial` references and `HitEfficiency` references dereference through `ref_cls.objects`, so under the new default they come back with attachments/spectra not loaded. Every consumer of a dereferenced document that reads a heavy field must reload or the result is silently empty. Known consumers are fixed in Tasks 2, 3, 5; the Inventory lists what was audited.
2. **`clone()` on a partial document raises.** `VersionedDocument.clone()` refuses a document with `_query_fields` set (`ValueError: Can't clone a partly loaded document`, verified). So every caller of `clone()` needs `.all_fields()` or `reload()`: `bulk_clone` (`.all_fields()`), the `clone_document` job (`whole=True`), `Component.clone` and `make_specific` (reload the owned/shared spec). The tests in Task 3 pin each.
3. **Silent empty results.** A partial document that is asked for its spectra returns empty, not an error. Two readers (`SpectrumROI.evaluate` and the termcalc spectrum code, both modes) get explicit raises (Tasks 2, 5). The check for one named spectrum is `spectra_keys`-based, so a spectrum that does not exist is still just "no value", not an error.
4. **Managers do not chain.** `HasAttachments.objects` is *replaced*, not combined, by any `objects` defined on a class that also uses the mixin. The mixin's docstring says so; the expected-exclusions table test (Task 3) catches the day someone adds a second default exclude and forgets this.
5. **Missing digest shows as a difference.** A version created before the migration, or raw-inserted by archive import, has no digest. Compared with a document that has one it reports every spectrum as `added`. The migration and `rebuild_spectra_digests` close this; a test pins the behaviour.
6. **Archive import bypasses `clean()`.** Hence `rebuild_spectra_digests`. (`import_documents`, the single-document JSON import, does go through validation and recomputes derived fields; both are tested.)
7. **Partial saves keep the excluded data.** Verified; Task 3 pins it with a test because everything else depends on it.
8. **`.only()` under a default exclude** silently does not load the excluded field. Use `.all_fields().only(...)`. `fields_query` (plan 05) must do so.
9. **`is_loaded()` is False for "left out, entirely or in part"**: a `with_spectra` load reports `is_loaded('spectra') == False` although the requested spectra are there. Code that needs "all of them" must use `_check_spectra_loaded()`; code that needs one uses `_check_spectrum_loaded(name)`, which looks at the map and `spectra_keys`, not at `is_loaded`.
10. **Migration idempotency.** `add_spectra_digest` can be run twice, or after a partial run.
11. **Spectrum names that are not projection-safe.** A name with `.` or `__`, a leading `$`, or an empty name is accepted and stored today (no validation). Projecting on it silently loads nothing. `with_spectra` falls back to all spectra for such names; a test pins that the spectrum is still found. (Rejecting such names on create is a separate, post-beta decision.)
12. **`remove_spectrum` of a spectrum an ROI links to.** The ROI guard must not raise there (`spectra_keys` still lists the removed name while `clean()` runs); it is tested in Task 5.

## Contract notes (for the overview and plans 03–06)

- **No `models/roles.py`, no `Role`, `fields_with`, `hidden_keys`, `deferred_fields`, `FIELD_ROLES`, `STORAGE_KEYS`, no `bulky=`.** Any plan text using those must say `derived_fields(cls)`, `HasAttachments`, or "the class's default queryset".
- `bgexplorer.versioning.verdoc.derived_fields(cls) -> tuple[str, ...]`. For `HitEfficiency`: `scalars_keys`, `spectra_keys`, `rois`, `spectra_digest`. For `Component` and its subclass `Assembly`: `hierarchy_level`. Nothing else is derived (`mass` and the other sums of an `Assembly` are recomputed too, but stay writable for now; see Known limits).
- `bgexplorer.models.fields.HasAttachments`: plain class; `attachments` field plus `objects` manager excluding `attachments__data`. Because it is listed first, `attachments` is the *first* entry in `_fields_ordered` of the classes that use it (visual order in views and forms may shift; see Known limits).
- **Default excludes (verified by a test over every versioned class):** `attachments.data` for Component, Assembly, EmissionSpec, RadonExposure, Assay, CosmogenicActivation, ActivatedMaterial; `spectra` for HitEfficiency; nothing for VersionSettings and SourceTerm.
- **Opt-in to heavy fields is `queryset.all_fields()`** (or `doc.reload()` for a document already in hand; `reload()` with no arguments loads everything). `documents.load_document(cls, version, objid, whole=False)` from plan 03 is unchanged; `whole=True` calls `.all_fields()`.
- **`aggregate` ignores the default excludes** (verified), so `get_attachment`-style aggregate pipelines keep working; `cls.objects(...).as_pymongo()` honours them (`.all_fields().as_pymongo()` includes everything).
- **Removed:** `CollectionViews.DEFERRED_FIELDS`, `deferred_fields`, `OVERVIEW_FIELDS`, `loads()`, `_endpoint_fields`; `VERSION_BULKY_FIELDS` (everywhere); `importexport.DERIVED_FIELDS`; `InlineAttachment.thumbnail` and the stored thumbnails (plan 05's text about thumbnails in the document JSON must be dropped; the image endpoint serves the attachment itself).
- **Added stored field:** `HitEfficiency.spectra_digest` (`MapField(StringField())`), derived. `SCHEMA_VERSION` becomes 2.
- `api.HIDDEN_FIELDS` stays as an explicit refusal list in `api.py`; it is not computed.
- `fields_query(qs, fields)` (plan 05) switches from `.only(...)` to `.all_fields().only(...)`; this plan makes that necessary.
- `SpectrumROI.evaluate` raises `ValueError` (via `hiteff._check_spectrum_loaded(self.link_spectrum)`) if its spectrum exists but was not loaded, instead of returning `None`. A spectrum that does not exist still gives `None`.
- `bgexplorer.models.hiteff.with_spectra(queryset, names=None)`: `queryset` loading every field and only the spectra in `names` (`None` = all, which is `.all_fields()`; `[]` = none). `HitEfficiency._check_spectrum_loaded(name)` and `_check_spectra_loaded()` are the guards. API handlers that need one spectrum of one document use `with_spectra(HitEfficiency.select_version(v)(original_id=oid), [name])`.
- **Endpoints added: none.**

## Deliberate differences from the brief

- **Task order.** The brief lists the mixin and manager first; here the behaviour-neutral reader fixes (`.all_fields()` at readers that must see heavy data) come *before* the default flip, so every commit is green.
- **`spectra_digest` is a `MapField(StringField())`** of `"<units> <binsunit> <sha1>"` keyed by spectrum name, not a flat list of hashes; see the rationale under Architecture.
- **`hierarchy_level` is derived** (decided in review). It stays a stored field (queried and sorted on), but an imported value is dropped, and the API treats it as read-only. For a plain `Component` that means an import always yields 1.
- **Stray `cache_token`/`calc_token`** in imported HitEfficiency JSON (the old `DERIVED_FIELDS` listed them but no class has them) become ordinary dynamic attributes, because `HitEfficiency` is a dynamic document. Nothing writes them any more. Unverified against real archives; check on first import of an old archive.

## Inventory (audited call sites)

Verified by reading the code at the commit this plan is written against. Paths are relative to `src/bgexplorer/`.

| Site | Today | After |
|---|---|---|
| `application/blueprints.py` `DEFERRED_FIELDS` (l.200), `OVERVIEW_FIELDS` (l.204), `deferred_fields` (l.216), `_endpoint_fields`, `loads()` (l.226) and its uses (l.351, 522, 904, 921, 941, 954) | per-endpoint deferral | deleted; `queryset` is `select_version(...)` |
| `blueprints.py` `overview_queryset` (l.326) | `OVERVIEW_FIELDS` | local `.only('name','hierarchy_level','description','material','mass','confidence_rating','purchaseinfo','modified','original_id','version_tags')` for component |
| `blueprints.py` `get_json` and the spectra endpoints (`spectra_json`, `import_spectrum`, `rename_spectrum`, `delete_spectrum`) | rely on `loads` | `flask.g.object.reload()` (after `check_writable` where present) |
| `blueprints.py` `bulk_clone` (l.522-529) | `self.queryset.get_or_404` | `self.queryset.all_fields().get_or_404` |
| `blueprints.py` `clone` (l.500) | submits the `clone_document` job | unchanged: the job loads with `whole=True` |
| `application/job_kinds.py` `_load` (l.76-81) | `CollectionViews.DEFERRED_FIELDS` | `select_version(version)`, `.all_fields()` if `whole` |
| `application/relativeto.py:33`, `models/sourceterm.py:344`, `:698` (`HitEffIndex.load`) | explicit `.exclude('spectra')` / `attachments__data` | nothing (the default does it) |
| `models/sourceterm.py` `load_hiteffs` (l.622) | `spectra` tri-state; a name is loaded by a `distinct('spectra_keys')` query plus an exclude of every other spectrum; `False` excludes `spectra` | `with_spectra(query, None)` for `True`, `with_spectra(query, [name])` for a name (no `distinct` query any more); `False` keeps `.exclude('spectra')` |
| `models/sourceterm.py` `check_version_units` | reads every spectrum through the default | `.all_fields()` (needs all of them) |
| `models/hiteff.py` `_check_rois` | loads every spectrum of every matching hit efficiency, to read the ROIs' spectra | `with_spectra(..., {roi.link_spectrum ...})` |
| `models/hiteff.py` `store_rois` | same, for every hit efficiency of the version | `with_spectra(..., {roi.link_spectrum ...})` |
| `models/hiteff.py` `add_spectrum`, `rename_spectrum`, `remove_spectrum`, `blueprints.py` spectrum import/rename/delete, the spectrum jobs, `spectra_json` | load every spectrum (`loads('spectra')`) | `.all_fields()` / `reload()`, deliberately **not** partial: `clean()` rebuilds `spectra_keys`, `spectra_digest` and the ROIs from the whole map and skips them on a partial document, and assigning `spectra` on a partial document drops the rest (verified). Plan 04's rename/delete jobs do not load in the request, only in the job. |
| `models/termcalc.py` `_scaled_spectra`, `_block` (`spectra is True`) | silently empty on partial | `hiteff._check_spectra_loaded()` |
| `models/termcalc.py` `_block` (`spectra` a name) | silently empty if the spectrum was not loaded | `hiteff._check_spectrum_loaded(name)` |
| `models/component.py` `Component.clone` (l.242), `make_specific` (l.218) | assume a dereferenced spec has attachments | `if not spec.is_loaded('attachments'): spec.reload()` |
| `versioning/diff.py` l.148/244, `versioning/control.py` l.381 | raw `coll.find(..., bulky)` | `cls.objects(id__in=ids).as_pymongo()`; `compare_document` uses the plain `select_version(...)` |
| `versioning/verdoc.py:365`, `models/component.py:86`, `emissionspec.py:198`, `cosmogenic.py:57`, `docs/development.md:56` | `VERSION_BULKY_FIELDS` | deleted |
| `models/importexport.py:18, 99` | `DERIVED_FIELDS` | `derived_fields(cls)` |
| `models/fields.py:35, 42` | `InlineAttachment.thumbnail` (never generated) | deleted |
| `VERSION_DERIVED`, `VERSION_LABEL_FIELDS`, `IDENTITY_FIELDS` (`verdoc.py`), `versioning/archive.py COPY_FIELDS`, `diff.py IGNORED_FIELDS`, `emissionspec.py OVERRIDE_FIELDS`, `budget/terms.py _exclude_large`, `forms.py field_kind` | | reviewed, left alone |
| `spectra_keys`/`scalars_keys` index queries (`budget/spectra.py`, `budget/terms.py`, `hiteff.py`) | | reviewed, left alone (stored, indexed lists) |
| `aggregate` pipelines | | unaffected: `aggregate` ignores the queryset's loaded fields (verified) |

## File Structure

| File | Change |
|---|---|
| `src/bgexplorer/versioning/verdoc.py` | add `derived_fields`; delete `VERSION_BULKY_FIELDS` |
| `src/bgexplorer/models/fields.py` | add `HasAttachments`; remove `InlineAttachment.thumbnail` |
| `src/bgexplorer/models/hiteff.py` | `derived=True`; `objects` manager; `with_spectra`, `_check_spectrum_loaded`; `spectra_digest`, `spectrum_digest`, `digests_from_son`; `clean()`; `_check_rois`, `store_rois` |
| `src/bgexplorer/models/component.py`, `emissionspec.py`, `cosmogenic.py` | `hierarchy_level` `derived=True`; mixin bases; drop `attachments =` and `VERSION_BULKY_FIELDS`; clone fixes |
| `src/bgexplorer/models/settings.py` | `SpectrumROI.evaluate` guard |
| `src/bgexplorer/models/termcalc.py` | guards (both modes) |
| `src/bgexplorer/models/sourceterm.py` | `load_hiteffs`, `check_version_units`, redundant excludes |
| `src/bgexplorer/models/schema.py` | `SCHEMA_VERSION = 2`, `add_spectra_digest` |
| `src/bgexplorer/models/signals.py` | `rebuild_spectra_digests`; `after_import` |
| `src/bgexplorer/models/importexport.py`, `versioning/diff.py`, `versioning/control.py` | derived list; raw sites |
| `src/bgexplorer/application/blueprints.py`, `relativeto.py`, `job_kinds.py`, `app.py`, `templates/view_hitefficiency.html` | per inventory; template global; derived hiding |
| `tests/test_field_defaults.py` | new (all test code below) |
| `tests/test_app.py` | `test4_deferred_fields` rewritten |
| `tests/test_app_emissionspec.py`, `test_app_hiteff.py`, `test_budget.py`, `test_component.py`, `test_hiteff.py`, `test_importexport.py`, `test_owned_specs.py`, `test_versionfile.py` | `.all_fields()` where they read heavy data or clone (Task 3 Step 7) |
| `docs/development.md` | document the conventions |

---

## Task 1: `derived=` keyword, `derived_fields` helper, migrate the old users

Behaviour neutral. **Files:** `versioning/verdoc.py`, `models/hiteff.py`, `models/component.py`, `models/importexport.py`, `application/app.py`, `application/templates/view_hitefficiency.html`, `tests/test_field_defaults.py`.

- [ ] **Step 1: Write the tests.** Create `tests/test_field_defaults.py`. There is no existing test of the derived-field import or of the template hiding, so these are new. The import test uses `import_documents(doc_cls, docs, version)` (`models/importexport.py`), which validates and runs `clean()`, so stale derived values in the JSON must come out recomputed.

```python test:imports
""" Derived fields, default exclusions of large fields and the spectra digest
"""
import unittest
import numpy as np
from mongoengine import disconnect
from bgexplorer.models.asymmetric import AsymmetricUncertainty
from bgexplorer.models.common import units
from bgexplorer.models.component import Assembly, Component
from bgexplorer.models.hiteff import HitEfficiency
from bgexplorer.models.histogram import Histogram
from bgexplorer.models.importexport import import_documents
from bgexplorer.versioning import control as vc
from bgexplorer.versioning.history import VersionEvent
from bgexplorer.versioning.record import VersionRecord
from bgexplorer.versioning.verdoc import derived_fields, versioned_classes
from tests.dbutil import connect_test_db
from tests.test_app_components import AppTestCase
```

```python test:append
def make_hist(offset=0., unit='dru/mBq/keV', edges=10):
    """ A spectrum of `edges` bins that differ by `offset` """
    return Histogram(
        AsymmetricUncertainty(np.ones(edges) + offset, np.zeros(edges))
        * units(unit), np.arange(edges + 1) * units.keV)


def make_hiteff(**kwargs):
    kwargs.setdefault('source', 'K40')
    kwargs.setdefault('location', 'c1')
    kwargs.setdefault('spectra', dict(s1=make_hist()))
    return HitEfficiency(**kwargs).save()


def raw(doc):
    """ What is stored for `doc`, whatever the default fields """
    return type(doc)._get_collection().find_one({'_id': doc.id})


class DbTestCase(unittest.TestCase):
    """ A database with a version 'main' and nothing else """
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


class TestDerivedFields(DbTestCase):
    def test_hitefficiency(self):
        self.assertEqual(sorted(derived_fields(HitEfficiency)),
                         ['rois', 'scalars_keys', 'spectra_keys'])

    def test_hierarchy_level(self):
        self.assertEqual(derived_fields(Component), ('hierarchy_level',))
        self.assertEqual(derived_fields(Assembly), ('hierarchy_level',))

    def test_not_derived(self):
        self.assertNotIn('spectra', derived_fields(HitEfficiency))
        self.assertNotIn('mass', derived_fields(Component))

    def test_rebuilt_on_save(self):
        h = make_hiteff(scalars=dict(v1='1 dru/mBq'))
        stored = raw(h)
        self.assertEqual(stored['scalars_keys'], ['v1'])
        self.assertEqual(stored['spectra_keys'], ['s1'])


class TestImportRebuildsDerived(DbTestCase):
    def test_import_documents(self):
        h = make_hiteff(scalars=dict(v1='1 dru/mBq'))
        son = raw(h)
        son.update(scalars_keys=['stale'], spectra_keys=['stale'],
                   rois={'stale': {'units': 'dru/mBq', 'str': '1 dru/mBq'}})
        vc.create_version('b', 'main')
        report = import_documents(HitEfficiency, [son], 'b')
        self.assertEqual(report.errors, [])
        self.assertEqual(len(report.created), 1)
        stored = raw(report.created[0])
        self.assertEqual(stored['scalars_keys'], ['v1'])
        self.assertEqual(stored['spectra_keys'], ['s1'])
        self.assertEqual(stored['rois'], {})


class TestImportRebuildsHierarchyLevel(DbTestCase):
    def test_a_stale_level_is_dropped(self):
        vc.create_version('b')
        for cls, name in ((Component, 'c'), (Assembly, 'a')):
            with self.subTest(cls=cls.__name__):
                son = raw(cls(name=name).save())
                son['hierarchy_level'] = 7
                report = import_documents(cls, [son], 'b')
                self.assertEqual(report.errors, [])
                self.assertEqual(
                    raw(report.created[0])['hierarchy_level'], 1)


class TestDerivedInTemplates(AppTestCase):
    def setUp(self):
        super().setUp()
        vc.create_version('main')
        self.h = make_hiteff(scalars=dict(v1='1 dru/mBq'))

    def test_view_hides_derived(self):
        url = self.url('hitefficiency.view', 'main', object=self.h)
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        html = self.html(response).lower()
        for name in derived_fields(HitEfficiency):
            with self.subTest(field=name):
                self.assertNotRegex(html, name.replace('_', '[ _]'))
        # the real content is still there
        self.assertIn('v1', html)
        self.assertIn('s1', html)
```

Run `tests/test_field_defaults.py`: expect `ImportError: cannot import name 'derived_fields'` (once the import works, `TestImportRebuildsHierarchyLevel` fails with `7 != 1` until `hierarchy_level` is marked; the template test would pass without the change, since the old template hid the same three names by hand, and is here to prove the replacement hides the same fields).

- [ ] **Step 2: Implement.**

`versioning/verdoc.py`, next to `strip_identity`:

```python
def derived_fields(cls) -> tuple:
    """ Names of the fields of `cls` marked `derived=True`: recomputed on
    save, so dropped on import and hidden from views and forms
    """
    return tuple(name for name, field in cls._fields.items()
                 if getattr(field, 'derived', False))
```

`models/hiteff.py`: add `derived=True` to the three field constructors:

```python
    scalars_keys = ListField(StringField(), derived=True)
    spectra_keys = ListField(StringField(), derived=True)
```

and to the `rois` field, further down in the same class:

```python
    rois = MapField(UncertainQuantityField(allownone=True),
                    required=False, default=dict, derived=True)
```

`models/component.py` l.104:

```python
    hierarchy_level = IntField(default=1, derived=True, help_text="how many levels of nested components are below us?")
```

(`Assembly.clean()` already recomputes it from its children on every save; a plain component keeps the default 1. The component pages and forms name their fields explicitly, so nothing else changes.)

`models/importexport.py`: delete the `DERIVED_FIELDS` tuple (l.18, with its `cache_token`/`calc_token` entries), import `derived_fields` from `..versioning.verdoc` (it already imports `strip_identity` from there) and replace the loop at l.99:

```python
        for key in derived_fields(get_document(cls_name)):
            son.pop(key, None)
```

`application/app.py`: import `derived_fields` with `VersionedDocument` from `..versioning.verdoc` and register it next to the other template globals (~l.305): `app.add_template_global(derived_fields, 'derived_fields')`.

`application/templates/view_hitefficiency.html:12`: replace the hard-coded `['scalars', 'spectra', 'rois', 'extra_metadata', 'scalars_keys', 'spectra_keys']` with `['scalars', 'spectra', 'extra_metadata'] + derived_fields(doc_cls) | list` (`doc_cls` is in the blueprint's template context, `blueprints.py:283`).

- [ ] **Step 3:** run `tests/test_field_defaults.py tests/test_importexport.py tests/test_hiteff.py`; all green.
- [ ] **Step 4: Commit** `Add derived= field keyword and derived_fields helper`.

---

## Task 2: Behaviour-neutral reader fixes

Every reader that must see heavy data says so explicitly *before* the default changes, so Task 3 cannot silently empty anything. **Files:** `models/sourceterm.py`, `models/hiteff.py`, `models/termcalc.py`, `tests/test_field_defaults.py`.

- [ ] **Step 1: Tests.** Add to `tests/test_field_defaults.py`:

```python test:imports
from unittest import mock

from bgexplorer.models.emissionspec import EmissionSpec, EmissionSource
from bgexplorer.models.hiteff import _check_rois, store_rois, with_spectra
from bgexplorer.models.settings import SpectrumROI, get_settings
from bgexplorer.models.sourceterm import (SourceTerm, check_version_units,
                                          load_hiteffs)
from bgexplorer.models.termcalc import TermCalculator
```

```python test:append
class TestReaders(DbTestCase):
    def setUp(self):
        super().setUp()
        spec = EmissionSpec(name='e', sources=[
            EmissionSource(name='K40', rate='1 mBq/kg')]).save()
        Component(name='c', mass='1 kg', location='c1', specs=[spec]).save()
        self.h = make_hiteff(scalars=dict(v1='1 dru/mBq'),
                             spectra=dict(s1=make_hist(), s2=make_hist(1)))
        self.term = SourceTerm.objects.get(source__name='K40')
        self.config = get_settings('main').hiteffdbconfig

    def test_load_hiteffs(self):
        for spectra, expected in ((True, ['s1', 's2']), ('s1', ['s1']),
                                  ('s2', ['s2']), ('nope', [])):
            with self.subTest(spectra=spectra):
                he = load_hiteffs([self.term], spectra)[self.h.original_id]
                # a named spectrum is a partial load of `spectra`
                self.assertEqual(he.is_loaded('spectra'), spectra is True)
                self.assertEqual(sorted(he.spectra), expected)
                # all the other fields are there in every case
                self.assertIn('v1', he.scalars)
                self.assertEqual(sorted(he.spectra_keys), ['s1', 's2'])
        he = load_hiteffs([self.term], False)[self.h.original_id]
        self.assertFalse(he.is_loaded('spectra'))

    def test_termcalc_spectra(self):
        hiteffs = load_hiteffs([self.term])
        spectra = TermCalculator(self.config, hiteffs).spectra(self.term)
        self.assertEqual(sorted(spectra), ['s1', 's2'])

    def test_termcalc_raises_on_partial(self):
        calc = TermCalculator(self.config,
                              load_hiteffs([self.term], spectra=False))
        with self.assertRaisesRegex(ValueError, 'not loaded'):
            calc.spectra(self.term)
        # scalars never need them
        self.assertIn('v1', calc.scalars(self.term))

    def test_hit_blocks_spectra_raises_on_partial(self):
        calc = TermCalculator(self.config,
                              load_hiteffs([self.term], spectra=False))
        calc.hit_blocks(self.term)
        with self.assertRaisesRegex(ValueError, 'not loaded'):
            calc.hit_blocks(self.term, spectra=True)

    def test_termcalc_named_spectrum(self):
        calc = TermCalculator(self.config,
                              load_hiteffs([self.term], spectra='s1'))
        blocks = calc.hit_blocks(self.term, spectra='s1')
        self.assertEqual([sorted(block.values) for block in blocks], [['s1']])

    def test_termcalc_named_spectrum_raises_on_partial(self):
        calc = TermCalculator(self.config,
                              load_hiteffs([self.term], spectra=False))
        with self.assertRaisesRegex(ValueError, 'not loaded'):
            calc.hit_blocks(self.term, spectra='s1')
        # a name no hit efficiency has is just empty, loaded or not
        self.assertEqual([block.values for block in
                          calc.hit_blocks(self.term, spectra='nope')], [{}])

    def test_check_version_units_loads_spectra(self):
        self.assertEqual(check_version_units('main'), [])
        bad = make_hiteff(scalars=dict(v1='1 dru/mBq'),
                          spectra=dict(s1=make_hist()))
        # validation rejects this, so go around it
        bad.spectra['s1'] = make_hist(unit='kg')
        bad.save(validate=False)
        problems = check_version_units('main')
        self.assertEqual(len(problems), 1)
        self.assertIn(str(bad.id), problems[0])
```

The three `...raises_on_partial` tests fail today (they get empty results); the others pin behaviour that must not change. `HitBlock.values` is assumed to be the dict of `HitValue` keyed by spectrum name (`termcalc.py` l.303 builds it); check that attribute name when first running the named-spectrum tests.

```python test:append
class TestWithSpectra(DbTestCase):
    def setUp(self):
        super().setUp()
        self.h = make_hiteff(scalars=dict(v1='1 dru/mBq'),
                             spectra={'s1': make_hist(), 's2': make_hist(1),
                                      'a b': make_hist(2)})

    def load(self, names):
        query = HitEfficiency.select_version('main')(
            original_id=self.h.original_id)
        return with_spectra(query, names).get()

    def test_loads_everything_but_the_other_spectra(self):
        for names, expected in ((None, ['a b', 's1', 's2']), (['s1'], ['s1']),
                                (['s2', 'a b'], ['a b', 's2']), ([], []),
                                (['nope'], []), ({'s1'}, ['s1'])):
            with self.subTest(names=names):
                he = self.load(names)
                self.assertEqual(sorted(he.spectra), expected)
                self.assertEqual(he.source, 'K40')
                self.assertIn('v1', he.scalars)
                self.assertEqual(sorted(he.spectra_keys),
                                 ['a b', 's1', 's2'])
                self.assertEqual(he.is_loaded('spectra'), names is None)

    def test_names_that_are_not_projection_paths_load_everything(self):
        # such a name is accepted and stored today; a projection on it would
        # silently load nothing
        for name in ('x__y', 'p.q'):
            he = HitEfficiency.select_version('main').all_fields().get(
                original_id=self.h.original_id)
            he.add_spectrum(name, make_hist(3))
        for name in ('x__y', 'p.q', '$d', ''):
            with self.subTest(name=name):
                he = self.load([name])
                self.assertIn('s1', he.spectra)  # all of them
                if name in ('x__y', 'p.q'):
                    self.assertIn(name, he.spectra)

    def test_a_partial_save_keeps_the_other_spectra(self):
        he = self.load(['s1'])
        he.location = 'c2'
        he.save()
        stored = raw(HitEfficiency.select_version('main').get(
            original_id=self.h.original_id))
        self.assertEqual(sorted(stored['spectra']), ['a b', 's1', 's2'])
        self.assertEqual(stored['location'], 'c2')


class TestRoiLoads(DbTestCase):
    """ ROI work reads only the spectra the ROIs link to """
    def setUp(self):
        super().setUp()
        self.h = make_hiteff(spectra={'s1': make_hist(), 's2': make_hist(1),
                                      's3': make_hist(2)})
        self.roi = SpectrumROI(spectrum='s2', start=0 * units.keV,
                               stop=5 * units.keV, mode='integrate')
        self.seen = []
        original = SpectrumROI.evaluate

        def spy(roi, hiteff, store=True):
            self.seen.append(sorted(hiteff.spectra))
            return original(roi, hiteff, store)
        patcher = mock.patch.object(SpectrumROI, 'evaluate', spy)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_store_rois_loads_only_the_linked_spectrum(self):
        self.assertEqual(store_rois('main', [self.roi]), 1)
        self.assertEqual(self.seen, [['s2']])
        stored = raw(HitEfficiency.select_version('main').get())
        self.assertEqual(list(stored['rois']), [self.roi.key])
        # the spectra are untouched
        self.assertEqual(sorted(stored['spectra']), ['s1', 's2', 's3'])

    def test_check_rois_loads_only_the_linked_spectrum(self):
        _check_rois('main', [self.roi])
        self.assertEqual(self.seen, [['s2']])
```

`TestRoiLoads` fails today (`['s1', 's2', 's3']`) and passes with Step 4; `TestWithSpectra` needs Step 2. (`mock.patch.object(..., spy)` replaces the method by a plain function, so `roi` is passed as `self` as for a normal method.)

- [ ] **Step 2: `with_spectra`** (`models/hiteff.py`, module level, after the class). The projection forms were checked by experiment, see "One spectrum at a time":

```python
def with_spectra(queryset, names=None):
    """ `queryset` of HitEfficiencies loading every field and only the
    spectra called `names` (all of them if None, none if empty). Undeclared
    (dynamic) attributes are not loaded unless `names` is None. A name that
    cannot be written as a projection path (`.`, `__`, a leading `$`, or
    empty) makes it load every spectrum, because a projection on it would
    silently load nothing.
    """
    if names is None:
        return queryset.all_fields()
    names = sorted(names)
    if any(not name or '.' in name or '__' in name or name.startswith('$')
           for name in names):
        return queryset.all_fields()
    others = [name for name in HitEfficiency._fields if name != 'spectra']
    return queryset.all_fields().only(
        *others, *(f'spectra.{name}' for name in names))
```

and next to `_check_spectra_loaded` (l.176):

```python
    def _check_spectrum_loaded(self, name):
        """ Raise ValueError if spectrum `name` exists but is not in this
        partly loaded document. A spectrum that does not exist is fine.
        """
        if (name in self.spectra or self.is_loaded('spectra')
                or name not in (self.spectra_keys or ())):
            return
        raise ValueError(f"Spectrum '{name}' was not loaded for this document")
```

(`self.is_loaded('spectra')` must be tested too: `clean()` evaluates the ROIs while `spectra_keys` still lists a spectrum that `remove_spectrum` just took out of a fully loaded map.)

- [ ] **Step 3: `load_hiteffs`** (`models/sourceterm.py`, l.~620). Replace the `spectra` handling with

```python
        if not spectra:
            query = query.exclude('spectra')
        else:
            query = with_spectra(query, None if spectra is True else [spectra])
```

(import `with_spectra` from `.hiteff` next to the existing `HitEfficiency` import). The `distinct('spectra_keys')` query is gone: one round trip less per call. `spectra=False` keeps its explicit exclude until Task 3 (then it is redundant but harmless; Task 3 Step 5 removes it). Without `all_fields()` inside `with_spectra` the named-spectrum branch under the Task 3 default would load no spectra at all (verified: `.exclude('spectra.s2')` on top of the default `exclude('spectra')` does not bring `s1` back).

- [ ] **Step 4: the other readers.**
  - `models/sourceterm.py` `check_version_units`: `list(HitEfficiency.select_version(version).all_fields())`. It needs every spectrum.
  - `models/hiteff.py` `_check_rois`: replace `spectra = [roi.link_spectrum for roi in rois]` and the query by

    ```python
    spectra = {roi.link_spectrum for roi in rois if roi.link_spectrum}
    query = HitEfficiency.select_version(version_tag)(
        spectra_keys__in=list(spectra))
    for he in with_spectra(query, spectra).no_cache():
    ```

    (an ROI with no `link_spectrum` used to put `None` in the `__in` list; it matches nothing either way).
  - `store_rois`: `queryset = with_spectra(HitEfficiency.select_version(version_tag), {roi.link_spectrum for roi in rois if roi.link_spectrum})`. `store_rois` writes `rois` only, with a raw `bulk_write`, so the partial documents are never saved.
  - termcalc guards, `models/termcalc.py`: call `hiteff._check_spectra_loaded()` (existing method, raises `ValueError("Spectra were not loaded for this document")`) in `_scaled_spectra` just before `scaled = []`, and in `_block` before the `for key, val in hiteff.spectra.items()` loop:

    ```python
        if spectra is True:
            hiteff._check_spectra_loaded()
        elif spectra:
            hiteff._check_spectrum_loaded(spectra)
    ```

    Both modes are guarded now; a named spectrum a hit efficiency does not have is still just absent from its block.
- [ ] **Step 5:** run `tests/test_field_defaults.py tests/test_hiteff.py tests/test_termcalc.py tests/test_signals.py tests/test_importexport.py`; green. **Commit** `Make heavy-field readers explicit before changing defaults`.

---

## Task 3: The flip — mixin, manager, call-site audit

**Files:** `models/fields.py`, `models/hiteff.py`, `component.py`, `emissionspec.py`, `cosmogenic.py`, `application/blueprints.py`, `application/job_kinds.py`, `application/relativeto.py`, `models/sourceterm.py`, `versioning/diff.py`, `versioning/control.py`, `versioning/verdoc.py`, `docs/development.md`, tests.

- [ ] **Step 1: Write the tests first** (they fail or error today). The expected-exclusions table must list *every* versioned class including subclasses; `all_versioned()` walks `versioned_classes()` (the base class per collection) and their subclasses, so a new class that is not in the table fails the test.

```python test:imports
import mongoengine
from mongoengine import queryset_manager
from bgexplorer.models.component import Assembly
from bgexplorer.models.cosmogenic import ActivatedMaterial
from bgexplorer.models.fields import HasAttachments, InlineAttachment
from bgexplorer.versioning.verdoc import VersionedDocument
```

```python test:append
def scalar(value):
    return AsymmetricUncertainty(value, 0.) * units('dru/mBq')


def attachment(data=b'hello'):
    result = InlineAttachment(data=data, filename='hello.txt',
                              mimetype='text/plain', description='test')
    result.clean()
    return result


def all_versioned():
    """ Every versioned class, including the subclasses """
    found = {}
    todo = list(versioned_classes())
    while todo:
        cls = todo.pop()
        if cls.__name__ not in found:
            found[cls.__name__] = cls
            todo.extend(cls.__subclasses__())
    return found


class TestDefaultExclusions(DbTestCase):
    # `_loaded_fields` of each class's default queryset
    EXPECTED = {
        'Component': {'attachments.data': 0},
        'Assembly': {'attachments.data': 0},
        'EmissionSpec': {'attachments.data': 0},
        'RadonExposure': {'attachments.data': 0},
        'Assay': {'attachments.data': 0},
        'CosmogenicActivation': {'attachments.data': 0},
        'ActivatedMaterial': {'attachments.data': 0},
        'HitEfficiency': {'spectra': 0},
        'VersionSettings': {},
        'SourceTerm': {},
    }

    def test_every_versioned_class(self):
        found = {name: cls.objects._loaded_fields.as_dict()
                 for name, cls in all_versioned().items()}
        self.assertEqual(found, self.EXPECTED)

    def test_hitefficiency_leaves_spectra_out(self):
        make_hiteff(spectra=dict(s1=make_hist(), s2=make_hist(1)))
        he = HitEfficiency.select_version('main').get(source='K40')
        self.assertFalse(he.is_loaded('spectra'))
        self.assertEqual(he.spectra_keys, ['s1', 's2'])

    def test_mixin_before_versioned_document(self):
        for cls in (Component, EmissionSpec, ActivatedMaterial):
            mro = cls.__mro__
            self.assertLess(mro.index(HasAttachments),
                            mro.index(VersionedDocument))

    def test_all_fields_loads_everything(self):
        he = make_hiteff()
        self.assertEqual(
            HitEfficiency.objects.all_fields()._loaded_fields.as_dict(), {})
        self.assertTrue(HitEfficiency.objects.all_fields().get(
            id=he.id).is_loaded('spectra'))
        self.assertEqual(he.reload().is_loaded('spectra'), True)

    def test_managers_do_not_chain(self):
        """ Why HasAttachments' docstring warns: a class's own manager
        replaces the inherited one instead of adding to it
        """
        class ChainBase(mongoengine.Document):
            meta = {'allow_inheritance': True,
                    'collection': 'bgx_p2_chain'}
            a = mongoengine.StringField()
            b = mongoengine.StringField()

            @queryset_manager
            def objects(cls, qs):
                return qs.exclude('a')

        class ChainChild(ChainBase):
            @queryset_manager
            def objects(cls, qs):
                return qs.exclude('b')

        try:
            self.assertEqual(ChainBase.objects._loaded_fields.as_dict(),
                             {'a': 0})
            self.assertEqual(ChainChild.objects._loaded_fields.as_dict(),
                             {'b': 0})
        finally:
            ChainBase.drop_collection()

    def test_only_does_not_load_excluded_fields(self):
        """ `.only()` on top of a default exclude silently skips the field
        """
        he = make_hiteff()
        partial = HitEfficiency.objects.only('source', 'spectra').get(
            id=he.id)
        self.assertFalse(partial.is_loaded('spectra'))
        full = HitEfficiency.objects.all_fields().only(
            'source', 'spectra').get(id=he.id)
        self.assertEqual(list(full.spectra), ['s1'])

    def test_exclude_one_spectrum(self):
        he = make_hiteff(spectra=dict(s1=make_hist(), s2=make_hist(1)))
        part = HitEfficiency.objects.all_fields().exclude('spectra.s2').get(
            id=he.id)
        self.assertEqual(list(part.spectra), ['s1'])

    def test_partial_save_keeps_excluded_data(self):
        he = make_hiteff(scalars=dict(v1='1 dru/mBq'))
        before = raw(he)
        part = HitEfficiency.objects.get(id=he.id)
        part.scalars['v2'] = scalar(2.)
        part.save()
        after = raw(he)
        self.assertEqual(after['scalars_keys'], ['v1', 'v2'])
        self.assertEqual(after['spectra'], before['spectra'])
        self.assertEqual(after['spectra_keys'], ['s1'])

    def test_partial_save_keeps_attachment_data(self):
        c = Component(name='c', mass='1 kg',
                      attachments=[attachment()]).save()
        part = Component.objects.get(id=c.id)
        self.assertFalse(part.is_loaded('attachments'))
        self.assertEqual(part.attachments[0].filename, 'hello.txt')
        part.mass = '2 kg'
        part.save()
        stored = raw(c)
        self.assertEqual(stored['attachments'][0]['data'], b'hello')
        self.assertEqual(stored['attachments'][0]['size'], 5)

    def test_as_pymongo(self):
        c = Component(name='c', attachments=[attachment()]).save()
        stored = Component.objects(id=c.id).as_pymongo().get()
        self.assertNotIn('data', stored['attachments'][0])
        self.assertIn('etag', stored['attachments'][0])
        stored = Component.objects(id=c.id).all_fields().as_pymongo().get()
        self.assertEqual(stored['attachments'][0]['data'], b'hello')

    def test_subclasses_inherit(self):
        c = Assembly(name='a', attachments=[attachment()]).save()
        self.assertFalse(Assembly.objects.get(id=c.id).is_loaded(
            'attachments'))
        self.assertFalse(Component.objects.get(id=c.id).is_loaded(
            'attachments'))


class TestOwnedSpecClone(DbTestCase):
    """ Specs reached through a reference are partial, so the copies of
    their attachments must load them first
    """
    def stored_specs(self, name):
        return list(EmissionSpec._get_collection().find({'name': name}))

    def test_clone_copies_attachment_data(self):
        c = Component(name='c', mass='1 kg', location='c1').save()
        spec = c.add_owned_spec(EmissionSpec(name='own', sources=dict(
            K40='1 mBq/kg')))
        spec.modify(push__attachments=attachment())
        partial = Component.select_version('main').get(name='c')
        with self.assertRaisesRegex(ValueError, 'partly loaded'):
            partial.clone()
        fresh = Component.select_version('main').all_fields().get(name='c')
        copy = fresh.clone(name='c2')
        copy.save()
        stored = self.stored_specs('own')
        self.assertEqual(len(stored), 2)
        for doc in stored:
            self.assertEqual(doc['attachments'][0]['data'], b'hello')

    def test_make_specific_copies_attachment_data(self):
        shared = EmissionSpec(name='shared', sources=dict(
            K40='1 mBq/kg')).save()
        shared.modify(push__attachments=attachment())
        Component(name='c', mass='1 kg', specs=[shared]).save()
        fresh = Component.select_version('main').get(name='c')
        copy = fresh.make_specific(fresh.specs[0])
        self.assertEqual(copy.name, 'shared (c)')
        stored = self.stored_specs('shared (c)')
        self.assertEqual(len(stored), 1)
        self.assertEqual(stored[0]['attachments'][0]['data'], b'hello')


class TestBulkClonePage(AppTestCase):
    def test_bulk_clone_keeps_attachment_data(self):
        vc.create_version('main')
        c = Component(name='c', mass='1 kg',
                      attachments=[attachment()]).save()
        url = self.url('component.bulk_clone', 'main')
        response = self.client.post(url, json={'ids': [str(c.original_id)]})
        self.assertEqual(response.status_code, 200)
        copies = list(Component._get_collection().find({'name': 'c (copy)'}))
        self.assertEqual(len(copies), 1)
        self.assertEqual(copies[0]['attachments'][0]['data'], b'hello')
```

Also rewrite `tests/test_app.py::TestAppSmall.test4_deferred_fields` (it asserted which endpoints load which fields through `CollectionViews.loads`; the new version asserts the default and the endpoint output, which is the behaviour that matters). Replace the whole method (the `loaded` helper above it stays):

```python
    def test4_deferred_fields(self):
        """ Large fields are left out of the default queries, so pages that
        don't need them don't load them, and endpoints that do reload them
        """
        hiteff = HitEfficiency.select_version(self.version).get(source='Th232')
        c1 = Component.select_version(self.version).get(name='c1')
        self.assertFalse(self.loaded('hitefficiency.view', hiteff, 'spectra'))
        self.assertFalse(self.loaded('component.view', c1, 'attachments'))
        with self.app.test_request_context():
            flask.g.active_version = self.version
            hiteff_url = flask.url_for('hitefficiency.get_json', object=hiteff)
            c1_url = flask.url_for('component.get_json', object=c1)
        self.assertIn('s1', self.client.get(hiteff_url).get_json()['spectra'])
        # populate() attached b'hello'
        self.assertIn('aGVsbG8=',
                      self.client.get(c1_url).get_data(as_text=True))
```

Run: expect the table test, `test_hitefficiency_leaves_spectra_out`, the mixin test (`ImportError: HasAttachments`) and the clone tests to fail.

- [ ] **Step 2: `HasAttachments`** (`models/fields.py`, below `AttachmentsField`; extend the `from mongoengine import (...)` line with `queryset_manager`).

```python
class HasAttachments:
    """ Mixin for versioned documents that carry attachments: declares the
    `attachments` field and makes the default queryset leave out the (large)
    attachment data. Load it with `.all_fields()`.

    WARNING: MongoEngine managers do not chain. A class that uses this mixin
    AND wants another default exclude must define its own `objects` that
    excludes both; a manager on the class replaces this one silently. The
    expected-exclusions test in tests/test_field_defaults.py covers every
    versioned class, so update its table when you do.

    List it before `VersionedDocument` in the bases.
    """
    attachments = AttachmentsField()

    @queryset_manager
    def objects(cls, qs):
        return qs.exclude('attachments__data')
```

- [ ] **Step 3: models.** `class Component(HasAttachments, VersionedDocument)` (`Assembly` inherits), `class EmissionSpec(HasAttachments, VersionedDocument)` and `class ActivatedMaterial(HasAttachments, VersionedDocument)`; in each, delete the `attachments = AttachmentsField()` line and the `VERSION_BULKY_FIELDS` line, and change the `from .fields import ... AttachmentsField` import to `HasAttachments`. Delete `VERSION_BULKY_FIELDS = ()` and its comment from `versioning/verdoc.py` (l.363-365). `HitEfficiency` gets (and imports `queryset_manager` from `mongoengine`):

```python
    @queryset_manager
    def objects(cls, qs):
        return qs.exclude('spectra')
```

- [ ] **Step 4: `blueprints.py`.** Delete `DEFERRED_FIELDS`, `OVERVIEW_FIELDS`, `self.deferred_fields`, `self._endpoint_fields`, `loads()` and every `@self.loads(...)` use; `queryset` becomes

```python
    @property
    def queryset(self):
        """ The active version, with the class's default fields """
        return self.doc_cls.select_version(flask.g.active_version)
```

`overview_queryset` keeps a local list for component (inventory). `get_json` and `spectra_json` start with `flask.g.object.reload()`; `import_spectrum`, `rename_spectrum` and `delete_spectrum` call it right after their `check_writable(...)`. `bulk_clone` uses `self.queryset.all_fields().get_or_404(objid)`.
- [ ] **Step 5: remaining call sites.** `job_kinds._load`:

```python
    queryset = cls.select_version(version)
    if whole:
        queryset = queryset.all_fields()
```

(drop the now-unused `CollectionViews` import if nothing else uses it). Remove the explicit excludes at `application/relativeto.py:33`, `models/sourceterm.py:344` and `:698`. `versioning/diff.py` l.148: drop `skip`/`.exclude(*skip)` from `load` (plain `cls.select_version(tag)(original_id=original_id).first()`); l.244 and `versioning/control.py` l.381: replace `coll.find({'_id': {'$in': ids}}, bulky or None)` with `cls.objects(id__in=ids).as_pymongo()` (honours the default exclude, so these comparisons read the digest and not the spectra). Delete `VERSION_BULKY_FIELDS` from `docs/development.md:56` (the conventions are written in Task 6).
- [ ] **Step 6: dereferenced owned specs.** `Component.make_specific` (l.218) and `Component.clone` (l.242), before `spec.clone(...)`:

```python
        if not spec.is_loaded('attachments'):
            spec.reload()
```

Without it `clone()` raises on the partial spec (Review Focus 2), and the tests `TestOwnedSpecClone` assert that the copy carries the attachment bytes.
- [ ] **Step 7: fix existing tests that read heavy fields from default queries** by adding `.all_fields()` to the query (do not weaken an assertion). The full suite run on the scratch tree found:

  | Test | Cause | Fix |
  |---|---|---|
  | `test_app_emissionspec.py::TestEmissionSpecPages::test_attachments`, `::test_remove_attachment` | the `get` helper (l.74) reads `.attachments[0].data` | `.all_fields()` in the helper |
  | `test_app_hiteff.py::TestHitEffPages::test_edit_keeps_spectra` | the `get` helper (l.36) reads `.spectra` | `.all_fields()` in the helper |
  | `test_budget.py::TestDashboard::test_spectrum_tables` (l.461) | the loop assigns spectra into partial documents (spectra not loaded) and saves them; the stored result no longer matches what the test expects (it failed with `'s2'` among the spectra loaded for `s1`), so assigning into a partial document's `spectra` is a trap worth knowing about | `select_version('main').all_fields()` |
  | `test_component.py::TestComponent::test7_component_spec` (l.149) | `c1.clone(...)` on a default-loaded component raises `Can't clone a partly loaded document` | `Component.objects.all_fields().get(...)` |
  | `test_importexport.py::TestImport::test_clone` (l.137, 149) | same | `.all_fields()` on both `get`s |
  | `test_owned_specs.py::TestOwnedSpecs::test_clone` (l.98) | same | `Component.select_version('main').all_fields().get(name='c1')` |
  | `test_versionfile.py::TestVersionFile::test_round_trip` (l.166, 170-171) | reads `attachments[0].data` and `spectra['s1']` | `.all_fields()` on the three `get`s |
  | `test_hiteff.py`: `TestHitEFficiency::test_ids` (l.51), `TestPartialLoad::check_intact` (l.321), `::test_is_loaded` (l.335), `TestSpectrumEditing::test_add_rename_remove` (l.425-445), `::test_units_and_loading` (l.458); the subtests of `test_save_without_spectra` fail through `check_intact` | read `spectra` through the default | `.all_fields()` at each of these queries |

  `tests/test_app_hiteff.py::TestHitEffPages::test_import` also failed in the scratch run, only because the scratch tree has no `examples/` directory; it reads `spectra_keys` only and needs no change (not run with the change: unverified).

- [ ] **Step 8: run the whole suite** (~14 min) and fix any remaining failures one by one. **Commit** `Exclude heavy fields from default queries via explicit managers`.

---

## Task 4: Spectra digest, thumbnail removal, migration 1 → 2

**Files:** `models/hiteff.py`, `models/fields.py`, `models/schema.py`, `models/signals.py`, tests.

- [ ] **Step 1: Tests first.** Update the derived set in `TestDerivedFields.test_hitefficiency` (Task 1) and add the new classes. Real-code highlights: `TestSpectraDigest` (format, content-only dependence, stored equals recomputed from the raw document, updates on edit, `rebuild_spectra_digests` touches only changed documents); `TestDigestDiff` (the diff of two versions shows `spectra_digest.s1` as `changed` with both digests, loads no spectra, shows added/removed spectra and unit changes, is silent for a scalar edit, shows a missing digest as a difference until rebuilt, and pins the known limit for a spectrum named `units`); `TestDigestDiffPage` (the rendered diff page shows the entry and both digest strings); `TestMigrationAddSpectraDigest`.

```text test:edit
<<<<
                         ['rois', 'scalars_keys', 'spectra_keys'])
====
                         ['rois', 'scalars_keys', 'spectra_digest',
                          'spectra_keys'])
>>>>
```

```text test:edit
<<<<
        self.assertEqual(after['spectra'], before['spectra'])
====
        self.assertEqual(after['spectra'], before['spectra'])
        self.assertEqual(after['spectra_digest'], before['spectra_digest'])
>>>>
```

```python test:imports
from bson import Binary
from bgexplorer.models.hiteff import spectrum_digest
from bgexplorer.models.schema import add_spectra_digest
from bgexplorer.models.signals import after_import, rebuild_spectra_digests
from bgexplorer.versioning.diff import compare_document
```

```python test:append
class TestDigestIsDerived(DbTestCase):
    def test_written_on_save(self):
        h = make_hiteff()
        self.assertEqual(raw(h)['spectra_digest'],
                         {'s1': spectrum_digest(make_hist())})

    def test_import_documents_recomputes(self):
        h = make_hiteff()
        son = raw(h)
        son['spectra_digest'] = {'stale': 'x'}
        vc.create_version('b', 'main')
        report = import_documents(HitEfficiency, [son], 'b')
        self.assertEqual(report.errors, [])
        self.assertEqual(raw(report.created[0])['spectra_digest'],
                         {'s1': spectrum_digest(make_hist())})

    def test_archive_import_rebuilds_digests(self):
        """ The archive import inserts raw documents, so clean() has not run
        """
        h = make_hiteff()
        HitEfficiency._get_collection().update_one(
            {'_id': h.id}, {'$unset': {'spectra_digest': ''}})
        self.assertNotIn('spectra_digest', raw(h))
        after_import('main')
        self.assertEqual(raw(h)['spectra_digest'],
                         {'s1': spectrum_digest(make_hist())})


class TestSpectraDigest(DbTestCase):
    def test_format(self):
        digest = spectrum_digest(make_hist())
        units_, bins, sha = digest.split(' ')
        self.assertEqual((units_, bins), ('dru/keV/mBq', 'keV'))
        self.assertRegex(sha, '^[0-9a-f]{40}$')
        self.assertEqual(spectrum_digest(None), 'none')

    def test_depends_on_content_only(self):
        # separately built spectra have different random variable ids
        self.assertEqual(spectrum_digest(make_hist()),
                         spectrum_digest(make_hist()))
        base = spectrum_digest(make_hist())
        self.assertNotEqual(base, spectrum_digest(make_hist(offset=1)))
        self.assertNotEqual(base, spectrum_digest(make_hist(unit='dru')))
        self.assertNotEqual(base, spectrum_digest(make_hist(edges=11)))
        shifted = Histogram(make_hist().hist,
                            (np.arange(11) + 1) * units.keV)
        self.assertNotEqual(base, spectrum_digest(shifted))
        wider = Histogram(make_hist().hist, np.arange(11) * units.eV)
        self.assertNotEqual(base, spectrum_digest(wider))

    def test_stored_digest_matches_raw_spectra(self):
        h = make_hiteff(spectra=dict(s1=make_hist(), s2=make_hist(1)))
        stored = raw(h)
        self.assertEqual(sorted(stored['spectra_digest']), ['s1', 's2'])
        self.assertEqual(HitEfficiency.digests_from_son(stored['spectra']),
                         stored['spectra_digest'])

    def test_updates_with_spectra(self):
        h = make_hiteff()
        full = HitEfficiency.objects.all_fields().get(id=h.id)
        full.add_spectrum('s2', make_hist(2))
        self.assertEqual(sorted(raw(h)['spectra_digest']), ['s1', 's2'])
        full.spectra['s1'] = make_hist(5)
        full.save()
        self.assertEqual(raw(h)['spectra_digest']['s1'],
                         spectrum_digest(make_hist(5)))

    def test_rebuild_only_updates_changed(self):
        h1 = make_hiteff(source='K40')
        h2 = make_hiteff(source='U238')
        coll = HitEfficiency._get_collection()
        coll.update_one({'_id': h1.id},
                        {'$set': {'spectra_digest': {'s1': 'stale'}}})
        before = raw(h2)
        self.assertEqual(rebuild_spectra_digests('main'), 1)
        self.assertEqual(raw(h1)['spectra_digest'],
                         {'s1': spectrum_digest(make_hist())})
        self.assertEqual(raw(h2), before)
        self.assertEqual(rebuild_spectra_digests('main'), 0)


class DigestDiffMixin:
    """ Two versions of a hit efficiency whose spectrum s1 differs """
    def make_versions(self):
        self.h = make_hiteff()
        vc.create_version('b', 'main')
        edited = HitEfficiency.select_version('b').all_fields().get(
            source='K40')
        edited.spectra['s1'] = make_hist(5)
        edited.save()
        self.old = spectrum_digest(make_hist())
        self.new = spectrum_digest(make_hist(5))


class TestDigestDiff(DigestDiffMixin, DbTestCase):
    def entries(self):
        result = compare_document(HitEfficiency, self.h.original_id,
                                  'main', 'b')
        return {entry.pathstr: entry for entry in result.entries}

    def test_changed_spectrum(self):
        self.make_versions()
        entries = self.entries()
        self.assertEqual(list(entries), ['spectra_digest.s1'])
        entry = entries['spectra_digest.s1']
        self.assertEqual((entry.kind, entry.left, entry.right),
                         ('changed', self.old, self.new))

    def test_diff_loads_no_spectra(self):
        self.make_versions()
        result = compare_document(HitEfficiency, self.h.original_id,
                                  'main', 'b')
        for doc in (result.left, result.right):
            self.assertFalse(doc.is_loaded('spectra'))

    def test_added_and_removed_spectra(self):
        self.make_versions()
        edited = HitEfficiency.select_version('b').all_fields().get(
            source='K40')
        edited.spectra['s2'] = make_hist(2)
        edited.save()
        entries = self.entries()
        self.assertEqual(entries['spectra_digest.s2'].kind, 'added')
        self.assertEqual(entries['spectra_digest.s2'].right,
                         spectrum_digest(make_hist(2)))
        result = compare_document(HitEfficiency, self.h.original_id,
                                  'b', 'main')
        kinds = {e.pathstr: e.kind for e in result.entries}
        self.assertEqual(kinds['spectra_digest.s2'], 'removed')

    def test_unit_change_is_visible(self):
        self.h = make_hiteff()
        vc.create_version('b', 'main')
        edited = HitEfficiency.select_version('b').all_fields().get(
            source='K40')
        edited.spectra['s1'] = make_hist(unit='dru/mBq/eV')
        edited.save()
        entry = self.entries()['spectra_digest.s1']
        self.assertIn('dru/keV/mBq', entry.left)
        self.assertIn('dru/eV/mBq', entry.right)

    def test_scalar_edit_does_not_touch_spectra_entries(self):
        self.h = make_hiteff(scalars=dict(v1='1 dru/mBq'))
        vc.create_version('b', 'main')
        edited = HitEfficiency.select_version('b').get(source='K40')
        edited.scalars['v1'] = scalar(2.)
        edited.save()
        self.assertEqual(sorted(self.entries()), ['scalars.v1'])

    def test_missing_digest_is_a_difference_until_rebuilt(self):
        self.h = make_hiteff()
        vc.create_version('b', 'main')
        edited = HitEfficiency.select_version('b').get(source='K40')
        edited.scalars['v1'] = scalar(2.)
        edited.save()
        HitEfficiency._get_collection().update_one(
            {'_id': self.h.id}, {'$unset': {'spectra_digest': ''}})
        self.assertIn('spectra_digest.s1', self.entries())
        rebuild_spectra_digests('main')
        self.assertNotIn('spectra_digest.s1', self.entries())

    def test_spectrum_named_units_hides_per_name_entries(self):
        """ Known limit: diff treats a dict with a 'units' or 'str' key as
        one quantity, so with such a spectrum name the digests are compared
        as a whole instead of by spectrum
        """
        self.h = make_hiteff(spectra=dict(units=make_hist(), s1=make_hist()))
        vc.create_version('b', 'main')
        edited = HitEfficiency.select_version('b').all_fields().get(
            source='K40')
        edited.spectra['s1'] = make_hist(5)
        edited.save()
        entries = self.entries()
        self.assertEqual(list(entries), ['spectra_digest'])
        self.assertEqual(entries['spectra_digest'].kind, 'changed')


class TestDigestDiffPage(DigestDiffMixin, AppTestCase):
    def setUp(self):
        super().setUp()
        vc.create_version('main')
        self.make_versions()

    def test_diff_page_shows_digests(self):
        url = self.url('hitefficiency.diff', 'main',
                       itemid=str(self.h.original_id), other_version='b')
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        html = self.html(response)
        self.assertIn('spectra_digest.s1', html)
        self.assertIn(self.old, html)
        self.assertIn(self.new, html)


class TestMigrationAddSpectraDigest(DbTestCase):
    def test_backfills_and_drops_thumbnails(self):
        db = mongoengine.get_db()
        h = make_hiteff(spectra=dict(s1=make_hist(), s2=make_hist(1)))
        c = Component(name='c', attachments=[attachment()]).save()
        # a document as version 1 stored it
        db[HitEfficiency._get_collection_name()].update_one(
            {'_id': h.id}, {'$unset': {'spectra_digest': ''}})
        db[Component._get_collection_name()].update_one(
            {'_id': c.id},
            {'$set': {'attachments.0.thumbnail': Binary(b'thumb')}})
        old_h, old_c = raw(h), raw(c)
        self.assertNotIn('spectra_digest', old_h)
        self.assertIn('thumbnail', old_c['attachments'][0])

        add_spectra_digest(db)

        new_h, new_c = raw(h), raw(c)
        self.assertEqual(new_h['spectra_digest'],
                         {'s1': spectrum_digest(make_hist()),
                          's2': spectrum_digest(make_hist(1))})
        self.assertNotIn('thumbnail', new_c['attachments'][0])
        self.assertEqual(new_c['attachments'][0]['data'], b'hello')
        for old, new in ((old_h, new_h), (old_c, new_c)):
            for key in ('modified', 'revision', 'version_tags'):
                self.assertEqual(old[key], new[key])

    def test_rerunnable(self):
        db = mongoengine.get_db()
        h = make_hiteff()
        c = Component(name='c', attachments=[attachment()]).save()
        before = (raw(h), raw(c))
        add_spectra_digest(db)
        self.assertEqual((raw(h), raw(c)), before)

    def test_other_versions_documents_too(self):
        """ Every stored copy is migrated, whatever its version """
        db = mongoengine.get_db()
        h = make_hiteff()
        vc.create_version('b', 'main')
        edited = HitEfficiency.select_version('b').get(source='K40')
        edited.scalars['v1'] = scalar(2.)
        edited.save()
        db[HitEfficiency._get_collection_name()].update_many(
            {}, {'$unset': {'spectra_digest': ''}})
        add_spectra_digest(db)
        for doc in HitEfficiency._get_collection().find():
            self.assertEqual(list(doc['spectra_digest']), ['s1'])
        self.assertEqual(HitEfficiency._get_collection().count_documents({}),
                         2)
        self.assertIsNotNone(h)
```

Run: expect `ImportError: spectrum_digest`.

- [ ] **Step 2: digest implementation** in `models/hiteff.py` (add `import hashlib`, `import numpy as np` and `utostr` from `.fields`; `utostr` renders units canonically, so `dru/keV/mBq`, not the order they were typed in):

```python
def spectrum_digest(hist) -> str:
    """ `"<units> <binsunit> <sha1>"` of a spectrum, or 'none'. The hash
    covers the values, uncertainties and bin edges (not the random
    variable ids)
    """
    if hist is None:
        return 'none'
    sha = hashlib.sha1()
    for array in (hist.hist.m.mode, hist.hist.m.s0, hist.hist.m.s1,
                  hist.bin_edges.m):
        sha.update(np.ascontiguousarray(array, dtype='<f8').tobytes())
    return (f'{utostr(hist.hist.u)} {utostr(hist.bin_edges.u)} '
            f'{sha.hexdigest()}')
```

On `HitEfficiency`, next to `scalars_keys`/`spectra_keys`: `spectra_digest = MapField(StringField(), derived=True)`, and

```python
    @classmethod
    def digests_from_son(cls, spectra_son: dict) -> dict:
        """ `spectra_digest` of the stored (raw) `spectra` of a document """
        field = cls._fields['spectra'].field
        return {name: spectrum_digest(None if value is None
                                      else field.to_python(value))
                for name, value in spectra_son.items()}
```

and in `clean()`, in the existing `if self.is_loaded('spectra'):` branch after `self.spectra_keys = list(self.spectra)`:

```python
            self.spectra_digest = {key: spectrum_digest(value)
                                   for key, value in self.spectra.items()}
```

so a partial document (spectra not loaded) never recomputes or wipes it. Measured: 0.048 ms per 200-bin spectrum for the digest (about 0.065 ms for `to_python`); larger spectra: unverified.

- [ ] **Step 3: remove thumbnails.** In `models/fields.py` delete `thumbnail = BinaryField()` from `InlineAttachment` and the `# generate thumbnail now or on demand?` comment. Attachments already store `etag` (sha1) and `size`.
- [ ] **Step 4: migration** in `models/schema.py`. Collection names are the MongoEngine ones: `hit_efficiency`, `component` (with `Assembly`), `emission_spec` (with `RadonExposure`, `Assay`, `CosmogenicActivation`), `activated_material`.

```python
SCHEMA_VERSION = 2


def add_spectra_digest(db):
    """ 1 -> 2: store `spectra_digest` on hit efficiencies and drop the
    stored attachment thumbnails. Re-runnable; leaves `modified` and
    `revision` alone, and migrates every stored copy in every version
    """
    from .hiteff import HitEfficiency
    coll = db['hit_efficiency']
    for doc in coll.find({'spectra_digest': {'$exists': False}},
                         {'spectra': 1}):
        coll.update_one({'_id': doc['_id']}, {'$set': {
            'spectra_digest': HitEfficiency.digests_from_son(
                doc.get('spectra') or {})}})
    for name in ('component', 'emission_spec', 'activated_material'):
        db[name].update_many({'attachments.thumbnail': {'$exists': True}},
                             {'$unset': {'attachments.$[].thumbnail': ''}})


migration(1)(add_spectra_digest)
```

Fix any test in `tests/test_schema.py` that pins the literal `SCHEMA_VERSION == 1`. Check that plan 01's registry check accepts this registration (it requires a migration for every version below `SCHEMA_VERSION`); unverified here.

- [ ] **Step 5: archive import.** In `models/signals.py` add `from pymongo import UpdateOne` and, above `after_import`:

```python
def rebuild_spectra_digests(version_tag: str) -> int:
    """ Recompute `spectra_digest` for the hit efficiencies of a version
    whose stored digest differs (archive import inserts raw documents, so
    `clean()` has not run). Returns the number updated
    """
    coll = HitEfficiency._get_collection()
    ops = []
    for doc in coll.find({'version_tags': version_tag},
                         {'spectra': 1, 'spectra_digest': 1}):
        digest = HitEfficiency.digests_from_son(doc.get('spectra') or {})
        if digest != doc.get('spectra_digest'):
            ops.append(UpdateOne({'_id': doc['_id']},
                                 {'$set': {'spectra_digest': digest}}))
    if ops:
        coll.bulk_write(ops)
    return len(ops)
```

and call `rebuild_spectra_digests(version_tag)` first in `after_import`, before `rebuild_sourceterms`.
- [ ] **Step 6: diff rendering needs no template change.** `diff.py` already walks nested dicts, so each spectrum is its own entry `spectra_digest.<name>` with `left`/`right` the digest strings, and `diff_document.html` prints `pathstr` and both values like any other field. `TestDigestDiff` (entry level) and `TestDigestDiffPage` (rendered page) pin that. (The earlier draft's "spectrum changed" template wording was dropped: the digest strings carrying the units are the more useful display.)
- [ ] **Step 7:** run `tests/test_field_defaults.py tests/test_schema.py tests/test_hiteff.py tests/test_importexport.py tests/test_versioncontrol*.py tests/test_versionfile.py`; green. **Commit** `Add spectra_digest, remove stored thumbnails, migration 1 to 2`.

**Cost** (record in the commit message): digest per 200-bin spectrum 0.048 ms; for a hit efficiency with 40 spectra that is about 2 ms per save, only when spectra are loaded. Measured on synthetic spectra; re-measure on a realistic archive (unverified).

---

## Task 5: ROI guard

`SpectrumROI.evaluate` (`models/settings.py`) used to read `hiteff.spectra` from whatever the dereferenced document happened to contain, and returned `None` when it was empty.

- [ ] **Step 1: Tests.**

No new imports: `SpectrumROI`, `with_spectra` and `get_settings` come from Task 2.

```python test:append
class TestRoiGuards(DbTestCase):
    def setUp(self):
        super().setUp()
        self.roi = SpectrumROI(spectrum='s1', start=0 * units.keV,
                               stop=5 * units.keV, mode='integrate')
        self.h = make_hiteff(scalars=dict(v1='1 dru/mBq'))

    def test_evaluate_raises_on_partial(self):
        he = HitEfficiency.select_version('main').get(source='K40')
        with self.assertRaisesRegex(ValueError, 'not loaded'):
            self.roi.evaluate(he, store=False)
        he = HitEfficiency.select_version('main').all_fields().get(
            source='K40')
        self.assertIsNotNone(self.roi.evaluate(he, store=False))

    def test_evaluate_with_the_linked_spectrum_loaded(self):
        # the document has s1 and s2; the ROI links to s1
        he = HitEfficiency.select_version('main').all_fields().get(
            source='K40')
        he.add_spectrum('s2', make_hist(1))
        query = HitEfficiency.select_version('main')(source='K40')
        he = with_spectra(query, ['s1']).get()
        self.assertIsNotNone(self.roi.evaluate(he, store=False))
        other = SpectrumROI(spectrum='s2', start=0 * units.keV,
                            stop=5 * units.keV, mode='integrate')
        with self.assertRaisesRegex(ValueError, 'not loaded'):
            other.evaluate(he, store=False)

    def test_a_spectrum_that_does_not_exist_is_not_an_error(self):
        he = HitEfficiency.select_version('main').get(source='K40')
        missing = SpectrumROI(spectrum='nope', start=0 * units.keV,
                              stop=5 * units.keV, mode='integrate')
        self.assertIsNone(missing.evaluate(he, store=False))
        unlinked = SpectrumROI(start=0 * units.keV, stop=5 * units.keV,
                               mode='integrate')
        self.assertIsNone(unlinked.evaluate(he, store=False))

    def test_removing_a_linked_spectrum_does_not_trip_the_guard(self):
        settings = get_settings('main')
        settings.hiteffdbconfig.rois = [self.roi]
        settings.save()
        he = HitEfficiency.select_version('main').all_fields().get(
            source='K40')
        he.remove_spectrum('s1')
        stored = raw(HitEfficiency.select_version('main').get(source='K40'))
        self.assertEqual(stored['spectra_keys'], [])

    def test_saving_settings_stores_rois(self):
        settings = get_settings('main')
        settings.hiteffdbconfig.rois = [self.roi]
        settings.save()
        self.assertEqual(list(raw(self.h)['rois']), [self.roi.key])
```

Run: `test_evaluate_raises_on_partial` and `test_evaluate_with_the_linked_spectrum_loaded` fail (they get `None`); the others pass (`test_removing_a_linked_spectrum_does_not_trip_the_guard` and `test_a_spectrum_that_does_not_exist_is_not_an_error` pin the cases a naive "spectra not loaded" guard would get wrong; `test_saving_settings_stores_rois` is the "no caller trips the guard" check: saving settings with ROIs goes through `store_rois`, which loads the linked spectra since Task 2).

- [ ] **Step 2:** in `SpectrumROI.evaluate`, call `hiteff._check_spectrum_loaded(self.link_spectrum)` before the `result = None` / `try:` (it is a method of the argument, added in Task 2; it must come before the `try`, or the `ValueError` would be turned into a `ValidationError`).
- [ ] **Step 3:** `HitEfficiency.clean()` recomputes `rois` and the digest only under `is_loaded('spectra')`, so a partial save never wipes them; `TestDefaultExclusions.test_partial_save_keeps_excluded_data` covers `spectra`, `spectra_keys` and `spectra_digest`.
- [ ] **Step 4:** document the known gap: when `norm` is edited on a partial hit efficiency the ROI-versus-norm unit check is skipped (same as before this plan). Run the subset above plus `tests/test_settings*.py`; **commit** `Raise when ROIs are evaluated without spectra`.

---

## Task 6: Whole-suite run and docs

- [ ] **Step 1:** write the conventions in `docs/development.md` (replacing the `VERSION_BULKY_FIELDS` sentence): a heavy field is excluded by an explicit `objects` manager where it is declared (`HasAttachments` for attachments; `HitEfficiency.objects` for spectra); managers do not chain, so a class with its own `objects` must exclude everything itself; opt in with `.all_fields()` or `doc.reload()`, and `.only()` needs `.all_fields().only(...)`; `clone()` needs a fully loaded document; `derived=True` marks recomputed fields; a stored derived fingerprint needs a migration and an import rebuild.
- [ ] **Step 2:** grep for leftovers: `grep -rn "DEFERRED_FIELDS\|deferred_fields\|OVERVIEW_FIELDS\|VERSION_BULKY\|DERIVED_FIELDS\|thumbnail" src tests docs` — only intentional hits (this plan's own text, plan 05).
- [ ] **Step 3:** run the whole suite once more (~14 min), drop the scratch database, **commit** `Document default-query conventions`.

---

## Self-Review

- **D1 coverage:** `derived=True` + `derived_fields`, including `hierarchy_level` (T1); `with_spectra` for the partial spectra loads (T2); mixin and manager, opt-in by `.all_fields()` (T3); `VERSION_BULKY_FIELDS` removed entirely (T3); digest on the default projection, diff rendering tested at entry and page level (T4); migration and archive import (T4).
- **Every commit green:** T1 and T2 are neutral; T3 contains the flip and the test fixes together.
- **Placeholders:** none. Every test is written out above; the code blocks marked as appended to `tests/test_field_defaults.py` were assembled from this document and run in a scratch tree (see "How this plan was checked").

## Known limits and open items

- **Unverified:** plan 01's exact `@migration`/registry behaviour, its command name and whether pending migrations are applied at `create_app` (D2: `ensure_schema` only syncs indexes; a pending migration fails with a clear message) — the scratch tree used a stand-in `schema.py`; each task's intermediate state (only the final tree was run); digest cost on much larger spectra; `HistogramField.to_python(None)` is guarded in `digests_from_son` but not exercised; how the visual field order (attachments first) looks in the views and forms (the mixin puts `attachments` first in `_fields_ordered`; the field instance is shared by the classes that use it, so `owner_document` points at the first class — nothing here uses it, but keep in mind).
- **Open:** stray `cache_token`/`calc_token` in old archives; `Assembly`'s other recomputed sums (`mass`, `volume`, the surface areas) are not marked `derived` (an imported value is overwritten by `clean()` anyway when there are children; with no children they are zeroed); spectrum names with `.`, `__` or a leading `$` are still accepted on create (only `with_spectra` copes with them; validating names is a separate decision); the ROI-versus-norm unit check is skipped when `norm` is edited without spectra loaded; a spectrum named `units` or `str` makes the digest diff a single entry (pinned by a test).
- **Plan 05 text** about thumbnails in document JSON no longer applies.
