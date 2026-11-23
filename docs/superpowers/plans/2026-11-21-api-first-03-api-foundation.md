# API-first 03: Foundation (layering, ETag, `modified` audit test) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Depends on:** plan 02 (`2026-11-21-api-first-02-*.md`, explicit default queries) has been executed: the heavy fields (`attachments.data`, `spectra`) are left out by the model's own default `objects` manager, `.all_fields()` loads them, and `blueprints.py` / `job_kinds.py` no longer contain `DEFERRED_FIELDS`, `deferred_fields`, `loads` or `OVERVIEW_FIELDS` (`job_kinds._load(whole=True)` already uses `.all_fields()`). This plan has no notion of field roles and does not exclude fields itself.

**API endpoints added: none.** This plan adds no HTTP route. The validators and error headers it builds are first attached to endpoints by plan 05.

**Goal:** The pieces every later API plan stands on exist and are pinned by tests: jobs and the API no longer depend on the Flask views, a document has a stable `ETag` / `Last-Modified` and conditional-request checking that surfaces as the standard API error, and a permanent test proves that `revision` and `modified` change on every content mutation (single, bulk and raw bulk writes).

**Architecture:** A new `application/documents.py` holds what the views, the jobs and the API all need (the class registry, `subclass_named`, `load_document`), taken from `blueprints.py` and `job_kinds.py` so that `job_kinds.py` stops importing `blueprints`. A new `application/etag.py` derives a weak validator from `(_id, revision)` and applies `If-Match` / `If-None-Match`; `APIError` gains response headers so that a 412 or a 304 is just an `APIError` rendered by one shared `error_response`. No new endpoint is added in this plan; plan 05 attaches the validators to the document endpoints.

**Tech Stack:** Python 3.13, Flask 3.1 / werkzeug 3.1, mongoengine, `unittest` (run with pytest), MongoDB at 127.0.0.1:27017.

**Spec:** `docs/superpowers/notes/2026-11-19-prebeta-review.md` sections 3.1, 4 and 7, and the overview `docs/superpowers/plans/2026-11-21-api-first-00-overview.md` ("Verified" and "ETag decision", contract table rows for `documents.py` and `etag.py`).

## Global Constraints

- Run tests with `PYTHONPATH=src BGEXPLORER_TEST_MONGODB_URI=mongodb://127.0.0.1:27017/<db> /home/agent/workspace/.venv/bin/python -m pytest <path> -v` from the repository root of the worktree. The server is the user's to use. Never run two pytest sessions at once (they share the database named in the URI and drop it). The full suite takes about 14 minutes: run it once, in Task 4, not per task.
- Existing tests are the regression oracle. No existing test is changed by this plan.
- Layering: `models` and `versioning` import nothing from `application`; `job_kinds`, `api`, `documents` and `etag` do not import `blueprints` (directly or through each other).
- No storage ids (`_id`, collection names) in any API response. The ETag hashes the storage id; it never shows it.
- `document_etag` is defined for saved documents only (it needs `id` and `revision`).
- Work on the feature branch of the series, commit after each task, never push.
- Python 3.13, line length as the surrounding file, no new dependencies.

## Review Focus

- The refactor must change no behaviour: `job_kinds` kinds and the views run exactly as before (which fields a document loads with is decided by the model's default query, plan 02, and is untouched here). Pinned by the unchanged job, API and component-page tests in Task 1 step 8, by `tests/test_documents.py` (default and `whole` loads), and by Task 4's full run.
- Only the import closure matters for layering, so the test checks `sys.modules` in a fresh interpreter, not source text. Pinned in `tests/test_layering.py`.
- A no-op write still increases `revision` (`save()` without a change bumps it). Plan 05 must therefore skip the save when a `PATCH` changes nothing, or its response ETag changes although nothing did. Pinned by `test_save_without_a_change` (Task 3) and `test_changes_when_saved_without_a_change` (Task 2).
- Tag-only operations (branch, tag, removing a document from a version, deleting a version) must not change `revision`: a client's ETag for a document in `main` stays valid when someone branches `main`. Pinned by `TestTagOnlyChanges` (Task 3).
- `If-Match` is compared weakly (RFC 9110 asks for strong), documented in `etag.py`. Check that the choice is acceptable: the tag we send is weak, and a client that sends it back should match.
- `Last-Modified` is derived from `modified`, which is stored as naive server-local time. The conversion assumes the server's zone has not changed since the write. Pinned by `test_last_modified_is_the_stored_time_in_utc`.

## File Structure

| File | Responsibility |
|------|----------------|
| `src/bgexplorer/application/documents.py` (new) | `REFERENCED_CLASSES`, `DOCUMENT_CLASSES`, `subclass_named`, `load_document`. |
| `src/bgexplorer/application/etag.py` (new) | `document_etag`, `validator_headers`, `add_validators`, `NotModified`, `check_preconditions`. |
| `src/bgexplorer/application/job_kinds.py` | Imports from `documents` instead of `blueprints`; loses `DOCUMENT_CLASSES` and `_load`. |
| `src/bgexplorer/application/blueprints.py` | Imports `REFERENCED_CLASSES`, `subclass_named` from `documents`; loses their definitions. |
| `src/bgexplorer/application/api.py` | `APIError.headers`; module-level `error_response`; the blueprint handler uses it. |
| `tests/test_layering.py` (new) | Import-closure tests. |
| `tests/test_documents.py` (new) | `load_document`: default query, `whole`, `LookupError`, `subclass_named`. |
| `tests/test_etag.py` (new) | ETag, validator headers, `check_preconditions`, `error_response`. |
| `tests/test_modified_tracking.py` (new) | The permanent audit of `revision` / `modified`. |

## Import analysis (what moves and what does not)

`job_kinds.py` imports, and what each needs:

| Import line today | Verdict |
|---|---|
| `from .blueprints import CollectionViews, REFERENCED_CLASSES, subclass_named` | The only line tying `job_kinds` to the views. After plan 02 `CollectionViews` is no longer used in `job_kinds.py` at all (plan 02 removed its one use, in `_load`, and should have dropped the name from this line: if it is still imported, remove it); `REFERENCED_CLASSES` is used only to build `DOCUMENT_CLASSES`. The remaining names go to `documents.py`. |
| `from .forms import update_object, list_snapshot, edited_rows` | Stays. `forms.py` imports nothing from `application`, so there is no cycle and nothing to move. |
| `from .api import APIError, update_settings, plan_to_json` | Stays. `api.py` imports only `.jobs` and `.auth`. |
| `from .jobs import build_url, export_path` | Stays. `application/jobs.py` imports `job_kinds` lazily inside `init_app`, so there is no import-time cycle. |
| `from bson import ObjectId`, `from bson.errors import InvalidId` | Removed: only `_load` used them; they move to `documents.py`. |

After the task, `bgexplorer.application.blueprints` is absent from `sys.modules` after `import bgexplorer.application.job_kinds` (verified: before it is present).

---

### Task 1: `documents.py` and the layering fix

**Files:**
- Create: `src/bgexplorer/application/documents.py`, `tests/test_layering.py`
- Modify: `src/bgexplorer/application/job_kinds.py`, `src/bgexplorer/application/blueprints.py`

**Interfaces:**
- Consumes: `bgexplorer.models.{component,emissionspec,hiteff,cosmogenic}` classes (unchanged).
- Produces (names fixed by the overview):
  - `REFERENCED_CLASSES: tuple[tuple[type, str], ...]` and `DOCUMENT_CLASSES: dict[str, type]`, moved unchanged.
  - `subclass_named(cls, name: str) -> type`, moved unchanged; raises `ValueError` for an unknown name.
  - `load_document(cls, version: str, objid: str, whole: bool = False)`: the document whose `original_id` is `objid` in `version`; without `whole` it is the class's default query (`cls.select_version(version)`, which already leaves out the heavy fields, plan 02); with `whole=True` the query is `.all_fields()` so the heavy fields are loaded too. It raises `LookupError` with the message the job kinds already used ("No X with id ... in 'v'; it may have been deleted"). Behaviour is the same as plan 02's `job_kinds._load`, which this function replaces.
  - Removed: `job_kinds.DOCUMENT_CLASSES`, `job_kinds._load`, `blueprints.REFERENCED_CLASSES`, `blueprints.subclass_named` (a grep of `src` and `tests` shows nothing else uses them). Nothing about heavy fields is removed from `blueprints.py` here: plan 02 already did that.

- [ ] **Step 1: Write the failing layering test**

Create `tests/test_layering.py`. (`etag` is added to the list in Task 2.)

```python
""" The layers of the package import downwards only: `models` and `versioning`
know nothing of `application`, and the modules that jobs and the API need do
not load the views.
"""
import subprocess
import sys
import unittest

NEEDS_NO_VIEWS = ('bgexplorer.application.job_kinds',
                  'bgexplorer.application.api',
                  'bgexplorer.application.documents')


def loaded_after_import(module: str) -> set:
    """ The names of the bgexplorer modules that are loaded once `module` is
    imported in a fresh interpreter """
    code = ("import sys; import " + module + "; "
            "print('\\n'.join(m for m in sys.modules "
            "if m.startswith('bgexplorer')))")
    out = subprocess.run([sys.executable, '-c', code], check=True,
                         capture_output=True, text=True).stdout
    return set(out.split())


class TestLayering(unittest.TestCase):
    def test_job_kinds_does_not_import_blueprints(self):
        loaded = loaded_after_import('bgexplorer.application.job_kinds')
        self.assertNotIn('bgexplorer.application.blueprints', loaded)

    def test_modules_below_the_views_do_not_load_them(self):
        for module in NEEDS_NO_VIEWS:
            with self.subTest(module=module):
                loaded = loaded_after_import(module)
                self.assertNotIn('bgexplorer.application.blueprints', loaded)

    def test_models_and_versioning_do_not_load_the_application(self):
        for module in ('bgexplorer.models.component',
                       'bgexplorer.models.settings',
                       'bgexplorer.versioning.control'):
            with self.subTest(module=module):
                loaded = loaded_after_import(module)
                self.assertEqual(
                    {m for m in loaded
                     if m.startswith('bgexplorer.application')}, set())


if __name__ == '__main__':
    unittest.main()
```

- [ ] **Step 2: Run it and see it fail**

Run: `PYTHONPATH=src BGEXPLORER_TEST_MONGODB_URI=mongodb://127.0.0.1:27017/bgx_test /home/agent/workspace/.venv/bin/python -m pytest tests/test_layering.py -v`

Expected: `test_job_kinds_does_not_import_blueprints` FAILS (`bgexplorer.application.blueprints` is loaded), `test_modules_below_the_views_do_not_load_them` FAILS (the `documents` subtest cannot import), `test_models_and_versioning_do_not_load_the_application` passes.

- [ ] **Step 3: Create `documents.py`**

```python
""" The versioned document classes that the application serves, and how to
find them by name or id. The views, the jobs and the API all need these, so
they live here and not in a module of views.
"""
import mongoengine as me
from bson import ObjectId
from bson.errors import InvalidId
from ..models.component import Component
from ..models.emissionspec import EmissionSpec
from ..models.hiteff import HitEfficiency
from ..models.cosmogenic import ActivatedMaterial

# versioned classes that documents refer to, and their blueprints
REFERENCED_CLASSES = ((Component, 'component'),
                      (EmissionSpec, 'emissionspec'),
                      (HitEfficiency, 'hitefficiency'),
                      (ActivatedMaterial, 'activatedmaterial'))

DOCUMENT_CLASSES = {cls.__name__: cls for cls, _ in REFERENCED_CLASSES}

def subclass_named(cls, name: str):
    """ The subclass of `cls` (or `cls`) with the lowercase class `name`,
    e.g. 'assembly' """
    classes = {full.rsplit('.', 1)[-1].lower(): full
               for full in cls._subclasses}
    if name.lower() not in classes:
        raise ValueError(f"Unknown type '{name}'")
    return me.base.get_document(classes[name.lower()])


def load_document(cls, version: str, objid: str, whole: bool = False):
    """ The document `objid` (its `original_id`, as a string) of `cls` in
    `version`. The class's default query leaves out the large fields (e.g.
    attachment data, spectra); with `whole` they are loaded too. Raises
    LookupError if there is no such document
    """
    queryset = cls.select_version(version)
    if whole:
        queryset = queryset.all_fields()
    try:
        return queryset.get(original_id=ObjectId(objid))
    except (cls.DoesNotExist, InvalidId):
        raise LookupError(f"No {cls.__name__} with id {objid} in "
                          f"'{version}'; it may have been deleted") from None
```

- [ ] **Step 4: Switch `job_kinds.py` to it**

In `src/bgexplorer/application/job_kinds.py`:

(a) Remove the two imports

```python
from bson import ObjectId
from bson.errors import InvalidId
```

(b) Replace the blueprints import (as plan 02 left it; it may name only `REFERENCED_CLASSES, subclass_named` if plan 02 dropped `CollectionViews`)

```python
from .blueprints import REFERENCED_CLASSES, subclass_named
```

with

```python
from .documents import DOCUMENT_CLASSES, load_document, subclass_named
```

(If the line still imports `CollectionViews`, it is unused after plan 02: do not carry it over.)

(c) Delete this block (between `wrapper`'s end and `def _view_url`), which is `_load` as plan 02 left it (default query; `.all_fields()` when `whole`). If plan 02's text differs in wording, delete its `DOCUMENT_CLASSES` and `_load` definitions anyway: `documents.load_document` is the same function.

```python
DOCUMENT_CLASSES = {cls.__name__: cls for cls, _ in REFERENCED_CLASSES}


def _load(cls, version: str, objid: str, whole: bool = False):
    """ The document `objid` of `cls` in `version`. The default query leaves
    out the large fields; with `whole` they are loaded too """
    queryset = cls.select_version(version)
    if whole:
        queryset = queryset.all_fields()
    try:
        return queryset.get(original_id=ObjectId(objid))
    except (cls.DoesNotExist, InvalidId):
        raise LookupError(f"No {cls.__name__} with id {objid} in "
                          f"'{version}'; it may have been deleted") from None


```

(d) Replace every call `_load(` with `load_document(`. There are four: in `save_document` (`obj = _load(cls, version, params['objid'])` and `owner = _load(Component, version, params['owner'])`), in `delete_document` and in `clone_document` (`whole=True`). Check with `grep -n "_load(" src/bgexplorer/application/job_kinds.py`: nothing must remain.

- [ ] **Step 5: Switch `blueprints.py` to it**

In `src/bgexplorer/application/blueprints.py`:

(a) Add the import directly above `from .forms import update_object, list_snapshot, edited_rows`:

```python
from .documents import REFERENCED_CLASSES, subclass_named
```

(b) Delete these definitions (they sit between `get_or_404`'s end and `def form_params`):

```python
# versioned classes that documents refer to, and their blueprints
REFERENCED_CLASSES = ((Component, 'component'),
                      (EmissionSpec, 'emissionspec'),
                      (HitEfficiency, 'hitefficiency'),
                      (ActivatedMaterial, 'activatedmaterial'))


def subclass_named(cls, name: str):
    """ The subclass of `cls` (or `cls`) with the lowercase class `name`,
    e.g. 'assembly' """
    classes = {full.rsplit('.', 1)[-1].lower(): full
               for full in cls._subclasses}
    if name.lower() not in classes:
        raise ValueError(f"Unknown type '{name}'")
    return me.base.get_document(classes[name.lower()])


```

Nothing else changes in `blueprints.py`: `CollectionViews` no longer has `DEFERRED_FIELDS`, `deferred_fields` or `loads` (plan 02 removed them). Check with `grep -n "DEFERRED_FIELDS\|deferred_fields\|loads(" src/bgexplorer/application/blueprints.py`: no output. If anything is left, plan 02 was not completed; stop and finish it first.

- [ ] **Step 6: Check the imports and the layering test**

Run: `/home/agent/workspace/.venv/bin/python -m flake8 --select=F src/bgexplorer/application/documents.py src/bgexplorer/application/job_kinds.py src/bgexplorer/application/blueprints.py` (if `flake8` is not installed, `python -m pyflakes` on the same files). Expected: no output (every remaining import in `blueprints.py` is still used; none became unused).

Run: `PYTHONPATH=src BGEXPLORER_TEST_MONGODB_URI=mongodb://127.0.0.1:27017/bgx_test /home/agent/workspace/.venv/bin/python -m pytest tests/test_layering.py -v`

Expected: 3 tests pass.

- [ ] **Step 7: Pin `load_document`**

Create `tests/test_documents.py`. It checks that the function uses the class's default query and `.all_fields()` for `whole`, without naming any field list of its own:

```python
import unittest
from mongoengine import disconnect
from bgexplorer.application.documents import (DOCUMENT_CLASSES, load_document,
                                              subclass_named)
from bgexplorer.models.component import Assembly, Component
from bgexplorer.models.fields import InlineAttachment
from bgexplorer.versioning.control import create_version
from tests.dbutil import connect_test_db
from tests.test_app import reset_database


class TestLoadDocument(unittest.TestCase):
    def setUp(self):
        reset_database()
        connect_test_db()
        create_version('main')
        self.doc = Component(name='c1', attachments=[
            InlineAttachment(filename='a.txt', data=b'hello')]).save()
        self.objid = str(self.doc.original_id)

    def tearDown(self):
        disconnect()

    def test_default_query_leaves_out_attachment_data(self):
        doc = load_document(Component, 'main', self.objid)
        self.assertEqual(doc.name, 'c1')
        self.assertEqual(doc.attachments[0].filename, 'a.txt')
        self.assertFalse(doc.attachments[0].data)

    def test_whole_loads_attachment_data(self):
        doc = load_document(Component, 'main', self.objid, whole=True)
        self.assertEqual(doc.attachments[0].data, b'hello')

    def test_subclass_gets_the_same_default_query(self):
        assembly = Assembly(name='a1', attachments=[
            InlineAttachment(filename='b.txt', data=b'bye')]).save()
        objid = str(assembly.original_id)
        self.assertFalse(
            load_document(Assembly, 'main', objid).attachments[0].data)
        self.assertEqual(
            load_document(Assembly, 'main', objid,
                          whole=True).attachments[0].data, b'bye')

    def test_unknown_or_malformed_id_raises_lookup_error(self):
        for objid in ('0' * 24, 'not-an-id'):
            with self.subTest(objid=objid):
                with self.assertRaisesRegex(LookupError, "in 'main'"):
                    load_document(Component, 'main', objid)

    def test_unknown_version_raises_lookup_error(self):
        with self.assertRaises(LookupError):
            load_document(Component, 'nope', self.objid)

    def test_registry(self):
        self.assertEqual(set(DOCUMENT_CLASSES),
                         {'Component', 'EmissionSpec', 'HitEfficiency',
                          'ActivatedMaterial'})
        self.assertIs(subclass_named(Component, 'assembly'), Assembly)
        with self.assertRaises(ValueError):
            subclass_named(Component, 'nonsense')


if __name__ == '__main__':
    unittest.main()
```

Run: `PYTHONPATH=src BGEXPLORER_TEST_MONGODB_URI=mongodb://127.0.0.1:27017/bgx_test /home/agent/workspace/.venv/bin/python -m pytest tests/test_documents.py -v`

Expected: 6 tests pass. If `test_default_query_leaves_out_attachment_data` fails because `data` is loaded, plan 02's `HasAttachments` default query does not apply to `select_version`: fix plan 02's class, not this function. (Not run when this plan was written: it needs plan 02's models. Marked unverified.)

- [ ] **Step 8: Run the tests that cover the moved code**

Run: `PYTHONPATH=src BGEXPLORER_TEST_MONGODB_URI=mongodb://127.0.0.1:27017/bgx_test /home/agent/workspace/.venv/bin/python -m pytest tests/test_jobs_edits.py tests/test_jobs_api.py tests/test_api_versions.py tests/test_import_document.py tests/test_app_components.py -q`

Expected: all pass (about 2 minutes; same count as before the refactor).

- [ ] **Step 9: Commit**

```bash
git add src/bgexplorer/application/documents.py src/bgexplorer/application/job_kinds.py src/bgexplorer/application/blueprints.py tests/test_layering.py tests/test_documents.py
git commit -m "Move document registry and loading out of the views so jobs do not import blueprints"
```

---

### Task 2: ETag, validators and conditional-request checks

**Files:**
- Create: `src/bgexplorer/application/etag.py`, `tests/test_etag.py`
- Modify: `src/bgexplorer/application/api.py`, `tests/test_layering.py`

**Interfaces:**
- Consumes: `APIError` (extended here), a saved `VersionedDocument` with `id`, `revision`, `modified`.
- Produces (rows `etag.py` of the overview; additions marked *new*):
  - `document_etag(doc) -> str`: `W/"<first 16 hex of sha1(f'{doc.id}:{doc.revision}')>"`. Stable across reads; changes with every change to the document's content and when a copy is replaced; does not contain the storage id.
  - `check_preconditions(doc, request) -> None`: `request.if_match` present and not matching (weak comparison, `*` matches) raises `APIError(412)`; `request.if_none_match` matching raises `NotModified` for GET/HEAD and `APIError(412)` for other methods.
  - `NotModified(doc)` *new*: subclass of `APIError` with status 304 and the validator headers; the overview names it, its base class is the detail added here.
  - `validator_headers(doc) -> dict` and `add_validators(response, doc) -> response` *new*: `ETag`, `Last-Modified` (UTC HTTP date from `modified`) and `Cache-Control: private, no-cache`. Plan 05 calls `add_validators` on every document response and `check_preconditions` before every read or write of one.
  - `APIError(message, status=400, fields=None, problems=None, headers=None)` *new field* `headers`, and module function `error_response(e: APIError) -> flask.Response` *new* in `api.py`: JSON body `{'error': {'message', ['fields'], ['problems']}}` with status `e.status` and the headers of `e`; a 304 has no body. The API blueprint's `APIError` handler now returns `error_response(e)`, so `NotModified` and 412 reach clients with no further wiring. (The app-level page ETag in `app.py` skips responses that already carry an `ETag`, so API responses are not touched by it.)
  - Existing `APIError` raisers and tests are unaffected (the `headers` argument is optional).

Design notes (decided, not open): the tag uses `(_id, revision)` rather than `modified` because `modified` has millisecond resolution, bulk loops share one value, and after a merge or a copy-on-write the version's copy is a different document with possibly an equal or lower `revision`. The hash keeps the storage id out of the API. A representation contains only the document, so a referenced document's change does not change the referrer's tag.

- [ ] **Step 1: Write the failing tests**

Create `tests/test_etag.py`:

```python
import datetime
import re
import time
import unittest
import flask
from mongoengine import disconnect
from werkzeug.http import parse_date
from bgexplorer.application.api import APIError, error_response
from bgexplorer.application.etag import (NotModified, add_validators,
                                         check_preconditions, document_etag,
                                         validator_headers)
from bgexplorer.models.component import Component
from bgexplorer.models.fields import InlineAttachment
from bgexplorer.versioning.control import create_branch, create_version
from tests.dbutil import connect_test_db
from tests.test_app import reset_database


class EtagCase(unittest.TestCase):
    def setUp(self):
        reset_database()
        connect_test_db()
        create_version('main')
        self.app = flask.Flask(__name__)
        self.doc = Component(name='c1', comment='a').save()

    def tearDown(self):
        disconnect()

    def get(self, name='c1'):
        return Component.select_version('main').get(name=name)

    def request(self, method='GET', **headers):
        return self.app.test_request_context('/x', method=method,
                                             headers=headers)

    def check(self, doc=None, method='GET', **headers):
        with self.request(method, **headers):
            check_preconditions(doc or self.get(), flask.request)


class TestDocumentEtag(EtagCase):
    def test_is_a_weak_tag_without_the_storage_id(self):
        tag = document_etag(self.doc)
        self.assertRegex(tag, r'^W/"[0-9a-f]{16}"$')
        self.assertNotIn(str(self.doc.id), tag)

    def test_is_the_same_whenever_the_document_is_read(self):
        tags = {document_etag(self.get()) for _ in range(3)}
        self.assertEqual(tags, {document_etag(self.doc)})

    def test_changes_when_saved(self):
        doc = self.get()
        doc.comment = 'b'
        doc.save()
        self.assertNotEqual(document_etag(self.get()), document_etag(self.doc))

    def test_changes_when_saved_without_a_change(self):
        before = document_etag(self.get())
        self.get().save()
        self.assertNotEqual(document_etag(self.get()), before)

    def test_changes_with_queryset_update(self):
        before = document_etag(self.get())
        Component.select_version('main').update(set__comment='b')
        self.assertNotEqual(document_etag(self.get()), before)

    def test_changes_with_document_update(self):
        before = document_etag(self.get())
        self.get().update(set__comment='b')
        self.assertNotEqual(document_etag(self.get()), before)

    def test_changes_with_attachment_push(self):
        before = document_etag(self.get())
        attachment = InlineAttachment(data=b'x', filename='f.txt',
                                      mimetype='text/plain', description='d')
        attachment.clean()
        self.get().modify(push__attachments=attachment)
        self.assertNotEqual(document_etag(self.get()), before)

    def test_copy_differs_from_the_original(self):
        """ After a copy-on-write edit the branch's copy and main's copy are
        different documents, even though they began identical """
        create_branch('b2', 'main')
        shared = document_etag(Component.select_version('b2').get(name='c1'))
        self.assertEqual(shared, document_etag(self.get()))
        doc = Component.select_version('b2').get(name='c1')
        doc.comment = 'z'
        doc.save()
        branch = Component.select_version('b2').get(name='c1')
        self.assertNotEqual(document_etag(branch), document_etag(self.get()))
        self.assertEqual(document_etag(self.get()), shared)

    def test_branching_keeps_the_tag(self):
        before = document_etag(self.get())
        create_branch('b2', 'main')
        self.assertEqual(document_etag(self.get()), before)


class TestValidatorHeaders(EtagCase):
    def test_last_modified_is_the_stored_time_in_utc(self):
        headers = validator_headers(self.get())
        stamp = parse_date(headers['Last-Modified'])
        self.assertEqual(stamp.tzinfo, datetime.timezone.utc)
        self.assertEqual(int(stamp.timestamp()),
                         int(self.get().modified.timestamp()))
        self.assertEqual(headers['ETag'], document_etag(self.get()))

    def test_add_validators_returns_the_response(self):
        with self.app.app_context():
            response = flask.jsonify(a=1)
            self.assertIs(add_validators(response, self.get()), response)
            self.assertEqual(response.headers['ETag'],
                             document_etag(self.get()))


class TestIfMatch(EtagCase):
    def test_matching_tag_passes(self):
        self.check(**{'If-Match': document_etag(self.get())})

    def test_strong_form_of_the_tag_passes(self):
        self.check(**{'If-Match': document_etag(self.get())[2:]})

    def test_star_passes(self):
        self.check(**{'If-Match': '*'})

    def test_no_header_passes(self):
        self.check(method='PATCH')

    def test_stale_tag_is_precondition_failed(self):
        old = document_etag(self.get())
        self.get().update(set__comment='b')
        with self.assertRaises(APIError) as caught:
            self.check(method='PATCH', **{'If-Match': old})
        self.assertEqual(caught.exception.status, 412)
        self.assertNotIsInstance(caught.exception, NotModified)

    def test_failure_response_has_the_standard_error_body(self):
        with self.assertRaises(APIError) as caught:
            self.check(method='PATCH', **{'If-Match': 'W/"0000000000000000"'})
        with self.app.app_context():
            response = error_response(caught.exception)
        self.assertEqual(response.status_code, 412)
        message = response.get_json()['error']['message']
        self.assertIn('changed since you read it', message)
        self.assertEqual(response.headers['ETag'], document_etag(self.get()))

    def test_one_of_several_tags_is_enough(self):
        tags = f'W/"0000000000000000", {document_etag(self.get())}'
        self.check(**{'If-Match': tags})


class TestIfNoneMatch(EtagCase):
    def test_get_with_the_current_tag_is_not_modified(self):
        with self.assertRaises(NotModified) as caught:
            self.check(**{'If-None-Match': document_etag(self.get())})
        self.assertEqual(caught.exception.status, 304)
        with self.app.app_context():
            response = error_response(caught.exception)
        self.assertEqual(response.status_code, 304)
        self.assertEqual(response.data, b'')
        self.assertEqual(response.headers['ETag'], document_etag(self.get()))
        self.assertIn('Last-Modified', response.headers)

    def test_head_with_the_current_tag_is_not_modified(self):
        with self.assertRaises(NotModified):
            self.check(method='HEAD',
                       **{'If-None-Match': document_etag(self.get())})

    def test_get_with_an_old_tag_passes(self):
        old = document_etag(self.get())
        self.get().update(set__comment='b')
        self.check(**{'If-None-Match': old})

    def test_put_with_star_or_current_tag_is_precondition_failed(self):
        """ `If-None-Match: *` on a PUT means 'only if it doesn't exist' """
        for value in ('*', document_etag(self.get())):
            with self.assertRaises(APIError) as caught:
                self.check(method='PUT', **{'If-None-Match': value})
            self.assertEqual(caught.exception.status, 412)

    def test_error_response_headers_of_other_errors(self):
        with self.app.app_context():
            response = error_response(APIError("bad", 400))
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.get_json(), {'error': {'message': 'bad'}})
        self.assertNotIn('ETag', response.headers)


if __name__ == '__main__':
    unittest.main()
```

Add `etag` to the layering test: in `tests/test_layering.py` change

```python
NEEDS_NO_VIEWS = ('bgexplorer.application.job_kinds',
                  'bgexplorer.application.api',
                  'bgexplorer.application.documents')
```

to

```python
NEEDS_NO_VIEWS = ('bgexplorer.application.job_kinds',
                  'bgexplorer.application.api',
                  'bgexplorer.application.documents',
                  'bgexplorer.application.etag')
```

- [ ] **Step 2: Run them and see them fail**

Run: `PYTHONPATH=src BGEXPLORER_TEST_MONGODB_URI=mongodb://127.0.0.1:27017/bgx_test /home/agent/workspace/.venv/bin/python -m pytest tests/test_etag.py tests/test_layering.py -v`

Expected: `tests/test_etag.py` fails to import (`cannot import name 'error_response'`), and the layering subtest for `etag` fails.

- [ ] **Step 3: Give `APIError` headers and add `error_response`**

In `src/bgexplorer/application/api.py` replace the `APIError` class

```python
class APIError(Exception):
    """ Error returned to the client as JSON """
    def __init__(self, message: str, status: int = 400,
                 fields: dict = None, problems: list = None):
        super().__init__(message)
        self.message = message
        self.status = status
        self.fields = fields
        self.problems = problems
```

with

```python
class APIError(Exception):
    """ Error returned to the client as JSON """
    def __init__(self, message: str, status: int = 400,
                 fields: dict = None, problems: list = None,
                 headers: dict = None):
        super().__init__(message)
        self.message = message
        self.status = status
        self.fields = fields
        self.problems = problems
        self.headers = headers


def error_response(e: APIError) -> flask.Response:
    """ The reply to a request that failed with `e`: the error as JSON, with
    the headers of `e`; a 304 has no body """
    if e.status == 304:
        response = flask.Response(status=304)
    else:
        error = dict(message=e.message)
        if e.fields:
            error['fields'] = e.fields
        if e.problems:
            error['problems'] = e.problems
        response = flask.jsonify(error=error)
        response.status_code = e.status
    response.headers.update(e.headers or {})
    return response
```

and in `init_app`'s blueprint handlers replace

```python
    @api.errorhandler(APIError)
    def api_error(e):
        error = dict(message=e.message)
        if e.fields:
            error['fields'] = e.fields
        if e.problems:
            error['problems'] = e.problems
        return flask.jsonify(error=error), e.status
```

with

```python
    @api.errorhandler(APIError)
    def api_error(e):
        return error_response(e)
```

- [ ] **Step 4: Create `etag.py`**

```python
""" Validators for conditional requests on documents.

The ETag of a document is a weak validator over its storage id and revision:
`revision` is increased by every change to the stored content of one copy of
a document, and the storage id is replaced whenever a version gets another
copy (copy-on-write, merge, import). The hash keeps the storage id out of the
API. `modified` is not used because it only has millisecond resolution and the
loops of bulk updates share one value.

`If-Match` is compared weakly, although RFC 9110 asks for strong comparison,
because the tag we send is weak and clients send it back as they got it.
"""
import datetime
import hashlib
from werkzeug.http import http_date
from .api import APIError


def _digest(doc) -> str:
    return hashlib.sha1(f'{doc.id}:{doc.revision}'.encode()).hexdigest()[:16]


def document_etag(doc) -> str:
    """ The ETag header value of the saved document `doc`. It changes with
    every change to the document, and is the same whenever it is read again
    """
    return f'W/"{_digest(doc)}"'


def validator_headers(doc) -> dict:
    """ The headers that tell a client what version of `doc` it was given.
    `modified` is stored as local time without a zone """
    modified = doc.modified.astimezone(datetime.timezone.utc)
    return {'ETag': document_etag(doc),
            'Last-Modified': http_date(modified),
            'Cache-Control': 'private, no-cache'}


def add_validators(response, doc):
    """ Put the validators of `doc` on `response`, and return it """
    response.headers.update(validator_headers(doc))
    return response


class NotModified(APIError):
    """ The client already has the current `doc`: answered with 304 and no
    body """
    def __init__(self, doc):
        super().__init__("Not modified", 304, headers=validator_headers(doc))


def check_preconditions(doc, request) -> None:
    """ Apply the `If-Match` and `If-None-Match` headers of `request` to the
    saved document `doc`. Raises APIError(412) if the client's copy is not the
    current one, so that a change would overwrite another's, and NotModified
    if a GET or HEAD is for a document that the client already has
    """
    tag = _digest(doc)
    if request.if_match and not request.if_match.contains_weak(tag):
        raise APIError("The document has changed since you read it; "
                       "get it again and repeat your change", 412,
                       headers=validator_headers(doc))
    if request.if_none_match and request.if_none_match.contains_weak(tag):
        if request.method in ('GET', 'HEAD'):
            raise NotModified(doc)
        raise APIError("The document already exists in this state", 412,
                       headers=validator_headers(doc))
```

- [ ] **Step 5: Run the tests**

Run: `PYTHONPATH=src BGEXPLORER_TEST_MONGODB_URI=mongodb://127.0.0.1:27017/bgx_test /home/agent/workspace/.venv/bin/python -m pytest tests/test_etag.py tests/test_layering.py -v`

Expected: all pass (26 tests).

- [ ] **Step 6: Check that error handling did not change**

Run: `PYTHONPATH=src BGEXPLORER_TEST_MONGODB_URI=mongodb://127.0.0.1:27017/bgx_test /home/agent/workspace/.venv/bin/python -m pytest tests/test_api_versions.py tests/test_jobs_api.py -q`

Expected: all pass (these exercise `APIError` responses through the blueprint handler).

- [ ] **Step 7: Commit**

```bash
git add src/bgexplorer/application/etag.py src/bgexplorer/application/api.py tests/test_etag.py tests/test_layering.py
git commit -m "Add document ETag, conditional-request checks and headers on API errors"
```

---

### Task 3: Permanent test of `revision` / `modified` tracking

**Files:**
- Create: `tests/test_modified_tracking.py`

**Interfaces:**
- Consumes: the models, `create_version`, `create_branch`, `create_tag`, `delete_version`, `get_settings` as they are. No source change: the audit found that every content write path already bumps `revision` and `modified`.
- Produces: tests only. They fail if any of these paths stops bumping, which would silently break the ETag of Task 2.

What is pinned (all against the real database, comparing the raw stored `revision` and `modified` before and after, so that mongoengine's in-memory state cannot hide a missed write):

| Class | Path |
|---|---|
| `TestMongoengineWrites` | `save()` with a change; `save()` with no change (also bumps, +1); queryset `.update` on one document; queryset `.update` on all documents of a version (bulk); `doc.update`; `doc.modify(push__attachments=...)` and `pull__attachments__id`; edit of a document shared with a branch (the branch gets a copy that is bumped, the other version's copy is untouched); `VersionSettings.update`. |
| `TestRawBulkWrites` | `store_rois` (raw `bulk_write` of `hiteff.py`, via ROI changes then saving the settings; also in a branch, where the shared hit efficiencies are copied first); `SourceTerm` sync (raw `bulk_write` of `sourceterm.py`, via a change of mass then `save()`). |
| `TestTagOnlyChanges` | `create_branch`, `create_tag`, removing a document from a version, and `delete_version` change no `revision` or `modified` of any document they share (documented as correct: content is unchanged). |

Known gaps, accepted and not tested (derived data, not user content): the reverse-delete `$pull` of a `HitEfficiency` from `SourceTerm.hiteffs` and the `SourceTerm` `stamp` updates do not bump. `SourceTerm`s are not served with ETags in this series.

- [ ] **Step 1: Write the test file**

Create `tests/test_modified_tracking.py`:

```python
""" `revision` and `modified` track every change to the content of a document.

The ETag of a document in the API is made from its storage id and `revision`
(see `application/etag.py`), so a write path that doesn't increase `revision`
would let two clients overwrite each other's changes unnoticed. These tests
pin the paths that were audited: the ones that write through mongoengine, and
the two raw bulk writes. Changes of tags only, which don't change content,
are pinned not to count.
"""
import time
import unittest
import numpy as np
from mongoengine import disconnect
from bgexplorer.models.asymmetric import AsymmetricUncertainty
from bgexplorer.models.common import units
from bgexplorer.models.component import Component
from bgexplorer.models.emissionspec import EmissionSpec, EmissionSource
from bgexplorer.models.fields import InlineAttachment
from bgexplorer.models.hiteff import HitEfficiency
from bgexplorer.models.histogram import Histogram
from bgexplorer.models.settings import (SpectrumROI, VersionSettings,
                                        get_settings)
from bgexplorer.models.sourceterm import SourceTerm
from bgexplorer.versioning.control import (create_branch, create_tag,
                                           create_version, delete_version)
from tests.dbutil import connect_test_db
from tests.test_app import reset_database

TRACKED = (Component, EmissionSpec, HitEfficiency, SourceTerm,
           VersionSettings)


def stored(cls, **query) -> dict:
    """ The `_id`, `revision` and `modified` of the one document of `cls`
    that matches `query`, as stored """
    docs = list(cls._get_collection().find(
        query, {'revision': 1, 'modified': 1}))
    assert len(docs) == 1, f"{len(docs)} {cls.__name__} match {query}"
    return docs[0]


def everything() -> dict:
    """ {(collection, _id): (revision, modified)} for all the documents """
    return {(cls.__name__, doc['_id']): (doc['revision'], doc['modified'])
            for cls in TRACKED
            for doc in cls._get_collection().find(
                {}, {'revision': 1, 'modified': 1})}


class TrackingCase(unittest.TestCase):
    def setUp(self):
        reset_database()
        connect_test_db()
        create_version('main')

    def tearDown(self):
        disconnect()

    def assertBumped(self, before: dict, after: dict):
        self.assertGreater(after['revision'], before['revision'])
        self.assertGreater(after['modified'], before['modified'])

    def assertSame(self, before: dict, after: dict):
        self.assertEqual(after['revision'], before['revision'])
        self.assertEqual(after['modified'], before['modified'])

    def changes(self, cls, action, **query):
        """ Run `action` and return the stored state of the document of
        `cls` matching `query` from before and after it """
        before = stored(cls, **query)
        # `modified` has millisecond resolution
        time.sleep(0.01)
        action()
        return before, stored(cls, **query)


class TestMongoengineWrites(TrackingCase):
    def setUp(self):
        super().setUp()
        self.c1 = Component(name='c1', comment='a').save()
        self.c2 = Component(name='c2', comment='a').save()

    def get(self, name='c1'):
        return Component.select_version('main').get(name=name)

    def test_save_with_a_change(self):
        def edit():
            obj = self.get()
            obj.comment = 'b'
            obj.save()
        self.assertBumped(*self.changes(Component, edit, name='c1'))

    def test_save_without_a_change(self):
        """ also counts, which is why an API update that changes nothing must
        not save: it would change the ETag """
        before, after = self.changes(Component, lambda: self.get().save(),
                                     name='c1')
        self.assertBumped(before, after)
        self.assertEqual(after['revision'], before['revision'] + 1)

    def test_queryset_update_of_one_document(self):
        before, after = self.changes(
            Component, lambda: Component.select_version('main').filter(
                name='c1').update(set__comment='c'), name='c1')
        self.assertBumped(before, after)
        self.assertEqual(Component.select_version('main').get(
            name='c1').comment, 'c')

    def test_queryset_update_of_all_documents(self):
        before = {n: stored(Component, name=n) for n in ('c1', 'c2')}
        time.sleep(0.01)
        Component.select_version('main').update(set__comment='d')
        for name, was in before.items():
            self.assertBumped(was, stored(Component, name=name))

    def test_instance_update(self):
        self.assertBumped(*self.changes(
            Component, lambda: self.get().update(set__comment='e'),
            name='c1'))

    def test_attachments_pushed_and_pulled(self):
        attachment = InlineAttachment(data=b'x', filename='f.txt',
                                      mimetype='text/plain',
                                      description='d')
        attachment.clean()
        self.assertBumped(*self.changes(
            Component, lambda: self.get().modify(push__attachments=attachment),
            name='c1'))
        self.assertBumped(*self.changes(
            Component, lambda: self.get().modify(
                pull__attachments__id=self.get().attachments[0].id),
            name='c1'))
        self.assertEqual(self.get().attachments, [])

    def test_edit_of_a_shared_document_in_a_branch(self):
        """ The branch gets its own copy, which has the new revision; the
        copy that the other version keeps is not touched """
        create_branch('b2', 'main')
        main_before = stored(Component, name='c1')
        self.assertEqual(Component.select_version('b2').get(
            name='c1').id, main_before['_id'])
        time.sleep(0.01)
        obj = Component.select_version('b2').get(name='c1')
        obj.comment = 'z'
        obj.save()
        main_after = stored(Component, _id=main_before['_id'])
        self.assertSame(main_before, main_after)
        branch = Component.select_version('b2').get(name='c1')
        self.assertNotEqual(branch.id, main_before['_id'])
        self.assertBumped(main_before, stored(Component, _id=branch.id))

    def test_settings_update(self):
        settings = get_settings('main')
        before = stored(VersionSettings, version_tags='main')
        time.sleep(0.01)
        settings.update(set__hiteffdbconfig=settings.hiteffdbconfig)
        self.assertBumped(before, stored(VersionSettings,
                                         version_tags='main'))


class TestRawBulkWrites(TrackingCase):
    def spectrum_hiteff(self, location: str) -> HitEfficiency:
        return HitEfficiency(
            source='h', location=location, spectra={'v1': Histogram(
                AsymmetricUncertainty.fromcounts(np.arange(10.))
                * units('dru/mBq'), np.arange(11) * units.keV)}).save()

    def set_roi(self, version: str, stop: float):
        """ Define the ROI, which the hit efficiencies are evaluated with
        when the settings are saved """
        settings = get_settings(version)
        settings.hiteffdbconfig.rois = [
            SpectrumROI(spectrum='v1', display_name='peak', mode='average',
                        start=0 * units.keV, stop=stop * units.keV)]
        settings.save()

    def test_store_rois(self):
        """ Saving settings with other ROIs stores new values in the hit
        efficiencies with a bulk write """
        self.spectrum_hiteff('l1')
        self.spectrum_hiteff('l2')
        self.set_roi('main', 5)
        before = {loc: stored(HitEfficiency, location=loc)
                  for loc in ('l1', 'l2')}
        time.sleep(0.01)
        self.set_roi('main', 8)
        for loc, was in before.items():
            self.assertBumped(was, stored(HitEfficiency, location=loc))

    def test_store_rois_in_a_branch_splits_off_copies(self):
        """ The hit efficiencies that the branch shares are copied first, and
        only the copies change """
        self.spectrum_hiteff('l1')
        self.set_roi('main', 5)
        create_branch('b', 'main')
        main_before = stored(HitEfficiency, location='l1')
        time.sleep(0.01)
        self.set_roi('b', 8)
        self.assertSame(main_before,
                        stored(HitEfficiency, _id=main_before['_id']))
        branch = HitEfficiency.select_version('b').get(location='l1')
        self.assertNotEqual(branch.id, main_before['_id'])
        self.assertBumped(main_before, stored(HitEfficiency, _id=branch.id))

    def test_sourceterm_sync(self):
        """ The source terms that change when their component does are
        written in a bulk operation """
        spec = EmissionSpec(name='e1', sources=[
            EmissionSource(name='Th232', rate='10 +- 1 mBq/kg')]).save()
        component = Component(name='c1', mass='2 kg', specs=[spec]).save()
        first = stored(SourceTerm, version_tags='main')
        self.assertEqual(first['revision'], 1)
        time.sleep(0.01)
        component.mass = 4 * units.kg
        component.save()
        self.assertEqual(SourceTerm.objects.count(), 1)
        second = stored(SourceTerm, version_tags='main')
        self.assertBumped(first, second)


class TestTagOnlyChanges(TrackingCase):
    def test_branching_and_deleting_do_not_touch_shared_documents(self):
        """ Documents that versions share keep their `revision` and
        `modified` when a version is made or removed, because their content
        is the same: the ETag of a document read in `main` stays valid """
        spec = EmissionSpec(name='e1', sources=[
            EmissionSource(name='Th232', rate='10 +- 1 mBq/kg')]).save()
        Component(name='c1', mass='2 kg', specs=[spec]).save()
        HitEfficiency(source='Th232', location='c1',
                      scalars=dict(v1='0.1 dru/mBq')).save()
        before = everything()
        self.assertGreater(len(before), 3)
        time.sleep(0.01)

        create_branch('b', 'main')
        create_tag('t', 'b')
        self.assertEqual(everything(), before)

        # removing a document from a version only removes the tag
        Component.select_version('b').get(name='c1').delete()
        for key, state in before.items():
            self.assertEqual(everything().get(key, state), state, key)

        delete_version('b', allow_tags=False)
        self.assertEqual({k: v for k, v in everything().items()
                          if k in before}, before)


if __name__ == '__main__':
    unittest.main()
```

- [ ] **Step 2: Run it**

Run: `PYTHONPATH=src BGEXPLORER_TEST_MONGODB_URI=mongodb://127.0.0.1:27017/bgx_test /home/agent/workspace/.venv/bin/python -m pytest tests/test_modified_tracking.py -v`

Expected: 12 tests pass (about 10 s). They pass at once because they pin existing behaviour; to see that they bite, temporarily remove the line `kwargs['inc__revision'] = 1` from both `VersionedQuerySet.update` and `VersionedQuerySet.modify` (`versioning/verdoc.py`, about lines 275 and 300): `test_queryset_update_*`, `test_instance_update`, `test_attachments_pushed_and_pulled` and `test_settings_update` must fail (5 tests; verified); restore it with `git checkout src/bgexplorer/versioning/verdoc.py`.

- [ ] **Step 3: Commit**

```bash
git add tests/test_modified_tracking.py
git commit -m "Pin that every content mutation bumps revision and modified"
```

---

### Task 4: Final checks

**Files:** none (verification only).

**Interfaces:** none.

- [ ] **Step 1: No stale references**

Run: `grep -rn "_load(\|from .blueprints import" src/bgexplorer/application/job_kinds.py src/bgexplorer/application/documents.py src/bgexplorer/application/etag.py; grep -rn "DEFERRED_FIELDS\|deferred_fields" src tests`

Expected: no output.

- [ ] **Step 2: Lint**

Run: `/home/agent/workspace/.venv/bin/python -m flake8 --select=F src/bgexplorer/application tests/test_layering.py tests/test_etag.py tests/test_modified_tracking.py`

Expected: no output.

- [ ] **Step 3: Full suite, once**

Run: `PYTHONPATH=src BGEXPLORER_TEST_MONGODB_URI=mongodb://127.0.0.1:27017/bgx_test /home/agent/workspace/.venv/bin/python -m pytest tests -q -p no:cacheprovider`

Expected: everything passes (about 14 minutes). Any failure that mentions `blueprints`, `job_kinds`, `documents`, `load_document` or `APIError` is a refactor regression: fix it, do not edit the test.

- [ ] **Step 4: Hand-offs written down**

These are for the plans that follow, no action here:
- This plan adds no endpoint. `documents.py` has no field list: which fields a document loads with is its class's default query (plan 02); a caller that needs the heavy fields passes `whole=True` or calls `.all_fields()` itself.
- Plan 05 uses `check_preconditions(doc, flask.request)` before every read and write of a document and `add_validators(response, doc)` on every document response; its `PATCH` must skip `save()` when nothing changed; it must test 304 and 412 over HTTP (plan 03 tests the pieces with a request context, because no document endpoint exists yet).
- Plan 04 should call `load_document` from `application/documents.py` for any new job kind that loads a document.
- Plan 05 builds `COLLECTIONS` on top of `documents.DOCUMENT_CLASSES` / `subclass_named` and loads single documents with `load_document`; its field selection (`fields_query`) switches to `.all_fields().only(...)` itself when a requested field is excluded by default.
