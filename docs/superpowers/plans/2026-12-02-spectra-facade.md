# HitEfficiency.spectra Facade Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Status: designed and prototyped, not implemented.** Parked until `merge/test-suite-shrink` (the branch being merged into `develop`) is working again. Do not start from `test-suite-shrink`; base the work on whatever `merge/test-suite-shrink` becomes once it is fixed, and re-check every line number below against it.

**Goal:** Stop `HitEfficiency.spectra` (about 587 KB per document, 2.35 GB of the 2.5 GB database, 4,202 documents) from being silently read as empty, or silently wiped on save, when it is excluded from a query. Remove the `is_loaded('spectra')` / `_query_fields` concept from the spectra code paths.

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

- Never push; commit per significant change; feature branch off the fixed `merge/test-suite-shrink`.
- Do not modify `/home/agent/workspace`; work in your own worktree.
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

## File Structure

- Create `src/bgexplorer/models/spectrafield.py`: `SpectrumNotLoaded`, `Spectra`, `SpectraField`, and the fetch-policy setting.
- Modify `src/bgexplorer/models/hiteff.py`: use `SpectraField`; `spectra_keys` `default=None`; `clean()` re-derives only when replaced or created; mutators via the facade; drop `_check_spectra_loaded`/`_check_spectrum_loaded` and `is_loaded('spectra')` use.
- Modify the strict consumers: `models/termcalc.py` (`:185`, `:288-291`), `models/settings.py` (`:326`), `application/blueprints.py` (`spectra_json`), `application/documents_api.py` (`left_out`), `application/job_kinds.py`, `models/signals.py`; the hit-efficiency templates read `spectra_keys` and need no change.
- Modify `tests/conftest` (or the test config) to select strict mode.
- Create `tests/test_spectrafield.py`.
- Optionally later: move the attachments partial-load logic out of `VersionedDocument` into `Component` (`make_specific`, `clone` use `is_loaded('attachments')`), so `VersionedDocument` no longer has `_query_fields` / `is_loaded` at all.

Line numbers in this plan come from `merge/test-suite-shrink` on 2026-12-02. Re-grep before editing:
`git grep -n -E "is_loaded|_query_fields|_check_spectr|spectra_keys|\.spectra\b"`.

## Task 1: Facade and field (standalone, with tests)

**Files:** create `src/bgexplorer/models/spectrafield.py`, `tests/test_spectrafield.py`.

**Interfaces:**
- Produces `SpectrumNotLoaded(ValueError)`, `Spectra`, `SpectraField`, `fetch_mode()` returning `'strict'` or `'lazy'`, read from env `BGEXPLORER_SPECTRA_FETCH` (default `lazy`).
- `Spectra` API. Free: `names()`, `in`, `len`, `iter`, `loaded()`, `is_complete()`. Data: `[name]`, `get`, `items`, `values`. Writes: `set`, `remove`, `rename`, `replace`. Also `require_complete()` (raises `SpectrumNotLoaded` unless every named spectrum is present, strict or not; `clone` uses it). No `pop`, `update`, `clear`.

- [ ] **Step 1:** Write tests against a small throwaway `Document` (not `HitEfficiency` yet) with fields `spectra`, `spectra_keys` (`ListField(default=None)`), `spectra_digest`, and a `queryset_manager` excluding `spectra`. Port the 11 probes from the appendix as assertions: new document names, excluded-load strictness, lazy single-spectrum fetch (no dirty mark), metadata save leaves spectra alone, add/remove/rename without loading, wholesale assignment re-derives, legacy document without keys, partial `only('spectra.z')` load, and the `to_mongo` residual-risk case. Add the unloaded-key-removal case and the dotted-name case.
- [ ] **Step 2:** Run it; expect failures (module missing).
- [ ] **Step 3:** Implement from the prototype in the appendix, plus: `remove` on a key not in `_d` calls `doc._mark_as_changed(f'spectra.{name}')`; `_load` of names that cannot be projection paths fetches the whole `spectra` field; `is_complete()`/`require_complete()`; `replace(mapping)` for `__set__`; `fetch_mode()` read at call time (so tests can switch it).
- [ ] **Step 4:** Run the tests; expect pass.
- [ ] **Step 5:** Commit.

## Task 2: Wire `HitEfficiency` to the field

**Files:** modify `src/bgexplorer/models/hiteff.py`; tests `tests/test_hiteff.py`, `tests/test_field_defaults.py`.

- [ ] **Step 1:** Change `spectra = SpectraField(HistogramField(allownone=True), required=False, default=dict)`; change `spectra_keys` to `ListField(StringField(), derived=True, default=None)` (check `test_field_defaults.py:73-74` and the field-defaults plan, which currently expects `[]`; update the assertion and note it in `docs/api.md:235,238`).
- [ ] **Step 2:** Rewrite `clean()`: re-derive `spectra_keys` and `spectra_digest` only if the field was replaced (`_spectra_replaced`) or the document is new (`_created`); otherwise leave them (the facade has kept them current). `check_dbconfig` iterates `self.spectra.loaded()` items (only what is in memory needs checking) and evaluates ROIs only when `spectra.is_complete()` or, in lazy mode, after fetching what the ROIs use.
- [ ] **Step 3:** Rewrite `add_spectrum`, `rename_spectrum`, `remove_spectrum` to call the facade, then `save()`. Delete `_check_spectra_loaded` and `_check_spectrum_loaded` (their callers move to the facade; see Task 3).
- [ ] **Step 4:** Add `HitEfficiency.clone` calling `self.spectra.require_complete()` before `super().clone()`.
- [ ] **Step 5:** Run `tests/test_hiteff.py`, `tests/test_field_defaults.py`, `tests/test_documents_api.py`, `tests/test_app_hiteff.py` (one pytest at a time); fix.
- [ ] **Step 6:** Add the migration step: confirm every stored document has `spectra_keys` (the `add_spectra_digest` migration in `schema.py:492-511` and `rebuild_spectra_digests` in `signals.py:357-379` already derive from stored spectra; extend the same pass to write `spectra_keys`, or add schema version 3). Test with a document lacking it.
- [ ] **Step 7:** Commit.

## Task 3: Migrate the call sites and set strict mode in tests

**Files:** `models/termcalc.py:185, 288-291`, `models/settings.py:326`, `application/blueprints.py` (`spectra_json`), `application/documents_api.py` (`left_out`: ask the facade whether it is complete), `application/job_kinds.py`, `models/signals.py`, test config.

- [ ] **Step 1:** In the test configuration (conftest / the app test fixture), set `BGEXPLORER_SPECTRA_FETCH=strict`. Run the whole suite once; every `SpectrumNotLoaded` is a real call site that reads an excluded spectrum. Fix each by loading with `with_spectra(...)` (already in `hiteff.py`) rather than catching.
- [ ] **Step 2:** Replace each `_check_spectra(…)` / `is_loaded('spectra')` call by the facade equivalent (`name in doc.spectra`, `doc.spectra[name]`, `doc.spectra.require_complete()`).
- [ ] **Step 3:** In production keep the default `lazy` mode so that anything the tests missed logs `lazy-loading spectra [...] of <id>` and still works. Grep the log after a day of use; each warning is a missed `with_spectra`.
- [ ] **Step 4:** Add the guard test that fails if `_data['spectra']` or `.to_mongo()['spectra']` is read outside `spectrafield.py` and `hiteff.py`.
- [ ] **Step 5:** Run the full suite (about 459 s on `test-suite-shrink`); commit.

## Task 4: Remove `is_loaded('spectra')` from `VersionedDocument` (optional follow-up)

- [ ] After Task 3, `git grep -n "is_loaded('spectra')\|is_loaded(\"spectra\")"` should be empty. `is_loaded` / `_query_fields` / `__slots__` in `verdoc.py` remain only for attachments. Moving that into `Component` (`make_specific`, `clone`) is a separate change; do it only if the user still wants `VersionedDocument` free of partial-load machinery.

## Open items

- `MapField(default=None)` load behaviour is unverified (not needed by this design; see above).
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
