# API-first 05: The Document API

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking. Read `2026-11-21-api-first-00-overview.md` first; its contracts table is binding.

**Goal:** Every document class that the pages edit (components and assemblies, emission specs, hit efficiencies, activated materials) can be listed, read, created, changed, replaced, deleted and cloned through `/api/v1/versions/<version>/<collection>`, and source terms (derived, so read-only) can be listed, read and bulk deleted or cloned. Reads carry ETags and answer `If-None-Match`; writes honour `If-Match`; every write is a plan-4 job (202 and `Location` while it runs, `Prefer: wait` honoured). The bulk bars of the overview tables and the source term table call this API instead of the HTML-prefixed `/bulk/*` routes.

**Architecture:** One new module, `application/documents_api.py`, with three layers kept apart: pure functions on documents (`document_json`, `merge_patch`, `apply_body`), loading helpers (`fetch_document`, `resolve_type`, `require_current`), and `add_document_routes(api)`, which `app.py` calls on the API blueprint before it is registered. The routes validate, run the cheap precondition check, and submit a job; the jobs (`save_json` is new; `delete_document`, `clone_document`, `bulk_*` and `sourceterms_bulk_*` exist) do the writes and re-check `If-Match` under the version's serial queue. A route never saves.

**Tech Stack:** Flask, MongoEngine, the in-repo jobs runner, `unittest.TestCase`. No new dependencies.

**Depends on:** plan 02 (`bgexplorer.models.roles`: `Role`, `fields_with`, `hidden_keys`, `deferred_fields`; `Role.DERIVED/HIDDEN/LISTED/BULKY/DEFERRED` filled in for the models), plan 03 (`application/documents.py`, `application/etag.py`, `APIError(headers=)`, `error_response`, `NotModified`), plan 04 (`item_ok`, `summarise`, `run_items`, the `bulk_*` and `sourceterms_bulk_*` kinds, `reject_read_only`, `submit_for_json`, `request_ids`). Plans 02 to 04 must be merged first; Tasks 1 and 2 only need plan 02 and plan 03's `APIError(headers=)`.

---

## Global Constraints

- Test command (set it in every shell; the shell does not persist between tool calls):
  `BGX_PYTEST="env PYTHONPATH=src BGEXPLORER_TEST_MONGODB_URI=mongodb://127.0.0.1:27017/bgx_plan05 /home/agent/workspace/.venv/bin/python -m pytest"`
  then `$BGX_PYTEST tests/test_documents_api.py -v` from the worktree root. Never run two pytest sessions at once (they share and drop the database). Do not run the full suite per task; run it once in Task 9 (about 14 minutes). Drop `bgx_plan05` when done: `mongosh --quiet mongodb://127.0.0.1:27017/bgx_plan05 --eval 'db.dropDatabase()'`.
- Tests are `unittest.TestCase` classes. API tests build their own app per test, exactly as `tests/test_api_versions.py` does (`connect_test_db()` then `mongoengine.disconnect()` in `setUpClass`; `reset_database()` then `create_app(...)` then the fixture saves in `setUp`; `mongoengine.disconnect()` in `tearDown`). Background-mode tests extend `ThreadedEditCase` (`tests/test_jobs_edits.py`). Eager jobs are the default in tests, so a write has finished when the response comes back.
- Existing tests are the regression oracle. The only existing assertions this plan changes are named: `tests/test_app.py::urls()` (Task 4), and plan 04's `tests/test_jobs_bulk.py` and `test_sourceterm_bulk` (Task 8).
- Public ids: a client only ever sees and sends `original_id` as a string. `_id`, `id` of a stored document, `version_tags`, `_cls` never leave the server (`document_json` is the only serializer, Task 1).
- Layering (`tests/test_layering.py`): `documents_api.py` imports `api`, `documents`, `etag`, `models`; it never imports `blueprints` or `job_kinds`. `job_kinds.py` imports `documents_api` for the pure helpers.
- A route never mutates. Every write goes through `submit_for_api`. `tests/test_no_request_mutations.py` (plan 04) must keep passing.
- No `except Exception: pass` anywhere. No placeholder values in `fields` errors: every `fields` entry says what is wrong.
- Feature branch off `develop`, a commit per task, never push.

## Review Focus

Spend review attention on these, not on the mechanical routes:

1. **Public ids only (Task 1, Task 4).** `document_json` must never leak a storage id: in a branch an edited document is a *copy* with a new `id` and the same `original_id`, and references hold `original_id`. Pinned by `test_a_document_is_identified_by_its_public_id_and_type` (diverged copy, `str(copy.id) not in json.dumps(j)`) and, over HTTP, `test_a_read_in_a_branch_has_the_public_id`.
2. **A no-op `PATCH` does not save (Task 2, Task 5).** `save()` always bumps `revision` and `modified`, so a client that re-sends what it got would change the ETag every time. `apply_body` returns whether anything changed and `save_json` saves only when it did (or when creating). Pinned by `test_a_patch_that_changes_nothing_does_not_save` and `test_a_round_trip_changes_nothing_for_every_class` (all four editable classes).
3. **`If-Match` is checked twice (Task 5).** In the request (fast `412` with the current `ETag`) and again inside the job under the version's serial queue (the authoritative check, because another job can run between the two). The in-job `412` carries no `ETag` header (a job's failure keeps status, fields and problems, not headers); the client re-`GET`s. Pinned by `test_if_match_is_checked_again_inside_the_job`.
4. **`PATCH` and `PUT` semantics (Task 2).** `PATCH` is RFC 7396 merge patch on the writable fields (objects merge, `null` removes, anything else replaces, lists replace whole); `PUT` replaces all writable fields, so what the body leaves out is reset to the class default. Read-only fields may be echoed back unchanged (a client's `GET` body is a valid `PUT` body) and are a `400` if changed. Pinned by `TestMergePatch`, `test_put_resets_what_the_body_leaves_out`, `test_read_only_fields_may_be_echoed_but_not_changed`.
5. **The bulk contract (Task 7).** `200` and `{'results': [{id, ok, error, copy?}], succeeded, failed}` even when some items failed (the request was valid; the items are the news); `403` for a tag before any job exists; `/components/bulk/clone` is routed to the bulk endpoint, not to `<objid>/clone`. Pinned by `test_a_partial_failure_is_200_with_per_item_results`, `test_bulk_on_a_tag_is_403_and_makes_no_job`, `test_bulk_is_not_confused_with_clone_of_an_object_named_bulk`.
6. **The edits to plan 04's helpers (Task 7).** `item_ok` gets an optional `copy`, and `run_items` accepts `(url, copy_id)` from an action. This changes plan 04's code, not its tests (the default is unchanged). It is listed under "Contract deviations".

## File Structure

| File | Change |
|---|---|
| `src/bgexplorer/application/documents_api.py` | new: `document_json`, `merge_patch`, `apply_body`, `fetch_document`, `resolve_type`, `require_current`, query helpers, `bulk_result`, `add_document_routes`, the `document_api_url` template global |
| `src/bgexplorer/application/job_kinds.py` | new kind `save_json`; `delete_document` and `clone_document` become `@reported`, load with `fetch_document`, `delete_document` takes an optional `if_match`, `clone_document` returns the copy's `id`; plan 04's `item_ok`/`run_items`/`bulk_clone`/`sourceterms_bulk_clone` carry the copy's id |
| `src/bgexplorer/application/app.py` | call `add_document_routes(api)` before the API blueprint is registered |
| `src/bgexplorer/application/blueprints.py` | remove the four `bulk` routes of plan 04 and `request_ids`, `submit_for_json` if nothing else uses them |
| `src/bgexplorer/application/jobs.py` | remove `submit_for_json` if unused (plan 04's helper) |
| `src/bgexplorer/application/templates/datatable.html` | `render(..., bulk=...)` puts the API URL and the job status URL on the bulk bar; `_bulk(action)` calls the API |
| `src/bgexplorer/application/templates/utils.html` | the source term table passes `bulk='sourceterms'` |
| `tests/test_documents_api.py` | new: all tests of Tasks 1 to 8 |
| `tests/test_app.py` | `urls()` and the "found everything" tuple know `collection` (Task 4) |
| `tests/test_jobs_bulk.py` | plan 04's route tests for the removed `bulk` routes are ported to the API (Task 8) |
| `docs/api.md` | a "Documents" section; the warning at the top is updated (Task 9) |

## Decisions, and the reasons

- **Collections and ids.** `components` (also assemblies, `type` says which), `emissionspecs`, `hitefficiencies`, `activatedmaterials`, `sourceterms`. These are the names of the classes in the plural, not the URL prefixes of the pages (`component`, `emissionspec`, ...), because an API names the thing and a page names the view. A document is `/<collection>/<original_id>`; there is no way to name a storage id.
- **Read-only fields.** `id`, `type`, `revision`, `modified` (server-set), `enteredby`, `owner`, `attachments` (set by the server or by endpoints that are not part of this plan), and every DERIVED field of the class (`scalars_keys`, `spectra_keys`, `rois` on `HitEfficiency`). A client may echo them; it may not change them.
- **What is out of scope, and why.** Attachment upload and delete, spectrum import, rename and delete, make-specific, and creating owned specs (`owner` is read-only) need a multipart or a different resource shape; they stay on the pages (their jobs exist since plan 04). Source term writes: a source term is derived from components and specs, so there is nothing to `PATCH`; only bulk delete and clone exist, which is what the UI offers. List filters (`?name=`) are not needed by any page; tables filter in the browser and `fields` plus paging cover scripts. The UI's `api/<id>` export routes stay: they are exports of one object for download, not part of the API. Each of these is a later, additive change.
- **Classic form posts stay.** The create and edit forms of the pages (`POST /components/new`, `.../edit`) are native form posts that redirect to a status page; they work without JavaScript, which is why plan 04 left them as `submit_and_redirect`. Only the calls made by JavaScript (`fetch` in the bulk bars) move to the API, because that is the part that would otherwise be a second, HTML-prefixed API.
- **Clone needs a body.** `POST .../clone` carries no data, but the API's `require_json` hook (plan 03) answers `415` to a `POST` without a JSON body. Sending `{}` is the price of one rule for the whole API instead of exceptions.
- **List ETag.** A list response has no `ETag` of its own. The app-level page ETag (`app.py`, keyed on the version's `cache_token`, which every save and delete touches) covers it, and `fields`/`limit`/`offset`/`sort` are part of the URL it is keyed on. Pinned by `test_the_list_validator_changes_after_a_write`.

## Known limitations (documented, not fixed)

- JSON is Python's dialect: a float `NaN` or `Infinity` in a document (it cannot come from a form) is written as `NaN`/`Infinity`, which strict parsers reject.
- No-op detection compares JSON representations. Two values that differ only below the representation (for example a quantity that prints the same) are treated as unchanged.
- `fields=spectra` loads whole spectra for every row of the page; `limit` bounds the damage. The default list leaves them out.
- Offset paging is not stable under concurrent writes (a row can appear twice or be skipped). Sorting by `modified` with the id as a tie-break keeps repeated reads of an unchanged version identical.
- Job `params` are stored in MongoDB, so a request body is bounded by 16 MB.
- A stale `PATCH` that echoes an old `modified` or `revision` without `If-Match` gets `400` ("read-only"), not `412`. Send `If-Match`.
- `If-Match` is optional: a write without it is last-writer-wins, as the pages are.
- The bulk success flash of the pages ("Deleted 3 documents") is gone; the page reloads and shows the result, and failures are shown in an alert.
- The routes and jobs cannot be run until plans 02 to 04 are in. The pure functions of Tasks 1 and 2 were prototyped against the real models; the tests below are what proves the rest.

---

### Task 1: `document_json`

**Files:**
- Create: `src/bgexplorer/application/documents_api.py`
- Create: `tests/test_documents_api.py`

**Interfaces:**
- Consumes (plan 02): `Role`, `fields_with`, `hidden_keys` from `bgexplorer.models.roles`.
- Produces: `OUTSIDE`, `hidden_names(cls) -> set`, `json_value(value)`, `strip_bulky(son, cls)`, `document_json(doc, fields=None, exclude=()) -> dict`.

`document_json` is the one serializer for the API. It starts from `doc.to_mongo()` (the stored form: references are already `original_id`, quantities already in their plain form, spectra already encoded arrays), removes what the server keeps to itself, and makes the rest JSON: encoded arrays become lists, `datetime` ISO strings, `ObjectId` strings, raw bytes (thumbnails) are dropped, attachments lose their `data`.

- [ ] **Step 1: Write the fixture and the failing tests.** Create `tests/test_documents_api.py`:

```python
""" The JSON API of the documents """
import json
import unittest
import mongoengine
import numpy as np
from bson import ObjectId
from bgexplorer.application import documents_api
from bgexplorer.application.api import APIError
from bgexplorer.application.app import create_app
from bgexplorer.models.asymmetric import AsymmetricUncertainty
from bgexplorer.models.common import units
from bgexplorer.models.component import Assembly, Component, Placement
from bgexplorer.models.emissionspec import EmissionSource, EmissionSpec
from bgexplorer.models.fields import InlineAttachment
from bgexplorer.models.hiteff import HitEfficiency
from bgexplorer.models.histogram import Histogram
from bgexplorer.models.roles import Role, fields_with
from bgexplorer.models.sourceterm import SourceTerm
from bgexplorer.versioning import control as vc
from bgexplorer.versioning.control import create_tag
from tests.dbutil import TEST_MONGODB_URI, connect_test_db
from tests.test_app import reset_database

API = '/api/v1'


class DocCase(unittest.TestCase):
    """ An app, a database and one document of each class, in `main` """
    @classmethod
    def setUpClass(cls):
        connect_test_db()
        mongoengine.disconnect()

    def setUp(self):
        reset_database()
        self.app = create_app(config={'MONGODB_URI': TEST_MONGODB_URI,
                                      'TESTING': True, 'LOGIN_DISABLED': True,
                                      'WTF_CSRF_ENABLED': False})
        self.client = self.app.test_client()
        self.spec = EmissionSpec(name='s1', sources=[
            EmissionSource(name='U238', rate='10 +- 1 mBq/kg')]).save()
        self.comp = Component(name='c1', mass='2 kg',
                              specs=[self.spec]).save()
        self.assembly = Assembly(name='a1', children=[
            Placement(component=self.comp, weight=2)]).save()
        self.hiteff = HitEfficiency(
            source='K40', location='c1', scalars=dict(v1='0.1 dru/mBq'),
            spectra=dict(s1=Histogram(
                AsymmetricUncertainty.fromcounts(np.arange(5.))
                * units('dru/mBq'), np.arange(6.) * units.keV))).save()

    def tearDown(self):
        mongoengine.disconnect()

    def url(self, collection, objid=None, tail='', version='main'):
        base = f'{API}/versions/{version}/{collection}'
        return base if objid is None else f'{base}/{objid}{tail}'

    def pid(self, doc):
        return str(doc.original_id)

    def fresh(self, doc, tag='main'):
        return type(doc).select_version(tag).get(original_id=doc.original_id)

    def diverge(self, doc, tag='b'):
        """ `doc` (a component) as it is in branch `tag` after an edit there:
        a copy with a storage id other than its public id """
        if not vc.version_exists(tag):
            vc.create_version(tag, 'main')
        copy = self.fresh(doc, tag)
        copy.comment = f'edited in {tag}'
        copy.save()
        copy = self.fresh(doc, tag)
        self.assertNotEqual(copy.id, copy.original_id)
        return copy

    def assertError(self, response, status, field=None):
        self.assertEqual(response.status_code, status, response.get_json())
        error = response.get_json()['error']
        self.assertTrue(error['message'])
        if field is not None:
            self.assertIn(field, error.get('fields', {}))
        return error


class TestDocumentJson(DocCase):
    def test_a_document_is_identified_by_its_public_id_and_type(self):
        copy = self.diverge(self.comp)
        j = documents_api.document_json(copy)
        self.assertEqual(j['id'], self.pid(self.comp))
        self.assertEqual(j['type'], 'component')
        self.assertNotIn(str(copy.id), json.dumps(j))
        for key in ('_id', '_cls', 'original_id', 'version_tags'):
            self.assertNotIn(key, j)

    def test_references_are_public_ids(self):
        copy = self.diverge(self.comp)
        self.assertEqual(
            documents_api.document_json(copy)['spec_entries'][0]['spec'],
            self.pid(self.spec))
        j = documents_api.document_json(self.fresh(self.assembly))
        self.assertEqual(j['children'][0]['component'], self.pid(self.comp))

    def test_the_json_is_plain_for_every_class(self):
        for doc, typename in ((self.spec, 'emissionspec'),
                              (self.comp, 'component'),
                              (self.assembly, 'assembly'),
                              (self.hiteff, 'hitefficiency')):
            j = documents_api.document_json(self.fresh(doc))
            self.assertEqual(j['type'], typename)
            json.dumps(j)       # no ObjectId, datetime, numpy or bytes

    def test_spectra_are_inline_and_can_be_left_out(self):
        h = self.fresh(self.hiteff)
        j = documents_api.document_json(h)
        self.assertEqual(list(j['spectra']), ['s1'])
        self.assertIsInstance(j['spectra']['s1'], dict)
        self.assertNotIn('spectra',
                         documents_api.document_json(h, exclude=('spectra',)))

    def test_derived_fields_are_shown(self):
        j = documents_api.document_json(self.fresh(self.hiteff))
        self.assertEqual(j['scalars_keys'], ['v1'])
        self.assertEqual(j['spectra_keys'], ['s1'])

    def test_attachments_show_their_metadata_but_not_their_bytes(self):
        c = Component(name='f', mass='1 kg', attachments=[InlineAttachment(
            filename='a.txt', data=b'\x00binary\xff')]).save()
        row = documents_api.document_json(self.fresh(c))['attachments'][0]
        self.assertEqual((row['filename'], row['size']), ('a.txt', 8))
        self.assertNotIn('data', row)
        self.assertNotIn('thumbnail', row)

    def test_fields_keeps_the_id_and_exclude_removes(self):
        c = self.fresh(self.comp)
        self.assertEqual(sorted(documents_api.document_json(
            c, fields={'name'})), ['id', 'name'])
        self.assertNotIn('name', documents_api.document_json(
            c, exclude=('name',)))

    def test_a_source_term_shows_only_its_listed_fields(self):
        term = SourceTerm.select_version('main').first()
        j = documents_api.document_json(term)
        self.assertEqual(j['type'], 'sourceterm')
        self.assertLessEqual(
            set(j), {'id', 'type'} | set(fields_with(SourceTerm, Role.LISTED)))

    def test_an_unsaved_document_has_no_id(self):
        self.assertIsNone(
            documents_api.document_json(Component(name='x'))['id'])
```

- [ ] **Step 2: Run, expect failure** — `$BGX_PYTEST tests/test_documents_api.py -v`. Expected: collection error `ImportError: cannot import name 'documents_api'`.

- [ ] **Step 3: Create `documents_api.py`** with this content:

```python
""" The JSON API of the documents: components and assemblies, emission specs,
hit efficiencies, activated materials and source terms, under
`/api/v1/versions/<version>/<collection>`.

The functions at the top are pure (no request): `document_json`,
`merge_patch` and `apply_body`. The routes validate and submit jobs; the jobs
in `job_kinds` do the writes """
import datetime
from bson import ObjectId
from ..models.arrays import decode_array, is_encoded_array
from ..models.roles import Role, fields_with, hidden_keys

# keys of the stored document that are not part of the public one: the public
# `id` is the `original_id`, and a version's tags are the version's business
OUTSIDE = ('original_id', 'version_tags')


def hidden_names(cls) -> set:
    """ Keys that a client never sees or sends for `cls` """
    return set(hidden_keys(cls)) | set(OUTSIDE)


def json_value(value):
    """ `value`, a part of a stored document, as plain JSON """
    if isinstance(value, dict):
        if is_encoded_array(value):
            return decode_array(value).tolist()
        # bytes (thumbnails) can't be shown, and are of no use without the file
        return {k: json_value(v) for k, v in value.items()
                if not isinstance(v, bytes)}
    if isinstance(value, (list, tuple)):
        return [json_value(v) for v in value]
    if isinstance(value, datetime.datetime):
        return value.isoformat()
    if isinstance(value, ObjectId):
        return str(value)
    return value


def strip_bulky(son: dict, cls) -> None:
    """ Remove the BULKY fields of `cls` (`attachments.data`) from `son` """
    for path in fields_with(cls, Role.BULKY):
        name, _, sub = path.partition('.')
        if not sub:
            son.pop(name, None)
        elif isinstance(son.get(name), list):
            for row in son[name]:
                row.pop(sub, None)


def document_json(doc, fields=None, exclude=()) -> dict:
    """ The public form of `doc`: `id` (its `original_id`) and `type` first,
    then its stored fields, with references as `original_id` strings, spectra
    inline and no bulky data. A derived class (source terms) shows only its
    LISTED fields. `fields` (a collection of names) limits the keys, always
    keeping `id`; `exclude` removes keys """
    cls = type(doc)
    son = doc.to_mongo().to_dict()
    strip_bulky(son, cls)
    hidden = hidden_names(cls)
    result = {'id': str(doc.original_id) if doc.original_id else None,
              'type': cls.__name__.lower()}
    for key, value in son.items():
        if key not in hidden:
            result[key] = json_value(value)
    if cls.VERSION_DERIVED:
        listed = fields_with(cls, Role.LISTED)
        result = {k: v for k, v in result.items()
                  if k in ('id', 'type') or k in listed}
    if fields is not None:
        result = {k: v for k, v in result.items() if k == 'id' or k in fields}
    return {k: v for k, v in result.items() if k not in exclude}
```

- [ ] **Step 4: Run** — `$BGX_PYTEST tests/test_documents_api.py -v`. Expected: 9 passed. If `test_a_source_term_shows_only_its_listed_fields` finds no term, the fixture is wrong, not the test: `SourceTerm.select_version('main')` is filled by saving `self.comp` with a spec.

- [ ] **Step 5: Commit** — `git add src/bgexplorer/application/documents_api.py tests/test_documents_api.py && git commit -m "Add document_json, the one public serializer of documents"`.

---

### Task 2: `merge_patch` and `apply_body`

**Files:**
- Modify: `src/bgexplorer/application/documents_api.py`
- Modify: `tests/test_documents_api.py`

**Interfaces:**
- Consumes: `parse_field`, `APIError` from `application/api.py`; `document_json`.
- Produces: `SERVER_FIELDS`, `SERVER_SET`, `read_only_names(cls)`, `writable_names(cls) -> list`, `merge_patch(target, patch)`, `override_state(doc)`, `changed_rows(before, after)`, `apply_body(doc, body, replace=False) -> bool` (True when `doc` was changed).

`apply_body` turns a JSON body into attribute assignments with the same parsing the forms use (`parse_field` makes `'3 kg'` a quantity, a list of dicts embedded documents, and so on, and raises `APIError(400, fields=...)` for what does not parse). It compares **representations**: the body's value against the current document's `document_json`. A field whose value is equal is not assigned, which is what makes the no-op detection work and keeps untouched embedded rows (and their ids) as they were.

Emission specs have a rule that the forms follow: when a user edits a source row that was generated from another (a decay chain), the row becomes an override (`generated_from` is cleared) so that regenerating does not overwrite it. `doc.mark_overrides(rows)` does that; `apply_body` calls it with the rows whose representation changed.

- [ ] **Step 1: Write the failing tests.** Append to `tests/test_documents_api.py`:

```python
class TestMergePatch(unittest.TestCase):
    def test_rfc_7396_examples(self):
        cases = [
            ({'a': 'b'}, {'a': 'c'}, {'a': 'c'}),
            ({'a': 'b'}, {'b': 'c'}, {'a': 'b', 'b': 'c'}),
            ({'a': 'b'}, {'a': None}, {}),
            ({'a': 'b', 'b': 'c'}, {'a': None}, {'b': 'c'}),
            ({'a': ['b']}, {'a': 'c'}, {'a': 'c'}),
            ({'a': 'c'}, {'a': ['b']}, {'a': ['b']}),
            ({'a': {'b': 'c'}}, {'a': {'b': 'd', 'c': None}}, {'a': {'b': 'd'}}),
            ({'a': [{'b': 'c'}]}, {'a': [1]}, {'a': [1]}),
            (['a', 'b'], ['c', 'd'], ['c', 'd']),
            ({'a': 'b'}, ['c'], ['c']),
            ({'a': 'foo'}, None, None),
            ({'a': 'foo'}, 'bar', 'bar'),
            ({'e': None}, {'a': 1}, {'e': None, 'a': 1}),
            ([1, 2], {'a': 'b', 'c': None}, {'a': 'b'}),
            ({}, {'a': {'bb': {'ccc': None}}}, {'a': {'bb': {}}}),
        ]
        for target, patch, expected in cases:
            with self.subTest(target=target, patch=patch):
                self.assertEqual(
                    documents_api.merge_patch(target, patch), expected)

    def test_the_target_is_not_changed(self):
        target = {'a': {'b': 1}}
        documents_api.merge_patch(target, {'a': {'b': None}})
        self.assertEqual(target, {'a': {'b': 1}})


class TestApplyBody(DocCase):
    def roundtrip(self, doc):
        return json.loads(json.dumps(documents_api.document_json(doc)))

    def test_a_round_trip_changes_nothing_for_every_class(self):
        for original in (self.spec, self.comp, self.assembly, self.hiteff):
            for replace in (False, True):
                with self.subTest(type=type(original).__name__,
                                  replace=replace):
                    doc = self.fresh(original)
                    self.assertFalse(documents_api.apply_body(
                        doc, self.roundtrip(doc), replace=replace))

    def test_a_patch_changes_only_what_it_names(self):
        c = self.fresh(self.comp)
        self.assertTrue(documents_api.apply_body(
            c, {'comment': 'hello', 'mass': '3 kg'}))
        self.assertEqual(c.comment, 'hello')
        self.assertIn('3', str(c.mass))
        self.assertEqual(c.name, 'c1')

    def test_null_removes_a_field_in_a_patch(self):
        c = self.fresh(self.comp)
        documents_api.apply_body(c, {'comment': 'hello'})
        self.assertTrue(documents_api.apply_body(c, {'comment': None}))
        self.assertFalse(c.comment)

    def test_put_resets_what_the_body_leaves_out(self):
        c = self.fresh(self.comp)
        c.comment = 'keep me?'
        self.assertTrue(documents_api.apply_body(
            c, {'name': 'renamed', 'mass': '2 kg'}, replace=True))
        self.assertEqual(c.name, 'renamed')
        self.assertFalse(c.comment)

    def test_bad_values_name_the_field(self):
        c = self.fresh(self.comp)
        with self.assertRaises(APIError) as caught:
            documents_api.apply_body(c, {'mass': 'garbage'})
        self.assertEqual(caught.exception.status, 400)
        self.assertIn('mass', caught.exception.fields)

    def test_unknown_fields_are_refused(self):
        with self.assertRaises(APIError) as caught:
            documents_api.apply_body(self.fresh(self.comp), {'bogus': 1})
        self.assertEqual(caught.exception.fields, {'bogus': 'unknown field'})

    def test_read_only_fields_may_be_echoed_but_not_changed(self):
        c = self.fresh(self.comp)
        current = self.roundtrip(c)
        self.assertFalse(documents_api.apply_body(
            c, {'revision': current['revision'], 'id': current['id'],
                'type': 'component'}))
        with self.assertRaises(APIError) as caught:
            documents_api.apply_body(c, {'revision': 99})
        self.assertEqual(caught.exception.fields, {'revision': 'read-only'})
        with self.assertRaises(APIError) as caught:
            documents_api.apply_body(self.fresh(self.hiteff),
                                     {'scalars_keys': ['x']})
        self.assertIn('scalars_keys', caught.exception.fields)

    def test_a_blank_document_is_filled_by_a_put(self):
        c = Component(version_tag='main')
        self.assertTrue(documents_api.apply_body(
            c, {'name': 'new', 'mass': '2 kg'}, replace=True))
        c.save()
        self.assertEqual(self.fresh(c).name, 'new')
        h = HitEfficiency(version_tag='main')
        documents_api.apply_body(
            h, {'source': 'K40', 'location': 'c1',
                'scalars': {'v': '1 dru/mBq'}}, replace=True)
        h.save()
        self.assertEqual(self.fresh(h).scalars_keys, ['v'])

    def test_scalars_merge_and_delete_by_key(self):
        h = self.fresh(self.hiteff)
        documents_api.apply_body(h, {'scalars': {'v2': '0.2 dru/mBq'}})
        h.save()
        h = self.fresh(self.hiteff)
        self.assertEqual(h.scalars_keys, ['v1', 'v2'])
        self.assertTrue(documents_api.apply_body(h, {'scalars': {'v1': None}}))
        self.assertEqual(sorted(h.scalars), ['v2'])

    def test_editing_a_generated_source_makes_it_an_override(self):
        spec = EmissionSpec.select_version('main').get(
            original_id=self.spec.original_id)
        generated = [s for s in spec.sources if s.generated_from is not None]
        self.assertTrue(generated, "the fixture should have a decay chain")
        body = self.roundtrip(spec)
        row = next(r for r in body['sources']
                   if r['name'] == generated[0].name)
        row['rate'] = {'str': '12 +- 1 mBq/kg'}
        self.assertTrue(documents_api.apply_body(
            spec, {'sources': body['sources']}))
        spec.save()
        spec = self.fresh(self.spec)
        edited = next(s for s in spec.sources if s.name == generated[0].name)
        self.assertIsNone(edited.generated_from)
        others = [s for s in spec.sources if s.name != generated[0].name
                  and s.name != 'U238']
        self.assertTrue(all(s.generated_from is not None for s in others))
```

- [ ] **Step 2: Run, expect failure** — `$BGX_PYTEST tests/test_documents_api.py -k "MergePatch or ApplyBody" -v`. Expected: `AttributeError: module ... has no attribute 'merge_patch'`.

- [ ] **Step 3: Add the code** to `documents_api.py`. Extend the import block with `from .api import APIError, parse_field` and add after `document_json`:

```python
# set by the server, whatever the body says
SERVER_FIELDS = ('id', 'type', 'revision', 'modified')
# set by the server or by other endpoints (attachments), not by this body
SERVER_SET = ('enteredby', 'owner', 'attachments')


def read_only_names(cls) -> set:
    return (set(SERVER_FIELDS) | set(SERVER_SET)
            | set(fields_with(cls, Role.DERIVED)))


def writable_names(cls) -> list:
    """ The fields of `cls` that a body may set, in the class's order """
    skip = read_only_names(cls) | hidden_names(cls)
    return [name for name in cls._fields if name not in skip]


def merge_patch(target, patch):
    """ RFC 7396: a patch that is not an object replaces the target; in an
    object, `null` removes a key, an object merges, anything else (lists
    too) replaces. Returns a new value """
    if not isinstance(patch, dict):
        return patch
    result = dict(target) if isinstance(target, dict) else {}
    for key, value in patch.items():
        if value is None:
            result.pop(key, None)
        else:
            result[key] = merge_patch(result.get(key), value)
    return result


def override_state(doc):
    """ The editable state of the source rows of an emission spec, by the
    row's id, or None for a document without them """
    if not hasattr(doc, 'mark_overrides'):
        return None
    return {str(source.id): {name: json_value(
                source.to_mongo().to_dict().get(name))
                for name in doc.OVERRIDE_FIELDS}
            for source in doc.sources}


def changed_rows(before: dict, after: dict) -> set:
    """ The ids of the rows in both states whose values differ """
    return {key for key, row in after.items()
            if key in before and before[key] != row}


def apply_body(doc, body: dict, replace: bool = False) -> bool:
    """ Set the writable fields of `doc` from `body`, as a merge patch or, if
    `replace`, as a replacement (what the body leaves out is reset to the
    class default). Returns True if anything changed; the caller saves only
    then. Raises APIError(400) with `fields` for what is read-only, unknown or
    does not parse. Fields whose JSON is equal to the current one are not
    assigned, so untouched embedded rows stay as they are """
    cls = type(doc)
    current = document_json(doc)
    writable = writable_names(cls)
    readonly = (set(current) - set(writable)) | read_only_names(cls)
    problems = {}
    for name, value in body.items():
        if name in readonly:
            if value != current.get(name):
                problems[name] = "read-only"
        elif name not in writable:
            problems[name] = "unknown field"
    if problems:
        raise APIError("Invalid fields: " + ', '.join(sorted(problems)),
                       fields=problems)
    given = {n: body[n] for n in writable if n in body}
    if replace:
        wanted = given
    else:
        wanted = merge_patch({n: current[n] for n in writable if n in current},
                             given)
    before = override_state(doc)
    blank = None
    changed = False
    for name in writable:
        if wanted.get(name) == current.get(name):
            continue
        changed = True
        if name in wanted:
            value = parse_field(cls, name, wanted[name])
        else:
            blank = blank or cls()
            value = getattr(blank, name)
        setattr(doc, name, value)
    if changed and before is not None:
        doc.mark_overrides(changed_rows(before, override_state(doc)))
    return changed
```

Note on `wanted.get(name) == current.get(name)`: in a PATCH `wanted` starts from the writable part of `current`, so only the named fields differ; in a PUT every field the body leaves out has no entry in `wanted`, so it differs from `current` exactly when `current` has a value, which is when it must be reset (a field that is already at its default is absent from the stored document, hence absent from `current`).

- [ ] **Step 4: Run** — `$BGX_PYTEST tests/test_documents_api.py -k "MergePatch or ApplyBody" -v`. Expected: all pass. If `test_editing_a_generated_source_makes_it_an_override` fails at `assertTrue(generated, ...)`, `EmissionSpec.sources` has no decay chain for `U238` with this fixture: use a source name that the repo's tests use for chains (`grep -n "generated_from" tests/*.py`) and keep the rest of the test.

- [ ] **Step 5: Commit** — `git commit -am "Add merge_patch and apply_body for the document API"`.

---

### Task 3: Loading helpers

**Files:**
- Modify: `src/bgexplorer/application/documents_api.py`
- Modify: `tests/test_documents_api.py`

**Interfaces:**
- Consumes (plan 03): `DOCUMENT_CLASSES`, `subclass_named` from `application/documents.py`; `check_preconditions` from `application/etag.py`; `get_json_object`, `get_version_record`, `check_editable` from `api.py`.
- Produces: `COLLECTION_CLASSES`, `COLLECTION_OF`, `MAX_PAGE`, `MAX_BULK`, `family(cls)`, `visible_names(cls)`, `bulky_paths(cls)`, `deferred_names(cls)`, `fetch_document(cls, version, objid, whole=False, deferred=True)`, `resolve_type(cls, typename)`, `require_current(doc, if_match)`, `query_int(name, default, minimum, maximum=None)`, `requested_fields(shown)`, `bulk_ids()`, `bulk_result(result)`.

`fetch_document` differs from plan 03's `load_document` in what it raises: an `APIError(404)`, which is what every API route and (through `reported`) every job wants, where `load_document` raises `LookupError` for the page code. It uses the same query.

- [ ] **Step 1: Write the failing tests.** Append:

```python
class TestFetchDocument(DocCase):
    def test_a_document_is_found_by_its_public_id(self):
        copy = self.diverge(self.comp)
        found = documents_api.fetch_document(
            Component, 'b', self.pid(self.comp))
        self.assertEqual(found.id, copy.id)
        self.assertEqual(documents_api.fetch_document(
            Component, 'main', self.pid(self.comp)).id, self.comp.id)

    def test_a_subclass_is_found_through_its_base(self):
        found = documents_api.fetch_document(
            Component, 'main', self.pid(self.assembly))
        self.assertIsInstance(found, Assembly)

    def test_unknown_and_malformed_ids_are_404(self):
        for objid in (str(ObjectId()), 'nonsense', ''):
            with self.subTest(objid=objid):
                with self.assertRaises(APIError) as caught:
                    documents_api.fetch_document(Component, 'main', objid)
                self.assertEqual(caught.exception.status, 404)

    def test_a_document_of_another_version_is_404(self):
        vc.create_version('empty')
        with self.assertRaises(APIError) as caught:
            documents_api.fetch_document(
                Component, 'empty', self.pid(self.comp))
        self.assertEqual(caught.exception.status, 404)

    def test_bulky_fields_are_left_out_unless_whole(self):
        c = Component(name='f', mass='1 kg', attachments=[InlineAttachment(
            filename='a.txt', data=b'\x00binary\xff')]).save()
        lean = documents_api.fetch_document(Component, 'main', self.pid(c))
        self.assertFalse(lean.attachments[0].data)
        whole = documents_api.fetch_document(
            Component, 'main', self.pid(c), whole=True)
        self.assertEqual(whole.attachments[0].data, b'\x00binary\xff')

    def test_deferred_fields_can_be_left_out(self):
        h = documents_api.fetch_document(
            HitEfficiency, 'main', self.pid(self.hiteff), deferred=False)
        self.assertFalse(h.spectra)
        h = documents_api.fetch_document(
            HitEfficiency, 'main', self.pid(self.hiteff))
        self.assertEqual(list(h.spectra), ['s1'])


class TestResolveType(DocCase):
    def test_none_and_the_class_itself(self):
        self.assertIs(documents_api.resolve_type(Component, None), Component)
        self.assertIs(documents_api.resolve_type(Component, 'component'),
                      Component)

    def test_a_subclass(self):
        self.assertIs(documents_api.resolve_type(Component, 'assembly'),
                      Assembly)

    def test_anything_else_is_a_400_on_type(self):
        for name in ('hitefficiency', 'nonsense'):
            with self.subTest(name=name):
                with self.assertRaises(APIError) as caught:
                    documents_api.resolve_type(Component, name)
                self.assertEqual(caught.exception.status, 400)
                self.assertIn('type', caught.exception.fields)


class TestRequireCurrent(DocCase):
    def test_a_stale_etag_is_412_and_a_current_one_passes(self):
        from bgexplorer.application.etag import document_etag
        c = self.fresh(self.comp)
        documents_api.require_current(c, None)
        documents_api.require_current(c, document_etag(c))
        documents_api.require_current(c, '*')
        with self.assertRaises(APIError) as caught:
            documents_api.require_current(c, 'W/"stale"')
        self.assertEqual(caught.exception.status, 412)


class TestCollections(unittest.TestCase):
    def test_every_collection_has_a_class_and_every_family_member_a_name(self):
        self.assertEqual(set(documents_api.COLLECTION_CLASSES), {
            'components', 'emissionspecs', 'hitefficiencies',
            'activatedmaterials', 'sourceterms'})
        self.assertEqual(documents_api.COLLECTION_OF['component'],
                         'components')
        self.assertEqual(documents_api.COLLECTION_OF['assembly'],
                         'components')

    def test_visible_names_cover_the_subclasses(self):
        self.assertIn('children', documents_api.visible_names(Component))
        self.assertIn('spectra', documents_api.visible_names(HitEfficiency))
        self.assertNotIn('_id', documents_api.visible_names(Component))
        self.assertNotIn('original_id', documents_api.visible_names(Component))
```

- [ ] **Step 2: Run, expect failure** — `$BGX_PYTEST tests/test_documents_api.py -k "Fetch or Resolve or Require or Collections" -v` → `AttributeError: ... 'fetch_document'`.

- [ ] **Step 3: Add the code.** Imports to add to `documents_api.py` (merge into the existing block):

```python
import flask
from bson.errors import InvalidId
from werkzeug.test import EnvironBuilder
from ..models.sourceterm import SourceTerm
from .api import (APIError, check_editable, get_json_object,
                  get_version_record, parse_field)
from .documents import DOCUMENT_CLASSES, subclass_named
from .etag import check_preconditions
```
(`APIError, parse_field` are already imported; keep one `from .api import` line.) Then append after `apply_body`:

```python
COLLECTION_CLASSES = {
    'components': DOCUMENT_CLASSES['Component'],
    'emissionspecs': DOCUMENT_CLASSES['EmissionSpec'],
    'hitefficiencies': DOCUMENT_CLASSES['HitEfficiency'],
    'activatedmaterials': DOCUMENT_CLASSES['ActivatedMaterial'],
    'sourceterms': SourceTerm,
}
MAX_PAGE = 500
MAX_BULK = 1000


def family(cls) -> list:
    """ `cls` and all its subclasses """
    found = [cls]
    for sub in cls.__subclasses__():
        found.extend(family(sub))
    return found


# the collection each class (and the page blueprint named like it) belongs to
COLLECTION_OF = {member.__name__.lower(): name
                 for name, cls in COLLECTION_CLASSES.items()
                 for member in family(cls)}


def visible_names(cls) -> set:
    """ The keys a document of `cls` or a subclass can show """
    names = {'id', 'type'}
    for member in family(cls):
        if member.VERSION_DERIVED:
            names |= set(fields_with(member, Role.LISTED))
        else:
            names |= set(member._fields) - hidden_names(member)
    return names


def bulky_paths(cls) -> list:
    """ The BULKY fields of `cls` as the `exclude` of a query """
    return [path.replace('.', '__') for path in fields_with(cls, Role.BULKY)]


def deferred_names(cls) -> list:
    """ The top-level fields that endpoint queries leave out unless asked """
    return [path.partition('.')[0]
            for path in fields_with(cls, Role.DEFERRED)]


def fetch_document(cls, version: str, objid: str, whole: bool = False,
                   deferred: bool = True):
    """ The document of `cls` that has `original_id` `objid` in `version`.
    Bulky fields are left out unless `whole`; deferred ones (spectra) unless
    `deferred`. Raises APIError(404) """
    query = cls.select_version(version)
    skip = [] if whole else bulky_paths(cls)
    if not whole and not deferred:
        skip += deferred_names(cls)
    if skip:
        query = query.exclude(*skip)
    try:
        return query.get(original_id=ObjectId(objid))
    except (cls.DoesNotExist, InvalidId, TypeError):
        raise APIError(f"No such {cls.__name__.lower()}: {objid}",
                       404) from None


def resolve_type(cls, typename):
    """ The class to create for a body's `type`: `cls` itself if none is
    given, or the subclass of `cls` with that name. A 400 on `type` """
    if typename is None or typename == cls.__name__.lower():
        return cls
    try:
        return subclass_named(cls, typename)
    except ValueError as e:
        raise APIError(str(e), fields={'type': str(e)}) from e


def require_current(doc, if_match):
    """ Raise APIError(412) if `if_match` (the value of an `If-Match` header,
    or None) does not match `doc`. Used by the jobs, which have no request """
    if if_match:
        request = EnvironBuilder(
            method='PUT', headers={'If-Match': if_match}).get_request()
        check_preconditions(doc, request)


def query_int(name: str, default: int, minimum: int, maximum: int = None
              ) -> int:
    """ The integer query parameter `name`, or a 400 """
    raw = flask.request.args.get(name)
    if raw is None:
        return default
    try:
        value = int(raw)
    except ValueError:
        value = None
    if value is None or value < minimum or (
            maximum is not None and value > maximum):
        bound = (f"between {minimum} and {maximum}" if maximum is not None
                 else f"at least {minimum}")
        raise APIError(f"{name} must be an integer {bound}",
                       fields={name: f"must be an integer {bound}"})
    return value


def requested_fields(shown: set):
    """ The set of names in the `fields` query parameter, or None if there is
    none. A 400 for an empty list or a name that no document shows """
    raw = flask.request.args.get('fields')
    if raw is None:
        return None
    names = {name for name in raw.split(',') if name}
    unknown = sorted(names - shown)
    if not names:
        raise APIError("fields is empty", fields={'fields': "no names given"})
    if unknown:
        raise APIError("Unknown fields: " + ', '.join(unknown),
                       fields={'fields': "unknown: " + ', '.join(unknown)})
    return names


def bulk_ids() -> list:
    """ The `ids` of a bulk request body, or a 400 """
    ids = get_json_object().get('ids')
    if (not isinstance(ids, list) or not ids
            or not all(isinstance(i, str) for i in ids)):
        raise APIError("ids must be a list of document ids",
                       fields={'ids': "must be a non-empty list of strings"})
    if len(ids) > MAX_BULK:
        raise APIError(f"At most {MAX_BULK} documents at a time",
                       fields={'ids': f"at most {MAX_BULK}"})
    return ids


def bulk_result(result: dict) -> dict:
    """ The public form of a bulk kind's result: the outcome of each item
    (and the id of the copy a clone made), without the page urls and flash
    messages the kinds also return """
    rows = []
    for item in result['results']:
        row = {'id': item['id'], 'ok': item['ok'], 'error': item['error']}
        if item.get('copy'):
            row['copy'] = item['copy']
        rows.append(row)
    return {'results': rows, 'succeeded': result['succeeded'],
            'failed': result['failed']}
```

Does `cls.DoesNotExist` exist for `SourceTerm`? Yes: every MongoEngine document class has it. `ObjectId(None)` raises `TypeError` and `ObjectId('')` raises `InvalidId`.

- [ ] **Step 4: Run** — the same command. Expected: all pass. A failure of `test_deferred_fields_can_be_left_out` means plan 02's `DEFERRED` role for `HitEfficiency.spectra` is missing: fix in plan 02's models, not here.

- [ ] **Step 5: Commit** — `git commit -am "Add fetch_document and the query helpers of the document API"`.

---

### Task 4: List and read, the wiring, and the smoke test

**Files:**
- Modify: `src/bgexplorer/application/documents_api.py`, `src/bgexplorer/application/app.py`, `tests/test_app.py`, `tests/test_documents_api.py`

**Interfaces:**
- Consumes: Task 3's helpers; `add_validators`, `check_preconditions` (plan 03); `get_version_record` (`api.py`).
- Produces: `resolve(collection) -> (cls, tag)`, `add_document_routes(api)` with endpoints `api.list_documents` (`GET .../<collection>`) and `api.get_document` (`GET .../<collection>/<objid>`).

Routes (all under the API blueprint, which prefixes `/api/v1`):

| Method and path | Endpoint |
|---|---|
| `GET /versions/<v>/<collection>` | `list_documents`: `{<collection>: [...], total, limit, offset}`; query `fields`, `limit` (1 to 500, default 100), `offset`, `sort` (`modified` or `-modified`, default `-modified`) |
| `GET /versions/<v>/<collection>/<objid>` | `get_document`: the document, `ETag` and `Last-Modified`; `304` on a matching `If-None-Match` (not for source terms, which have no stable validator of their own) |

The list leaves out bulky and deferred fields (spectra) unless `fields` names them. `sort=-modified` with the storage id as a tie-break is stable for a version that is not being written to.

- [ ] **Step 1: Write the failing tests.** Append:

```python
class TestList(DocCase):
    def get(self, collection, **query):
        return self.client.get(self.url(collection), query_string=query)

    def test_a_list_has_the_collection_the_total_and_the_page(self):
        r = self.get('components')
        self.assertEqual(r.status_code, 200)
        body = r.get_json()
        self.assertEqual(sorted(d['name'] for d in body['components']),
                         ['a1', 'c1'])
        self.assertEqual((body['total'], body['limit'], body['offset']),
                         (2, 100, 0))
        self.assertEqual({d['type'] for d in body['components']},
                         {'component', 'assembly'})

    def test_the_default_leaves_out_spectra_and_fields_asks_for_them(self):
        row = self.get('hitefficiencies').get_json()['hitefficiencies'][0]
        self.assertNotIn('spectra', row)
        self.assertEqual(row['spectra_keys'], ['s1'])
        row = self.get('hitefficiencies', fields='source,spectra').get_json()[
            'hitefficiencies'][0]
        self.assertEqual(sorted(row), ['id', 'source', 'spectra'])
        self.assertEqual(list(row['spectra']), ['s1'])
        self.assertEqual(row['source'], 'K40')

    def test_fields_limits_the_keys_but_keeps_the_id(self):
        rows = self.get('components', fields='name').get_json()['components']
        self.assertTrue(all(sorted(r) == ['id', 'name'] for r in rows))

    def test_paging_and_sort(self):
        Component(name='c3', mass='1 kg').save()
        names = lambda **q: [d['name'] for d in self.get(
            'components', **q).get_json()['components']]
        newest = names(sort='-modified')
        self.assertEqual(newest[0], 'c3')
        self.assertEqual(names(sort='modified'), newest[::-1])
        self.assertEqual(names(limit=1, offset=1), [newest[1]])
        self.assertEqual(self.get('components', limit=1).get_json()['total'],
                         3)

    def test_bad_queries_are_400_with_the_parameter(self):
        for query, field in ((dict(limit=0), 'limit'),
                             (dict(limit=501), 'limit'),
                             (dict(limit='x'), 'limit'),
                             (dict(offset=-1), 'offset'),
                             (dict(sort='name'), 'sort'),
                             (dict(fields='bogus'), 'fields'),
                             (dict(fields=''), 'fields')):
            with self.subTest(query=query):
                self.assertError(self.get('components', **query), 400, field)

    def test_the_list_validator_changes_after_a_write(self):
        first = self.get('components')
        self.assertEqual(self.get('components').headers.get('ETag'),
                         first.headers.get('ETag'))
        c = self.fresh(self.comp)
        c.comment = 'changed'
        c.save()
        self.assertNotEqual(self.get('components').headers.get('ETag'),
                            first.headers.get('ETag'))

    def test_a_source_term_list_shows_listed_fields_only(self):
        rows = self.get('sourceterms').get_json()['sourceterms']
        self.assertTrue(rows)
        listed = set(fields_with(SourceTerm, Role.LISTED))
        for row in rows:
            self.assertLessEqual(set(row), {'id', 'type'} | listed)

    def test_an_unknown_collection_or_version_is_404(self):
        self.assertEqual(self.client.get(
            f'{API}/versions/main/widgets').status_code, 404)
        self.assertError(self.client.get(self.url(
            'components', version='nope')), 404)

    def test_a_read_in_a_branch_has_the_public_id(self):
        copy = self.diverge(self.comp)
        rows = self.client.get(self.url('components', version='b')).get_json()[
            'components']
        row = next(r for r in rows if r['name'] == 'c1')
        self.assertEqual(row['id'], self.pid(self.comp))
        self.assertNotIn(str(copy.id), json.dumps(rows))


class TestRead(DocCase):
    def test_a_document_with_its_validators(self):
        r = self.client.get(self.url('components', self.pid(self.comp)))
        self.assertEqual(r.status_code, 200)
        body = r.get_json()
        self.assertEqual((body['id'], body['name'], body['type']),
                         (self.pid(self.comp), 'c1', 'component'))
        self.assertTrue(r.headers['ETag'].startswith('W/"'))
        self.assertIn('Last-Modified', r.headers)

    def test_if_none_match_gives_304_until_the_document_changes(self):
        url = self.url('components', self.pid(self.comp))
        etag = self.client.get(url).headers['ETag']
        r = self.client.get(url, headers={'If-None-Match': etag})
        self.assertEqual(r.status_code, 304)
        self.assertEqual(r.headers['ETag'], etag)
        c = self.fresh(self.comp)
        c.comment = 'x'
        c.save()
        self.assertEqual(self.client.get(
            url, headers={'If-None-Match': etag}).status_code, 200)

    def test_spectra_are_inline(self):
        body = self.client.get(self.url(
            'hitefficiencies', self.pid(self.hiteff))).get_json()
        self.assertEqual(list(body['spectra']), ['s1'])

    def test_a_subclass_is_read_through_its_collection(self):
        body = self.client.get(self.url(
            'components', self.pid(self.assembly))).get_json()
        self.assertEqual(body['type'], 'assembly')
        self.assertEqual(body['children'][0]['component'], self.pid(self.comp))

    def test_a_source_term_has_no_etag(self):
        term = SourceTerm.select_version('main').first()
        r = self.client.get(self.url('sourceterms', str(term.original_id)))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.get_json()['type'], 'sourceterm')
        self.assertNotIn('ETag', r.headers)

    def test_unknown_and_malformed_ids_are_404(self):
        for objid in (str(ObjectId()), 'nonsense'):
            self.assertError(self.client.get(
                self.url('components', objid)), 404)
        self.assertError(self.client.get(self.url(
            'components', self.pid(self.hiteff))), 404)

    def test_a_read_is_not_a_write(self):
        before = self.fresh(self.comp).revision
        self.client.get(self.url('components', self.pid(self.comp)))
        self.assertEqual(self.fresh(self.comp).revision, before)
```


- [ ] **Step 2: Run, expect failure** — `$BGX_PYTEST tests/test_documents_api.py -k "TestList or TestRead" -v` → every request is a `404` (no routes yet).

- [ ] **Step 3: Add the routes.** Append to `documents_api.py`:

```python
def resolve(collection: str):
    """ (class, version tag) for a request, or APIError(404) for a version
    that does not exist """
    tag = flask.g.active_version
    get_version_record(tag)
    return COLLECTION_CLASSES[collection], tag


def document_response(doc, status: int = 200):
    response = flask.jsonify(document_json(doc))
    response.status_code = status
    return response if doc.VERSION_DERIVED else add_validators(response, doc)


def add_document_routes(api):
    """ Add the routes of the documents to the API blueprint `api`. Call
    before the blueprint is registered """
    base = ('/versions/<active_version>/<any('
            + ','.join(COLLECTION_CLASSES) + '):collection>')

    @api.get(base)
    def list_documents(collection):
        cls, tag = resolve(collection)
        asked = requested_fields(visible_names(cls))
        limit = query_int('limit', 100, 1, MAX_PAGE)
        offset = query_int('offset', 0, 0)
        sort = flask.request.args.get('sort', '-modified')
        if sort not in ('modified', '-modified'):
            raise APIError("sort must be 'modified' or '-modified'",
                           fields={'sort': "must be 'modified' or '-modified'"})
        query = cls.select_version(tag)
        total = query.count()
        left_out = deferred_names(cls)
        skip = bulky_paths(cls) + [n for n in left_out
                                   if asked is None or n not in asked]
        if skip:
            query = query.exclude(*skip)
        rows = query.order_by(sort, 'id').skip(offset).limit(limit)
        hidden = tuple(n for n in left_out
                       if asked is None or n not in asked)
        return flask.jsonify({
            collection: [document_json(doc, asked, hidden) for doc in rows],
            'total': total, 'limit': limit, 'offset': offset})

    @api.get(base + '/<objid>')
    def get_document(collection, objid):
        cls, tag = resolve(collection)
        doc = fetch_document(cls, tag, objid)
        if not cls.VERSION_DERIVED:
            check_preconditions(doc, flask.request)
        return document_response(doc)
```
Also add `from .etag import add_validators, check_preconditions` (extend the import from Task 3).

Hold on: `flask.jsonify` of a dict keeps key order? Flask's default JSON provider sorts keys (`sort_keys=True`) in Flask 2; the tests do not depend on order. The `document_json` doc says "`id` and `type` first"; say "first in the Python dict".

- [ ] **Step 4: Register the routes in `app.py`.** Add `from .documents_api import add_document_routes` with the other application imports, and between `csrf.exempt(api)` and `app.register_blueprint(api, url_prefix=f'/api/{API_VERSION}')`:

```python
    add_document_routes(api)
```
(Blueprint routes must be added before `register_blueprint`.)

- [ ] **Step 5: Make the page smoke test know the new endpoints.** `tests/test_app.py::urls()` builds every GET url and, for a rule with `objid`, looks up the objects of the rule's blueprint, which there is none for `api`. In `urls()`, after `values['active_version']` is set and `itemkey` is computed, add this block before `if itemkey not in rule.arguments:`:

```python
            if 'collection' in rule.arguments:
                for collection, cls in documents_api.COLLECTION_CLASSES.items():
                    if itemkey in rule.arguments:
                        objects = list(cls.select_version(
                            self.version)[:self.maxobjects])
                    else:
                        objects = [None]
                    for obj in objects:
                        built = dict(values, collection=collection)
                        if obj is not None:
                            built[itemkey] = str(obj.original_id)
                        yield rule.endpoint, rule.build(built)[1]
                continue
```
Add `from bgexplorer.application import documents_api` to the imports, and add `'api.list_documents', 'api.get_document'` to the tuple that holds `'api.list_versions', 'api.get_version'` ("make sure the url discovery found everything", near line 149). Rationale: the smoke test now also serializes every document of the populated test database through `document_json`, which is exactly the coverage that catches a class (activated materials, assemblies with odd references) that the fixture of this plan does not have.

- [ ] **Step 6: Run** — `$BGX_PYTEST tests/test_documents_api.py -v` (all pass), then `$BGX_PYTEST tests/test_app.py -k test1_get_all -v` (passes; it takes a few minutes). A failure in the smoke test on one document is a serializer bug: reproduce it with `document_json` on that document and fix `json_value`.

- [ ] **Step 7: Commit** — `git add -A src tests && git commit -m "Add the list and read routes of the document API"`.

---

### Task 5: `save_json`, create, `PATCH` and `PUT`

**Files:**
- Modify: `src/bgexplorer/application/job_kinds.py`, `src/bgexplorer/application/documents_api.py`, `tests/test_documents_api.py`

**Interfaces:**
- Consumes: `apply_body`, `fetch_document`, `require_current`, `resolve_type` (Tasks 2, 3); `submit_for_api`, `check_editable`, `validation_fields`, `get_json_object` (`api.py`); `Reported`, `reported`, `EDIT` (`job_kinds.py`).
- Produces: kind `save_json` (params `cls, version, mode, objid, type, body, if_match`; result `{'id', 'changed'}`); routes `POST /<collection>` (`create_document`), `PATCH` and `PUT /<collection>/<objid>` (`patch_document`, `put_document`); helpers `writable(collection)`, `created(...)`, `change(...)`.

`mode` is `create`, `patch` or `put`. The kind saves a new document always (a `save()` of a new document is a creation, not a no-op), and an existing one only if `apply_body` says something changed.

- [ ] **Step 1: Write the failing tests.** Append:

```python
class TestCreate(DocCase):
    def post(self, collection, body, **kw):
        return self.client.post(self.url(collection), json=body, **kw)

    def test_creates_an_assembly_through_the_components_collection(self):
        r = self.post('components', {'type': 'assembly', 'name': 'a2'})
        self.assertEqual(r.status_code, 201, r.get_data(as_text=True))
        body = r.get_json()
        self.assertEqual((body['type'], body['name']), ('assembly', 'a2'))
        self.assertTrue(r.headers['Location'].endswith(
            f"/versions/main/components/{body['id']}"))
        self.assertTrue(r.headers['ETag'].startswith('W/"'))
        self.assertEqual(Assembly.select_version('main').get(
            original_id=ObjectId(body['id'])).name, 'a2')

    def test_creates_a_component_and_a_hit_efficiency(self):
        r = self.post('components', {'name': 'c9', 'mass': '3 kg'})
        self.assertEqual(r.status_code, 201, r.get_data(as_text=True))
        self.assertEqual(r.get_json()['type'], 'component')
        r = self.post('hitefficiencies',
                      {'source': 'Th232', 'location': 'c9',
                       'scalars': {'v1': '0.3 dru/mBq'}})
        self.assertEqual(r.status_code, 201, r.get_data(as_text=True))
        self.assertEqual(r.get_json()['scalars_keys'], ['v1'])

    def test_a_missing_required_field_is_400_with_the_field(self):
        self.assertError(self.post('hitefficiencies', {}), 400, 'source')
        self.assertError(self.post('components', {'mass': '1 kg'}), 400,
                         'name')
        self.assertEqual(Component.select_version('main').count(), 2)

    def test_the_client_does_not_choose_the_id(self):
        self.assertError(self.post('components', {
            'id': str(ObjectId()), 'name': 'x', 'mass': '1 kg'}), 400, 'id')

    def test_the_type_must_belong_to_the_collection(self):
        self.assertError(self.post('components', {
            'type': 'hitefficiency', 'name': 'x'}), 400, 'type')
        self.assertError(self.post('components', {
            'type': 3, 'name': 'x'}), 400, 'type')

    def test_a_tag_is_403_and_a_source_term_collection_405(self):
        create_tag('v1', 'main')
        r = self.client.post(self.url('components', version='v1'),
                             json={'name': 'x', 'mass': '1 kg'})
        self.assertError(r, 403)
        r = self.post('sourceterms', {})
        self.assertError(r, 405)
        self.assertEqual(r.headers['Allow'], 'GET, HEAD, OPTIONS')

    def test_a_body_that_is_not_json_is_415_and_not_an_object_400(self):
        r = self.client.post(self.url('components'), data='name=x')
        self.assertEqual(r.status_code, 415)
        self.assertError(self.client.post(
            self.url('components'), json=['name']), 400)


class TestPatch(DocCase):
    def patch(self, body, doc=None, **kw):
        doc = doc or self.comp
        return self.client.patch(self.url('components', self.pid(doc)),
                                 json=body, **kw)

    def test_a_patch_changes_only_what_it_names(self):
        got = self.client.get(self.url('components', self.pid(self.comp)))
        before, etag_before = got.get_json(), got.headers['ETag']
        r = self.patch({'comment': 'hi'})
        self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
        body = r.get_json()
        self.assertEqual((body['comment'], body['name']), ('hi', 'c1'))
        self.assertEqual(body['revision'], before['revision'] + 1)
        self.assertNotEqual(r.headers['ETag'], etag_before)
        self.assertEqual(self.fresh(self.comp).comment, 'hi')

    def test_a_patch_that_changes_nothing_does_not_save(self):
        url = self.url('components', self.pid(self.comp))
        got = self.client.get(url)
        r = self.client.patch(url, json=got.get_json())
        self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
        self.assertEqual(r.headers['ETag'], got.headers['ETag'])
        self.assertEqual(r.get_json()['revision'], got.get_json()['revision'])
        self.assertEqual(self.fresh(self.comp).revision,
                         got.get_json()['revision'])
        r = self.patch({'name': 'c1'})
        self.assertEqual(r.headers['ETag'], got.headers['ETag'])

    def test_null_removes_a_field(self):
        self.patch({'comment': 'hi'})
        r = self.patch({'comment': None})
        self.assertEqual(r.status_code, 200)
        self.assertNotIn('comment', r.get_json())
        self.assertFalse(self.fresh(self.comp).comment)

    def test_a_patch_in_a_branch_forks_the_document_and_keeps_its_id(self):
        vc.create_version('b', 'main')
        r = self.client.patch(self.url('components', self.pid(self.comp),
                                       version='b'), json={'comment': 'b'})
        self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
        self.assertEqual(r.get_json()['id'], self.pid(self.comp))
        self.assertEqual(self.fresh(self.comp, 'b').comment, 'b')
        self.assertFalse(self.fresh(self.comp, 'main').comment)

    def test_validation_errors_are_400_with_fields(self):
        self.assertError(self.patch({'mass': 'garbage'}), 400, 'mass')
        self.assertError(self.patch({'bogus': 1}), 400, 'bogus')
        self.assertError(self.patch({'revision': 99}), 400, 'revision')
        self.assertError(self.patch({'name': None}), 400, 'name')
        self.assertEqual(self.fresh(self.comp).name, 'c1')

    def test_if_match_with_a_stale_etag_is_412_with_the_current_etag(self):
        url = self.url('components', self.pid(self.comp))
        stale = self.client.get(url).headers['ETag']
        self.patch({'comment': 'one'})
        current = self.client.get(url).headers['ETag']
        r = self.patch({'comment': 'two'}, headers={'If-Match': stale})
        self.assertError(r, 412)
        self.assertEqual(r.headers['ETag'], current)
        self.assertEqual(self.fresh(self.comp).comment, 'one')
        r = self.patch({'comment': 'two'}, headers={'If-Match': current})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.fresh(self.comp).comment, 'two')

    def test_if_match_is_checked_again_inside_the_job(self):
        from unittest import mock
        before = self.fresh(self.comp).revision
        with mock.patch.object(documents_api, 'check_preconditions',
                               side_effect=[None, APIError("changed", 412)]):
            r = self.patch({'comment': 'late'},
                           headers={'If-Match': 'W/"anything"'})
        self.assertError(r, 412)
        self.assertEqual(self.fresh(self.comp).revision, before)

    def test_unknown_documents_are_404_and_tags_403(self):
        self.assertError(self.client.patch(self.url(
            'components', str(ObjectId())), json={'comment': 'x'}), 404)
        create_tag('v1', 'main')
        r = self.client.patch(self.url('components', self.pid(self.comp),
                                       version='v1'), json={'comment': 'x'})
        self.assertError(r, 403)

    def test_a_source_term_cannot_be_patched(self):
        term = SourceTerm.select_version('main').first()
        r = self.client.patch(self.url('sourceterms', str(term.original_id)),
                              json={'name': 'x'})
        self.assertError(r, 405)

    def test_attachments_survive_a_patch(self):
        c = Component(name='f', mass='1 kg', attachments=[InlineAttachment(
            filename='a.txt', data=b'\x00binary\xff')]).save()
        r = self.patch({'comment': 'x'}, doc=c)
        self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
        self.assertEqual(self.fresh(c).attachments[0].data, b'\x00binary\xff')

    def test_a_hit_efficiency_scalar_is_merged(self):
        r = self.client.patch(
            self.url('hitefficiencies', self.pid(self.hiteff)),
            json={'scalars': {'v2': '0.2 dru/mBq'}})
        self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
        self.assertEqual(r.get_json()['scalars_keys'], ['v1', 'v2'])


class TestPut(DocCase):
    def put(self, body, doc=None, **kw):
        doc = doc or self.comp
        return self.client.put(self.url('components', self.pid(doc)),
                               json=body, **kw)

    def test_put_resets_what_the_body_leaves_out(self):
        c = self.fresh(self.comp)
        c.comment = 'bye'
        c.save()
        r = self.put({'name': 'c1', 'mass': '2 kg'})
        self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
        self.assertNotIn('comment', r.get_json())
        self.assertFalse(self.fresh(self.comp).comment)

    def test_the_body_of_a_get_is_a_valid_put(self):
        url = self.url('components', self.pid(self.comp))
        got = self.client.get(url)
        r = self.client.put(url, json=got.get_json())
        self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
        self.assertEqual(r.headers['ETag'], got.headers['ETag'])

    def test_a_put_without_the_required_fields_is_400_and_changes_nothing(self):
        self.assertError(self.put({'comment': 'x'}), 400, 'name')
        self.assertEqual(self.fresh(self.comp).name, 'c1')

    def test_a_source_term_cannot_be_replaced(self):
        term = SourceTerm.select_version('main').first()
        self.assertError(self.client.put(
            self.url('sourceterms', str(term.original_id)), json={}), 405)
```

Notes: `test_a_patch_in_a_branch_forks_the_document_and_keeps_its_id` relies on `vc.create_version('b', 'main')` branching with tags only, the document being forked on the first edit. `{'name': None}` removes `name`, which is required, so the save fails validation; this pins the `Reported("Invalid document", 400, fields)` conversion in `save_json` (a `ValidationError` is not mapped by `reported`).

- [ ] **Step 2: Run, expect failure** — `$BGX_PYTEST tests/test_documents_api.py -k "TestCreate or TestPatch or TestPut" -v` → `405 Method Not Allowed` for every write.

- [ ] **Step 3: Add the `save_json` kind** to `job_kinds.py` (next to `save_settings`). Imports to add: `from .documents_api import apply_body, fetch_document, require_current, resolve_type` and `from .api import validation_fields` (extend the existing `.api` import line). Code:

```python
@jobs.job_kind('save_json', label='Saving a document', **EDIT)
@reported
def save_json(params):
    """ `params`: cls, version, mode ('create', 'patch' or 'put'), objid (not
    for create), type (create only; a subclass name or None), body (the JSON
    object), if_match (the `If-Match` header or None). A document that the
    body leaves as it is is not saved, because a save is a new revision """
    version = params['version']
    cls = DOCUMENT_CLASSES[params['cls']]
    check_writable(version)
    jobs.progress(0, stage='saving')
    if params['mode'] == 'create':
        doc = resolve_type(cls, params.get('type'))(version_tag=version)
    else:
        doc = fetch_document(cls, version, params['objid'], whole=True)
        require_current(doc, params.get('if_match'))
    changed = apply_body(doc, params['body'],
                         replace=params['mode'] != 'patch')
    if params['mode'] == 'create' or changed:
        try:
            doc.save()
        except ValidationError as e:
            raise Reported("Invalid document", 400, validation_fields(e)) from e
    return {'id': str(doc.original_id), 'changed': changed}
```
`DOCUMENT_CLASSES` is imported in `job_kinds.py` by plan 03 (from `.documents`).

- [ ] **Step 4: Add the routes** to `add_document_routes` (inside the function, after `get_document`). First two module-level helpers before it, and the imports `from .api import submit_for_api, validation_fields` (merge):

```python
def writable(collection: str):
    """ (class, version tag) for a request that changes documents: a 403 for
    a tag, a 405 for the derived source terms """
    cls, tag = resolve(collection)
    if cls.VERSION_DERIVED:
        raise APIError(f"{collection} are derived from the components and "
                       "can't be changed one by one", 405,
                       headers={'Allow': 'GET, HEAD, OPTIONS'})
    check_editable(tag)
    return cls, tag


def created(collection, cls, tag, objid):
    doc = fetch_document(cls, tag, objid)
    response = document_response(doc, 201)
    response.headers['Location'] = flask.url_for(
        'api.get_document', active_version=tag, collection=collection,
        objid=objid)
    return response


def change(collection, objid, mode):
    """ A PATCH or PUT: check the preconditions against the current document
    now (a fast 412 that carries the current ETag), then submit the job, which
    checks them again when it runs """
    cls, tag = writable(collection)
    body = get_json_object()
    doc = fetch_document(cls, tag, objid, deferred=False)
    check_preconditions(doc, flask.request)
    job, early = submit_for_api('save_json', {
        'cls': cls.__name__, 'version': tag, 'mode': mode, 'objid': objid,
        'type': None, 'body': body,
        'if_match': flask.request.headers.get('If-Match')}, tag)
    return early or document_response(fetch_document(cls, tag, objid))
```
and in `add_document_routes`:

```python
    @api.post(base)
    def create_document(collection):
        cls, tag = writable(collection)
        body = get_json_object()
        if 'id' in body:
            raise APIError("A new document gets its id from the server",
                           fields={'id': "not allowed when creating"})
        typename = body.pop('type', None)
        if typename is not None and not isinstance(typename, str):
            raise APIError("type must be a string",
                           fields={'type': "must be a string"})
        resolve_type(cls, typename)
        job, early = submit_for_api('save_json', {
            'cls': cls.__name__, 'version': tag, 'mode': 'create',
            'objid': None, 'type': typename, 'body': body,
            'if_match': None}, tag)
        return early or created(collection, cls, tag, job.result['id'])

    @api.patch(base + '/<objid>')
    def patch_document(collection, objid):
        return change(collection, objid, 'patch')

    @api.put(base + '/<objid>')
    def put_document(collection, objid):
        return change(collection, objid, 'put')
```
`get_json_object` is expected to raise `APIError(400)` for a body that is not an object. The `405` for sources terms is raised by `writable` before the body is read, so `PUT .../sourceterms/<id>` with `{}` gives 405.

- [ ] **Step 5: Run** — `$BGX_PYTEST tests/test_documents_api.py -v`. Expected: all pass. If `test_if_match_is_checked_again_inside_the_job` returns 200, `require_current` is not calling the module-global `check_preconditions` (check that `documents_api.py` imports the name and does not alias it).

- [ ] **Step 6: Run the regression for the kinds** — `$BGX_PYTEST tests/test_jobs_edits.py -v`. Expected: pass (this task touched no existing kind).

- [ ] **Step 7: Commit** — `git add -A src tests && git commit -m "Add create, PATCH and PUT of documents as save_json jobs"`.

---

### Task 6: Delete and clone

**Files:**
- Modify: `src/bgexplorer/application/job_kinds.py`, `src/bgexplorer/application/documents_api.py`, `tests/test_documents_api.py`

**Interfaces:**
- Consumes: kinds `delete_document` (params `cls, version, objid`; now also `if_match`) and `clone_document` (params `cls, version, objid`).
- Produces: `DELETE /<collection>/<objid>` (`delete_document` route; `204`), `POST /<collection>/<objid>/clone` (`clone_document` route; `201`, `Location` of the copy). The `clone_document` kind's result gains `'id'` (the copy's `original_id`).

Both kinds are used by the pages, so the changes keep their results (`messages`, `redirect`) and only add. They become `@reported` and load with `fetch_document`: until now they raised `LookupError` for an unknown document (not mapped by `reported`, so a job failure with no status), which the API needs as a `404`. Pages that delete or clone a document that is gone get the same message with a `404` now.

- [ ] **Step 1: Write the failing tests.** Append:

```python
class TestDelete(DocCase):
    def delete(self, doc=None, **kw):
        doc = doc or self.comp
        return self.client.delete(self.url('components', self.pid(doc)), **kw)

    def test_delete_is_204_and_removes_it_from_this_version_only(self):
        vc.create_version('b', 'main')
        r = self.client.delete(self.url('components', self.pid(self.comp),
                                        version='b'))
        self.assertEqual(r.status_code, 204)
        self.assertEqual(r.get_data(), b'')
        self.assertEqual(Component.select_version('b').filter(
            original_id=self.comp.original_id).count(), 0)
        self.assertEqual(Component.select_version('main').filter(
            original_id=self.comp.original_id).count(), 1)

    def test_a_deleted_document_is_404(self):
        self.delete()
        self.assertError(self.client.get(self.url(
            'components', self.pid(self.comp))), 404)
        self.assertError(self.delete(), 404)

    def test_if_match_guards_a_delete(self):
        url = self.url('components', self.pid(self.comp))
        stale = self.client.get(url).headers['ETag']
        self.client.patch(url, json={'comment': 'x'})
        self.assertError(self.delete(headers={'If-Match': stale}), 412)
        self.assertEqual(self.client.get(url).status_code, 200)
        current = self.client.get(url).headers['ETag']
        self.assertEqual(self.delete(headers={'If-Match': current})
                         .status_code, 204)

    def test_a_tag_is_403_and_source_terms_405(self):
        create_tag('v1', 'main')
        self.assertError(self.client.delete(self.url(
            'components', self.pid(self.comp), version='v1')), 403)
        term = SourceTerm.select_version('main').first()
        self.assertError(self.client.delete(self.url(
            'sourceterms', str(term.original_id))), 405)


class TestClone(DocCase):
    def clone(self, doc=None, body=None, version='main'):
        doc = doc or self.comp
        return self.client.post(
            self.url('components', self.pid(doc), '/clone', version),
            json={} if body is None else body)

    def test_clone_makes_a_named_copy_and_points_to_it(self):
        r = self.clone()
        self.assertEqual(r.status_code, 201, r.get_data(as_text=True))
        body = r.get_json()
        self.assertEqual(body['name'], 'c1 (copy)')
        self.assertNotEqual(body['id'], self.pid(self.comp))
        self.assertTrue(r.headers['Location'].endswith(
            f"/components/{body['id']}"))
        self.assertTrue(r.headers['ETag'].startswith('W/"'))
        self.assertEqual(Component.select_version('main').count(), 3)

    def test_an_assembly_is_cloned_as_an_assembly(self):
        self.assertEqual(self.clone(self.assembly).get_json()['type'],
                         'assembly')

    def test_clone_needs_a_json_body(self):
        r = self.client.post(self.url(
            'components', self.pid(self.comp), '/clone'))
        self.assertEqual(r.status_code, 415)

    def test_unknown_is_404_and_a_tag_403(self):
        self.assertError(self.client.post(self.url(
            'components', str(ObjectId()), '/clone'), json={}), 404)
        create_tag('v1', 'main')
        self.assertError(self.clone(version='v1'), 403)
```

- [ ] **Step 2: Run, expect failure** — `$BGX_PYTEST tests/test_documents_api.py -k "TestDelete or TestClone" -v` → `405` from the framework for every request.

- [ ] **Step 3: Update the two kinds** in `job_kinds.py`:

```python
@jobs.job_kind('delete_document', label='Deleting a document', **EDIT)
@reported
def delete_document(params):
    """ `params`: cls, version, objid, and optionally if_match (an `If-Match`
    header value that the document must still match) """
    version = params['version']
    cls = DOCUMENT_CLASSES[params['cls']]
    check_writable(version)
    obj = fetch_document(cls, version, params['objid'], deferred=False)
    require_current(obj, params.get('if_match'))
    # only removes it from this version
    obj.delete()
    return {'messages': [[f"Deleted {obj} from {version}", 'success']],
            'redirect': build_url(f'{cls.__name__.lower()}.overview',
                                  active_version=version)}


@jobs.job_kind('clone_document', label='Copying a document', **EDIT)
@reported
def clone_document(params):
    """ `params`: cls, version, objid. The result has the `id` of the copy """
    version = params['version']
    cls = DOCUMENT_CLASSES[params['cls']]
    check_writable(version)
    original = fetch_document(cls, version, params['objid'], whole=True)
    copy = original.clone()
    if hasattr(copy, 'name'):
        copy.name = f"{original.name} (copy)"
    copy.save()
    return {'id': str(copy.original_id),
            'messages': [[f"Created {copy} as a copy of {original}",
                          'success']],
            'redirect': build_url(f'{cls.__name__.lower()}.edit',
                                  objid=str(copy.original_id),
                                  active_version=version)}
```
Replace plan 03's `load_document` uses in these two kinds only; if `load_document` and `_load` have no other user in `job_kinds.py`, drop their imports (`grep -n "load_document\|_load(" src/bgexplorer/application/job_kinds.py`).

- [ ] **Step 4: Add the routes** inside `add_document_routes`:

```python
    @api.delete(base + '/<objid>')
    def delete_document(collection, objid):
        cls, tag = writable(collection)
        doc = fetch_document(cls, tag, objid, deferred=False)
        check_preconditions(doc, flask.request)
        job, early = submit_for_api('delete_document', {
            'cls': cls.__name__, 'version': tag, 'objid': objid,
            'if_match': flask.request.headers.get('If-Match')}, tag)
        return early or flask.Response(status=204)

    @api.post(base + '/<objid>/clone')
    def clone_document(collection, objid):
        cls, tag = writable(collection)
        fetch_document(cls, tag, objid, deferred=False)
        job, early = submit_for_api('clone_document', {
            'cls': cls.__name__, 'version': tag, 'objid': objid}, tag)
        return early or created(collection, cls, tag, job.result['id'])
```
Route functions here are named `delete_document`/`clone_document` like the kinds; they are in different modules and endpoint names are `api.delete_document`, `api.clone_document`, which do not clash with the page blueprints' endpoints.

- [ ] **Step 5: Run** — `$BGX_PYTEST tests/test_documents_api.py tests/test_jobs_edits.py -v`. Expected: pass. `test_jobs_edits.py` covers the pages' delete and clone, which now run through the changed kinds.

- [ ] **Step 6: Commit** — `git add -A src tests && git commit -m "Add delete and clone of documents to the API"`.

---

### Task 7: Bulk delete and clone, the template global, and the copy id

**Files:**
- Modify: `src/bgexplorer/application/job_kinds.py` (plan 04's helpers and the two clone kinds), `src/bgexplorer/application/documents_api.py`, `tests/test_documents_api.py`

**Interfaces:**
- Consumes (plan 04): kinds `bulk_delete`, `bulk_clone` (params `cls, version, ids`), `sourceterms_bulk_delete`, `sourceterms_bulk_clone` (params `version, ids`); `item_ok`, `run_items`.
- Produces: `POST /<collection>/bulk/<action>` (`bulk_documents`; `action` is `delete` or `clone`); template global `document_api_url(collection=None)`; the `copy` key of an item result.

Contract (the shape plan 04 fixed, plus `copy`): `{'results': [{'id', 'ok', 'error', 'copy'?}], 'succeeded', 'failed'}`. Status `200` when the job ran, whatever the items did; `400` for bad `ids`; `403` for a tag (no job is made); `202` while the job is still running. For `clone`, `copy` is the `original_id` of the new document, so a script can go on with it.

- [ ] **Step 1: Write the failing tests.** Append:

```python
class TestBulk(DocCase):
    def bulk(self, collection, action, ids, version='main'):
        return self.client.post(
            self.url(collection, 'bulk', f'/{action}', version),
            json={'ids': ids})

    def test_bulk_delete(self):
        extra = Component(name='c2', mass='1 kg').save()
        r = self.bulk('components', 'delete',
                      [self.pid(self.comp), self.pid(extra)])
        self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
        body = r.get_json()
        self.assertEqual((body['succeeded'], body['failed']), (2, 0))
        self.assertEqual({row['id'] for row in body['results']},
                         {self.pid(self.comp), self.pid(extra)})
        self.assertTrue(all(row['ok'] and row['error'] is None
                            for row in body['results']))
        self.assertEqual(Component.select_version('main').filter(
            name__in=['c1', 'c2']).count(), 0)

    def test_a_partial_failure_is_200_with_per_item_results(self):
        r = self.bulk('components', 'delete',
                      [self.pid(self.comp), str(ObjectId()), 'nonsense'])
        self.assertEqual(r.status_code, 200)
        body = r.get_json()
        self.assertEqual((body['succeeded'], body['failed']), (1, 2))
        by_id = {row['id']: row for row in body['results']}
        self.assertTrue(by_id[self.pid(self.comp)]['ok'])
        self.assertFalse(by_id['nonsense']['ok'])
        self.assertTrue(by_id['nonsense']['error'])
        self.assertNotIn('url', by_id['nonsense'])

    def test_bulk_clone_reports_the_copies(self):
        r = self.bulk('components', 'clone',
                      [self.pid(self.comp), self.pid(self.assembly)])
        self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
        rows = r.get_json()['results']
        self.assertTrue(all(row['ok'] and row['copy'] for row in rows))
        self.assertTrue(all(row['copy'] != row['id'] for row in rows))
        names = sorted(Component.select_version('main').scalar('name'))
        self.assertEqual(names, ['a1', 'a1 (copy)', 'c1', 'c1 (copy)'])
        copy = self.client.get(self.url('components', rows[0]['copy']))
        self.assertEqual(copy.status_code, 200)

    def test_bulk_on_source_terms(self):
        terms = [str(t.original_id)
                 for t in SourceTerm.select_version('main')]
        self.assertTrue(terms)
        r = self.bulk('sourceterms', 'clone', terms[:1])
        self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
        self.assertEqual(r.get_json()['succeeded'], 1)
        self.assertTrue(r.get_json()['results'][0]['copy'])
        r = self.bulk('sourceterms', 'delete', terms[:1])
        self.assertEqual(r.get_json()['succeeded'], 1)

    def test_bad_bodies_are_400_on_ids(self):
        for body in ({}, {'ids': []}, {'ids': 'x'}, {'ids': [1]},
                     {'ids': ['x'] * (documents_api.MAX_BULK + 1)}):
            with self.subTest(body=str(body)[:30]):
                self.assertError(self.client.post(
                    self.url('components', 'bulk', '/delete'), json=body),
                    400, 'ids')

    def test_bulk_on_a_tag_is_403_and_makes_no_job(self):
        from bgexplorer.jobs import models
        create_tag('v1', 'main')
        before = models.Job.objects.count()
        self.assertError(self.bulk('components', 'delete',
                                   [self.pid(self.comp)], 'v1'), 403)
        self.assertEqual(models.Job.objects.count(), before)
        self.assertEqual(Component.select_version('v1').filter(
            original_id=self.comp.original_id).count(), 1)

    def test_bulk_is_not_confused_with_clone_of_an_object_named_bulk(self):
        r = self.bulk('components', 'clone', [self.pid(self.comp)])
        self.assertEqual(r.status_code, 200)
        self.assertIn('results', r.get_json())

    def test_an_unknown_action_is_404(self):
        self.assertEqual(self.client.post(
            self.url('components', 'bulk', '/explode'),
            json={'ids': ['x']}).status_code, 404)

    def test_the_other_classes_have_bulk_too(self):
        r = self.bulk('hitefficiencies', 'delete', [self.pid(self.hiteff)])
        self.assertEqual(r.get_json()['succeeded'], 1)
        r = self.bulk('emissionspecs', 'clone', [self.pid(self.spec)])
        self.assertEqual(r.get_json()['succeeded'], 1)

    def test_the_list_validator_changes_after_a_bulk_delete(self):
        first = self.client.get(self.url('components')).headers.get('ETag')
        self.bulk('components', 'delete', [self.pid(self.assembly)])
        self.assertNotEqual(
            self.client.get(self.url('components')).headers.get('ETag'),
            first)
```
(If `Component.select_version(...).scalar('name')` is not available in the installed MongoEngine, use `[c.name for c in ...]`.)

- [ ] **Step 2: Run, expect failure** — `$BGX_PYTEST tests/test_documents_api.py -k TestBulk -v` → `404`/`405` (the bulk URL is read as the `<objid>/clone`-less document route).

- [ ] **Step 3: Carry the copy's id in plan 04's helpers** (`job_kinds.py`).
  - `item_ok`: `def item_ok(item_id, url=None, copy=None) -> dict:` returning `{'id': str(item_id), 'ok': True, 'error': None, 'url': url}` plus `'copy': str(copy)` only when `copy is not None`.
  - `run_items`: replace `results.append(item_ok(objid, action(objid)))` with
    ```python
            outcome = action(objid)
            url, copy = outcome if isinstance(outcome, tuple) else (outcome, None)
            results.append(item_ok(objid, url, copy))
    ```
    and extend its docstring: "`action` returns the item's url or None, or a `(url, copy_id)` for a clone".
  - `bulk_clone`: the inner function ends `return build_url(...), str(copy.original_id)` (keep the `build_url(...)` call as it is, as the first element of the tuple).
  - `sourceterms_bulk_clone`: the inner function becomes `copy = _load_sourceterm(version, stid).clone().save(); return None, str(copy.original_id)`.
  Existing plan-04 tests assert `item_ok('a', '/a')` equals `{'id','ok','error','url'}` (no `copy`) and keep passing; add one test to `tests/test_job_items.py`:
  ```python
      def test_a_copy_is_reported_only_when_there_is_one(self):
          self.assertNotIn('copy', kinds.item_ok('a'))
          self.assertEqual(kinds.item_ok('a', None, 'b')['copy'], 'b')
  ```

- [ ] **Step 4: Add the route and the template global** in `add_document_routes`:

```python
    @api.post(base + '/bulk/<any(delete,clone):action>')
    def bulk_documents(collection, action):
        cls, tag = resolve(collection)
        check_editable(tag)
        ids = bulk_ids()
        if cls.VERSION_DERIVED:
            kind, params = f'sourceterms_bulk_{action}', {
                'version': tag, 'ids': ids}
        else:
            kind, params = f'bulk_{action}', {
                'cls': cls.__name__, 'version': tag, 'ids': ids}
        job, early = submit_for_api(kind, params, tag)
        return early or flask.jsonify(bulk_result(job.result))

    @api.app_template_global('document_api_url')
    def document_api_url(collection=None):
        """ The list URL of `collection`, by default the one of the page
        blueprint being rendered, in the active version """
        collection = collection or COLLECTION_OF[flask.request.blueprint]
        return flask.url_for('api.list_documents',
                             active_version=flask.g.active_version,
                             collection=collection)
```
Werkzeug picks the rule with more static parts, so `/components/bulk/clone` is the bulk rule and not `<objid>/clone`; the test above pins it. The `403` comes from `check_editable` before `bulk_ids`, so a tag is refused with no job even for a bad body.

- [ ] **Step 5: Run** — `$BGX_PYTEST tests/test_documents_api.py tests/test_job_items.py tests/test_jobs_bulk.py -v`. Expected: pass (plan 04's `tests/test_jobs_bulk.py` still tests the HTML bulk routes, which Task 8 removes).

- [ ] **Step 6: Commit** — `git add -A src tests && git commit -m "Add bulk delete and clone to the document API"`.

---

### Task 8: Move the bulk bars to the API

**Files:**
- Modify: `src/bgexplorer/application/templates/datatable.html`, `src/bgexplorer/application/templates/utils.html`, `src/bgexplorer/application/blueprints.py`, `src/bgexplorer/application/jobs.py`, `tests/test_jobs_bulk.py`, `tests/test_documents_api.py`

**Interfaces:**
- Consumes: `document_api_url` (Task 7), `jobs.status` route (`/jobs/<job_id>/status`).
- Produces: bulk bars that post to `/api/v1/versions/<v>/<collection>/bulk/<action>`; no `bulk` routes in the page blueprints.

The only JavaScript-initiated mutations in the pages are the bulk delete and clone of the overview tables and of the source term table. They are moved because after this plan each would be a second, HTML-prefixed copy of an API endpoint. The create and edit forms, attachments, spectra and the other `POST`s are classic form posts that redirect to a status page; they stay (see "Decisions").

- [ ] **Step 1: Write the failing tests** (UI wiring, in `tests/test_documents_api.py`):

```python
from tests.test_app_components import AppTestCase


class TestBulkBarsUseTheApi(AppTestCase):
    def setUp(self):
        super().setUp()
        vc.create_version('main')
        self.spec = EmissionSpec(name='e1', sources=[
            EmissionSource(name='K40', rate='1 mBq/kg')]).save()
        self.c3 = Component(name='c3', mass='1 kg', specs=[self.spec]).save()

    def test_every_overview_with_a_bulk_bar_points_at_its_collection(self):
        pages = {'component.overview': 'components',
                 'assembly.overview': 'components',
                 'emissionspec.overview': 'emissionspecs',
                 'hitefficiency.overview': 'hitefficiencies',
                 'activatedmaterial.overview': 'activatedmaterials'}
        for endpoint, collection in pages.items():
            with self.subTest(endpoint=endpoint):
                html = self.html(self.client.get(self.url(endpoint)))
                self.assertIn(
                    f'data-bulk-api="/api/v1/versions/main/{collection}"',
                    html)

    def test_the_source_term_table_points_at_sourceterms(self):
        html = self.html(self.client.get(
            self.url('component.sourceterms', object=self.c3)))
        self.assertIn(
            'data-bulk-api="/api/v1/versions/main/sourceterms"', html)

    def test_the_status_page_url_is_on_the_bar(self):
        html = self.html(self.client.get(self.url('component.overview')))
        self.assertIn('data-jobs-status="/jobs/JOBID/status"', html)

    def test_the_html_bulk_routes_are_gone(self):
        endpoints = {rule.endpoint for rule in self.app.url_map.iter_rules()}
        self.assertFalse([e for e in endpoints if 'bulk' in e
                          and not e.startswith('api.')], endpoints)

    def test_every_page_blueprint_with_documents_has_a_collection(self):
        for name in self.app.blueprints:
            cls = getattr(self.app.blueprints[name], 'doc_cls', None)
            if cls is not None:
                self.assertIn(name, documents_api.COLLECTION_OF)
```
The names of the page endpoints (`assembly.overview`, `hitefficiency.overview`, ...) and of the source term page (`component.sourceterms` with `object=`) are the ones the existing tests use (`self.url('component.sourceterms', object=c3)`); if an overview endpoint does not exist under one of these names, take the list from `grep -n "overview" src/bgexplorer/application/blueprints.py` and fix the dict, which is data, not logic.

- [ ] **Step 2: Run, expect failure** — `$BGX_PYTEST tests/test_documents_api.py -k TestBulkBars -v` → no `data-bulk-api` in the HTML.

- [ ] **Step 3: Update `datatable.html`.**
  1. In the macro `render`, put the API URL and the status URL on the bulk bar. Change the signature's `bulk=false` to take either `true` or a collection name, and the bar's opening tag (line ~154) to:
     ```jinja
     {%- if bulk %}
     {%- set collection = bulk if bulk is string else none %}
     <div id="bulk-bar" class="mb-2" style="visibility: hidden"
          data-bulk-api="{{ document_api_url(collection) }}"
          data-jobs-status="{{ url_for('jobs.status', job_id='JOBID') }}">
     ```
     (Keep the modal and buttons as they are; the `{%- if bulk %}` that starts the modal block already exists, so put the `set` there, once, and reuse `collection` in the bar.)
  2. In the script, replace `var _base = window.location.pathname.replace(/\/$/, '');` with nothing (it is no longer used; if the `bulk-export` code uses it, keep it) and replace the two `fetch` listeners and plan 04's `_bulk` (or, if plan 04 has not been merged, the bodies at lines ~110 to 118) by:
     ```js
        async function _bulk(action) {
            var response = await fetch(_bar.dataset.bulkApi + '/bulk/' + action, {
                method: 'POST',
                headers: {'Content-Type': 'application/json'},
                body: JSON.stringify({ids: [..._selected]})
            });
            var reply = await response.json().catch(function() { return {}; });
            if (response.status === 202 && reply.id) {
                // still running: the status page goes on to this page when it is done
                location.href = _bar.dataset.jobsStatus.replace('JOBID', reply.id)
                    + '?next=' + encodeURIComponent(location.pathname + location.search);
                return;
            }
            if (!response.ok) {
                alert((reply.error && reply.error.message) || 'The request failed (' + response.status + ')');
            } else if (reply.failed) {
                alert(reply.failed + ' failed:\n' + reply.results.filter(function(r) { return !r.ok; })
                    .map(function(r) { return r.id + ': ' + r.error; }).join('\n'));
            }
            location.reload();
        }
        document.getElementById('bulk-delete-confirm').addEventListener('click', function() {
            _deleteModal.hide();
            _bulk('delete');
        });
        document.getElementById('bulk-clone').addEventListener('click', function() { _bulk('clone'); });
     ```
     The `202` body is the job's JSON (`id` is the job id), as `api.accepted` writes it.
  3. The overview macro (`overview`, line ~176) keeps `bulk=true` (the page's blueprint decides the collection through `COLLECTION_OF`). In `utils.html:44`, the source term table: `datatable.render(headers, bulk='sourceterms', ajax_url=data_url, ...)`.
  The `_csrf` variable is still used by other code in that script if `grep -n "_csrf" datatable.html` finds more than the removed fetches; remove it only if it is unused.

- [ ] **Step 4: Remove the old routes.** In `blueprints.py` delete the four routes (`bulk_delete` and `bulk_clone` of `CollectionViews`, `sourceterms_bulk_delete` and `sourceterms_bulk_clone`), then `request_ids`; in `jobs.py` delete `submit_for_json`; each only if `grep -rn "request_ids\|submit_for_json\|bulk_delete\|bulk_clone" src tests` shows no other user. (If plan 04's later tasks added another user of `submit_for_json`, keep it.) The kinds stay: the API submits them.

- [ ] **Step 5: Port plan 04's tests.** `tests/test_jobs_bulk.py` tests the removed routes (`self.client.post(self.url('component.bulk_delete'), json={'ids': ...})`, the flashes, the `reject_read_only` cases). Rewrite each as the same assertion over `POST /api/v1/versions/<v>/components/bulk/delete|clone`, keeping what it pins (the per-item results, the partial failure, the tag `403`, the foreign-lock queueing) and dropping what no longer exists (the flashed messages, the `reply.wait` URL). `test_sourceterm_bulk` in `tests/test_app_components.py` is ported the same way, to `/sourceterms/bulk/delete` and `/clone`. The kind-level tests (`run_items`, the kinds called with params) are untouched.
  Then add a foreign-lock test for the new endpoints to `tests/test_documents_api.py`:

```python
from bgexplorer.jobs import models as job_models
from bgexplorer.versioning.locks import acquire_lock, release_lock
from tests.test_jobs_edits import ThreadedEditCase, only_job


class TestInTheBackground(ThreadedEditCase):
    def test_a_patch_during_a_lock_is_accepted_and_runs_afterwards(self):
        url = f'{API}/versions/b/components/{self.c1.original_id}'
        token = acquire_lock('b', 'someone else')
        try:
            r = self.client.patch(url, json={'comment': 'late'},
                                  headers={'Prefer': 'respond-async'})
            self.assertEqual(r.status_code, 202, r.get_data(as_text=True))
            self.assertIn('/jobs/', r.headers['Location'])
            job = only_job('save_json')
            self.assertIsNone(Component.select_version('b').get(
                original_id=self.c1.original_id).comment)
        finally:
            release_lock('b', token)
        self.assertEqual(self.finish(job.id).status, 'succeeded')
        self.assertEqual(Component.select_version('b').get(
            original_id=self.c1.original_id).comment, 'late')
        self.assertIsNone(Component.select_version('main').get(
            original_id=self.c1.original_id).comment)

    def test_a_bulk_during_a_lock_is_accepted_too(self):
        token = acquire_lock('b', 'someone else')
        try:
            r = self.client.post(
                f'{API}/versions/b/components/bulk/clone',
                json={'ids': [str(self.c1.original_id)]},
                headers={'Prefer': 'respond-async'})
            self.assertEqual(r.status_code, 202, r.get_data(as_text=True))
            job = only_job('bulk_clone')
        finally:
            release_lock('b', token)
        job = self.finish(job.id)
        self.assertEqual(job.status, 'succeeded')
        self.assertEqual(job.result['succeeded'], 1)
```
`ThreadedEditCase` logs in as an editor in `setUp`, and the API uses the same sessions. The `Prefer: respond-async` header makes the API answer `202` without waiting (plan 03's `wait_preference`); without it a job that waits for a lock would be waited for until `JOBS_API_WAIT_SECONDS`.

- [ ] **Step 6: Run** — `$BGX_PYTEST tests/test_documents_api.py tests/test_jobs_bulk.py tests/test_app_components.py tests/test_no_request_mutations.py -v`. Expected: pass. Then open an overview page in a browser with the dev server (`/home/agent/workspace/.venv/bin/python -m bgexplorer ...` as in `docs/development.md`), select two rows, clone, delete, and check the console for errors: the JS cannot be unit-tested here, and this is the one check that it works.

- [ ] **Step 7: Commit** — `git add -A src tests && git commit -m "Move the bulk bars of the tables to the document API"`.

---

### Task 9: Docs, regression, self-review

**Files:**
- Modify: `docs/api.md`

- [ ] **Step 1: Update `docs/api.md`.** Replace the warning at the top with: "The API is at version `v1` and still incomplete: versions and documents can be managed; attachments, spectra and importing files go through the web pages. Expect changes while Background Explorer is in alpha." Add a "Documents" section after the versions sections, with:
  - the collections table (`components` (also assemblies, `type` says which), `emissionspecs`, `hitefficiencies`, `activatedmaterials`, `sourceterms` (read-only, bulk delete and clone)), the identity (`id` is the public id, the only one there is; references in a document are such ids), and the read-only fields (`id`, `type`, `revision`, `modified`, `enteredby`, `owner`, `attachments` and the derived fields: echoing them back unchanged is fine, changing them is `400`);
  - one request and response example for each of: list (with `fields`, `limit`, `offset`, `sort`), `GET` (ETag, `If-None-Match` and `304`), `POST` (`type`, `201`, `Location`), `PATCH` (merge patch, `null` removes a key, lists replace whole; a body that changes nothing does not create a revision), `PUT` (replace; the body of a `GET` is valid), `DELETE` (`204`, only from this version), `clone` (body `{}`, `201`), bulk (the result shape with the example of a partial failure, `copy` for clones);
  - concurrency: `If-Match` on `PATCH`, `PUT` and `DELETE`, `412` carries the current `ETag` when it is found at once and not when another change slips in while the job waits (re-`GET`); `Prefer: respond-async` and `Prefer: wait=N` for the `202` flow, linking to the jobs section;
  - the limits from "Known limitations" that a client can meet (NaN dialect, offset paging, the 16 MB body).

- [ ] **Step 2: Run the whole suite once** — `$BGX_PYTEST tests -q` (about 14 minutes; nothing else may run). Expected: all pass. Fix what fails in the task that caused it, not here.

- [ ] **Step 3: Check the layering and the placeholders** — `$BGX_PYTEST tests/test_layering.py -v` passes; `grep -rn "TODO\|FIXME\|XXX" src/bgexplorer/application/documents_api.py` finds nothing; `python -c "import bgexplorer.application.job_kinds"` (with `PYTHONPATH=src`) imports without a cycle.

- [ ] **Step 4: Drop the scratch database and commit** — `mongosh --quiet mongodb://127.0.0.1:27017/bgx_plan05 --eval 'db.dropDatabase()'`, then `git add -A docs src tests && git commit -m "Document the document API"`.

---

## Contract deviations and assumptions

Report to the overview's owner; none of them is applied to the overview here.

1. **New kind `save_json`** (`EDIT`; params `cls, version, mode, objid, type, body, if_match`; result `{'id', 'changed'}`). The overview lists no kind for `PATCH`/`PUT`/`POST` of a document. Not `save_document` (the page edit kind, which takes a form).
2. **`clone_document`'s result gains `id`** (the copy's `original_id`); **`delete_document` takes an optional `if_match`**. Both additive. Both kinds become `@reported` and load with `fetch_document` (a `404` `APIError`) instead of `load_document` (a `LookupError`), so a vanished document is a `404` job failure rather than an unmapped error.
3. **Plan 04's helpers change**: `item_ok(item_id, url=None, copy=None)` adds `copy` only when given, `run_items` accepts `(url, copy_id)` from an action, and `bulk_clone` and `sourceterms_bulk_clone` return it. Plan 04's `bulk` params (`cls, version, ids`; `version, ids`) are used as they are.
4. **Plan 04's four HTML bulk routes, `request_ids`, `submit_for_json` (if nothing else uses it), `tests/test_jobs_bulk.py`'s route tests and `test_sourceterm_bulk` are replaced** by the API and ported tests (Task 8). Plan 04 should either not write them or expect this edit.
5. **`add_document_routes(api)` is called from `app.py`** between `csrf.exempt(api)` and `register_blueprint`; the pure logic is in `documents_api.py`, which imports `api`, `documents`, `etag`; `job_kinds.py` imports `documents_api`.
6. **`tests/test_app.py::urls()` is edited** (a `collection` branch) and the "found everything" tuple gets `api.list_documents`, `api.get_document`. Plan 06 also edits this file for its own endpoints (`SKIP_ENDPOINTS`); the two edits are in different places, but rebase carefully.
7. **API shapes the overview left open**: the list key is the collection name with `total`, `limit`, `offset`; collection names are plural class names, not the page prefixes; source terms are read-only plus bulk; `clone` needs a `{}` JSON body (because of the `415` rule); the list has no `ETag` of its own (it relies on the app-level page ETag); `If-Match` is optional; the in-job `412` has no `ETag` header.
8. **Deferred, with reasons above**: attachments, spectrum import/rename/delete, make-specific, creating owned specs (`owner` is read-only), list filters, the `api/<id>` export routes.
9. **Dropped**: the flash of the bulk bars' success message. **Added dependency**: the template global `document_api_url`, registered on the API blueprint, so it is available in every page template.

## Self-Review

- Spec coverage: list with `fields`, paging and sort (Task 4); create, `PATCH`, `PUT` with `If-Match` and the no-op skip (Task 5); delete and clone (Task 6); bulk with the per-item shape (Task 7); `document_json` with public ids, spectra inline and no bulky data over the classes the fixture has, and the smoke test over every populated class (Tasks 1, 4); the UI's JS mutations moved (Task 8); docs (Task 9).
- Every task starts with a failing test and ends with a commit; every step has the code or the exact edit.
- Names are consistent across tasks: `fetch_document(cls, version, objid, whole=False, deferred=True)`, `require_current(doc, if_match)`, `resolve_type(cls, typename)`, `apply_body(doc, body, replace=False)`, `writable(collection)`, `resolve(collection)`, `document_response(doc, status=200)`, `created(collection, cls, tag, objid)`, `bulk_result(result)`, kinds `save_json`, `delete_document`, `clone_document`, `bulk_delete`, `bulk_clone`, `sourceterms_bulk_delete`, `sourceterms_bulk_clone`.

## Open questions (for the user)

1. Should `If-Match` be required for `PATCH`, `PUT` and `DELETE` (a `428` without it), as the safest API would? The plan makes it optional because the pages are last-writer-wins and a script that does not care should not need an extra `GET`.
2. Should a client be able to choose the `id` of a created document (an import script that wants to re-create a document with its old id)? The plan refuses it (`400` on `id`); allowing it needs a rule for collisions between versions.
3. Is the collection naming (`hitefficiencies`, `activatedmaterials`) the one the API-CLI should use after beta? Changing it later is a breaking change.
