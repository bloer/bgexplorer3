# Pre-beta code review (2026-11-19)

Scope: structure, caching, files-per-feature / merge conflicts, schema, best practices, test health.
Method: static reading of `src/`, git-history replay (217 commits, 20 merges re-run with `git merge-tree`),
and measurements on `scripts/standard_scenario.py` (16k SourceTerms, 2000 hit efficiencies, 501 components)
and a copy of the CDMS database (2.6 GB, 40.7k terms). No repo code was changed.

"Before beta" = changes a schema, an API/response contract or on-disk data, which get expensive once users have data.
"After beta" = code motion or internal cleanup that can be done any time.

## Summary

| # | Finding | Tag | Effort |
|---|---|---|---|
| 1 | Add `schema_version` + index-sync step; drop stale indexes | **before** | S |
| 2 | Move HitEfficiency spectra/`extra_metadata` out of the main document (branch/delete time scales with spectra volume) | **deferred** (decision 2026-11-21): API contract stays inline; split later in the backend, see 3.1 and 7 | L |
| 3 | Make the term stamp cover hit-efficiency content; shrink what bumps the calc token to settings only | **before** (touches stored `stamp`) | M |
| 4 | Declare field roles (derived / hidden / overview / listed) once on the model | **before** | S-M |
| 5 | Bulk endpoints swallow exceptions and still report success | **before** (response contract) | S |
| 6 | Delete dead cache code (`_results_cache`, `_cached`), merge cache layers, move cache infra out of `sourceterm.py` | after | M |
| 7 | View registry + split `blueprints.py` / `signals.py` / `app.py` | after (do `budget/__init__` fix now) | M-L |
| 8 | Test infrastructure: `conftest.py`, autouse cache reset, xdist | after (conftest before) | M |
| 9 | Hygiene: `.orig` files, `v1/`, flake8 config, stale branches | now | S |
| 10 | API-first: route every UI mutation through jobs + version locks; add a document-level API (section 7) | **before** (response/URL contract) | L |
| 11 | Table-row HTML-fragment endpoints become data endpoints rendered in JS, with a `format` parameter (section 7) | **before** (response contract) | M |
| 12 | Token auth for the API; API-CLI for version cloning and bulk import/export | after (decided) | M |

## 1. Caching: how much is real?

### Layers, and what each one actually buys (measured)

Scenario: root assembly of the standard scenario (4392 terms in the root's table), warm Mongo on localhost.

| Situation | term_table | table | dashboard | BoM | total |
|---|---|---|---|---|---|
| Everything cold | 6.5 s | 0.28 | 0.16 | 5.2 | 12.1 s |
| Everything warm | 0.001 | 0.001 | 0.001 | 0.001 | 4 ms |
| Table+filtered layers dropped, **term cache warm** | 0.46 | 0.15 | 0.11 | 2.6 | 3.3 s |
| Filtered layer dropped only | 0.001 | 0.10 | 0.10 | 2.56 | 2.8 s |
| After editing a leaf's comment (no effect on results) | 0.18 | 0.29 | 0.15 | 5.3 | 5.9 s |
| After editing one assay rate | 0.16 (18 of 4392 terms recomputed) | 0.27 | 0.13 | 5.2 | 5.7 s |
| After re-saving one hit efficiency, unchanged | **7.5** | 0.33 | 0.14 | 4.5 | **12.5 s** |
| After re-saving version settings, unchanged | **7.0** | 0.27 | 0.12 | 5.1 | **12.5 s** (and the save itself took 18.8 s) |

Answers to the specific questions:

* **Per-term stamp + `_term_cache`: earns its keep.** It turns an edit's cost for `term_table` from ~7 s into 0.16 s, and recomputes exactly
  the affected terms (18 of 4392 for an assay edit, 0 for a comment edit). This is the one layer that survives edits.
* **Version `cache_token` layers (`tables`, `filtered`, `spectra`, ETag) are wiped by every edit.** In a read-mostly deployment (tags, browsing)
  they persist and the 4 ms warm path is great. During editing they are rebuilt every time, i.e. the "frequently recreating the
  whole version cache" worry is true for these layers, but only for the cheap ones: `table` and `dashboard` recompute in ~0.1 s from a warm
  term table; the `tables` layer saves ~0.1 s per request.
* **The expensive thing that is not incrementally cached is the BoM (2.6-5 s), and that is a compute problem, not a caching one.**
  Profile: 5328 `TermTable.total()` calls spend ~5 s in `bilinear_sum` (~1 ms each), and ~3.6 s is N+1 lazy dereferencing
  (`_lazy_load_refs`, 625 calls) inside `_component_cells`. Batch-loading the referenced documents and vectorising `bilinear_sum`
  across rows would take more off the BoM than any cache work, and the BoM rows endpoint is also the biggest HTTP response (1.3 MB, 1.2 s warm).
* **The calc token is the one real design problem.** Anything other than a SourceTerm/Component/EmissionSpec bumps the version-wide `CalcToken`:
  one hit efficiency (of 2000) or a no-op settings save discards every cached term record. Cost: 7 s for the next view of this
  16k-term scenario, and on CDMS-sized data much more. `update_hiteff` already re-saves exactly the SourceTerms that use the changed hit
  efficiency, so putting the hit efficiency's id and revision (or content digest) into each term's stamp makes the token redundant
  for hit efficiencies; the token would then cover only genuine global inputs (display units, ROI definitions). This changes the stored
  `stamp`, so do it before beta.
* **Two hashes for the same job.** `SourceTerm.stamp` (`content_stamp`, sha1) and `sync_sourceterms._digest` (sha1 of JSON) both answer
  "did this term change?". They should be one function.
* **`_results_cache` / `_cached` are dead.** No production caller (only `tests/test_admin.py`); it still takes a byte budget and an entry in
  `ResultsCache.instances` and the purge loops. Delete.
* **Token round-trips are cheap locally** (warm request: 4 `get_cache_token` DB calls, ~1 ms each in total), but each cache lookup does one
  and the ETag adds up to 3 more. On a remote Mongo this is 4-10 round trips per request; memoise the token per request (`flask.g`).
* **ETag/304**: pages 20-50 ms full vs 5-8 ms 304; BoM rows 1226 ms vs 8.7 ms. Worth keeping, mostly for the BoM and for big pages.

### Recommended cache simplification

1. Keep `_term_cache` and the per-term stamp (the only layer with incremental value).
2. Fold the stamp/digest into a single `content_stamp`; include hit-efficiency identity in it; reduce `CalcToken` to a settings digest
   (or store that digest in the settings document and delete the `CalcToken` collection and `_replace_calc_token` hook).
3. Replace `_table_cache`, `_filtered_cache`, `_spectra_cache` (and the dead `_results_cache`) with one `ResultsCache`
   keyed by `(version cache_token, view, args)`, with a separate byte budget only for spectra.
4. Move `ResultsCache` and the token/purge bookkeeping out of `models/sourceterm.py` into e.g. `models/cache.py`;
   `budget/terms.py` and `grouping.py` currently import the private `_cache_key`/`_ref_id`.
5. Remove the six hand-placed `settings.touch(..., terms_only=True)` calls in `signals.py` by deriving "terms only" from the class
   (`VERSION_TOUCH_TERMS_ONLY` already exists); a forgotten call today means silently stale results.
6. Memoise tokens per request; stop `GET`s writing stamps (`terms.py:124` backfill) once a migration step (see 2) fills them.

## 2. Files per feature and merge conflicts

Evidence from history: median commit touches 2 files, but features that add a view or derived field touch 11-63 (jobs 63, caching 18,
BoM 11, `confidence_rating` 7). 6 of 20 historical merges conflicted; hot spots: `blueprints.py` (3 of 6),
`app.py`, `view_sourceterms.html`, `sourceterm.py` (2 each), and `budget/__init__.py` (re-export + `__all__`).
Co-change pairs: `signals.py`+`sourceterm.py` (10), `emissionspec.py`+`sourceterm.py` (8), `hiteff.py`+`sourceterm.py` (8).

Root causes and fixes:

* **Field roles live in four hand-kept lists**: `api.py HIDDEN_FIELDS`, `importexport.py DERIVED_FIELDS`, `blueprints.py OVERVIEW_FIELDS/DEFERRED_FIELDS`,
  `sourceterm.py _LISTED_FIELDS`. A new derived field must be added to the right subset of each; missing one leaks into export or the API
  silently. Put roles on the model (e.g. field metadata or a class-level `FIELD_ROLES`) and derive all four. **Before beta**: it
  is the thing that decides which fields are serialized.
* **`budget/__init__.py` lists every name twice** (import and `__all__`) so two people adding views conflict twice. Import submodules
  instead of re-exporting names. Trivial, do now.
* **No notion of "a component view".** A view is a route in `CollectionViews._create_endpoints` (319-726, 407 lines, complexity 83),
  guarded by `issubclass(Component)`, plus a hard-coded tab in `viewbase.html`. Introduce a small registry
  (`@view(applies_to=Component, tab=...)`) like `jobs/kinds.py`, which is the one extension point that already works well (a new job
  kind is ~1 file). Split `blueprints.py` into per-feature modules; keep endpoint names (templates and `has_diff_page` depend on them).
* **`signals.py` is three isinstance chains** (post_save/pre_delete/post_delete); each new derived class edits all three. Use
  per-class registration (`@on_save(Component)`).
* **`create_app` is 304 lines** mixing wiring, ETag logic (conflicted in two merges), template filters and error handlers. Move ETag/page state to
  `application/etag.py`, filters/globals to `application/templating.py`.
* **`models/sourceterm.py` (917 lines, churn 24 in 120 commits) is the gravity well**: document, sync, caches, hiteff index, unit audit.
  Split into `sourceterm` (document), `sourceterm_sync`, `cache`, `hiteffindex`. Do this when no long-lived branch exists
  (`merge-unit-cleaning` conflicts in `signals.py`, `sourceterm.py`, `versioning/control.py`).
* `edit_emissionspec.html` and `edit_hitefficiency.html` are near-duplicates; share a partial. Inline CSS/JS in `view_billofmaterials.html` should
  move to `static/`.

## 3. Schema and data (measured on the CDMS copy)

1. **HitEfficiency documents average 620 KB** (spectra and `extra_metadata` inline). Branching writes `$addToSet` on every document in the
   version: 25 s for CDMS, 15 s of it HitEfficiency; delete 10.7 s. On a slimmed copy the tag update is 0.19 s (vs 9.7) and the pull 0.13 s (vs 12.2),
   i.e. 50-90x. Cost grows with spectra volume. Moving spectra into their own collection keyed by `(original_id, revision)` is the biggest schema win and the
   hardest to do after users have data.
   Mechanism (measured on the CDMS copy, 16 GB WiredTiger cache so no disk reads): one `$addToSet` over all 4202 HitEfficiencies takes 4-9 s and
   WiredTiger writes 1.9-3.0 GB per pass (the collection is 2.6 GB), with ~0 MB read. An update that changes the document's size (an array
   growing or shrinking, a longer string) is journaled as a whole new document: 600 docs of 620 KB = 79 MB journal, 0.55-0.78 s. An update
   that keeps the size (`'A'` to `'B'`) is journaled as a small delta: 0.1 MB, 0.11-0.16 s, ~5x faster; setting a field to its current value
   is skipped (`nModified=0`). Preallocating room for tags (MMAPv1-style padding, removed in MongoDB 4.2) does not apply. The fix is to
   make the documents small, not to make the tag field cheaper.
   Source for the mechanism (read from `mongodb/mongo` master, `wiredtiger_record_store.cpp`, not from a manual page; there is no
   user-facing documentation of this): `_updateWithDamages` applies same-size in-place updates through `WT_CURSOR::modify`; for other
   updates `wtUpdateRecord` rewrites the whole record, and only tries to compute a diff (`wiredtiger_calc_modify`) when
   `!_isLogged && len > kMinLengthForDiff` ("documents larger than 1KB, up to 16 changes representing up to 10% of the data"; the code
   comment says logged tables are skipped because WT recovery is not trusted with non-idempotent operations). The page-level layer is
   documented: WiredTiger's block manager "is a no-overwrite system" (source.wiredtiger.com arch-block). **Caveat:** the measurements
   above are from a standalone mongod, whose tables are logged, so the diff path is off.
   **Replica-set re-measurement (single-node `rs0`, 600 real HitEfficiencies, 0.63 MB each):** the 79 MB journal amplification
   disappears (0.2 MB, same as a same-size update), but wall time does not: `$addToSet`/`$pull` of a tag takes 0.7-1.2 s (standalone
   0.5-0.7 s) against 0.2-0.3 s for a same-size `$set` (standalone 0.1-0.2 s), i.e. still ~3-4x, about 1-2 ms per document. So the
   rewrite cost is real but modest, and the standalone-derived 50-90x figures overstate it for a replica-set deployment. Not measured:
   checkpoint load, and a replica set with secondaries (each rewrite also goes through the oplog and replication).
   **Decision (2026-11-21): defer the split.** The remaining cost only hits whole-version operations (branch, delete, merge), users
   should not have to know about it, and the other benefits (copy-on-write copying 600 KB per revision, I/O when projecting spectra
   out of reads) are unmeasured. Trigger to revisit: branch or merge time on production data above an agreed bound. Keep the later
   migration cheap: do item 1 (`schema_version`, index sync, backfill step) first, and keep storage out of the API contract (section 7).
   Only HitEfficiency is large: every other collection averages 0.9-1.7 KB
   (source_term 1.1 KB), where 20k same-size updates take 0.3 s and the rewrite cost is irrelevant.
   Cost of the post_save handlers (standard scenario, local mongod): leaf save 0.04-0.09 s (18-32 commands), level-2 assembly 0.24 s,
   assay rate edit 2.1 s (60 updates, 0.05 s inside mongod), root assembly save 8.6 s (550 commands but only 1.35 s inside mongod; 3 updates;
   the rest is Python: reading and hydrating all 4392 terms, `SourceTerm.derive` x4392, lazy reference loading). So reducing the number of
   *writes* in the handlers gains little; the lever is skipping the rebuild when no term-relevant field changed (a comment edit on the root
   currently re-derives everything) and replacing the 500+ per-document reads with batched loads.
   If spectra are moved out later, key them by a payload id shared between revisions: copy-on-write edits then also stop copying 600 KB per revision. `load_hiteffs(..., spectra=False)` already separates the two access patterns. Also decide which
   fields of the `DynamicVersionedDocument` HitEfficiency are fixed before beta.
2. **No `schema_version` and no migrations.** Add a one-document `version_info` collection and a startup function that runs `ensure_indexes`
   and drops indexes not in `meta`. Stale indexes already exist in real DBs (`source_term`: `assemblyPath_1`, `placement_ids_1`, `source.id_1`), so every
   deployment already differs. (`component._cls_1_children.component_1` is declared by `Assembly` and is not stale.) Data migrations are never run by the
   server, only by `bgexplorer-schema upgrade`; the server only syncs indexes and refuses a database that needs a migration or is newer. That is where
   one-time backfills (term stamps) belong, and where legacy `.npz` array decoding could be retired. The `source__id` query (`sourceterm.py:261`) is dead
   code: nothing passes an `EmissionSource`, so `source.id_1` is dropped and no index is added. Implemented: `models/schema.py`, plan 1.
3. **SourceTerm stays persisted.** 54 MB vs 2.6 GB for hit efficiencies, so storage is not the issue; cost is maintenance:
   full rebuild 145 s (3.6 ms/term), saving the top assembly 26 s, `update_hiteff` saves terms one at a time and scans all terms per hit
   efficiency (86 ms each). Make `update_hiteff` bulk, and make `rebuild_sourceterms` build-then-swap
   (it deletes then regenerates, so readers can see an empty or partial version). No-op save of settings takes 18.8 s on the standard scenario:
   skip the rebuild when nothing relevant changed.
4. `version_record`/`calc_token` hot docs are fine (0.36 ms per touch). Largest document measured 620 KB; inline attachments are the
   likeliest route to the 16 MB limit.
5. Unexplained: repeated `Error calculating livetime for HitEfficiency ... (Pb210, ...)` when rebuilding the CDMS copy; check against the source DB.

## 4. Other structural and best-practice items

* **Error handling (before beta, response contract):** `blueprints.py:517, 533, 710, 723` use `except Exception: pass` in bulk delete/clone,
  so locked versions, permission errors and validation failures vanish and the response claims success. Return per-item results.
* **Dead/non-atomic code:** `update_placement` ("this doesn't work!!", never connected); `update_parent` recurses up the tree synchronously inside
  the request; circular-reference checks for assemblies are TODOs (`component.py:305-330`).
* **Import-time side effects:** signals connected at import without `sender`; `archive.configure(...)` at import; `blueprints.py:221`
  monkey-patches `get_or_404` onto the shared QuerySet class per `CollectionViews`; `app.py:121` uses `importlib.metadata` after
  `import importlib` only (works because another module imports it); `bgexplorer_version()` re-reads metadata per call.
* **Process-local caches:** with several workers each keeps its own copy and its own token view; fine now but worth a line in the deployment docs.
* **Security hygiene:** auth guards and CSRF handling look sound; no login rate limiting, a broad `except Exception` in merge rollback
  (`versioning/control.py:440-465`), `jobs.py:325 cancel` checks visibility before role.
* **Packaging/ops:** unpinned dependencies, Python 3.12 in one place and 3.13 in another, no lint step in CI (flake8: 541 findings,
  211 of them F-class: 73 unused imports, 19 unused variables, 116 star-import warnings; 186 long lines), AGENTS.md says Docker is "not yet implemented" but a Dockerfile exists.
* **Hygiene:** untracked `*.orig` files (6) and `v1/` (contains `auth.cfg`; check for secrets before `git add -A`); add `*.orig`/`*.rej` to `.gitignore`;
  most "unmerged" branches are already patch-merged (`git cherry`): only `feature/snolab7tower-import` and `merge-unit-cleaning` carry unique work.

## 5. Test health

* 739 test functions (838 test items plus 650 subtests), ~16k lines, 58 files. Full serial run on a fresh DB: **838 passed, 5 skipped,
  0 failures in 14 min** (wall 14m04s, but only ~3m15s user CPU: the rest is waiting on Mongo, sleeps and lock/job timeouts, so the suite parallelises well).
  The slowest single tests are ~2.3 s each, so the time is a long tail of many 0.5-2 s tests rather than a few outliers.
* No `conftest.py`: `create_app(config=...)` repeated in 13 places; DB setup/teardown boilerplate in ~94 and ~39 places. Seven files clear global
  caches by hand, and nothing does it automatically, so a new test that forgets leaks cache state. Several tests read private cache state
  (`_term_cache`, `_table_cache`, `ResultsCache.instances`), so the cache refactor above will break them: add the autouse fixture first.
* Real sleeps in `test_merge.py`, `test_jobs_runner.py`, `test_lock_leases.py` (up to 1.8 s) are a flake risk; use injectable clocks or events.
* No DB-free fast path (mongomock can't do `$merge`). pytest-xdist with a per-worker database name is the cheapest way to cut the run time.
* Coverage and reversed-order runs were not completed.

## 6. Suggested order

1. Now (hours): `.gitignore` + delete `.orig`; fix `budget/__init__.py`; delete `_results_cache`/`_cached`; `conftest.py` with autouse cache reset; per-request token memo.
2. Before beta (days): schema_version + index sync + stale index drop; stamp covering hit-efficiency identity and calc token reduced to settings;
   one `content_stamp` function; field roles on the model; the API-first rework and table-data endpoints (section 7, which also
   covers bulk-endpoint error reporting). The HitEfficiency spectra split is deferred (3.1).
3. After beta (weeks): single results cache and `models/cache.py`; view registry and `blueprints.py` split; per-class signal registration;
   `update_hiteff` bulk and build-then-swap `rebuild_sourceterms`; BoM compute (batch dereference, vectorised `bilinear_sum`); test fixtures and xdist;
   token auth and the API-CLI (section 7); the spectra split if its trigger is reached.

## 7. API-first rework (decisions of 2026-11-21 and proposed order)

### Principle (decided)

bgexplorer is API-first: every mutation goes through an API endpoint, including those the UI initiates, unless there is a good reason
otherwise. The UI keeps its own read endpoints that return HTML pages. Asynchronous data fetches also go to API endpoints.

### Where things stand (verified in `application/api.py`, `job_kinds.py`, `blueprints.py`)

* The `/api/v1` version endpoints (`create_version`, `update_version`, `merge_version`, `export_version`, `import_version`,
  `delete_version`) do take version locks and run as jobs: `submit_for_api` returns 202 + `Location` and honours `Prefer: wait`;
  kinds are `EDIT` (serial per version, retry while `VersionLockedError`) or `WHOLE` (serial and exclusive). The UI uses the same
  kinds through `submit_and_redirect` for document save, delete, clone, version settings and rebuild.
* There is **no document-level API**: nothing under `/api/v1` creates, reads, updates or deletes a component, spec, hit efficiency etc.
* These UI mutations run directly in the request thread, so they bypass both jobs and `_enforce_writable`'s lease handling
  (a locked version gives a plain error or, in the bulk routes, silent success): `bulk/delete` and `bulk/clone` (`except Exception: pass`,
  `blueprints.py` ~510-535), `attachments/add|delete` (~589-620), `makespecific` (~641), `sourceterms/bulk/delete|clone` (~702-725),
  `spectra/import|rename|delete` (~920-960) and `import_from` (~402).
* `application/job_kinds.py` imports from `blueprints` and `forms`, so the layer that should be below the views depends on them. Move the
  shared pieces (`CollectionViews.DEFERRED_FIELDS`, `REFERENCED_CLASSES`, `subclass_named`, form helpers) down before adding kinds.

### Contract decisions

* **Spectra stay inline** in the HitEfficiency representation (see 3.1). Make the contract split-proof now, which is cheap:
  opaque ids and ETags (never storage ids or collection names; the ETag of a version comes from its `VersionRecord`); sparse fieldsets
  (`?exclude=spectra` or `?fields=`) on read endpoints, also useful for list views; defined write semantics for an omitted `spectra`
  field (unchanged on `PATCH`, replaced on `PUT`); any later separate spectra access is a new endpoint, never a change to the inline shape.
* The version archive is already a second inline contract: `manifest.json` (with `format_version`, currently 1) plus one Extended JSON
  document per line per collection. After a later split, export joins and import splits, with no format-version bump.
* **Authentication:** token auth is post-beta unless it would make API tests significantly harder. It should not: the tests already run with
  `LOGIN_DISABLED` and CSRF off, and `wants_json()` is `request.path.startswith('/api/')`. Avoid adding steps that users will miss.
* **API-CLI** (subset of endpoints, mainly version cloning and bulk import/export) is post-beta.
* **Bulk endpoints** return per-item results (id, status, error) instead of swallowing exceptions; this is item 5 and part of the API contract.

### Fragment endpoints become data (decided: item 11)

Inventory of endpoints that return HTML fragments: `overview_data` (`blueprints.py:340`), `billofmaterials_rows` (628), the results
table (~870-881) and `sourceterm_data` (664), plus the picker fetch in `forms.html:45-49`. Most are table rows. `table_rows()`
(`blueprints.py:44`) renders a template and parses the HTML back into `[html, sort]` cells, so the data exists before it is rendered.
`results_table.html` bakes LaTeX (`\({:LS}\)`) into the HTML and `static/bgplots.js:928-940` injects it and calls MathJax. The bill of
materials result is already typed cells. Target: endpoints return typed values (number with uncertainty, unit, link target, sort key),
take a `format` parameter (LaTeX/MathJax or plain), and JavaScript renders the cells. This also removes the per-row template rendering cost.

### Proposed order (mine, not yet agreed)

1. Item 1 first (`schema_version`, index sync): later steps may change stored data, and it is the home for backfills.
2. Item 4 (field roles on the model): the document serializer, validation and the data endpoints all need to know which fields are
   derived, hidden, listed or shown in overviews. Item 3 (stamp and calc token) is independent and can run in parallel, but it decides
   which edits trigger a rebuild, which sets the cost of a document-level `PATCH`.
3. Move the shared pieces below `blueprints.py` (above) and put the document API in its own package rather than in `blueprints.py`,
   so it does not conflict with the later `blueprints.py` split.
4. Mechanical step: route the direct mutations listed above through jobs (`EDIT` kind) with per-item results. This closes the
   lock/job gap without waiting for the document API and fixes item 5.
5. Document-level API (create, read, patch/put, delete, clone per class) with sparse fieldsets, ETags/`If-Match`, and the same job kinds;
   then switch the UI forms to post to it, keeping `submit_and_redirect` for the redirect behaviour.
6. Table-data endpoints and the JavaScript renderers (item 11). This can start once item 4 exists and is independent of 5.
7. After beta: token auth, API-CLI, view registry and `blueprints.py` split.

### Still unverified

Whether `update_assembly` can skip the rebuild when no term-relevant field changed (this sets the cost of a trivial `PATCH`); where the
`If-Match` ETag for a single document comes from (`original_id` + revision?); job overhead on a trivial edit; serialisation of serial
jobs across several worker processes; CSRF behaviour under `/api` when called from the UI's own JavaScript.

## Scratch data

Measurements used scratch DBs `bgx_review_cache` (built with `scripts/standard_scenario.py --clean`), `bgx_review_schema` (CDMS copy),
`bgx_review_structure` and `bgx_review_testhealth`, plus a throwaway single-node replica set. All were dropped on 2026-11-21. The
existing CDMS and profiling DBs were not modified.
