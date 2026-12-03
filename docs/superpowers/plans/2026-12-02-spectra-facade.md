# HitEfficiency.spectra Facade Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Status: designed and prototyped, not implemented.** Ready to start. This branch (`spectra-facade-plan`, worktree `.claude/worktrees/prebeta-review`) was rebased on 2026-12-03 onto `develop` at `f5e48d4` (which contains the merged `merge/test-suite-shrink`). Line numbers below were re-checked against that commit; re-grep anyway before editing.

**Goal:** Stop `HitEfficiency.spectra` (about 587 KB per document, 2.35 GB of the 2.5 GB database, 4,202 documents) from being silently read as empty, or silently wiped on save, when it is excluded from a query. Remove the whole `is_loaded` / `_query_fields` partial-load tracking from the codebase (Task 4), not only from the spectra paths: it is wrong in some cases (for example after a reload), so it is more dangerous than useful. The facade keeps spectra access safe, and the code that needs attachment data is small enough to check the data directly.

**Architecture:** `HitEfficiency.spectra` becomes a `SpectraField(MapField)` whose `__get__` returns a `Spectra` facade over the underlying `BaseDict`. The facade is the only way to read or change spectra. Reads of names are free (answered from the stored `spectra_keys`); reads of data go through a fetch policy (strict raises `SpectrumNotLoaded`; lazy fetches that one spectrum with a projection, logs a warning, and does not mark it dirty). Writes (`set`, `remove`, `rename`, `replace`) update `spectra_keys` and `spectra_digest` in real time, so they cannot drift. Strict is the test setting; lazy-with-warning is the production fallback.

**Tech Stack:** MongoEngine, MongoDB, pytest. venv `/home/agent/workspace/.venv`, run with `PYTHONPATH=src`; Mongo at `127.0.0.1:27017` (point tests at it with `BGEXPLORER_TEST_MONGODB_URI`). One pytest at a time.

## Decisions already made (with the user)

- Solve only `HitEfficiency.spectra`. Attachments are out of scope (they are read only on export, explicit requests and clone, and the latter two go through aggregation).
- Strict error mode that catches most problems in tests, plus a safe logging fallback for the rest. Chosen by config/environment variable.
- No `__set__` guard. Assigning `doc.spectra = {...}` is destructive whether or not the data was loaded, so it is an explicit whole replacement: keys and digest are re-derived from it.
- A separate spectra collection was considered and rejected for now: it would have to be a `VersionedDocument` (or have its own copy-on-write handler and back-reference check on delete), duplicating `VersionedDocument` and `VersionedReferenceField`, and does not make branching faster.
- Default-exclude on the queryset manager is kept (`HitEfficiency.objects` returns `qs.exclude('spectra')`), because the facade makes the excluded state safe.
- **Keep `spectra_keys` as a stored, indexed list; do not make it a property.** In-memory uses could read `spectra_digest` keys, but three DB queries need the multikey index: `budget/spectra.py:19` `distinct('spectra_keys')` (index-only; the alternative is an unindexed `$objectToArray` aggregation that reads all 2.35 GB), `hiteff.py:353` `spectra_keys=key` and `hiteff.py:455` `spectra_keys__in`. mongoengine resolves query kwargs through `_fields`, so a property would raise `InvalidQueryError`. A property would also change `derived_fields` (importexport, API read-only handling, `docs/api.md`, `test_field_defaults.py:73-74`) and the `meta` indexes. The facade is the sole writer of both fields, so they stay in sync.

## Global Constraints

- Never push; commit per significant change; work on branch `spectra-facade-plan` (based on `develop`).
- Do not modify `/home/agent/workspace`; work in the worktree `/home/agent/workspace/.claude/worktrees/prebeta-review`. Run tests with `PYTHONPATH=src /home/agent/workspace/.venv/bin/python -m pytest ...` from there, one pytest at a time (they share one Mongo DB).
- No subagents.
- Existing documents keep working: no document may be left with `spectra_keys` unknown (None) after the migration step, or the facade raises on `names()`.
- The strict-mode exception is a `ValueError` subclass, because `_check_spectra_loaded` currently raises `ValueError` and callers/tests catch it.

## Mongoengine behaviour the design depends on (all verified by probe)

- `BaseDocument.__init__` `getattr`s unset fields to apply defaults, so `SpectraField.__get__` must return `None` through, not wrap it.
- `_clear_changed_fields` walks `getattr(doc, 'spectra')` by path, so the facade class needs `_reverse_db_field_map = {}`.
- `BaseDict.pop`, `clear` and `update` mark the whole `spectra` field changed, which writes `{...only the loaded keys}` over the stored dict and wipes the unloaded spectra. `__setitem__` and `__delitem__` mark only that key. So the facade has no `pop`/`update`/`clear`; removal uses `del self._d[name]`.
- Removing a key that was never loaded marks nothing, so the stored data would be orphaned. Fix: `doc._mark_as_changed(f'spectra.{name}')`, or `d[name] = None; del d[name]`. Both produce `$unset spectra.<name>`. Verified in `probe_empty.py`.
- `ListField(default=None)` stores `[]` for an empty list and loads as `None` when never written, so it distinguishes "no spectra" from "unknown". `MapField(default=None)` is **not yet verified**; do not rely on it (names come from `spectra_keys`, not the digest).
- Names containing `.`, or `__`, or a leading `$`, or empty, cannot be a projection path `spectra.<name>`; fetching one must load the whole `spectra` field (see `with_spectra` in `hiteff.py`, which already applies this rule).
- `_delta()` returns `(set_data, unset_data)`.
- mongoengine's collection name for a class `HE` is `h_e`; irrelevant to the real model, but matters in standalone probes.

## Known residual risk

`doc._data['spectra']` and `doc.to_mongo()` bypass the facade. `to_mongo()` of an excluded document emits `spectra: {}` next to the full `spectra_keys`; it cannot simply omit the key, because `_delta` would then `$unset` changed paths. Mitigation: a test that greps for `_data['spectra']` / `_data.get('spectra')` outside the facade module, and a note in the field's docstring. `to_mongo()` on excluded documents is only used by `save`, which goes through `_delta`.

## Review Focus

- A document loaded by `HitEfficiency.objects` (spectra excluded), edited in a metadata field and saved: the stored spectra must be untouched.
- Adding / removing / renaming one spectrum on an excluded document, then saving: only that key changes in the database; the others survive.
- Removing a spectrum that was never loaded: `$unset spectra.<name>` happens; no orphan data stays in the database.
- A legacy document with no `spectra_keys`: loud (strict) or whole-field fetch (lazy), never "empty".
- `clone()` and copy-on-write of a version with excluded spectra: the copy has every spectrum (the copy-on-write itself is a database-level id swap and does not read the field; `clone` must call `require_complete`).
- A spectrum name containing `.`: set, get and remove all work.
- After Task 4: a reloaded document, a `.only('source')` document and a default-query `Component` can each be saved after a metadata edit without touching the stored `scalars`, `spectra` or attachment data; cloning a document whose attachment data was not loaded raises (or loads it) instead of copying blanks.

## File Structure

- Create `src/bgexplorer/models/spectrafield.py`: `SpectrumNotLoaded`, `Spectra`, `SpectraField`, and the fetch-policy setting.
- Modify `src/bgexplorer/models/hiteff.py`: use `SpectraField`; `spectra_keys` `default=None`; `clean()` re-derives only when replaced or created; mutators via the facade; drop `_check_spectra_loaded`/`_check_spectrum_loaded` and `is_loaded('spectra')` use.
- Modify the strict consumers: `models/termcalc.py` (`:185`, `:288-291`), `models/settings.py` (`:326`), `application/blueprints.py` (`spectra_json`, `:675`), `models/signals.py` (`rebuild_spectra_digests`, `:357`, migration only); `application/documents_api.py` (`left_out`) is Task 4. `application/job_kinds.py` already loads spectra targets with `whole=True` (`_spectrum_target`), so it needs a check, not a change. The hit-efficiency templates read `spectra_keys` and need no change.
- Modify `tests/conftest` (or the test config) to select strict mode.
- Create `tests/test_spectrafield.py`.
- Task 4 removes `is_loaded` / `_query_fields` from `versioning/verdoc.py`, and changes `models/fields.py` (`HasAttachments`), `models/component.py`, `models/hiteff.py` (scalars), `application/documents_api.py`, `docs/development.md` and the tests listed there.

Line numbers in this plan were re-checked against `develop` at `f5e48d4` on 2026-12-03. Re-grep before editing:
`git grep -n -E "is_loaded|_query_fields|_check_spectr|spectra_keys|\.spectra\b" -- 'src/*.py' 'tests/*.py'`.

## Task 1: Facade and field (standalone, with tests)

**Files:** create `src/bgexplorer/models/spectrafield.py`, `tests/test_spectrafield.py`.

**Interfaces:**
- Produces `SpectrumNotLoaded(ValueError)`, `Spectra`, `SpectraField`, `fetch_mode()` returning `'strict'` or `'lazy'`, read from env `BGEXPLORER_SPECTRA_FETCH` (default `lazy`).
- `Spectra` API. Free: `names()`, `in`, `len`, `iter`, `loaded()`, `is_complete()`. Data: `[name]`, `get`, `items`, `values`. Writes: `set`, `remove`, `rename`, `replace`. Also `require_complete()` (raises `SpectrumNotLoaded` unless every named spectrum is present, strict or not; `clone` uses it). No `pop`, `update`, `clear`.

- [ ] **Step 1:** Write tests against a small throwaway `Document` (not `HitEfficiency` yet) with fields `spectra`, `spectra_keys` (`ListField(default=None)`), `spectra_digest`, and a `queryset_manager` excluding `spectra`. Port the 11 probes from the appendix as assertions: new document names, excluded-load strictness, lazy single-spectrum fetch (no dirty mark), metadata save leaves spectra alone, add/remove/rename without loading, wholesale assignment re-derives, legacy document without keys, partial `only('spectra.z')` load, and the `to_mongo` residual-risk case. Add the unloaded-key-removal case and the dotted-name case.
- [ ] **Step 2:** Run it; expect failures (module missing).
- [ ] **Step 3:** Implement from the prototype in the appendix, plus: `remove` on a key not in `_d` calls `doc._mark_as_changed(f'spectra.{name}')`; `_load` of names that cannot be projection paths fetches the whole `spectra` field; `is_complete()`/`require_complete()`; `replace(mapping)` for `__set__`; `fetch_mode()` read at call time (so tests can switch it). `is_complete()` returns False, never raises, when `spectra_keys` was not loaded (a `.only('source')` document): Task 4 relies on this for `clean()` and `document_json`.
- [ ] **Step 4:** Run the tests; expect pass.
- [ ] **Step 5:** Commit.

## Task 2: Wire `HitEfficiency` to the field

**Files:** modify `src/bgexplorer/models/hiteff.py`; tests `tests/test_hiteff.py`, `tests/test_field_defaults.py`.

- [ ] **Step 1:** Change `spectra = SpectraField(HistogramField(allownone=True), required=False, default=dict)`; change `spectra_keys` to `ListField(StringField(), derived=True, default=None)` (grep `tests/test_field_defaults.py` and `tests/test_documents_api.py` for assertions that a new or `.only()` document has `spectra_keys == []`, and update them; `test_field_defaults.py:774` already tolerates a missing key; `docs/api.md:239` says `spectra_keys` names the spectra, which stays true).
- [ ] **Step 2:** Rewrite `clean()`: re-derive `spectra_keys` and `spectra_digest` only if the field was replaced (`_spectra_replaced`) or the document is new (`_created`); otherwise leave them (the facade has kept them current). `check_dbconfig` iterates `self.spectra.loaded()` items (only what is in memory needs checking) and evaluates ROIs only when `spectra.is_complete()` or, in lazy mode, after fetching what the ROIs use.
- [ ] **Step 3:** Rewrite `add_spectrum`, `rename_spectrum`, `remove_spectrum` to call the facade, then `save()`. Delete `_check_spectra_loaded` and `_check_spectrum_loaded` (their callers move to the facade; see Task 3).
- [ ] **Step 4:** Add `HitEfficiency.clone` calling `self.spectra.require_complete()` before `super().clone()`.
- [ ] **Step 5:** Run `tests/test_hiteff.py`, `tests/test_field_defaults.py`, `tests/test_documents_api.py`, `tests/test_app_hiteff.py` (one pytest at a time); fix.
- [ ] **Step 6:** Add the migration step: confirm every stored document has `spectra_keys` (the `add_spectra_digest` migration at `schema.py:492` and `rebuild_spectra_digests` at `signals.py:357` already derive from stored spectra; extend the same pass to write `spectra_keys`, or raise `SCHEMA_VERSION` (`schema.py:41`, now 2) to 3 with a new migration, following the instructions at the top of `schema.py`). Test with a document lacking it.
- [ ] **Step 7:** Commit.

## Task 3: Migrate the call sites and set strict mode in tests

**Files:** `models/termcalc.py:185, 288-291`, `models/settings.py:326`, `application/blueprints.py` (`spectra_json`, `:675`), `models/signals.py`, test config. (`documents_api.left_out` moves to Task 4; `job_kinds.py` already loads whole, only confirm.)

- [ ] **Step 1:** In the test configuration (conftest / the app test fixture), set `BGEXPLORER_SPECTRA_FETCH=strict`. Run the whole suite once; every `SpectrumNotLoaded` is a real call site that reads an excluded spectrum. Fix each by loading with `with_spectra(...)` (already in `hiteff.py`) rather than catching.
- [ ] **Step 2:** Replace each `_check_spectra(…)` / `is_loaded('spectra')` call by the facade equivalent (`name in doc.spectra`, `doc.spectra[name]`, `doc.spectra.require_complete()`).
- [ ] **Step 3:** In production keep the default `lazy` mode so that anything the tests missed logs `lazy-loading spectra [...] of <id>` and still works. Grep the log after a day of use; each warning is a missed `with_spectra`.
- [ ] **Step 4:** Add the guard test that fails if `_data['spectra']` or `.to_mongo()['spectra']` is read outside `spectrafield.py` and `hiteff.py`.
- [ ] **Step 5:** Run the full suite (about 13 minutes; `--ignore=tests/test_browser.py` still takes about that long; set `BGEXPLORER_TEST_MONGODB_URI=mongodb://127.0.0.1:27017`); commit.

## Task 4: Remove `is_loaded` and its supporting machinery

Decided with the user: remove all of it, not only the spectra uses. `_query_fields` is copied from the queryset when a document is loaded, and it does not work in some cases (the user's example: following a reload), so a wrong answer is worse than none. Spectra are now safe through the facade; attachment data is needed in only three places, which check the data itself.

**Everything to delete** (re-grep: `git grep -n -E "is_loaded|_query_fields|_loaded_fields|QueryFieldList" -- 'src/*.py' 'tests/*.py'`):
- `versioning/verdoc.py`: `VersionedDocument.is_loaded`; `'_query_fields'` in `__slots__` (`:353`) and its assignment in `__init__` (`:396`); the `reload` override (`:446`, it only resets `_query_fields`); the `_query_fields` guard in `clone` (`:435`); the `_loaded_fields` recording in `VersionedQuerySet._loaded` (`:65-73`; keep setting `active_version`, fix the docstring that mentions `is_loaded`); `QueryFieldList` and any other import that becomes unused.
- `application/documents_api.py`: the `_query_fields` reading in `left_out` (`:53-66`).
- `models/hiteff.py`: the `is_loaded('scalars')` uses (`:173`, `:207`).
- `models/component.py`: `is_loaded('attachments')` (`:216`, `:242`).
- Tests that call `is_loaded` (list below).

**Replacements.** Read the code at each site first; these are the intended behaviours:

1. **Attachments (`models/fields.py`, `HasAttachments`).** Add `attachments_loaded() -> bool` (true unless some attachment has `data is None`; the default query's `exclude('attachments__data')` leaves it `None`, and a document that is reloaded or loaded whole has it) and `load_attachments()` (`reload()` if not `attachments_loaded()`). Add `HasAttachments.clone` that raises `ValueError("Attachment data was not loaded; load the document with all_fields()")` if not `attachments_loaded()`, then calls `super().clone(...)` (the mixin is listed before `VersionedDocument` in the bases, so `super()` reaches it). `Component.make_specific` and `Component.clone` call `spec.load_attachments()` where they now call `spec.is_loaded('attachments')` / `reload()`. This works after a reload because it looks at the data, not at how the document was loaded.
2. **`VersionedDocument.clone` (`verdoc.py`).** No partial-load guard. The heavy fields are guarded by their owners (`HitEfficiency.clone` calls `spectra.require_complete()` in Task 2; `HasAttachments.clone` above). Accepted consequence: cloning a document loaded with `.only(...)` or `.exclude('spec_entries')` no longer raises, and the copy gets defaults for what was left out. The production clone paths (`job_kinds.clone_document`, `_clone_one`, source-term clone) load whole or load by id; confirm each uses `all_fields()` / `whole=True`, and fix any that does not.
3. **Scalars (`models/hiteff.py`).** `check_dbconfig` loops over `self.scalars` unconditionally (an unloaded map is `{}`, so nothing is checked). `clean()` re-derives `scalars_keys` only if `self._created` or the `scalars` field changed (`any(f == 'scalars' or f.startswith('scalars.') for f in self._get_changed_fields())`), the same rule as `spectra_keys` in Task 2. Otherwise a `.only('source')` document saved after an edit would write `scalars_keys: []`. ROIs are evaluated only when `self.spectra.is_complete()` (Task 2).
4. **`documents_api.left_out`.** Replace by a facade question: a field is left out if it is a `SpectraField` and `not getattr(doc, name).is_complete()`; nothing else is ever left out. `document_json(doc, fields)` already shows only the names in `fields`, which is how `fields_query` (`.only(...)`) results are filtered, and `attachments` are always shown without bytes. `apply_body`'s guard (`:261`) keeps only the spectra check. Accepted consequence: `document_json(doc)` without `fields` on a document loaded with `.only()` now shows defaults for what was left out; its callers (`document_response`, the list route with `asked`) pass whole or default-query documents or `fields`.
5. **`docs/development.md` "Partly loaded documents" (`:62-`) and the docstrings** in `documents_api.py`, `fields.py` and `verdoc.py`: describe the facade, `attachments_loaded()`, and that there is no general partial-load flag.

**Steps:**
- [ ] **Step 1:** After Task 3, `git grep -n -E "is_loaded\('spectra'\)|_check_spectr" -- 'src/*.py'` is empty (it should be, from Tasks 2-3). Tests first: write failing tests for `attachments_loaded` / `load_attachments` / `HasAttachments.clone` (default-query `Component` raises on `clone()`; after `load_attachments()` or `all_fields()` it copies the data; a `reload()`ed document counts as loaded); for `scalars_keys` surviving a save of a `.only('source')` document; and for `left_out` / `document_json` through the facade.
- [ ] **Step 2:** Make the replacements 1-4, then delete the machinery in `verdoc.py`.
- [ ] **Step 3:** Update the existing tests. Delete `tests/test_hiteff.py::test_is_loaded` (`:392`; the facade tests cover spectra and `loaded()`/`is_complete()` replace it). In `tests/test_field_defaults.py` replace `is_loaded('spectra')` (`:156, 162, 234, 337, 351-365, 585`) by `spectra.is_complete()` (or `loaded()` where a subset is asserted) and `is_loaded('attachments')` (`:392, 410, 412`) by `attachments_loaded()`; in `TestOwnedSpecClone` (`:429`) a default-query `Component` with no attachments of its own now clones, so assert the copies of the owned spec carry the attachment data instead of expecting `'partly loaded'`. In `tests/test_app.py` (`:192-215`) change the `loaded()` helper to ask `flask.g.object.spectra.is_complete()` / `attachments_loaded()`. In `tests/test_importexport.py` (`:154`) drop the assertion that cloning a `.exclude('spec_entries')` document raises. Rewrite `TestLeftOut` (`tests/test_documents_api.py:126-148`): keep the whole/unsaved and default-query spectra cases, drop the `.only` and partly-excluded-attachments cases and add a `document_json(doc, fields)` case.
- [ ] **Step 4:** `git grep -n -E "is_loaded|_query_fields|_loaded_fields|QueryFieldList" -- 'src/*.py' 'tests/*.py' docs` finds nothing (docs and the plan file excepted). Run `tests/test_hiteff.py`, `tests/test_field_defaults.py`, `tests/test_documents_api.py`, `tests/test_app.py`, `tests/test_component.py`, `tests/test_owned_specs.py`, `tests/test_importexport.py`, `tests/test_jobs_bulk.py` (one at a time), then the full suite.
- [ ] **Step 5:** Commit (one commit for the attachment helpers and callers, one for removing the machinery, if they separate cleanly).

## Open items

- `MapField(default=None)` load behaviour is unverified (not needed by this design; see above).
- A facade write on a document with excluded spectra (strict mode) saves without re-evaluating the ROIs, because `clean()` evaluates them only when `spectra.is_complete()`. The production paths (`job_kinds._spectrum_target`) load whole, so ROIs stay current; decide in Task 2 whether the mutators should require a complete document.
- Task 4 decides: `clone()` of an `.only(...)` document no longer raises (only spectra and attachment data are guarded).
- Whether `spectra_keys` stays `default=None` forever or the migration lets us return to `[]` (then "unknown" cannot be told from "empty", and the facade could not detect a missing list). Prefer keeping `None`.
- The earlier, unrelated open items still stand: the schema migration timing measurement on a production-sized copy, the `create_version` timing check (decides whether a spectra collection is worth revisiting), and the opt-in `TestAppExamples` decision.

## Appendix: prototype (verified by 11 probes against Mongo)

Condensed from `probe_facade.py`. The digest stub `digest(v)` stands in for `spectrum_digest` of `hiteff.py`.

```python
class SpectrumNotLoaded(ValueError):
    pass


class Spectra:
    """ The only way to reach a document's spectra """
    __slots__ = ('_doc', '_d')
    _reverse_db_field_map = {}      # mongoengine _clear_changed_fields() walks getattr(doc, 'spectra') by path

    def __init__(self, doc, d):
        self._doc, self._d = doc, d

    def names(self):
        keys = self._doc._data.get('spectra_keys')
        if keys is None:
            if self._doc._created:
                return list(self._d)
            raise SpectrumNotLoaded('spectra_keys was not loaded')
        return list(keys)

    __iter__ = lambda self: iter(self.names())
    __len__ = lambda self: len(self.names())
    __contains__ = lambda self, name: name in self.names()

    def _load(self, names):
        missing = [n for n in names if n not in self._d]
        if not missing:
            return
        if fetch_mode() == 'strict':
            raise SpectrumNotLoaded(f'spectra {missing} were not loaded')
        log.warning('lazy-loading spectra %s of %s', missing, self._doc.id)
        proj = {f'spectra.{n}': 1 for n in missing}      # whole field if a name is not projectable
        row = type(self._doc)._get_collection().find_one({'_id': self._doc.id}, proj) or {}
        field = type(self._doc)._fields['spectra'].field
        for n, v in (row.get('spectra') or {}).items():
            dict.__setitem__(self._d, n, field.to_python(v))   # no change mark

    def __getitem__(self, name):
        if name not in self.names():
            raise KeyError(name)
        self._load([name])
        return self._d[name]

    def items(self):
        names = self.names()
        self._load(names)
        return [(n, self._d[n]) for n in names]

    def loaded(self):
        return list(self._d)

    def set(self, name, hist):
        doc = self._doc
        self._d[name] = hist
        if doc._data.get('spectra_keys') is not None:
            if name not in doc.spectra_keys:
                doc.spectra_keys.append(name)
            doc.spectra_digest[name] = spectrum_digest(hist)

    def remove(self, name):
        doc = self._doc
        if name not in self.names():
            raise KeyError(name)
        if name in self._d:
            del self._d[name]       # BaseDict.pop() would mark the WHOLE field changed
        else:
            doc._mark_as_changed(f'spectra.{name}')     # unloaded: else the stored data is orphaned
        if doc._data.get('spectra_keys') is not None:
            doc.spectra_keys.remove(name)
            doc.spectra_digest.pop(name, None)

    def rename(self, old, new):
        hist = self[old]
        self.remove(old)
        self.set(new, hist)


class SpectraField(MapField):
    def __get__(self, instance, owner=None):
        if instance is None:
            return self
        d = super().__get__(instance, owner)
        if d is None:       # BaseDocument.__init__ getattr()s unset fields to apply defaults
            return None
        return Spectra(instance, d)

    def __set__(self, instance, value):
        if isinstance(value, Spectra):
            value = dict(value.items())
        super().__set__(instance, value)
        instance.__dict__['_spectra_replaced'] = True


# On HitEfficiency:
def __init__(self, *a, **kw):
    super().__init__(*a, **kw)
    if not self._created:
        self.__dict__.pop('_spectra_replaced', None)   # set by __set__ while loading from the DB

def clean(self):
    d = self._data['spectra']
    if self.__dict__.pop('_spectra_replaced', False) or self._created:
        self.spectra_keys = sorted(d)
        self.spectra_digest = {k: spectrum_digest(v) for k, v in d.items()}
```

Probe results the prototype passed: new document names from the dict; excluded load answers `names`/`in`/`len` with no query and raises on item access in strict mode; lazy mode does one projected `find_one` and leaves `_changed_fields` empty; a metadata edit saves without touching spectra; `set`/`remove` on an excluded document produce only `$set spectra.<name>` / `$unset spectra.<name>`; wholesale assignment re-derives keys and digest; a legacy document without keys raises, not recurses; `only('spectra.z')` serves `z` and raises for the others; `save()`, `validate()`, `to_json()`, `repr` and `==` build the facade without side effects.
