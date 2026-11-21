# API-first Rework: Overview and Shared Contracts

> **For agentic workers:** This is the index of six plans. Execute them in the order below, each with superpowers:subagent-driven-development (recommended) or superpowers:executing-plans. Each plan produces working, tested software on its own. Steps use checkbox (`- [ ]`) syntax.

**Goal:** bgexplorer becomes API-first before beta: every mutation, whether it starts in the UI or in a script, runs as a version-locked job through an API endpoint; there is a document-level API; and table data reaches the browser as typed data, not HTML fragments.

**Spec:** `docs/superpowers/notes/2026-11-19-prebeta-review.md`, sections 3.1, 4 and 7 (decisions of 2026-11-21).

## Decisions this plan implements

1. All mutations go through API endpoints and the jobs infrastructure (`EDIT` kind: serial per version, waits on `VersionLockedError`). The UI keeps its own read endpoints for HTML pages; asynchronous data fetches go to API endpoints.
2. HitEfficiency spectra stay inline in the document and in the API contract. The spectra split is deferred; nothing here may expose storage ids, collection names or a spectra id.
3. Token auth and the API-CLI are after beta and are not in these plans. Tests use `LOGIN_DISABLED` and CSRF off, as `tests/test_api_versions.py` does.
4. Table-row fragment endpoints become data endpoints with a `format` parameter (LaTeX/MathJax or plain), rendered by JavaScript.
5. Bulk endpoints report per-item results and never swallow exceptions.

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
| 1 | `2026-11-21-api-first-01-schema-version.md` | none | item 1 |
| 2 | `2026-11-21-api-first-02-field-roles.md` | none (run after 1 so backfills have a home) | item 4 |
| 3 | `2026-11-21-api-first-03-api-foundation.md` | none (run after 2) | layering fix, ETag, `modified` audit test |
| 4 | `2026-11-21-api-first-04-mutations-via-jobs.md` | 3 | item 5, item 10 (first half) |
| 5 | `2026-11-21-api-first-05-document-api.md` | 2, 3, 4 | item 10 (second half) |
| 6 | `2026-11-21-api-first-06-table-data-endpoints.md` | 2, 3 | item 11 (can run in parallel with 5) |

Out of these plans, by decision: item 3 of the review (term stamp and calc token; independent, decides the cost of a trivial `PATCH`), item 6-9 and 12 (after beta or hygiene).

## Shared contracts (names are fixed so the plans line up)

Each plan's tasks have `Produces:` blocks that must match this table exactly; a plan that needs a different signature changes this table in the same commit and says so.

| Module | Name | Signature / meaning | Plan |
|---|---|---|---|
| `bgexplorer/models/schema.py` | `SCHEMA_VERSION` | `int`, the version this code writes | 1 |
| | `ensure_schema` | `(*, drop_stale_indexes: bool = True) -> SchemaReport`; creates indexes from the models' `meta`, drops indexes not declared there, runs pending migrations, stores the version in collection `version_info` (document `_id: 'schema'`) | 1 |
| | `migration` | decorator `@migration(from_version: int)` registering a function `(db) -> None` that moves the data from `from_version` to `from_version + 1` | 1 |
| `bgexplorer/models/roles.py` | `Role` | `enum.Enum`: `DERIVED`, `HIDDEN`, `OVERVIEW`, `LISTED`, `BULKY` | 2 |
| | `fields_with` | `(cls, role: Role) -> tuple[str, ...]`; dotted names allowed for `BULKY` (e.g. `'attachments.data'`) | 2 |
| | `deferred_fields` | `(cls) -> tuple[str, ...]`: what `CollectionViews.DEFERRED_FIELDS` is now, derived from the roles | 2 |
| `bgexplorer/application/documents.py` | `REFERENCED_CLASSES`, `DOCUMENT_CLASSES` | moved from `blueprints.py` and `job_kinds.py` | 3 |
| | `subclass_named` | `(cls, name: str) -> type` | 3 |
| | `load_document` | `(cls, version: str, objid: str, whole: bool = False)`; raises `LookupError` | 3 |
| `bgexplorer/application/etag.py` | `document_etag` | `(doc) -> str`, the weak ETag above | 3 |
| | `check_preconditions` | `(doc, request) -> None`; raises `APIError(412)` on a failed `If-Match` and `APIError(304)`-style via `NotModified` on `If-None-Match` | 3 |
| `bgexplorer/application/job_kinds.py` | per-item result | every bulk kind returns `{'results': [{'id': str, 'ok': bool, 'error': str \| None, 'url': str \| None}], 'succeeded': int, 'failed': int}` | 4 |
| | kinds | `bulk_delete`, `bulk_clone`, `add_attachment`, `delete_attachment`, `make_specific`, `import_spectrum`, `rename_spectrum`, `delete_spectrum`, `import_item`, `sourceterms_bulk_delete`, `sourceterms_bulk_clone` (all `EDIT`) | 4 |
| `bgexplorer/application/documents_api.py` | `document_json` | `(doc, fields: Optional[Sequence[str]] = None, exclude: Sequence[str] = ()) -> dict` | 5 |
| | endpoints | under `/api/v1/versions/<version>/<collection>`; list, create, read (ETag), `PATCH`, `PUT`, delete, clone, bulk | 5 |
| `bgexplorer/application/table_data.py` | `format_cell` | `(value, fmt: str) -> dict` with `fmt in {'latex', 'plain'}`; typed cell `{'v': ..., 'text': str, 'sort': ..., 'href': Optional[str]}` | 6 |

## Global Constraints (every plan)

- Run tests with `PYTHONPATH=src BGEXPLORER_TEST_MONGODB_URI=mongodb://127.0.0.1:27017/<db> /home/agent/workspace/.venv/bin/python -m pytest <path> -v` from the repository root of the worktree. The server at 127.0.0.1:27017 is the user's to use. Never run two pytest sessions at once; they share the database named in the URI and drop it. The full suite takes about 14 minutes; run it once at the end of a plan, not per task.
- Tests are `unittest.TestCase` classes using `tests/dbutil.py` and `reset_database()` from `tests/test_app.py`, with the app fixture of `tests/test_api_versions.py`: `create_app(config={'MONGODB_URI': TEST_MONGODB_URI, 'TESTING': True, 'LOGIN_DISABLED': True, 'WTF_CSRF_ENABLED': False})`.
- Existing tests are the regression oracle; change one only where the plan says the behaviour it pins is replaced.
- Layering: `models` and `versioning` import nothing from `application`; `application/job_kinds.py` imports nothing from `blueprints` after plan 3.
- No storage ids (`_id`, collection names, payload ids) in any API request or response. `original_id` is the public identity, as a string.
- Job `params` and `result` are JSON-serialisable only. Uploaded files are passed by path, as `import_version` does.
- Work on a feature branch off `develop`, commit after each task, never push.
- Python 3.13, line length as the surrounding file, no new dependencies.

## Contract reconciliation (after the plans were written, 2026-11-21)

The plans were written in parallel against the table above. These deviations were reported by the authors and are accepted; where a plan's text and this table differ, **the plan wins** and this section is the index of the differences.

| Plan | Deviation from the table | Consumed by |
|---|---|---|
| 1 | Additions only: `check_schema`, `SchemaError`, `SchemaTooNewError`, `declared_indexes`, `owned_classes`. | none |
| 2 | `Role.DEFERRED` added (spectra: skipped by endpoint queries, loaded for version comparison); `deferred_fields = BULKY + DEFERRED`. Code lives in `versioning/roles.py`, re-exported by `models/roles.py`. Adds `STORAGE_KEYS`, `hidden_keys(*classes)`, `FIELD_ROLES` class attribute. Dead `calc_token` entries dropped; stray `cache_token`/`calc_token` keys in imported HitEfficiency JSON are now kept, not stripped. | 5, 6 use `hidden_keys`/`fields_with` |
| 3 | `APIError` gains `headers`; `NotModified` subclasses `APIError`; `api.py` gets `error_response`; `etag.py` gets `validator_headers`, `add_validators`; `If-Match` compared weakly; `deferred_fields(cls)` in `documents.py` has today's body until plan 2 replaces it. No HTTP endpoint is added by plan 3. | 5 wires 304/412 over HTTP |
| 4 | Single-item kinds return a one-entry per-item result; extra kinds `import_documents`, `import_assays`; helpers `reject_read_only`, `submit_for_json`, `run_items`, `consumed_upload`; `parse_spectrum` moves out of `blueprints.py`. | 5 |
| 5 | New kind `save_json`; `clone_document` returns the copy's `id`; `delete_document` takes `if_match`; plan 4's `item_ok`/`run_items` carry a `copy` id; plan 4's four bulk routes and tests are replaced by the API; `app.py` calls `add_document_routes(api)`; `tests/test_app.py::urls()` edited. | 6 (shared edit of `urls()`) |
| 6 | Typed cells carry extra keys beyond `v/text/sort/href`; `format_cell` takes optional `href`; new modules `tables.py`, `table_api.py`, `static/bgtables.js`; `format` defaults to `plain`; DataTables `order` on an unsortable column is a 400; endpoints `GET /versions/<v>/tables/<kind>` and `.../tables/<kind>/<objid>/<table>`. | none |

### Cross-plan items to settle at execution time

1. **Plan 4 vs 5 overlap.** Plan 4 builds four bulk routes that plan 5 then replaces. Executing 4 then 5 is correct but wasteful; if plan 5 is executed straight after plan 4, skip plan 4's bulk-route *tests* that plan 5 deletes.
2. **`tests/test_app.py::urls()`** is edited by both plans 5 and 6. Run 5 and 6 sequentially, not in parallel, or expect a trivial conflict.
3. **Route shadowing.** `/versions/<v>/tables/<kind>` (plan 6) against `/versions/<v>/<collection>/<id>` (plan 5): werkzeug prefers the static segment, but plan 5's collection lookup must 404 unknown collections. Verify with one test when both have landed.
4. **Behaviour changes needing the user's agreement** (collected from the authors' open questions):
   - Locked/read-only versions: existing edit, delete, clone and settings routes change from 403 to queueing/rejection through `reject_read_only` (plan 4).
   - Radiopurity import as a serial job (plan 4, Task 9).
   - `If-Match` required (428 without it)? Client-chosen ids on create? Collection names `hitefficiencies`, `activatedmaterials` final? (plan 5)
   - Strays `cache_token`/`calc_token` in imported HitEfficiency JSON are kept (plan 2); `hierarchy_level` not marked `DERIVED` (plan 2).
   - Startup runs `ensure_schema` in every worker, stops on an unbuildable index, and needs `dropIndex` privilege (plan 1).
   - Existing `<ul>` flashes render escaped; new messages are plain text (plan 4).
5. **Unverified by the authors:** plans 1 and 3 had their code run against scratch copies; plans 2, 4, 5 and 6 were checked against the source by reading only. Expect small fixes (line numbers, helper names) in the first run of each.
