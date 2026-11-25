# API-first Rework: Overview and Shared Contracts

> **For agentic workers:** This is the index of six plans. Execute them **strictly in the order below** (1 to 6), each with superpowers:subagent-driven-development (recommended) or superpowers:executing-plans. Each plan produces working, tested software on its own. Steps use checkbox (`- [ ]`) syntax.

**Goal:** bgexplorer becomes API-first before beta: every mutation, whether it starts in the UI or in a script, runs as a version-locked job through an API endpoint; there is a document-level API; and table data reaches the browser as typed data, not HTML fragments. On the way, the heavy fields (attachment data, spectra) become invisible to every query that does not ask for them, and the schema gets a version number with explicit migrations.

**Spec:** `docs/superpowers/notes/2026-11-19-prebeta-review.md`, sections 3.1, 4 and 7 (decisions of 2026-11-21, revised 2026-11-23).

## Decisions this plan implements

1. All mutations go through API endpoints and the jobs infrastructure (`EDIT` kind: serial per version, waits on `VersionLockedError`). The UI keeps its own read endpoints for HTML pages; asynchronous data fetches go to API endpoints.
2. HitEfficiency spectra stay inline in the document and in the API contract. The spectra split is deferred; nothing here may expose storage ids, collection names or a spectra id.
3. Token auth and the API-CLI are after beta and are not in these plans. Tests use `LOGIN_DISABLED` and CSRF off, as `tests/test_api_versions.py` does.
4. Table-row fragment endpoints become data endpoints with a `format` parameter (LaTeX/MathJax or plain), rendered by JavaScript. The **template** says how a table looks (`<th data-field=… data-render=…>`); no Python code lists table columns.
5. Bulk endpoints report per-item results and never swallow exceptions.
6. **Schema migrations are explicit** (plan 1). A server only syncs *indexes* at start; a pending data migration stops it with a message naming `bgexplorer-schema upgrade`.
7. **There are no field roles** (plan 2). No `Role` enum, no `bulky=`. A heavy field is excluded by default by one explicit `queryset_manager` where it is declared (`HasAttachments` mixin; `HitEfficiency.objects`); code that needs it says `.all_fields()`. `derived=True` is a keyword on field constructors. Version comparison uses the default projection plus fingerprints (`attachments[].etag`, the new `HitEfficiency.spectra_digest`); `VERSION_BULKY_FIELDS` is deleted.
8. **The API uses the UI's collection names**: `component` (assemblies included), `emission`, `hiteff`, `activation` (and `sourceterm` read/bulk only). A page URL and its API URL share the noun.
9. **Table data lives under the collection**: `/api/v1/versions/<v>/<collection>/tabledata` and `/api/v1/versions/<v>/<collection>/<objid>/tabledata/<table>`. There is no top-level `tables`.
10. Radiopurity: the `GET` search stays synchronous; the import `POST` is a serial `EDIT` job (locking version edits is less disruptive than tying up a worker).

## Verified: `revision` and `modified` track every content change

Audit of 2026-11-21 (script run against a scratch database; the permanent version of it is Task 2 of plan 03):

| Write path | Bumps `revision` and `modified`? | Where |
|---|---|---|
| `doc.save()` (new or changed) | yes | `verdoc.py` `pre_save_post_validation`: `revision += 1`, `modified = now` |
| `doc.save()` with nothing changed | **yes** (revision still +1) | same; so a no-op `PATCH` must skip the save to keep its ETag |
| `Model.select_version(v)....update(...)` single or bulk | yes | `VersionedQuerySet.update` adds `inc__revision`, `set__modified` |
| `doc.update(...)`, `doc.modify(push__attachments=...)`, `doc.modify(pull__attachments__id=...)` | yes | `VersionedQuerySet.update/modify` via `doc._qs` |
| Edit of a document shared with another version (copy-on-write) | yes, on the branch's copy; the other version's copy is untouched | `prepare_edit` plus the above |
| Settings `vsettings.update(set__hiteffdbconfig=...)` | yes | same |
| Raw `bulk_write` in `store_rois` (`hiteff.py:387`) and `SourceTerm` sync (`sourceterm.py:~890`) | yes, they set both explicitly | explicit `$set modified`, `$inc revision` |
| Tag-only changes (branch, merge adopt, delete, restore, archive import) | no, by design: content is unchanged | `control.py`, `maintenance.py`, `archive.py` |
| Reverse-delete `PULL` of a `HitEfficiency` from `SourceTerm.hiteffs` (`verdoc.py:~255`) and `SourceTerm` `stamp` updates (`terms.py:124`) | no | derived `SourceTerm` data only; not user content, accepted |

**ETag decision.** `modified` has millisecond resolution and bulk loops share one `now`, and after a merge a version's copy can be replaced by another version's copy with an equal or lower `revision`. So the ETag of a document is a weak validator over `(_id, revision)`: `W/"<first 16 hex of sha1(f'{_id}:{revision}')>"`. `_id` changes whenever a copy is replaced or split (copy-on-write, merge adopt, import), `revision` changes on every edit of one copy, and hashing keeps the storage id out of the API. `modified` is returned in the body and as `Last-Modified`, and sorts lists. Representations contain only the document; references are `original_id` strings, so a referenced document's change does not change the referrer's ETag.

## Order and dependencies

| # | Plan | Depends on | Maps to review item |
|---|---|---|---|
| 1 | `2026-11-21-api-first-01-schema-version.md` | none | item 1 (schema version, explicit migrations, index sync) |
| 2 | `2026-11-21-api-first-02-field-defaults.md` | 1 (first user of `@migration`; SCHEMA_VERSION 1 to 2) | item 4 (field defaults, derived, spectra digest) |
| 3 | `2026-11-21-api-first-03-api-foundation.md` | 2 | layering fix, ETag, `modified` audit test |
| 4 | `2026-11-21-api-first-04-mutations-via-jobs.md` | 3 | item 5, item 10 (first half) |
| 5 | `2026-11-21-api-first-05-document-api.md` | 2, 3, 4 | item 10 (second half) |
| 6 | `2026-11-21-api-first-06-table-data-endpoints.md` | 5 (reuses `COLLECTIONS` and `fields_query`) | item 11 |

Strictly sequential: plan 2 runs against today's `blueprints.py` and `job_kinds.py` (it removes `loads`/`DEFERRED_FIELDS`/`deferred_fields`); plan 3 is written against the result; plan 6 needs plan 5's collection registry and field selection, and running 5 and 6 one after the other removes the shared edit of `tests/test_app.py::urls()` as a conflict.

Out of these plans, by decision: item 3 of the review (term stamp and calc token; independent, decides the cost of a trivial `PATCH`), items 6-9 and 12 (after beta or hygiene).

## Shared contracts (names are fixed so the plans line up)

Each plan's tasks have `Produces:` blocks that must match this table; where a plan's text and this table differ, **the plan wins** and the "Deviations" section below indexes the difference.

| Module | Name | Signature / meaning | Plan |
|---|---|---|---|
| `bgexplorer/models/schema.py` | `SCHEMA_VERSION`, `BASELINE_VERSION` | `int`: the version this code writes; the version assumed for an existing database with no stored version | 1 |
| | `ensure_schema` | `(*, drop_stale_indexes: bool = True) -> SchemaReport`: **indexes only**; run by every worker at start. Raises `MigrationPendingError` (names `bgexplorer-schema upgrade`) or `SchemaTooNewError` and changes nothing | 1 |
| | `upgrade_schema` | `(*, drop_stale_indexes: bool = True) -> SchemaReport`: runs pending migrations, then `ensure_schema`. Called **only** by the `bgexplorer-schema upgrade` command | 1 |
| | `check_schema` | `() -> SchemaReport`: dry run | 1 |
| | `migration` | decorator `@migration(from_version: int)` registering `(db) -> None` that moves the data from `from_version` to `from_version + 1`; must be safe to run twice | 1 |
| `bgexplorer/versioning/verdoc.py` | `derived_fields` | `(cls) -> tuple[str, ...]`: names of fields declared `derived=True` | 2 |
| `bgexplorer/models/fields.py` | `HasAttachments` | plain mixin class: declares `attachments` and `objects` (excludes `attachments__data`); listed before `VersionedDocument`. Docstring warns that managers do not chain | 2 |
| `bgexplorer/models/hiteff.py` | `HitEfficiency.objects`, `spectra_digest` | default query excludes `spectra`; `spectra_digest` is a derived `MapField(StringField())`, `name -> "<units> <binsunit> <sha1>"`, computed in `clean()`; SCHEMA_VERSION 2 migration backfills it; archive import rebuilds it | 2 |
| *(removed by plan 2)* | `Role`, `fields_with`, `hidden_keys`, `deferred_fields`, `OVERVIEW_FIELDS`, `DEFERRED_FIELDS`, `loads()`, `VERSION_BULKY_FIELDS`, `importexport.DERIVED_FIELDS`, `InlineAttachment.thumbnail` | opt-in to heavy fields is `.all_fields()` at the call site | 2 |
| `bgexplorer/application/documents.py` | `REFERENCED_CLASSES`, `DOCUMENT_CLASSES` | moved from `blueprints.py` and `job_kinds.py` | 3 |
| | `subclass_named` | `(cls, name: str) -> type` | 3 |
| | `load_document` | `(cls, version: str, objid: str, whole: bool = False)`; `whole=True` is `.all_fields()`; raises `LookupError` | 3 |
| `bgexplorer/application/etag.py` | `document_etag`, `check_preconditions` | weak ETag above; `If-Match` gives `412`, `If-None-Match` gives `304` (`NotModified`) | 3 |
| `bgexplorer/application/job_kinds.py` | per-item result | every bulk kind returns `{'results': [{'id': str, 'ok': bool, 'error': str \| None, 'url': str \| None}], 'succeeded': int, 'failed': int}` (plan 5 adds an optional `copy` id) | 4 |
| | kinds (all `EDIT`) | `bulk_delete`, `bulk_clone`, `add_attachment`, `delete_attachment`, `make_specific`, `import_spectrum`, `rename_spectrum`, `delete_spectrum`, `import_item`, `sourceterms_bulk_delete`, `sourceterms_bulk_clone`, `import_documents`, `import_assays` (13); plan 5 adds `save_json` | 4, 5 |
| `bgexplorer/application/documents_api.py` | `COLLECTIONS` | `dict[str, type]`: `component`, `emission`, `hiteff`, `activation`, `sourceterm` | 5 |
| | `document_json` | `(doc, fields: Optional[Sequence[str]] = None) -> dict`: an allowlist built from `cls._fields` | 5 |
| | `fetch_document` | `(cls, version, objid, whole=False)`: `load_document` that raises `APIError(404)` | 5 |
| | `fields_query` | `(qs, fields) -> qs`: `.only(...)`, switching to `.all_fields().only(...)` when a requested field is excluded by default | 5 |
| | `ObjectIdConverter` | URL converter `objid` (24 hex digits); routes use `<objid:objid>` | 5 |
| | `add_document_routes` | `(api) -> None`, called by `app.py` | 5 |
| `bgexplorer/application/tables.py`, `table_api.py`, `static/bgtables.js` | `format_cell` | `(value, fmt: str, href=None) -> dict`, `fmt in {'latex', 'plain'}` (default `plain`); typed cell `{'v', 'text', 'sort', 'href'}` plus type-specific keys | 6 |
| | `bgtables.js` | builds the DataTables `columns` from `th.dataset` (`data-field`, `data-fields`, `data-render`, `data-sort`), a named renderer registry, `ajax.data` sends `fields=`; all renderers HTML-escape | 6 |

## API endpoint summary

The complete list of `/api/v1` endpoints after plan 6 (plan 5 repeats this table under "The API at a glance"; keep them in sync). `<v>` a version name, `<c>` a collection (`component`, `emission`, `hiteff`, `activation`; `sourceterm` where stated), `<objid>` a document's public id (`original_id`, 24 hex digits). "Job" means the route submits an `EDIT` job (`202` and `Location` while it runs, `Prefer: wait` honoured); "sync" means the route answers itself.

| Method | Path | Purpose | Sync / job | Validators | Plan |
|---|---|---|---|---|---|
| GET | `/versions` | list versions | sync | page `ETag` | exists; 3 |
| POST | `/versions` | create a version (`201`) | sync | none | exists; 3 |
| GET | `/versions/<v>` | one version | sync | as plan 3 | exists; 3 |
| PATCH | `/versions/<v>` | change description or flags | job `update_version` | as plan 3 | exists; 3/4 |
| GET | `/versions/<v>/merge` | the merge plan | sync | none | exists; 3 |
| POST | `/versions/<v>/merge` | merge | job `merge` | none | exists; 4 |
| GET | `/versions/<v>/export` | export as a file | job `export_version` | none | exists; 4 |
| POST | `/versions/import` | import (multipart), `201` | job `import_version` | none | exists; 4 |
| DELETE | `/versions/<v>` | delete a version, `204` | job `delete_version` | none | exists; 4 |
| GET | `/jobs`, `/jobs/<id>` | list jobs; one job's state and result | sync | none | exists; 4 |
| POST | `/jobs/<id>/cancel` | cancel | sync | none | exists; 4 |
| GET | `/versions/<v>/<c>` | list: `{items, total, limit, offset}`; `fields`, `limit`, `offset`, `sort` | sync | page `ETag` | 5 |
| POST | `/versions/<v>/<c>` | create (body `type` picks a subclass); `201` + `Location` | job `save_json` | none | 5 |
| GET | `/versions/<v>/<c>/<objid>` | one document, spectra inline | sync | `ETag`, `Last-Modified`, `304` | 5 |
| PATCH | `/versions/<v>/<c>/<objid>` | RFC 7396 merge patch of writable fields | job `save_json` | `If-Match`, `412` when stale | 5 |
| PUT | `/versions/<v>/<c>/<objid>` | replace all writable fields | job `save_json` | `If-Match`, `412` when stale | 5 |
| DELETE | `/versions/<v>/<c>/<objid>` | delete, `204` | job `delete_document` | `If-Match` | 5 |
| POST | `/versions/<v>/<c>/<objid>/clone` | clone | job `clone_document` | none | 5 |
| POST | `/versions/<v>/<c>/bulk/delete`, `/bulk/clone` | many (`{ids}`), `200` with per-item results | job `bulk_delete`, `bulk_clone` (`sourceterm`: `sourceterms_bulk_*`) | none | 5 |
| GET | `/versions/<v>/<c>/tabledata` | rows of a collection for a table; DataTables paging, search, order; `fields`, `format`, `owned`, `type` | sync | page `ETag` | 6 |
| GET | `/versions/<v>/<c>/<objid>/tabledata/<table>` | one object's sub-table: `contributions`, `billofmaterials`, `sourceterms` | sync | page `ETag` | 6 |

`sourceterm` has list, read and bulk delete/clone only (it is derived). Everything else that mutates is a **page route** that submits a plan-4 job (`/explore/<v>/<c>/...`: attachments, make-specific, spectra, import-from-version, file import, radiopurity import); plan 4's table lists them. The page URLs that only read (`GET /explore/...`, `GET /radiopurity`) are unchanged.

## Global Constraints (every plan)

- Run tests with `PYTHONPATH=src BGEXPLORER_TEST_MONGODB_URI=mongodb://127.0.0.1:27017/<db> /home/agent/workspace/.venv/bin/python -m pytest <path> -v` from the repository root of the worktree. The server at 127.0.0.1:27017 is the user's to use. Never run two pytest sessions using the same `<db>` at once; they share the database named in the URI and drop it. Parallel test sessions must use a unique db name. The full suite takes about 14 minutes; run it once at the end of a plan, not per task.
- Tests are `unittest.TestCase` classes using `tests/dbutil.py` and `reset_database()` from `tests/test_app.py`, with the app fixture of `tests/test_api_versions.py`: `create_app(config={'MONGODB_URI': TEST_MONGODB_URI, 'TESTING': True, 'LOGIN_DISABLED': True, 'WTF_CSRF_ENABLED': False})`.
- Existing tests are the regression oracle; change one only where the plan says the behaviour it pins is replaced.
- Layering: `models` and `versioning` import nothing from `application`; `application/job_kinds.py` imports nothing from `blueprints` after plan 3.
- No storage ids (`_id`, collection names, payload ids) in any API request or response. `original_id` is the public identity, as a string.
- Job `params` and `result` are JSON-serialisable only. Uploaded files are passed by path, as `import_version` does.
- Work on a feature branch off `develop`, commit after each task, never push.
- Python 3.13, line length as the surrounding file, no new dependencies.

## Deviations (reported by the plan authors, accepted)

| Plan | Deviation from the contracts above | Consumed by |
|---|---|---|
| 1 | Additions: `SchemaError`, `SchemaTooNewError`, `MigrationPendingError`, `declared_indexes`, `owned_classes`, the `bgexplorer-schema` command (`status`, `upgrade [--keep-stale-indexes]`), a maintenance-page "Update the indexes" button. The registry starts empty; plan 2 registers the first `@migration(1)`. A held lock fails fast. The other command-line tools (`bgexplorer-users`, `-versions`, `-jobs`) call a read-only `require_current_schema()` and refuse an unmigrated or newer database; a static test fails if any module but the `bgexplorer-schema` command can migrate. The review note's stale-index claim for `component._cls_1_children.component_1` was wrong (it is `Assembly`'s) and plan 1 corrects the note. | 2 |
| 2 | `spectra_digest` is a `MapField` keyed by spectrum name, not the flat sorted list of the brief (per-name diff, no sorting, units visible). A spectrum *named* `units` or `str` collapses the diff to one entry (pinned by a test). `SpectrumROI.evaluate` and the termcalc spectrum code (both the all-spectra and the named-spectrum mode) now raise when the spectra they need are not loaded; `with_spectra(query, names)` loads one or a few spectra (used by `load_hiteffs(spectra=name)`, `_check_rois`, `store_rois`). `Component.clone` and `make_specific` reload partial specs. `InlineAttachment.thumbnail` and the stored thumbnails are removed. `hierarchy_level` is `derived=True` (so an import rebuilds it, and the API treats it as read-only). Stray `cache_token`/`calc_token` keys in imported HitEfficiency JSON become ordinary dynamic attributes. 17 existing tests need `.all_fields()` (listed in Task 3). | 3, 4, 5 |
| 3 | `APIError` gains `headers`; `NotModified` subclasses `APIError`; `api.py` gets `error_response`; `etag.py` gets `validator_headers`, `add_validators`; `If-Match` compared weakly. No HTTP endpoint is added. | 5 |
| 4 | `reject_read_only` answers a tag or other read-only version with a 403 whose message says nobody may change it ("you don't have permission"), while a merely locked version is accepted and queued; there is no per-request eager switch (`JOBS_MODE` is deployment config; clients send `Prefer: respond-async` or `wait=N`). Single-item kinds return a one-entry per-item result; helpers `reject_read_only`, `submit_for_json`, `run_items`, `consumed_upload`; `parse_spectrum` moves to `spectrum_files.py`. Adds no `/api/v1` endpoint. | 5 |
| 5 | New kind `save_json`; `clone_document` returns the copy's `id`; `delete_document` takes `if_match`; `item_ok`/`run_items` carry a `copy` id; plan 4's four bulk page routes are replaced by the API; `fetch_document` next to `load_document` (raises `APIError(404)` rather than `LookupError`); list envelope `{items, total, limit, offset}`, `MAX_PAGE` 500; `document_json` reads the private `_query_fields` (a test fails first on a MongoEngine upgrade). | 6 |
| 6 | Field tables return rows `{id, url, class, cells: {path: cell}}`, no `columns`; `order[0][field]` is a field name; `length` 1 to 1000 (default 100, own `MAX_PAGE` in `table_api.py`; `0` and `-1` are `400`); `format_cell` takes an optional `href`; new modules `tables.py`, `table_api.py`, `static/bgtables.js`. | none |

### Cross-plan items to settle at execution time

1. **Plan 4 vs 5 overlap.** Plan 4 builds four bulk page routes that plan 5 replaces. Executing 4 then 5 is correct but wasteful; skip plan 4's bulk-route *tests* that plan 5 deletes if they are done back to back.
2. **Route shadowing.** Plan 5's `<objid:objid>` is a 24-hex converter, so plan 6's static `.../<c>/tabledata` and plan 5's `.../<c>/bulk/...` never match a document route. `TestRouting` (plan 5) and `test_objid_route_unaffected`, `test_tabledata_is_not_an_objid` (plan 6) pin it.
3. **The mixin's base order and subclass inheritance** were verified for `HasAttachments` listed first only; the reverse order and `Assembly` inheriting the manager are covered by plan 2's expected-exclusions table test, not by an experiment.
4. **Behaviour changes needing the user's agreement:**
   - Locked versions: existing edit, delete, clone and settings routes change from a 403 to queueing the job behind the lock (plan 4). Tags and other read-only versions stay a 403, now with a message that says it is a permission matter. Decided.
   - `If-Match` required (428 without it)? Client-chosen ids on create? (plan 5; both default to "no".)
   - Startup runs `ensure_schema` (indexes only) in every worker, stops on an unbuildable index, and needs `dropIndex` privilege when stale-index dropping is on (plan 1).
   - Existing `<ul>` flashes render escaped; new messages are plain text (plan 4).
   - `SpectrumROI.evaluate` and termcalc raise when the spectra they need are not loaded instead of returning empty (plan 2).
   - `bgexplorer-users`, `-versions` and `-jobs` refuse to run on a database that needs a migration or is newer than the code (plan 1).
5. **Unverified by the authors:** plans 1 and 2 had their final code run against scratch databases (plan 1: full suite, 888 passed; plan 2: 45 new tests and the affected files, but not the whole suite after the last fixes, and not with plan 1's real `schema.py`); plans 3 and 4 were run in part or checked against the source; plans 5 and 6 were checked against the source by reading and prototyping only. Expect small fixes (line numbers, helper names) in the first run of each. Also unverified: the digest's cost on the CDMS-sized copy, jobs overhead, cross-process serialisation, CSRF on `/api` from the UI's own JavaScript, DataTables honouring `td data-order`.
