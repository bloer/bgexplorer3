# API-first 04: Every Request-Thread Mutation Becomes a Job

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking. Read `2026-11-21-api-first-00-overview.md` first; its contracts table is binding.

**Goal:** Every route that still changes data inside the request thread (bulk delete/clone, attachments, make-specific, spectra, import-from-version, file import, sourceterm bulk, radiopurity import) runs as an `EDIT`-kind job: serial per version, version-locked, waiting while the version is locked, and reporting each item's outcome. Each route stays at its URL as a thin wrapper that submits the job. Reads stay synchronous: the radiopurity search page (`GET /radiopurity`) is not touched; only its import `POST` becomes a job. Serialising version edits behind that import is less disruptive than tying up a web worker for the length of its network search and saves.

**Architecture:** One new kind per mutation in `application/job_kinds.py`, built from four small helpers (`run_items`, `summarise`, `report_messages`, `consumed_upload`). Two web helpers in `application/jobs.py` (`reject_read_only`, `submit_for_json`) plus two upload helpers. Routes call the existing `submit_and_redirect` (HTML) or the new `submit_for_json` (the datatable JSON endpoints). The `/api/v1` bulk endpoints of plan 05 call the same kinds through `submit_for_api`.

**Tech Stack:** Flask, MongoEngine, the in-repo jobs runner, `unittest.TestCase`. No new dependencies.

**Depends on:** plan 03 (`application/documents.py`: `DOCUMENT_CLASSES`, `load_document(cls, version, objid, whole=False)`, `subclass_named`; `job_kinds.py` no longer imports `blueprints`), which in turn depends on plan 02. After plan 02 there are no field roles, no `deferred_fields` and no `@self.loads(...)` decorators: heavy fields (`attachments.data`, `spectra`) are excluded by the default `objects` query of the model, and code that needs them opts in with mongoengine's `.all_fields()`. `load_document(..., whole=True)` is `.all_fields()`; the default (`whole=False`) loads a document without them, which is safe to edit and save (an excluded field is kept in the database). Every job kind below that copies a whole document, or reads or writes spectra or attachment data, loads it with `whole=True` / `.all_fields()`.

---

## Global Constraints

- Test command (set it in every shell; the shell does not persist between tool calls):
  `BGX_PYTEST="env PYTHONPATH=src BGEXPLORER_TEST_MONGODB_URI=mongodb://127.0.0.1:27017/bgx_plan04 /home/agent/workspace/.venv/bin/python -m pytest"`
  then `$BGX_PYTEST tests/test_jobs_bulk.py -v` from the worktree root. Never run two pytest sessions at once (they share and drop the database). Do not run the full suite per task; run it once at the end (about 14 minutes). Drop `bgx_plan04` when done: `mongosh --quiet mongodb://127.0.0.1:27017/bgx_plan04 --eval 'db.dropDatabase()'`.
- Tests are `unittest.TestCase` classes. Eager-mode tests extend `AppTestCase` (`tests/test_app_components.py`); background-mode tests extend `ThreadedEditCase` (`tests/test_jobs_edits.py`). Use `clear_jobs()` from `tests/test_jobs_app.py` in `setUp`.
- Existing tests are the regression oracle. The only existing assertions this plan changes are named in Task 8 (the import flash is plain text) and none else.
- Job `params` and `result` are JSON only. Files travel by path; the job removes them.
- Layering: `job_kinds.py` imports nothing from `blueprints`. `blueprints.py` may import `job_kinds` (for `Reported`, `shared_spec`).
- No `except Exception: pass` anywhere. Every swallowed failure is recorded as a per-item error, and unexpected ones are also logged with a traceback.
- Per-item result shape (contract): `{'results': [{'id': str, 'ok': bool, 'error': str | None, 'url': str | None}], 'succeeded': int, 'failed': int}`. Extra keys (`messages`, `redirect`) are allowed beside it. Single-item kinds return one entry on success and raise `Reported` on failure (the job fails and the error and status are kept).
- Feature branch off `develop`, a commit per task, never push.

## Review Focus

Spend review attention on these, not on the mechanical conversions:

1. **`reject_read_only` and the locked-version path (Task 1, Task 10).** Today every converted route starts with `check_writable(flask.g.active_version)`, which also raises `VersionLockedError` (a 403) while any other operation holds the version. In production an edit made during a merge is therefore refused with a 403 instead of queueing, which defeats `retry_on=(VersionLockedError,)`. The existing locked-version tests in `tests/test_jobs_edits.py` do not see it because `hold_locks` registers the lock in the test thread, so the request thread's own check passes. The new tests use `acquire_lock`, which makes a foreign lock even in the same thread.
2. **The retry rule in `run_items` (Task 2).** A bulk job that meets a lock re-queues and runs again from the start. Re-raising `VersionLockedError` is only safe while nothing has been done yet, otherwise a retry clones the already-cloned items twice. After the first success, a lock is recorded per item instead.
3. **Uploads and retries (Task 1, 4, 6, 8).** `import_version_file` currently removes its upload in a `finally`, including when the job is about to be retried on `VersionLockedError`; the retry then fails with `FileNotFoundError`. `consumed_upload` keeps the file in that one case.
4. **The JSON contract of the datatable endpoints (Task 2).** 200 with the result, a JSON error with the job's status when the job fails, 202 with a status URL while it runs.

## File Structure

| File | Change |
|---|---|
| `src/bgexplorer/application/jobs.py` | add `reject_read_only`, `save_upload`, `remove_upload`, `submit_for_json` |
| `src/bgexplorer/application/job_kinds.py` | add helpers (`item_ok`, `item_failed`, `summarise`, `report_messages`, `error_text`, `consumed_upload`, `replying`, `run_items`, `shared_spec`, `import_report_messages`) and 13 kinds; `import_version_file` uses `consumed_upload` |
| `src/bgexplorer/application/spectrum_files.py` | new: `parse_spectrum` moved out of `blueprints.py` |
| `src/bgexplorer/application/blueprints.py` | routes become wrappers; `flash_import_report` and `parse_spectrum` removed; `check_writable` replaced |
| `src/bgexplorer/application/radiopurity.py`, `versions.py` | `check_writable` replaced by `reject_read_only`; the `POST /radiopurity` import becomes a wrapper (`GET` search unchanged) |
| `src/bgexplorer/application/templates/datatable.html` | one `_bulk(action)` function replaces the two fetch blocks |
| `tests/test_job_items.py` | new: helpers (Task 1) |
| `tests/test_jobs_bulk.py` | new: Tasks 2, 3 |
| `tests/test_jobs_mutations.py` | new: Tasks 4 to 9 |
| `tests/test_jobs_edits.py` | add the foreign-lock tests of Task 10 |

## Endpoints and job kinds this plan changes

This plan adds **no** `/api/v1` endpoint. It converts existing UI routes (HTML pages and the page-script JSON endpoints, which keep their URLs) into thin wrappers that submit an `EDIT` job (serial per version, scope = the version changed), and it leaves reads synchronous. Plan 05's `/api/v1/versions/<v>/<collection>/...` write endpoints call the same kinds through `submit_for_api`. In the paths below `<c>` is the UI collection name: `component`, `emission`, `hiteff` or `activation` (the blueprint prefix `/explore/<v>/<c>`); `<v>` is the version.

| Method | UI path | Collections | Sync or job | Kind (all `EDIT`) | Params |
|---|---|---|---|---|---|
| POST | `/explore/<v>/<c>/bulk/delete` (JSON `{ids}`) | all | job (`submit_for_json`: 200, 4xx/5xx, or 202 + status URL) | `bulk_delete` | `cls, version, ids` |
| POST | `/explore/<v>/<c>/bulk/clone` (JSON `{ids}`) | all | job (`submit_for_json`) | `bulk_clone` | `cls, version, ids` |
| POST | `/explore/<v>/<c>/<objid>/sourceterms/bulk/delete` | all | job (`submit_for_json`) | `sourceterms_bulk_delete` | `version, ids` |
| POST | `/explore/<v>/<c>/<objid>/sourceterms/bulk/clone` | all | job (`submit_for_json`) | `sourceterms_bulk_clone` | `version, ids` |
| POST | `/explore/<v>/<c>/<objid>/attachments/add` | those with attachments (`component`, `emission`) | job (`submit_and_redirect`) | `add_attachment` | `cls, version, objid, path, filename, mimetype, description` |
| POST | `/explore/<v>/<c>/<objid>/attachments/<attachmentid>/delete` | same | job | `delete_attachment` | `cls, version, objid, attachment_id` |
| POST | `/explore/<v>/component/<objid>/makespecific/<specid>` | `component` | job | `make_specific` | `version, objid, specid` |
| POST | `/explore/<v>/hiteff/<objid>/spectra/import` | `hiteff` | job | `import_spectrum` | `version, objid, path, ...` |
| POST | `/explore/<v>/hiteff/<objid>/spectra/rename` | `hiteff` | job | `rename_spectrum` | `version, objid, ...` |
| POST | `/explore/<v>/hiteff/<objid>/spectra/delete` | `hiteff` | job | `delete_spectrum` | `version, objid, ...` |
| POST | `/explore/<v>/<c>/import_from/<from_version>/<itemid>` | all | job | `import_item` | `cls, version, from_version, objid` |
| POST | `/explore/<v>/<c>/import` (the GET form page stays synchronous) | all | job | `import_documents` (not in the contract list) | `cls, version, path, filename` |
| POST | `/explore/<v>/emission/radiopurity` | `emission` | job | `import_assays` (not in the contract list) | `version, term, synonyms, selected` |
| GET | `/explore/<v>/emission/radiopurity` | `emission` | **sync, unchanged** | none | search page; reads only, nothing is saved |

Also changed, without a new kind: every converted route, and the already-converted `edit`, `delete`, `clone` and `edit_settings` routes, call `reject_read_only` instead of `check_writable` (Task 10), so a locked version queues the edit instead of answering 403, while a tag or other read-only version still gets a 403 whose message says it is read-only and that the change is not permitted.

**There is no eager switch per request, in the API or the pages.** Whether a job runs inline is deployment config only (`JOBS_MODE`: `eager` is the default under `TESTING`; `thread` or `process` in production). A client chooses only how long to wait for the result: `Prefer: respond-async` (always `202` and a job URL) or `Prefer: wait=N` (up to 3600 s; the default is `JOBS_API_WAIT_SECONDS`), and `Preference-Applied` reports what was used (`application/api.py`, `docs/api.md`). A locked version therefore behaves the same in every mode: the edit is accepted and the job waits for the lock. The new lock tests use `acquire_lock` for a foreign lock.

`import_item` is `EDIT` scoped to the destination, not `WHOLE`: `import_document` already takes `hold_locks([to_tag, from_tag])`, and it only reads `from_tag`, so a concurrent edit of the source version waits on the lock for the short time it takes and nothing needs to be excluded for longer.

## Notes on per-item database calls

`bulk_delete`, `bulk_clone` and the sourceterm kinds do one query and one write per item (`load_document` then `delete()` or `clone().save()`). Leave them. A delete or clone runs the document's `post_save`/`post_delete` handlers (term sync, reverse references, tag bookkeeping) which cannot be batched safely, the jobs are serial and run off the request thread, selections are tens of rows, and `jobs.progress` gives the user feedback. The old code's cost was the same; what changes is that it no longer blocks a request or hides failures.

---

### Task 1: Helpers

**Files:**
- Modify: `src/bgexplorer/application/jobs.py`
- Modify: `src/bgexplorer/application/job_kinds.py`
- Create: `tests/test_job_items.py`

**Interfaces (Produces):**

```python
# application/jobs.py
def reject_read_only(version: str) -> None: ...      # 403 "no permission" for tags; a lock is accepted
def save_upload(upload: werkzeug FileStorage) -> str: ...   # path in files_dir()
def remove_upload(path: str) -> None: ...            # ignores a missing file

# application/job_kinds.py
def item_ok(item_id, url: Optional[str] = None) -> dict
def item_failed(item_id, error: str) -> dict
def summarise(results: list, **extra) -> dict         # per-item contract + extra keys
def report_messages(verb: str, past: str, results: list, noun: str = 'item') -> list
def error_text(error: BaseException) -> str
def consumed_upload(path: str)                        # context manager
```

- [ ] **Step 1: Write the failing tests** — `tests/test_job_items.py`:

```python
""" The helpers that bulk and upload jobs are built from """
import os
import tempfile
import unittest
from bgexplorer.application import job_kinds as kinds
from bgexplorer.application import jobs as appjobs
from bgexplorer.versioning import control as vc
from bgexplorer.versioning.locks import acquire_lock, release_lock
from bgexplorer.versioning.verdoc import (ReadOnlyVersionError,
                                          VersionLockedError, check_writable)
from tests.test_app_components import AppTestCase


class TestItemResults(unittest.TestCase):
    def test_summarise_counts_and_keeps_extra_keys(self):
        results = [kinds.item_ok('a', '/a'), kinds.item_failed('b', 'no'),
                   kinds.item_ok('c')]
        out = kinds.summarise(results, messages=[['x', 'success']])
        self.assertEqual((out['succeeded'], out['failed']), (2, 1))
        self.assertEqual(out['results'][0],
                         {'id': 'a', 'ok': True, 'error': None, 'url': '/a'})
        self.assertEqual(out['results'][1],
                         {'id': 'b', 'ok': False, 'error': 'no', 'url': None})
        self.assertEqual(out['messages'], [['x', 'success']])

    def test_ids_are_strings(self):
        from bson import ObjectId
        oid = ObjectId()
        self.assertEqual(kinds.item_ok(oid)['id'], str(oid))

    def test_report_messages(self):
        results = [kinds.item_ok('a'), kinds.item_failed('b', 'gone')]
        self.assertEqual(
            kinds.report_messages('delete', 'Deleted', results, 'document'),
            [['Deleted 1 document', 'success'],
             ['Could not delete b: gone', 'danger']])

    def test_report_messages_caps_the_failures_it_lists(self):
        results = [kinds.item_failed(str(i), 'x') for i in range(8)]
        messages = kinds.report_messages('clone', 'Cloned', results)
        self.assertEqual(len(messages), kinds.MAX_LISTED + 1)
        self.assertEqual(messages[-1], ['and 3 more failed', 'danger'])

    def test_nothing_selected(self):
        self.assertEqual(kinds.report_messages('delete', 'Deleted', []),
                         [['Nothing was selected', 'warning']])

    def test_error_text_matches_what_the_pages_showed(self):
        self.assertEqual(kinds.error_text(KeyError("No spectrum 'x'")),
                         "No spectrum 'x'")
        self.assertEqual(kinds.error_text(ValueError('bad')), 'bad')
        self.assertEqual(kinds.error_text(LookupError()), 'LookupError')


class TestConsumedUpload(unittest.TestCase):
    def make(self):
        handle, path = tempfile.mkstemp()
        os.close(handle)
        self.addCleanup(lambda: os.path.exists(path) and os.remove(path))
        return path

    def test_removed_after_success(self):
        path = self.make()
        with kinds.consumed_upload(path):
            pass
        self.assertFalse(os.path.exists(path))

    def test_removed_after_a_failure(self):
        path = self.make()
        with self.assertRaises(ValueError):
            with kinds.consumed_upload(path):
                raise ValueError('bad file')
        self.assertFalse(os.path.exists(path))

    def test_kept_while_the_job_will_be_retried(self):
        path = self.make()
        with self.assertRaises(VersionLockedError):
            with kinds.consumed_upload(path):
                raise VersionLockedError('locked')
        self.assertTrue(os.path.exists(path))

    def test_a_missing_file_is_not_an_error(self):
        with kinds.consumed_upload('/nonexistent/bgx-upload'):
            pass


class TestRejectReadOnly(AppTestCase):
    def setUp(self):
        super().setUp()
        vc.create_version('main')
        vc.create_version('b', 'main')

    def test_a_tag_is_refused_and_the_message_says_why(self):
        vc.create_tag('t', 'main')
        with self.assertRaises(ReadOnlyVersionError) as caught:
            appjobs.reject_read_only('t')
        # a permissions refusal, naming the version and the way out
        message = str(caught.exception)
        self.assertIn("'t'", message)
        self.assertIn('read-only', message)
        self.assertIn('permission', message)
        self.assertNotIsInstance(caught.exception, VersionLockedError)


    def test_a_locked_version_is_accepted_so_that_the_job_can_wait(self):
        token = acquire_lock('b', 'someone else')
        self.addCleanup(release_lock, 'b', token)
        with self.assertRaises(VersionLockedError):
            check_writable('b')
        appjobs.reject_read_only('b')

    def test_an_editable_version_is_accepted(self):
        appjobs.reject_read_only('b')


if __name__ == '__main__':
    unittest.main()
```

- [ ] **Step 2: Run, expect failure** — `$BGX_PYTEST tests/test_job_items.py -v` → `AttributeError: module ... has no attribute 'item_ok'` (and `reject_read_only`).

- [ ] **Step 3: Implement `jobs.py` helpers.** Add near `new_upload_path` (the file already imports `os`, `flask`; change the existing `from ..versioning.verdoc import current_user_name` to import `check_writable, ReadOnlyVersionError, VersionLockedError, current_user_name`):

```python
def save_upload(upload) -> str:
    """ Save an uploaded file for a job, which takes it by path and removes
    it. Returns the path """
    path = new_upload_path()
    upload.save(path)
    return path


def remove_upload(path: str) -> None:
    try:
        os.remove(path)
    except FileNotFoundError:
        pass


def reject_read_only(version: str) -> None:
    """ Refuse a change to a tag or other read-only version at once, as a
    403 whose message says that nobody may change it ("Version 't' is
    read-only: you don't have permission to change it ..."). This is a
    permission, not a transient state: it cannot be cured by waiting.

    A version that is only locked at the moment (a merge or another job is
    running) is accepted, because that is transient: the job waits for the
    lock to end (`retry_on=VersionLockedError`) and the page says "queued".
    """
    try:
        check_writable(version)
    except VersionLockedError:
        pass
    except ReadOnlyVersionError as e:
        raise ReadOnlyVersionError(
            f"{e}: you don't have permission to change it. Make your change "
            "in an editable version (clone it first if need be).") from e
```

- [ ] **Step 4: Implement the `job_kinds.py` helpers.** Add `import contextlib`, `import logging`, `from typing import Optional`, and `from .jobs import build_url, export_path, remove_upload` (extend the existing import). After `reported`:

```python
log = logging.getLogger(__name__)
# failures a bulk message names one by one; the rest are counted
MAX_LISTED = 5


def error_text(error: BaseException) -> str:
    """ What a page shows for an error: its first argument, if it has one,
    so that a KeyError isn't shown in quotes """
    if error.args:
        return str(error.args[0])
    return type(error).__name__


def item_ok(item_id, url: Optional[str] = None) -> dict:
    return {'id': str(item_id), 'ok': True, 'error': None, 'url': url}


def item_failed(item_id, error: str) -> dict:
    return {'id': str(item_id), 'ok': False, 'error': error, 'url': None}


def summarise(results: list, **extra) -> dict:
    """ The result of a bulk kind: the outcome of each item and the counts,
    and `extra` keys such as `messages` and `redirect` """
    succeeded = sum(1 for r in results if r['ok'])
    return {'results': results, 'succeeded': succeeded,
            'failed': len(results) - succeeded, **extra}


def report_messages(verb: str, past: str, results: list,
                    noun: str = 'item') -> list:
    """ Flash messages for the results of a bulk job: how many were done and
    which were not, and why. e.g. ('delete', 'Deleted', results, 'document') """
    done = sum(1 for r in results if r['ok'])
    failed = [r for r in results if not r['ok']]
    messages = []
    if done:
        messages.append([f"{past} {done} {noun}{'' if done == 1 else 's'}",
                         'success'])
    for r in failed[:MAX_LISTED]:
        messages.append([f"Could not {verb} {r['id']}: {r['error']}",
                         'danger'])
    if len(failed) > MAX_LISTED:
        messages.append([f"and {len(failed) - MAX_LISTED} more failed",
                         'danger'])
    if not results:
        messages.append(["Nothing was selected", 'warning'])
    return messages


@contextlib.contextmanager
def consumed_upload(path: str):
    """ Remove the uploaded file at `path` when the job is over. Not when it
    is about to be retried because the version is locked, which needs it """
    try:
        yield path
    except VersionLockedError:
        raise
    except BaseException:
        remove_upload(path)
        raise
    else:
        remove_upload(path)
```

- [ ] **Step 5: Use it in `import_version_file`.** Replace the `try: with open(...) ... finally: os.remove` block with:

```python
    jobs.progress(0, stage='importing')
    with consumed_upload(params['path']):
        with open(params['path'], 'rb') as fileobj:
            try:
                archive.import_version(fileobj, tag,
                                       editable=params['editable'],
                                       description=params['description'])
            except KeyError as e:
                raise Reported(str(e.args[0]), 409,
                               {'version_tag': "already exists"}) from e
```
Drop the now unused `import os` only if nothing else in the file uses it (`grep -n "os\." src/bgexplorer/application/job_kinds.py`).

- [ ] **Step 6: Run** — `$BGX_PYTEST tests/test_job_items.py tests/test_jobs_versions.py -v` (the second file is whichever existing test module covers `import_version`; find it with `grep -ln import_version tests/*.py`). Expected: all pass.

- [ ] **Step 7: Commit** — `git add -A src tests && git commit -m "Job helpers: per-item results, upload cleanup that survives a retry, reject_read_only"`

---

### Task 2: `bulk_delete` and `bulk_clone`, the JSON wrapper and the datatable JS

**Files:**
- Modify: `src/bgexplorer/application/job_kinds.py`, `src/bgexplorer/application/jobs.py`, `src/bgexplorer/application/blueprints.py`, `src/bgexplorer/application/templates/datatable.html`
- Create: `tests/test_jobs_bulk.py`

**Interfaces (Produces):**

```python
# job_kinds.py
def run_items(version: str, ids: list, action, stage: str) -> list   # list of item results
# action(objid) -> Optional[str] url; raises for a failed item

# jobs.py
def submit_for_json(kind: str, params: dict, scope: str) -> flask.Response
#   200 job.result | 202 {'job','wait'} | status {'error'}
```

**Behaviour of `run_items`:** `check_writable(version)` once; for each id `jobs.check_cancelled()`, call `action(id)`; domain errors (`LookupError`, `InvalidId`, `ValueError`, `PermissionError`, `ValidationError`, `PintError`) become a failed item; `VersionLockedError` is re-raised while no item has succeeded (the whole job retries) and recorded otherwise; anything else is logged with its traceback and recorded as `Unexpected error: ...`. Progress is reported per item.

- [ ] **Step 1: Write the failing tests** — `tests/test_jobs_bulk.py`:

```python
""" Bulk delete and clone as jobs """
import threading
import time
import unittest
from unittest import mock
from bson import ObjectId
from bgexplorer.application import job_kinds
from bgexplorer.jobs import models
from bgexplorer.models.component import Component
from bgexplorer.versioning import control as vc
from bgexplorer.versioning.locks import acquire_lock, release_lock
from tests.test_app_components import AppTestCase
from tests.test_jobs_app import clear_jobs
from tests.test_jobs_edits import ThreadedEditCase, only_job


class BulkCase(AppTestCase):
    def setUp(self):
        super().setUp()
        clear_jobs()
        vc.create_version('main')
        self.docs = [Component(name=f'c{i}', mass='1 kg').save()
                     for i in (1, 2, 3)]
        vc.create_version('b', 'main')

    def ids(self, *docs):
        return [str(d.original_id) for d in docs]

    def post(self, endpoint, ids, version='b'):
        return self.client.post(self.url(endpoint, version),
                                json={'ids': ids})

    def names(self, version='b'):
        return sorted(c.name for c in Component.select_version(version))

    def page_text(self):
        return self.html(self.client.get(self.url('component.overview', 'b')))


class TestBulkDelete(BulkCase):
    def test_deletes_and_reports_each_item(self):
        c1, c2, c3 = self.docs
        response = self.post('component.bulk_delete', self.ids(c1, c2))
        self.assertEqual(response.status_code, 200)
        body = response.get_json()
        self.assertEqual((body['succeeded'], body['failed']), (2, 0))
        self.assertEqual([r['id'] for r in body['results']],
                         self.ids(c1, c2))
        self.assertEqual(self.names(), ['c3'])
        self.assertEqual(len(self.names('main')), 3)
        job = only_job()
        self.assertEqual((job.kind, job.scope, job.status),
                         ('bulk_delete', 'b', 'succeeded'))
        self.assertEqual(job.origin,
                         self.url('component.bulk_delete', 'b'))
        self.assertIn('Deleted 2 documents', self.page_text())

    def test_one_failing_item_does_not_stop_the_others(self):
        c1, c2, c3 = self.docs
        missing = str(ObjectId())
        response = self.post('component.bulk_delete',
                             [str(c1.original_id), missing,
                              str(c3.original_id)])
        self.assertEqual(response.status_code, 200)
        body = response.get_json()
        self.assertEqual([r['ok'] for r in body['results']],
                         [True, False, True])
        self.assertEqual((body['succeeded'], body['failed']), (2, 1))
        self.assertIn(missing, body['results'][1]['id'])
        self.assertTrue(body['results'][1]['error'])
        self.assertEqual(self.names(), ['c2'])
        self.assertIn(f'Could not delete {missing}', self.page_text())

    def test_an_unexpected_error_is_logged_and_reported_not_swallowed(self):
        c1, c2, _ = self.docs
        real = job_kinds._delete_one

        def flaky(doc):
            if doc.name == 'c1':
                raise RuntimeError('boom')
            real(doc)
        with mock.patch.object(job_kinds, '_delete_one', flaky), \
                self.assertLogs(job_kinds.log, 'ERROR'):
            body = self.post('component.bulk_delete',
                             self.ids(c1, c2)).get_json()
        self.assertEqual([r['ok'] for r in body['results']], [False, True])
        self.assertIn('boom', body['results'][0]['error'])

    def test_a_read_only_version_is_refused_and_makes_no_job(self):
        vc.create_tag('t', 'main')
        response = self.post('component.bulk_delete', self.ids(*self.docs),
                             version='t')
        self.assertEqual(response.status_code, 403)
        self.assertEqual(models.Job.objects.count(), 0)
        self.assertEqual(len(self.names('t')), 3)

    def test_a_bad_body_is_a_400_and_makes_no_job(self):
        for body in ({}, {'ids': 'c1'}, {'ids': [1, 2]}):
            response = self.client.post(
                self.url('component.bulk_delete', 'b'), json=body)
            self.assertEqual(response.status_code, 400, body)
        self.assertEqual(models.Job.objects.count(), 0)

    def test_an_empty_selection_says_so(self):
        response = self.post('component.bulk_delete', [])
        self.assertEqual(response.get_json()['succeeded'], 0)
        self.assertIn('Nothing was selected', self.page_text())


class TestBulkClone(BulkCase):
    def test_clones_with_a_new_name_and_reports_the_url(self):
        c1, c2, _ = self.docs
        response = self.post('component.bulk_clone', self.ids(c1, c2))
        self.assertEqual(response.status_code, 200)
        body = response.get_json()
        self.assertEqual((body['succeeded'], body['failed']), (2, 0))
        self.assertEqual(self.names(),
                         ['c1', 'c1 (copy)', 'c2', 'c2 (copy)', 'c3'])
        copy = Component.select_version('b').get(name='c1 (copy)')
        self.assertEqual(body['results'][0]['url'],
                         self.url('component.view', 'b', object=copy))
        self.assertEqual(only_job().kind, 'bulk_clone')
        self.assertIn('Cloned 2 documents', self.page_text())

    def test_one_failing_item_does_not_stop_the_others(self):
        c1, _, c3 = self.docs
        missing = str(ObjectId())
        body = self.post('component.bulk_clone',
                         [str(c1.original_id), missing,
                          str(c3.original_id)]).get_json()
        self.assertEqual([r['ok'] for r in body['results']],
                         [True, False, True])
        self.assertEqual(len(self.names()), 5)
        self.assertIn(f'Could not clone {missing}', self.page_text())

    def test_a_read_only_version_is_refused(self):
        vc.create_tag('t', 'main')
        self.assertEqual(self.post('component.bulk_clone',
                                   self.ids(*self.docs), 't').status_code,
                         403)
        self.assertEqual(models.Job.objects.count(), 0)


class TestBulkInTheBackground(ThreadedEditCase):
    def setUp(self):
        super().setUp()
        self.c2 = Component(name='c2', mass='1 kg').save()
        self.c3 = Component(name='c3', mass='1 kg').save()
        vc.create_version('c', 'main')

    def post(self, endpoint, ids, version='c'):
        return self.client.post(self.url(endpoint, version),
                                json={'ids': ids})

    def count(self):
        return Component.select_version('c').count()

    def test_a_locked_version_makes_the_job_wait_not_fail(self):
        # a foreign lock, as a merge holds it: not hold_locks, which would
        # let this thread write
        token = acquire_lock('c', 'a merge')
        try:
            response = self.post('component.bulk_delete',
                                 [str(self.c1.original_id)])
            self.assertEqual(response.status_code, 202)
            self.assertIn('/jobs/', response.get_json()['wait'])
            self.finish(only_job().id, 1.0)
            self.assertEqual(only_job().status, 'queued')
            self.assertEqual(self.count(), 3)
        finally:
            release_lock('c', token)
        job = self.finish(only_job().id)
        self.assertEqual(job.status, 'succeeded')
        self.assertEqual(self.count(), 2)

    def test_a_lock_after_some_items_are_done_does_not_repeat_them(self):
        real = job_kinds._clone_one
        calls = []

        def lock_on_second(doc):
            calls.append(doc.name)
            if len(calls) == 2:
                raise job_kinds.VersionLockedError('locked')
            return real(doc)
        with mock.patch.object(job_kinds, '_clone_one', lock_on_second):
            self.post('component.bulk_clone',
                      [str(self.c1.original_id), str(self.c2.original_id)])
            job = self.finish(only_job().id)
        self.assertEqual(job.status, 'succeeded')
        names = [c.name for c in Component.select_version('c')]
        self.assertEqual(names.count('c1 (copy)'), 1)
        results = job.result['results']
        self.assertEqual([r['ok'] for r in results], [True, False])
        self.assertEqual(calls, ['c1', 'c2'])

    def test_two_bulk_operations_on_one_version_never_run_at_once(self):
        events = []
        lock = threading.Lock()

        def slow_delete(doc):
            with lock:
                events.append(('start', doc.name))
            time.sleep(0.15)
            doc.delete()
            with lock:
                events.append(('end', doc.name))
        with mock.patch.object(job_kinds, '_delete_one', slow_delete):
            first = self.post('component.bulk_delete',
                              [str(self.c1.original_id),
                               str(self.c2.original_id)])
            second = self.post('component.bulk_delete',
                               [str(self.c3.original_id)])
            self.assertEqual((first.status_code, second.status_code),
                             (202, 202))
            for job in models.Job.objects(kind='bulk_delete'):
                self.finish(job.id, 10)
        self.assertEqual(events, [('start', 'c1'), ('end', 'c1'),
                                  ('start', 'c2'), ('end', 'c2'),
                                  ('start', 'c3'), ('end', 'c3')])
        self.assertEqual(self.count(), 0)

    def test_a_clone_waits_for_a_delete_of_the_same_version(self):
        events = []

        def slow_delete(doc):
            events.append(('delete start', doc.name))
            time.sleep(0.3)
            doc.delete()
            events.append(('delete end', doc.name))
        real_clone = job_kinds._clone_one

        def clone(doc):
            events.append(('clone', doc.name))
            return real_clone(doc)
        with mock.patch.object(job_kinds, '_delete_one', slow_delete), \
                mock.patch.object(job_kinds, '_clone_one', clone):
            self.post('component.bulk_delete', [str(self.c1.original_id)])
            self.post('component.bulk_clone', [str(self.c2.original_id)])
            for job in models.Job.objects:
                self.finish(job.id, 10)
        self.assertEqual(events, [('delete start', 'c1'),
                                  ('delete end', 'c1'), ('clone', 'c2')])


if __name__ == '__main__':
    unittest.main()
```

- [ ] **Step 2: Run, expect failure** — `$BGX_PYTEST tests/test_jobs_bulk.py -v` → 404 on `component.bulk_delete` is registered already, so expect assertion failures such as `KeyError: 'succeeded'` / missing `_delete_one`.

- [ ] **Step 3: Add `run_items` and the kinds to `job_kinds.py`.** Imports to add: `from bson.errors import InvalidId`, `from pint.errors import PintError`, `from .documents import DOCUMENT_CLASSES, load_document` (plan 03 moved them; delete the local `DOCUMENT_CLASSES` and `_load` if plan 03 left them). Code:

```python
ITEM_ERRORS = (LookupError, InvalidId, ValueError, PermissionError,
               ValidationError, PintError)


def run_items(version: str, ids: list, action, stage: str) -> list:
    """ Call `action(objid)` for each of `ids` and return the result of each
    item. `action` returns the item's url or None, and raises for a failure.
    A version that is locked makes the whole job retry, but only while no
    item has been done, because a retry starts again from the first """
    check_writable(version)
    total = len(ids)
    jobs.progress(0, total, stage=stage)
    results = []
    for n, objid in enumerate(ids, 1):
        jobs.check_cancelled()
        try:
            results.append(item_ok(objid, action(objid)))
        except VersionLockedError as e:
            if not any(r['ok'] for r in results):
                raise
            results.append(item_failed(objid, error_text(e)))
        except ITEM_ERRORS as e:
            results.append(item_failed(objid, error_text(e)))
        except Exception as e:
            log.exception("%s failed for %s", stage, objid)
            results.append(item_failed(objid, f"Unexpected error: {e}"))
        jobs.progress(n, total)
    return results


def _delete_one(doc) -> None:
    doc.delete()


def _clone_one(doc):
    copy = doc.clone()
    if hasattr(copy, 'name'):
        copy.name = f"{doc.name} (copy)"
    copy.save()
    return copy


@jobs.job_kind('bulk_delete', label='Deleting documents', **EDIT)
@reported
def bulk_delete(params):
    """ `params`: cls, version, ids (original ids). Removes each from the
    version, as `delete_document` does for one """
    version = params['version']
    cls = DOCUMENT_CLASSES[params['cls']]

    def delete(objid):
        _delete_one(load_document(cls, version, objid))
    results = run_items(version, params['ids'], delete, 'deleting')
    return summarise(results, messages=report_messages(
        'delete', 'Deleted', results, 'document'))


@jobs.job_kind('bulk_clone', label='Copying documents', **EDIT)
@reported
def bulk_clone(params):
    """ `params`: cls, version, ids. Each copy is named like the original
    with " (copy)" and is in the same version """
    version = params['version']
    cls = DOCUMENT_CLASSES[params['cls']]

    def clone(objid):
        copy = _clone_one(load_document(cls, version, objid, whole=True))
        return build_url(f'{cls.__name__.lower()}.view',
                         objid=str(copy.original_id), active_version=version)
    results = run_items(version, params['ids'], clone, 'copying')
    return summarise(results, messages=report_messages(
        'clone', 'Cloned', results, 'document'))
```

(The `_delete_one` / `_clone_one` indirection is the seam the tests patch; keep them module-level.)

- [ ] **Step 4: Add `submit_for_json` to `jobs.py`** (after `submit_and_redirect`):

```python
def submit_for_json(kind: str, params: dict, scope: Optional[str]
                    ) -> flask.Response:
    """ `submit_and_redirect` for the JSON endpoints that the pages call with
    fetch. If the job ends within the grace period: 200 and its result, and
    its messages are flashed for the page that the script reloads. If it
    fails: the error, with the job's status, also flashed. If it is still
    going: 202 and the status page, which takes the user on to the `next` of
    the request body """
    body = flask.request.get_json(silent=True) or {}
    job = submit_and_wait(kind, params, scope)
    if job.status == 'succeeded':
        flash_result(job)
        return flask.jsonify(job.result)
    if job.status in models.FINISHED:
        text = failure_text(job)
        flask.flash(text, 'danger')
        status = (job.result or {}).get('status', 500)
        return flask.jsonify(error=text), (status if job.status == 'failed'
                                           and 400 <= status < 600 else 409)
    target = safe_next(body.get('next')) or '/'
    return flask.jsonify(
        job=str(job.id),
        wait=flask.url_for('jobs.status', job_id=job.id, next=target)), 202
```

- [ ] **Step 5: Convert the routes in `blueprints.py`.** Add a module function next to `get_or_404`:

```python
def request_ids() -> list:
    """ The `ids` list of a JSON body, or a 400 """
    ids = (flask.request.get_json(silent=True) or {}).get('ids')
    if not isinstance(ids, list) or not all(isinstance(i, str) for i in ids):
        flask.abort(400, "ids must be a list of document ids")
    return ids
```
Replace the two routes (`bulk_clone` loses its `@self.loads(*self.deferred_fields)` decorator, which plan 02 has already removed together with `deferred_fields`; the request loads nothing, and the job loads each document with `load_document(..., whole=True)`, i.e. `.all_fields()`, so the copy carries the spectra and attachment data that the default query leaves out):

```python
        @self.post('/bulk/delete')
        def bulk_delete():
            appjobs.reject_read_only(flask.g.active_version)
            return appjobs.submit_for_json(
                'bulk_delete',
                {'cls': self.doc_cls.__name__,
                 'version': flask.g.active_version, 'ids': request_ids()},
                flask.g.active_version)

        @self.post('/bulk/clone')
        def bulk_clone():
            appjobs.reject_read_only(flask.g.active_version)
            return appjobs.submit_for_json(
                'bulk_clone',
                {'cls': self.doc_cls.__name__,
                 'version': flask.g.active_version, 'ids': request_ids()},
                flask.g.active_version)
```
(Use the same `cls` value the existing `clone` route puts in its job params.)

- [ ] **Step 6: Update the JS** in `datatable.html`. Replace the bodies of the `bulk-delete-confirm` and `bulk-clone` listeners (lines ~110-120) with calls to one function, defined just after `var _base = ...`:

```js
        async function _bulk(action) {
            var response = await fetch(_base + '/bulk/' + action, {
                method: 'POST',
                headers: {'Content-Type': 'application/json', 'X-CSRFToken': _csrf},
                body: JSON.stringify({ids: [..._selected], next: location.pathname + location.search})
            });
            var reply = await response.json().catch(function() { return {}; });
            if (response.status === 202 && reply.wait) { location.href = reply.wait; return; }
            if (!response.ok && !reply.error) { alert('The request failed (' + response.status + ')'); }
            location.reload();   // the outcome, and any failures, are flashed
        }
```
and
```js
        document.getElementById('bulk-delete-confirm').addEventListener('click', async function() {
            _deleteModal.hide();
            await _bulk('delete');
        });
        document.getElementById('bulk-clone').addEventListener('click', function() { return _bulk('clone'); });
```

- [ ] **Step 7: Run** — `$BGX_PYTEST tests/test_jobs_bulk.py -v`. Expected: all pass. Then `$BGX_PYTEST tests/test_app_components.py -k "bulk or overview" -v` (existing bulk page behaviour).

- [ ] **Step 8: Check the JS in a browser** (Playwright MCP): start the app (`PYTHONPATH=src` with the repo's usual run command against the scratch DB), open a component overview, select two rows, clone, confirm the page reloads with "Cloned 2 documents"; select a row, delete, confirm "Deleted 1 document". Then try a read-only tag: the buttons' request gets a 403 and an alert, not a silent reload. Note the result in the commit message; if no browser is available, say so.

- [ ] **Step 9: Commit** — `git add -A src tests && git commit -m "Bulk delete and clone are EDIT jobs with per-item results"`

---

### Task 3: `sourceterms_bulk_delete` and `sourceterms_bulk_clone`

**Files:**
- Modify: `src/bgexplorer/application/job_kinds.py`, `src/bgexplorer/application/blueprints.py`
- Modify: `tests/test_jobs_bulk.py` (add classes)

- [ ] **Step 1: Add tests** to `tests/test_jobs_bulk.py` (add `import json`, `from bgexplorer.models.emissionspec import EmissionSpec, EmissionSource`, `from bgexplorer.models.sourceterm import SourceTerm`):

```python
class TestSourceTermBulk(AppTestCase):
    def setUp(self):
        super().setUp()
        clear_jobs()
        vc.create_version('main')
        spec = EmissionSpec(name='e3', sources=[
            EmissionSource(name=f'S{i}', rate='1 mBq/kg')
            for i in range(3)]).save()
        self.c3 = Component(name='c3', mass='1 kg', specs=[spec]).save()
        rows = json.loads(self.client.get(self.url(
            'component.sourceterm_data', 'main', object=self.c3)
        ).get_data())['data']
        self.ids = [row['DT_RowId'] for row in rows]
        self.count = SourceTerm.select_version('main').count

    def post(self, action, ids):
        return self.client.post(self.url(
            f'component.sourceterms_bulk_{action}', 'main', object=self.c3),
            json={'ids': ids})

    def test_clone_and_delete_report_each_item(self):
        before = self.count()
        body = self.post('clone', self.ids[:2]).get_json()
        self.assertEqual((body['succeeded'], body['failed']), (2, 0))
        self.assertEqual(self.count(), before + 2)
        body = self.post('delete', self.ids[:2]).get_json()
        self.assertEqual((body['succeeded'], body['failed']), (2, 0))
        self.assertEqual(self.count(), before)
        self.assertEqual([j.kind for j in models.Job.objects.order_by('created')],
                         ['sourceterms_bulk_clone', 'sourceterms_bulk_delete'])

    def test_one_failing_item_does_not_stop_the_others(self):
        before = self.count()
        missing = str(ObjectId())
        body = self.post('delete', [self.ids[0], missing, self.ids[1]]
                         ).get_json()
        self.assertEqual([r['ok'] for r in body['results']],
                         [True, False, True])
        self.assertEqual(self.count(), before - 2)
        self.assertIn(f'Could not delete {missing}', self.html(
            self.client.get(self.url('component.sourceterms', 'main',
                                     object=self.c3))))

    def test_a_read_only_version_is_refused(self):
        vc.create_tag('t', 'main')
        response = self.client.post(self.url(
            'component.sourceterms_bulk_delete', 't', object=self.c3),
            json={'ids': self.ids})
        self.assertEqual(response.status_code, 403)
        self.assertEqual(models.Job.objects.count(), 0)


class TestSourceTermBulkInTheBackground(ThreadedEditCase):
    def test_a_locked_version_makes_the_job_wait(self):
        spec = EmissionSpec(name='e3', sources=[
            EmissionSource(name='S0', rate='1 mBq/kg')]).save()
        c3 = Component(name='c3', mass='1 kg', specs=[spec]).save()
        vc.create_version('d', 'main')
        rows = json.loads(self.client.get(self.url(
            'component.sourceterm_data', 'd', object=c3)).get_data())['data']
        ids = [row['DT_RowId'] for row in rows]
        before = SourceTerm.select_version('d').count()
        token = acquire_lock('d', 'a merge')
        try:
            response = self.client.post(self.url(
                'component.sourceterms_bulk_clone', 'd', object=c3),
                json={'ids': ids})
            self.assertEqual(response.status_code, 202)
        finally:
            release_lock('d', token)
        self.assertEqual(self.finish(only_job().id).status, 'succeeded')
        self.assertEqual(SourceTerm.select_version('d').count(),
                         before + len(ids))
```
Add `import json`, the model imports and `from bgexplorer.versioning.locks import ...` already imported at the top of the file. If `component.sourceterms` renders flashes elsewhere than the page chosen here, use `component.overview`.

- [ ] **Step 2: Run, expect failure** (`KeyError: 'succeeded'`).

- [ ] **Step 3: Add the kinds** to `job_kinds.py` (`from ..models.sourceterm import SourceTerm`):

```python
def _load_sourceterm(version: str, stid: str):
    try:
        return SourceTerm.select_version(version).get(
            original_id=ObjectId(stid))
    except SourceTerm.DoesNotExist:
        raise LookupError(f"No SourceTerm with id {stid}") from None


@jobs.job_kind('sourceterms_bulk_delete', label='Deleting source terms',
               **EDIT)
@reported
def sourceterms_bulk_delete(params):
    """ `params`: version, ids (original ids of source terms) """
    version = params['version']

    def delete(stid):
        _delete_one(_load_sourceterm(version, stid))
    results = run_items(version, params['ids'], delete, 'deleting')
    return summarise(results, messages=report_messages(
        'delete', 'Deleted', results, 'source term'))


@jobs.job_kind('sourceterms_bulk_clone', label='Copying source terms',
               **EDIT)
@reported
def sourceterms_bulk_clone(params):
    """ `params`: version, ids """
    version = params['version']

    def clone(stid):
        _load_sourceterm(version, stid).clone().save()
    results = run_items(version, params['ids'], clone, 'copying')
    return summarise(results, messages=report_messages(
        'clone', 'Cloned', results, 'source term'))
```

- [ ] **Step 4: Convert the two routes** in `blueprints.py` (~702-725), keeping their decorators and URLs:

```python
        def sourceterms_bulk_delete():
            appjobs.reject_read_only(flask.g.active_version)
            return appjobs.submit_for_json(
                'sourceterms_bulk_delete',
                {'version': flask.g.active_version, 'ids': request_ids()},
                flask.g.active_version)

        def sourceterms_bulk_clone():
            appjobs.reject_read_only(flask.g.active_version)
            return appjobs.submit_for_json(
                'sourceterms_bulk_clone',
                {'version': flask.g.active_version, 'ids': request_ids()},
                flask.g.active_version)
```
The `SourceTerm` and `get_or_404` imports in `blueprints.py` stay if other code uses them (`grep -n "SourceTerm\|get_or_404" src/bgexplorer/application/blueprints.py`).

- [ ] **Step 5: Run** — `$BGX_PYTEST tests/test_jobs_bulk.py tests/test_app_components.py -k "bulk or SourceTerm" -v`. Expected: pass, including the existing `test_sourceterm_bulk`.

- [ ] **Step 6: Commit** — `git commit -am "Source term bulk delete and clone are EDIT jobs"` (add the new test edits with `git add tests`).

---

### Task 4: `add_attachment` and `delete_attachment`

**Files:**
- Modify: `job_kinds.py`, `blueprints.py`
- Create: `tests/test_jobs_mutations.py`

**Interfaces (Produces):** kinds `add_attachment` (params `cls, version, objid, path, filename, mimetype, description`), `delete_attachment` (params `cls, version, objid, attachment_id`). Both return the per-item shape with one entry (`id` = the attachment id for delete, the filename for add).

- [ ] **Step 1: Failing tests** — create `tests/test_jobs_mutations.py` with the shared fixture and the attachment tests. Look at `attach` in `tests/test_app_emissionspec.py` for the multipart helper and copy its call.

```python
""" Attachments, specs, spectra and imports as jobs """
import io
import os
import time
import unittest
from unittest import mock
from bson import ObjectId
from bgexplorer.application import jobs as appjobs, job_kinds
from bgexplorer.jobs import models
from bgexplorer.models.component import Component
from bgexplorer.models.emissionspec import EmissionSpec, EmissionSource
from bgexplorer.versioning import control as vc
from bgexplorer.versioning.locks import acquire_lock, release_lock
from tests.test_app_components import AppTestCase
from tests.test_jobs_app import clear_jobs
from tests.test_jobs_edits import ThreadedEditCase, only_job


def uploads_left(app) -> list:
    with app.app_context():
        folder = appjobs.files_dir()
    return [name for name in os.listdir(folder) if name.startswith('upload-')]


class MutationCase(AppTestCase):
    def setUp(self):
        super().setUp()
        clear_jobs()
        vc.create_version('main')
        self.e1 = EmissionSpec(name='e1', sources=[
            EmissionSource(name='K40', rate='1 mBq/kg')]).save()
        self.c1 = Component(name='c1', mass='1 kg', specs=[self.e1]).save()
        vc.create_version('b', 'main')
        self.addCleanup(lambda: self.assertEqual(uploads_left(self.app), []))


class TestAttachments(MutationCase):
    def attach(self, version='b', data=b'hello', name='note.txt'):
        return self.client.post(
            self.url('emissionspec.add_attachments', version, object=self.e1),
            data={'fupload': (io.BytesIO(data), name),
                  'description': 'a note'},
            content_type='multipart/form-data')

    def attachments(self, version='b'):
        return EmissionSpec.select_version(version).get(
            name='e1').attachments

    def test_add(self):
        response = self.attach()
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers['Location'],
                         self.url('emissionspec.attachments', 'b',
                                  object=self.e1))
        (attachment,) = self.attachments()
        self.assertEqual((attachment.filename, attachment.description),
                         ('note.txt', 'a note'))
        self.assertEqual(self.attachments('main'), [])
        job = only_job()
        self.assertEqual((job.kind, job.scope, job.status),
                         ('add_attachment', 'b', 'succeeded'))
        self.assertNotIn('data', job.params)
        self.assertEqual(job.result['succeeded'], 1)

    def test_delete(self):
        self.attach()
        (attachment,) = self.attachments()
        url = self.url('emissionspec.delete_attachment', 'b', object=self.e1,
                       attachmentid=str(attachment.id))
        response = self.client.post(url)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.attachments(), [])
        self.assertEqual(models.Job.objects(kind='delete_attachment').get()
                         .status, 'succeeded')
        self.assertIn(f'Removed attachment {attachment.filename}',
                      self.html(self.client.get(response.headers['Location'])))

    def test_deleting_an_unknown_attachment_is_a_404_and_makes_no_job(self):
        url = self.url('emissionspec.delete_attachment', 'b', object=self.e1,
                       attachmentid=str(ObjectId()))
        self.assertEqual(self.client.post(url).status_code, 404)
        self.assertEqual(models.Job.objects(kind='delete_attachment').count(),
                         0)

    def test_a_failing_job_is_reported_and_removes_the_upload(self):
        with mock.patch.object(job_kinds.InlineAttachment, 'clean',
                               side_effect=ValueError('too big')):
            response = self.attach()
        self.assertEqual(response.status_code, 302)
        self.assertEqual(only_job().status, 'failed')
        self.assertIn('too big', self.html(self.client.get(self.url(
            'emissionspec.attachments', 'b', object=self.e1))))
        self.assertEqual(self.attachments(), [])

    def test_read_only_makes_no_job_and_leaves_no_file(self):
        vc.create_tag('t', 'main')
        self.assertEqual(self.attach('t').status_code, 403)
        self.assertEqual(models.Job.objects.count(), 0)


class TestAttachmentsInTheBackground(ThreadedEditCase):
    def test_add_waits_for_a_locked_version_and_keeps_the_file(self):
        e1 = EmissionSpec(name='e1', sources=[
            EmissionSource(name='K40', rate='1 mBq/kg')]).save()
        vc.create_version('d', 'main')
        token = acquire_lock('d', 'a merge')
        try:
            response = self.client.post(
                self.url('emissionspec.add_attachments', 'd', object=e1),
                data={'fupload': (io.BytesIO(b'x'), 'n.txt'),
                      'description': 'd'},
                content_type='multipart/form-data')
            self.assertEqual(response.status_code, 303)
            self.finish(only_job().id, 1.0)
            self.assertEqual(only_job().status, 'queued')
            self.assertEqual(len(uploads_left(self.app)), 1)
        finally:
            release_lock('d', token)
        self.assertEqual(self.finish(only_job().id).status, 'succeeded')
        self.assertEqual(uploads_left(self.app), [])
        self.assertEqual(len(EmissionSpec.select_version('d').get(
            name='e1').attachments), 1)
```
(`ThreadedEditCase` has no `self.app` instance attribute in the shown code but `cls.app` is a class attribute, so `self.app` works in both bases. If the permission check in the test base class needs a login role for uploads, `ThreadedEditCase` already logs in an editor.)

- [ ] **Step 2: Run** `$BGX_PYTEST tests/test_jobs_mutations.py -k Attachments -v`; expect failures (`add_attachment` not a kind: `only_job()` raises `DoesNotExist`).

- [ ] **Step 3: Kinds** in `job_kinds.py` (`from ..models.fields import InlineAttachment`):

```python
@jobs.job_kind('add_attachment', label='Adding an attachment', **EDIT)
@reported
def add_attachment(params):
    """ `params`: cls, version, objid, path (of the uploaded file, which is
    removed), filename, mimetype, description """
    version = params['version']
    cls = DOCUMENT_CLASSES[params['cls']]
    check_writable(version)
    with consumed_upload(params['path']):
        doc = load_document(cls, version, params['objid'])
        with open(params['path'], 'rb') as fileobj:
            data = fileobj.read()
        attachment = InlineAttachment(
            data=data, filename=params['filename'],
            mimetype=params['mimetype'], description=params['description'])
        attachment.clean()
        doc.modify(push__attachments=attachment)
    return summarise([item_ok(params['filename'])])


@jobs.job_kind('delete_attachment', label='Removing an attachment', **EDIT)
@reported
def delete_attachment(params):
    """ `params`: cls, version, objid, attachment_id """
    version = params['version']
    cls = DOCUMENT_CLASSES[params['cls']]
    check_writable(version)
    doc = load_document(cls, version, params['objid'])
    attachment = next((a for a in doc.attachments
                       if str(a.id) == params['attachment_id']), None)
    if attachment is None:
        raise Reported("No such attachment", 404)
    # a versioned modify, so other versions keep it
    doc.modify(pull__attachments__id=attachment.id)
    return summarise([item_ok(params['attachment_id'])], messages=[
        [f"Removed attachment {attachment.filename}", 'success']])
```

- [ ] **Step 4: Routes** (`blueprints.py`, inside `if self.has_attachments:`). The delete route keeps its existing `attachment_id()` validation so that an unknown id is a 404 before any job exists:

```python
            @self.post('<objid>/attachments/add')
            def add_attachments():
                appjobs.reject_read_only(flask.g.active_version)
                upload = flask.request.files['fupload']
                description = flask.request.form['description']
                path = appjobs.save_upload(upload)
                try:
                    return appjobs.submit_and_redirect(
                        'add_attachment',
                        {'cls': self.doc_cls.__name__,
                         'version': flask.g.active_version,
                         'objid': str(flask.g.object.original_id),
                         'path': path, 'filename': upload.filename,
                         'mimetype': upload.mimetype,
                         'description': description},
                        flask.g.active_version,
                        flask.url_for('.attachments', object=flask.g.object))
                except BaseException:
                    appjobs.remove_upload(path)
                    raise

            @self.post('<objid>/attachments/<attachmentid>/delete')
            def delete_attachment(attachmentid):
                appjobs.reject_read_only(flask.g.active_version)
                obj = flask.g.object
                attachment = next(a for a in obj.attachments
                                  if a.id == attachment_id(attachmentid))
                return appjobs.submit_and_redirect(
                    'delete_attachment',
                    {'cls': self.doc_cls.__name__,
                     'version': flask.g.active_version,
                     'objid': str(obj.original_id),
                     'attachment_id': str(attachment.id)},
                    flask.g.active_version,
                    flask.url_for('.attachments', object=obj))
```
The `except BaseException` removes the file only if submitting itself failed; after a successful submit the job owns the file. (A job cancelled while queued leaves its file; the existing `_sweep_files` removes it by age.)

- [ ] **Step 5: Run** the attachment tests and `$BGX_PYTEST tests/test_app_emissionspec.py -v`. Expected: pass.

- [ ] **Step 6: Commit** — `git add -A src tests && git commit -m "Attachments are added and removed by EDIT jobs"`

---

### Task 5: `make_specific`

**Files:** `job_kinds.py`, `blueprints.py`, `tests/test_jobs_mutations.py`.

**Interfaces (Produces):** kind `make_specific` (params `version, objid, specid`); helper `shared_spec(component, specid) -> spec`, which raises `Reported` 404 or 400 and is used by the route (for the unchanged 404/400 pages) and by the job.

- [ ] **Step 1: Tests** (append to `tests/test_jobs_mutations.py`; see the existing `make_specific` test around `tests/test_app_components.py:388` for the fixture of a shared spec, and reuse its calls):

```python
class TestMakeSpecific(MutationCase):
    def url_for_spec(self, version='b', specid=None):
        return self.url('component.make_specific', version, object=self.c1,
                        specid=specid or str(self.e1.original_id))

    def test_the_component_gets_its_own_copy(self):
        response = self.client.post(self.url_for_spec())
        self.assertEqual(response.status_code, 302)
        c1 = Component.select_version('b').get(name='c1')
        copy = c1.specs[0]
        self.assertEqual(copy.owner.original_id, c1.original_id)
        self.assertEqual(response.headers['Location'],
                         self.url('emissionspec.edit', 'b', object=copy))
        self.assertIn('c1 now has its own copy of e1',
                      self.html(self.client.get(response.headers['Location'])))
        job = only_job()
        self.assertEqual((job.kind, job.scope), ('make_specific', 'b'))
        self.assertEqual(job.result['succeeded'], 1)

    def test_unknown_spec_is_a_404_and_makes_no_job(self):
        response = self.client.post(self.url_for_spec(
            specid=str(ObjectId())))
        self.assertEqual(response.status_code, 404)
        self.assertEqual(models.Job.objects.count(), 0)

    def test_an_owned_spec_is_a_400(self):
        self.client.post(self.url_for_spec())
        c1 = Component.select_version('b').get(name='c1')
        response = self.client.post(self.url_for_spec(
            specid=str(c1.specs[0].original_id)))
        self.assertEqual(response.status_code, 400)

    def test_read_only(self):
        vc.create_tag('t', 'main')
        self.assertEqual(self.client.post(self.url_for_spec('t')).status_code,
                         403)
        self.assertEqual(models.Job.objects.count(), 0)

    def test_a_spec_deleted_before_the_job_runs_fails_the_job_with_a_404(self):
        job_id = self.app.extensions['jobs'].submit(
            'make_specific',
            {'version': 'b', 'objid': str(self.c1.original_id),
             'specid': str(ObjectId())}, scope='b')
        job = models.get(job_id)
        self.assertEqual(job.status, 'failed')
        self.assertEqual(job.result['status'], 404)


class TestMakeSpecificInTheBackground(ThreadedEditCase):
    def test_waits_for_a_locked_version(self):
        e1 = EmissionSpec(name='e1', sources=[
            EmissionSource(name='K40', rate='1 mBq/kg')]).save()
        c2 = Component(name='c2', mass='1 kg', specs=[e1]).save()
        vc.create_version('d', 'main')
        token = acquire_lock('d', 'a merge')
        try:
            response = self.client.post(self.url(
                'component.make_specific', 'd', object=c2,
                specid=str(e1.original_id)))
            self.assertEqual(response.status_code, 303)
        finally:
            release_lock('d', token)
        self.assertEqual(self.finish(only_job().id).status, 'succeeded')
        self.assertIsNotNone(Component.select_version('d').get(name='c2')
                             .specs[0].owner)
```

- [ ] **Step 2: Run, expect failure** (`only_job()` finds no `make_specific` job).

- [ ] **Step 3: Kind**:

```python
def shared_spec(component, specid: str):
    """ The spec of `component` with original id `specid`, if it can be
    replaced by a copy of the component's own; `Reported` 404 or 400 if not """
    spec = next((s for s in component.specs
                 if str(getattr(s, 'original_id', '')) == specid), None)
    if spec is None:
        raise Reported("No such spec on this component", 404)
    if spec.owner is not None:
        raise Reported(f"{spec.name} already belongs to {component.name}",
                       400)
    return spec


@jobs.job_kind('make_specific', label='Copying a spec for a component',
               **EDIT)
@reported
def make_specific(params):
    """ `params`: version, objid (of the component), specid """
    version = params['version']
    check_writable(version)
    component = load_document(Component, version, params['objid'],
                              whole=True)
    spec = shared_spec(component, params['specid'])
    copy = component.make_specific(spec)
    url = build_url('emissionspec.edit', objid=str(copy.original_id),
                    active_version=version)
    return summarise(
        [item_ok(params['specid'], url)],
        messages=[[f"{component.name} now has its own copy of {spec.name}",
                   'success']],
        redirect=url)
```
`make_specific` copies the shared spec, and `clone()` refuses a partially loaded document, so the spec must have its attachment data. Unverified: how `component.specs` loads each spec once plan 02's default exclusion is in place (a dereference may or may not go through the model's `objects`). In this step, add an assertion to the success test that the copy keeps the spec's attachment (give the shared spec one), and if it fails make `shared_spec` re-load the spec with `EmissionSpec.select_version(version).all_fields().get(original_id=...)`.

- [ ] **Step 4: Route**:

```python
            @self.post('/<objid>/makespecific/<specid>')
            def make_specific(specid):
                """ Replace a shared spec with a copy of our own """
                appjobs.reject_read_only(flask.g.active_version)
                try:
                    job_kinds.shared_spec(flask.g.object, specid)
                except job_kinds.Reported as e:
                    flask.abort(e.job_data['status'], str(e))
                version = flask.g.active_version
                return appjobs.submit_and_redirect(
                    'make_specific',
                    {'version': version,
                     'objid': str(flask.g.object.original_id),
                     'specid': specid},
                    version,
                    flask.url_for('.view', object=flask.g.object))
```
Add `from . import job_kinds` to the imports of `blueprints.py` if plan 03 has not made it importable; there must be no cycle (`job_kinds` no longer imports `blueprints`).

- [ ] **Step 5: Run** `$BGX_PYTEST tests/test_jobs_mutations.py -k MakeSpecific -v` and `$BGX_PYTEST tests/test_app_components.py -k specific -v`. Expected: pass.

- [ ] **Step 6: Commit** — `git commit -am "make_specific is an EDIT job"` (after `git add` of tests).

---

### Task 6: Spectra: `import_spectrum`, `rename_spectrum`, `delete_spectrum`

**Files:** `job_kinds.py`, `blueprints.py`, new `spectrum_files.py`, `tests/test_jobs_mutations.py`.

- [ ] **Step 1: Move `parse_spectrum`.** In `blueprints.py` it is the last function of the file (from `def parse_spectrum` to the end, with any helper it uses). Cut it, with the imports it needs (`json`, `Histogram`), into `src/bgexplorer/application/spectrum_files.py` unchanged. Run `grep -rn "parse_spectrum" src tests` and fix any import. Run `$BGX_PYTEST tests/test_app_hiteff.py -v` before going on; expected: pass.

- [ ] **Step 2: Tests** (append; look at `post_spectrum` and `test_spectra` in `tests/test_app_hiteff.py` for a valid spectrum file and the flash texts, which must stay identical):

```python
from bgexplorer.models.hiteff import HitEfficiency

SPECTRUM = b"0 1 5\n1 2 6\n2 3 7\n"      # use the file content test_app_hiteff.py posts


class TestSpectra(MutationCase):
    def setUp(self):
        super().setUp()
        self.he = HitEfficiency(source='K40', location='c1',
                                scalars=dict(v1='0.1 dru/mBq')).save()
        vc.create_version('h', 'main')

    def post(self, action, **form):
        upload = form.pop('file', None)
        data = dict(form)
        if upload is not None:
            data['file'] = (io.BytesIO(upload[0]), upload[1])
        return self.client.post(
            self.url(f'hitefficiency.{action}_spectrum', 'h', object=self.he),
            data=data, content_type='multipart/form-data')

    def spectra(self):
        return HitEfficiency.select_version('h').get(source='K40').spectra

    def flashed(self):
        return self.html(self.client.get(self.url(
            'hitefficiency.edit', 'h', object=self.he)))

    def test_import_rename_delete(self):
        # same arguments as post_spectrum in test_app_hiteff.py
        response = self.post('import', file=(SPECTRUM, 's.txt'),
                             name='first', units='keV', binsunit='keV')
        self.assertEqual(response.status_code, 302)
        self.assertIn("Imported spectrum 'first'", self.flashed())
        self.assertEqual(list(self.spectra()), ['first'])
        self.post('rename', name='first', newname=' second ')
        self.assertIn("Renamed spectrum 'first' to 'second'", self.flashed())
        self.post('delete', name='second')
        self.assertIn("Deleted spectrum 'second'", self.flashed())
        self.assertEqual(list(self.spectra()), [])
        self.assertEqual(sorted(j.kind for j in models.Job.objects),
                         ['delete_spectrum', 'import_spectrum',
                          'rename_spectrum'])

    def test_each_failure_is_flashed_as_before(self):
        self.assertIn('Choose a file to import',
                      self.html(self.client.get(self.post(
                          'import', name='x').headers['Location'])))
        self.assertEqual(models.Job.objects.count(), 0)
        self.post('rename', name='nope', newname='x')
        self.assertIn("No spectrum 'nope'", self.flashed())
        self.post('delete', name='nope')
        self.assertIn("nope", self.flashed())
        self.post('import', file=(b'not a spectrum', 'bad.txt'), name='b')
        self.assertEqual(models.Job.objects(kind='import_spectrum').get()
                         .status, 'failed')
        self.assertEqual(uploads_left(self.app), [])

    def test_overwrite_is_needed_to_replace(self):
        self.post('import', file=(SPECTRUM, 's.txt'), name='s',
                  units='keV', binsunit='keV')
        self.post('import', file=(SPECTRUM, 's.txt'), name='s',
                  units='keV', binsunit='keV')
        self.assertIn("Spectrum 's' already exists", self.flashed())
        self.post('import', file=(SPECTRUM, 's.txt'), name='s',
                  units='keV', binsunit='keV', overwrite='on')
        self.assertIn("Imported spectrum 's'", self.flashed())

    def test_read_only(self):
        vc.create_tag('t', 'h')
        response = self.client.post(
            self.url('hitefficiency.delete_spectrum', 't', object=self.he),
            data={'name': 'x'})
        self.assertEqual(response.status_code, 403)
        self.assertEqual(models.Job.objects.count(), 0)


class TestSpectraInTheBackground(ThreadedEditCase):
    def test_waits_for_a_locked_version_and_keeps_the_file(self):
        he = HitEfficiency(source='K40', location='c1',
                           scalars=dict(v1='0.1 dru/mBq')).save()
        vc.create_version('h', 'main')
        token = acquire_lock('h', 'a merge')
        try:
            response = self.client.post(
                self.url('hitefficiency.import_spectrum', 'h', object=he),
                data={'file': (io.BytesIO(SPECTRUM), 's.txt'), 'name': 's',
                      'units': 'keV', 'binsunit': 'keV'},
                content_type='multipart/form-data')
            self.assertEqual(response.status_code, 303)
            self.finish(only_job().id, 1.0)
            self.assertEqual(len(uploads_left(self.app)), 1)
        finally:
            release_lock('h', token)
        self.assertEqual(self.finish(only_job().id).status, 'succeeded')
        self.assertEqual(uploads_left(self.app), [])
        self.assertEqual(list(HitEfficiency.select_version('h').get(
            source='K40').spectra), ['s'])
```
Replace `SPECTRUM` and the `units`/`binsunit` arguments with exactly what `post_spectrum` in `tests/test_app_hiteff.py` sends; the values above only illustrate the shape. Replace the `delete`-of-unknown assertion with the exact text `remove_spectrum` raises (read `models/hiteff.py`).

- [ ] **Step 3: Run, expect failure.**

- [ ] **Step 4: Kinds** (`from pint.errors import PintError`, `import mongoengine as me`, `from ..models.hiteff import HitEfficiency`, `from .spectrum_files import parse_spectrum`):

```python
SPECTRUM_ERRORS = (KeyError, ValueError, me.ValidationError, PintError)


@contextlib.contextmanager
def replying(*errors):
    """ Make `errors` raised inside a reply to the person who asked, as the
    spectra pages always showed them """
    try:
        yield
    except errors as e:
        raise Reported(error_text(e), 400) from e


def _spectrum_target(params):
    """ The hit efficiency with its spectra: the default query leaves them
    out, and saving a document that was loaded without them would not touch
    them, so import, rename and delete must load them (`whole=True` is
    `.all_fields()`) """
    check_writable(params['version'])
    return load_document(HitEfficiency, params['version'], params['objid'],
                         whole=True)


@jobs.job_kind('import_spectrum', label='Importing a spectrum', **EDIT)
@reported
def import_spectrum(params):
    """ `params`: version, objid, path (of the uploaded file, which is
    removed), filename, name ('' for the file's name), units, binsunit
    ('' for none), overwrite """
    check_writable(params['version'])
    name = params['name'].strip() or params['filename'].rsplit('.', 1)[0]
    with consumed_upload(params['path']):
        doc = _spectrum_target(params)
        with replying(*SPECTRUM_ERRORS):
            with open(params['path'], 'rb') as fileobj:
                hist = parse_spectrum(fileobj.read(), params['filename'],
                                      params['units'] or None,
                                      params['binsunit'] or None)
            doc.add_spectrum(name, hist, overwrite=params['overwrite'])
    return summarise([item_ok(name)], messages=[
        [f"Imported spectrum '{name}'", 'success']])


@jobs.job_kind('rename_spectrum', label='Renaming a spectrum', **EDIT)
@reported
def rename_spectrum(params):
    """ `params`: version, objid, name, newname """
    doc = _spectrum_target(params)
    with replying(*SPECTRUM_ERRORS):
        doc.rename_spectrum(params['name'], params['newname'])
    return summarise([item_ok(params['newname'].strip())], messages=[
        [f"Renamed spectrum '{params['name']}' to "
         f"'{params['newname'].strip()}'", 'success']])


@jobs.job_kind('delete_spectrum', label='Deleting a spectrum', **EDIT)
@reported
def delete_spectrum(params):
    """ `params`: version, objid, name """
    doc = _spectrum_target(params)
    with replying(*SPECTRUM_ERRORS):
        doc.remove_spectrum(params['name'])
    return summarise([item_ok(params['name'])], messages=[
        [f"Deleted spectrum '{params['name']}'", 'success']])
```
`check_writable(params['version'])` before the `consumed_upload` block: a locked version raises before the file is touched, which keeps it for the retry.

- [ ] **Step 5: Routes** (`_create_spectra_endpoints`). Remove `done` and `errors`. The three POST routes carry no loading decorator (plan 02 removed `loads`); the request needs no document at all, and each job loads the spectra itself through `_spectrum_target` (Step 4: `load_document(..., whole=True)`, i.e. `.all_fields()`). `flask.g.object`, loaded by the blueprint without `spectra`, is used only for its `original_id` and for the redirect. Keep `spectra_json`:

```python
        def edit_target():
            return flask.url_for('.edit', object=flask.g.object,
                                 _anchor='spectra')

        def submit_spectrum(kind, **params):
            version = flask.g.active_version
            return appjobs.submit_and_redirect(
                kind, {'version': version,
                       'objid': str(flask.g.object.original_id), **params},
                version, edit_target())

        @self.post('/<objid>/spectra/import')
        def import_spectrum():
            appjobs.reject_read_only(flask.g.active_version)
            form = flask.request.form
            upload = flask.request.files.get('file')
            if not upload or not upload.filename:
                flask.flash("Choose a file to import", 'danger')
                return flask.redirect(edit_target())
            path = appjobs.save_upload(upload)
            try:
                return submit_spectrum(
                    'import_spectrum', path=path, filename=upload.filename,
                    name=form.get('name', ''), units=form.get('units', ''),
                    binsunit=form.get('binsunit', ''),
                    overwrite='overwrite' in form)
            except BaseException:
                appjobs.remove_upload(path)
                raise

        @self.post('/<objid>/spectra/rename')
        def rename_spectrum():
            appjobs.reject_read_only(flask.g.active_version)
            form = flask.request.form
            return submit_spectrum('rename_spectrum',
                                   name=form.get('name', ''),
                                   newname=form.get('newname', ''))

        @self.post('/<objid>/spectra/delete')
        def delete_spectrum():
            appjobs.reject_read_only(flask.g.active_version)
            return submit_spectrum(
                'delete_spectrum', name=flask.request.form.get('name', ''))
```
The failure flash is the job's error text, which is the old `done(error=...)` text (`error_text`). Remove the now unused `PintError`/`me` imports from `blueprints.py` if nothing else uses them.

- [ ] **Step 6: Run** `$BGX_PYTEST tests/test_jobs_mutations.py -k Spectra -v` and `$BGX_PYTEST tests/test_app_hiteff.py -v`. Expected: pass, including the existing flash texts.

- [ ] **Step 7: Commit** — `git add -A src tests && git commit -m "Spectrum import, rename and delete are EDIT jobs"`

---

### Task 7: `import_item` (`import_from`)

**Files:** `job_kinds.py`, `blueprints.py`, `tests/test_jobs_mutations.py`.

**Decision.** `EDIT` on the destination, not `WHOLE` (see File Structure). `import_document` takes `hold_locks` on both versions itself.

**Interfaces (Produces):** kind `import_item`, params `cls, version, from_version, objid`; failures are `Reported`: 404 for a bad id or a missing version, 409 with `problems` (the ids of missing references) for `VersionControlError`.

- [ ] **Step 1: Tests** (append). Mirror the fixtures of `tests/test_import_document.py::TestImportPages`; keep its tests as they are and add:

```python
class TestImportItem(MutationCase):
    def setUp(self):
        super().setUp()
        vc.create_version('e', 'main')
        c = Component.select_version('e').get(name='c1')
        c.description = 'newer'
        c.save()

    def import_url(self, version='b', source='e', objid=None):
        return self.url('component.import_from', version,
                        from_version=source,
                        itemid=objid or str(self.c1.original_id))

    def test_import(self):
        response = self.client.post(self.import_url())
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Component.select_version('b').get(name='c1')
                         .description, 'newer')
        self.assertEqual(response.headers['Location'],
                         self.url('component.view', 'b', object=self.c1))
        self.assertIn("Imported c1 from 'e'",
                      self.html(self.client.get(response.headers['Location'])))
        job = only_job()
        self.assertEqual((job.kind, job.scope), ('import_item', 'b'))
        self.assertEqual(job.result['succeeded'], 1)

    def test_unknown_item_and_version_are_404s(self):
        self.assertEqual(self.client.post(
            self.import_url(objid='nonsense')).status_code, 404)
        self.assertEqual(self.client.post(
            self.import_url(source='nope')).status_code, 404)

    def test_read_only(self):
        vc.create_tag('t', 'main')
        self.assertEqual(self.client.post(
            self.import_url('t')).status_code, 403)
        self.assertEqual(models.Job.objects.count(), 0)


class TestImportItemInTheBackground(ThreadedEditCase):
    def test_waits_for_a_locked_version(self):
        vc.create_version('e', 'main')
        c = Component.select_version('e').get(name='c1')
        c.description = 'newer'
        c.save()
        token = acquire_lock('b', 'a merge')
        try:
            response = self.client.post(self.url(
                'component.import_from', 'b', from_version='e',
                itemid=str(self.c1.original_id)))
            self.assertEqual(response.status_code, 303)
        finally:
            release_lock('b', token)
        self.assertEqual(self.finish(only_job().id).status, 'succeeded')
        self.assertEqual(Component.select_version('b').get(name='c1')
                         .description, 'newer')
```
Check the actual route rule for `import_from` (`grep -n "import_from" src/bgexplorer/application/blueprints.py`) and use its real argument names in `self.url`.

- [ ] **Step 2: Run, expect failure** (no `import_item` job).

- [ ] **Step 3: Kind** (imports: `from ..versioning.control import import_document` as `vc.import_document`):

```python
@jobs.job_kind('import_item', label='Importing a document from a version',
               **EDIT)
@reported
def import_item(params):
    """ `params`: cls, version (the destination), from_version, objid.
    Replaces the destination's copy with the copy in `from_version` """
    version, source = params['version'], params['from_version']
    cls = DOCUMENT_CLASSES[params['cls']]
    jobs.progress(0, stage='importing')
    try:
        doc = vc.import_document(cls, params['objid'], source, version)
    except InvalidId as e:
        raise Reported(f"No {cls.__name__} with id {params['objid']}",
                       404) from e
    except KeyError as e:
        raise Reported(f"Version {e} does not exist", 404) from e
    except vc.VersionControlError as e:
        if isinstance(e, vc.MergeError):
            raise
        raise Reported(str(e), 409, problems=e.problems) from e
    name = getattr(doc, 'name', None) or params['objid']
    url = build_url(f'{cls.__name__.lower()}.view',
                    objid=str(doc.original_id), active_version=version)
    return summarise([item_ok(params['objid'], url)],
                     messages=[[f"Imported {name} from '{source}'",
                                'success']], redirect=url)
```

- [ ] **Step 4: Route.** It keeps the `check_writable`-then-job shape, and the missing-references page as it was: the names come from `describe_refs`, which lives in `blueprints.py`, so the route reads the failed job's `problems`:

```python
        def import_from(from_version, itemid):
            """ Replace the active version's copy of an item with the copy
            in `from_version` """
            this = flask.g.active_version
            appjobs.reject_read_only(this)
            job = appjobs.submit_and_wait(
                'import_item',
                {'cls': self.doc_cls.__name__, 'version': this,
                 'from_version': from_version, 'objid': itemid}, this)
            if job.status == 'succeeded':
                appjobs.flash_result(job)
                return flask.redirect(
                    appjobs.safe_next(job.result.get('redirect'))
                    or flask.url_for('.overview'))
            if job.status not in job_models.FINISHED:
                return appjobs.waiting_page(
                    job, flask.url_for('.view', objid=itemid))
            data = job.result or {}
            if job.status == 'failed' and data.get('problems'):
                missing = describe_refs(map(ObjectId, data['problems']),
                                        from_version)
                flask.flash(flask.render_template_string(
                    "{{ message }}{% if names %}:<ul>{% for name in names %}"
                    "<li>{{ name }}</li>{% endfor %}</ul>{% endif %}",
                    message=job.error,
                    names=[missing.get(ObjectId(p), (None, p))[1]
                           for p in data['problems']]), 'danger')
                return flask.redirect(flask.url_for(
                    '.diff', itemid=itemid, other_version=from_version))
            flask.abort(data.get('status', 500) if job.status == 'failed'
                        else 409, appjobs.failure_text(job))
```
(`job_models` is `from ..jobs import models as job_models`, imported at the top of `blueprints.py`; Tasks 7 and 8 both use it.) The existing `<ul>` flash is left as it is: `tests/test_import_document.py` pins it, and see the open question about its escaping.

- [ ] **Step 5: Run** `$BGX_PYTEST tests/test_jobs_mutations.py -k ImportItem tests/test_import_document.py tests/test_lock_leases.py -v` (two invocations if pytest rejects mixed `-k` use). Expected: pass, including the existing 404, 403 and missing-references tests.

- [ ] **Step 6: Commit** — `git add -A src tests && git commit -m "import_from is an EDIT job"`

---

### Task 8: `import_documents` (the document-file import at `POST /import`)

Not in the contract's kind list but it is a request-thread mutation of the same kind (`import_documents(...)` in `import_`), so it belongs here. Plan 05's bulk API can reuse it.

**Files:** `job_kinds.py`, `blueprints.py`, `tests/test_jobs_mutations.py`, and the two existing assertions named below.

**Behaviour change (the only one in this plan).** `flash_import_report` built `<ul>` HTML, which `base.html` shows escaped (`{{ message }}`), so the page showed literal tags. The job's messages are plain text with `; ` separators. `tests/test_app_components.py:452-473` and `tests/test_app_hiteff.py:141` assert only the leading `Imported N documents` and `Dropped references` text and keep passing.

- [ ] **Step 1: Tests** (append). Use the multipart helper that the existing import tests in `tests/test_app_components.py` (~line 440) use to build the file:

```python
class TestImportFile(MutationCase):
    def upload(self, data, name='docs.json', version='b'):
        return self.client.post(
            self.url('component.import_', version),
            data={'file': (io.BytesIO(data), name)},
            content_type='multipart/form-data')

    def test_report_is_flashed_and_the_documents_are_listed_per_item(self):
        payload = ...  # build as the existing test at test_app_components.py:~440 does
        response = self.upload(payload)
        self.assertEqual(response.status_code, 302)
        job = only_job()
        self.assertEqual(job.kind, 'import_documents')
        self.assertEqual(job.result['failed'], 0)
        self.assertIn('Imported 1 documents', self.html(self.client.get(
            response.headers['Location'])))
        self.assertEqual(uploads_left(self.app), [])

    def test_an_unreadable_file_is_the_400_page_it_always_was(self):
        response = self.upload(b'not json')
        self.assertEqual(response.status_code, 400)
        self.assertIn("Can't read docs.json", self.html(response))
        self.assertEqual(uploads_left(self.app), [])

    def test_a_document_that_cannot_be_imported_is_reported_per_item(self):
        payload = ...  # a document the importer rejects, as test_import_document.py builds one
        job = only_job() if self.upload(payload) else None
        self.assertEqual(job.result['failed'], 1)
        self.assertFalse(job.result['results'][0]['ok'])

    def test_no_file(self):
        response = self.client.post(self.url('component.import_', 'b'),
                                    data={})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(models.Job.objects.count(), 0)

    def test_read_only(self):
        vc.create_tag('t', 'main')
        self.assertEqual(self.upload(b'[]', version='t').status_code, 403)
        self.assertEqual(models.Job.objects.count(), 0)
```
Fill the two `...` payloads from the existing tests at `tests/test_app_components.py:~440-475` (a document dict that imports, and one that drops a reference) before running: they are copies of fixtures that already exist there.

- [ ] **Step 2: Run, expect failure.**

- [ ] **Step 3: Kind and message builder** (`from ..models.importexport import iter_json_documents, import_documents as import_docs`):

```python
def import_report_messages(report) -> list:
    """ Flash messages for an `ImportReport`, in plain text """
    messages = []
    if report.created:
        messages.append([f"Imported {len(report.created)} documents",
                         'success'])
    if report.dropped_refs:
        messages.append(["Dropped references to documents not in this "
                         "version: " + '; '.join(f"{label}: {ref}"
                                                for label, ref in
                                                report.dropped_refs),
                         'warning'])
    if report.errors:
        messages.append(["Not imported: " + '; '.join(
            f"{label}: {error}" for label, error in report.errors),
            'danger'])
    if not (report.created or report.errors):
        messages.append(["Nothing to import", 'warning'])
    return messages


@jobs.job_kind('import_documents', label='Importing documents from a file',
               **EDIT)
@reported
def import_documents_file(params):
    """ `params`: cls, version, path (of the uploaded file, which is
    removed), filename """
    version = params['version']
    cls = DOCUMENT_CLASSES[params['cls']]
    check_writable(version)
    with consumed_upload(params['path']):
        try:
            with open(params['path'], 'rb') as fileobj:
                docs = list(iter_json_documents(fileobj, params['filename']))
        except (ValueError, OSError) as e:
            raise Reported(f"Can't read {params['filename']}: {e}",
                           400) from e
        jobs.progress(0, len(docs), stage='importing')
        report = import_docs(cls, docs, version)
    results = [item_ok(doc.original_id,
                       build_url(f'{cls.__name__.lower()}.view',
                                 objid=str(doc.original_id),
                                 active_version=version))
               for doc in report.created]
    results += [item_failed(label, error) for label, error in report.errors]
    return summarise(results, messages=import_report_messages(report),
                     redirect=build_url(f'{cls.__name__.lower()}.overview',
                                        active_version=version))
```

- [ ] **Step 4: Route.** Remove `flash_import_report` from `blueprints.py`, and the imports of `iter_json_documents` and `import_documents` there if nothing else uses them:

```python
        @self.route('/import', methods=['GET', 'POST'])
        def import_():
            appjobs.reject_read_only(flask.g.active_version)
            if flask.request.method == 'POST':
                upload = flask.request.files.get('file')
                if not upload or not upload.filename:
                    flask.flash("Choose a file to import", 'danger')
                    return flask.render_template('import.html'), 400
                version = flask.g.active_version
                path = appjobs.save_upload(upload)
                try:
                    job = appjobs.submit_and_wait(
                        'import_documents',
                        {'cls': self.doc_cls.__name__, 'version': version,
                         'path': path, 'filename': upload.filename},
                        version)
                except BaseException:
                    appjobs.remove_upload(path)
                    raise
                target = flask.url_for('.overview')
                if job.status == 'succeeded':
                    appjobs.flash_result(job)
                    return flask.redirect(target)
                if job.status not in job_models.FINISHED:
                    return appjobs.waiting_page(job, target)
                flask.flash(appjobs.failure_text(job), 'danger')
                if job.status == 'failed' and (job.result or {}
                                               ).get('status') == 400:
                    return flask.render_template('import.html'), 400
                return flask.redirect(target)
            return flask.render_template('import.html')
```

- [ ] **Step 5: Run** `$BGX_PYTEST tests/test_jobs_mutations.py -k ImportFile -v`, then `$BGX_PYTEST tests/test_app_components.py -k import -v` and `$BGX_PYTEST tests/test_app_hiteff.py -k import -v`. Expected: pass.

- [ ] **Step 6: Commit** — `git add -A src tests && git commit -m "Importing documents from a file is an EDIT job; its report is plain text"`

---

### Task 9: `import_assays` (the radiopurity import)

Also a request-thread mutation (`assay.save()` in `application/radiopurity.py`), and it makes a network request that is better off in a job. Only the import `POST` becomes a job. The search page (`GET /radiopurity`, `search()`) stays synchronous and is not touched: it only reads, so it needs no job and no lock. The import job repeats the search, so it holds up other edits of that version for the length of the HTTP search; that is accepted (the user's decision), because making version edits wait is less disruptive than tying up a web worker for the same time.

**Files:** `job_kinds.py`, `radiopurity.py`, `tests/test_jobs_mutations.py`.

- [ ] **Step 1: Tests.** Reuse the stub of the radiopurity search from `tests/test_app_radiopurity.py` (it builds the records and patches `rp.search`; copy that setup into this class). The existing test there asserts `Imported 2 assays`, which must keep passing.

```python
class TestImportAssays(MutationCase):
    # set up the stubbed rp.search exactly as tests/test_app_radiopurity.py does
    def post(self, selected, version='b'):
        return self.client.post(self.url('radiopurity.import_selected',
                                         version),
                                data={'q': 'copper', 'id': selected})

    def test_each_selected_record_is_a_result(self):
        response = self.post(['r1', 'missing', 'r2'])
        self.assertEqual(response.status_code, 302)
        job = only_job()
        self.assertEqual(job.kind, 'import_assays')
        self.assertEqual([r['ok'] for r in job.result['results']],
                         [True, False, True])
        text = self.html(self.client.get(response.headers['Location']))
        self.assertIn('Imported 2 assays', text)
        self.assertIn('Could not import missing: no longer in the search '
                      'results', text)

    def test_a_search_failure_is_flashed_and_goes_back(self):
        # make the stubbed search raise rp.RadiopurityError('down')
        response = self.post(['r1'])
        self.assertEqual(only_job().status, 'failed')
        self.assertIn('down', self.html(self.client.get(
            response.headers['Location'])))

    def test_nothing_selected_makes_no_job(self):
        self.post([])
        self.assertEqual(models.Job.objects.count(), 0)

    def test_the_search_page_stays_synchronous(self):
        """ GET reads only: it renders the results at once, makes no job
        and saves nothing (the same assertions as the existing search test
        in tests/test_app_radiopurity.py) """
        response = self.client.get(self.url('radiopurity.search', 'b',
                                            q='copper'))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(models.Job.objects.count(), 0)
        self.assertEqual(Assay.select_version('b').count(), 0)

    def test_read_only(self):
        vc.create_tag('t', 'main')
        self.assertEqual(self.post(['r1'], 't').status_code, 403)
        self.assertEqual(models.Job.objects.count(), 0)
```
Add a threaded test as in Task 5: with `acquire_lock('d', ...)` the POST returns 303 and the assays exist after `release_lock` and `self.finish(...)`. (`Assay` is `bgexplorer.models.assay.Assay`; add the import to this test module if it is not there.)

- [ ] **Step 2: Run, expect failure.**

- [ ] **Step 3: Kind** (`from ..models import radiopurity as rp`):

```python
@jobs.job_kind('import_assays', label='Importing assays from radiopurity.org',
               **EDIT)
@reported
def import_assays(params):
    """ `params`: version, term, synonyms, selected (record ids). The search
    is made again here rather than trusting values sent by the client """
    version = params['version']
    check_writable(version)
    jobs.progress(0, stage='searching')
    try:
        records, _ = rp.search(params['term'], params['synonyms'])
    except rp.RadiopurityError as e:
        raise Reported(str(e), 502) from e
    byid = {r.id: r for r in records}
    names = []

    def one(recid):
        record = byid.get(recid)
        if record is None:
            raise LookupError("no longer in the search results")
        assay = record.to_assay(version)
        assay.save()
        names.append(assay.name)
        return build_url('emissionspec.view', objid=str(assay.original_id),
                         active_version=version)
    results = run_items(version, params['selected'], one, 'importing')
    messages = report_messages('import', 'Imported', results, 'assay')
    if names and messages and messages[0][1] == 'success':
        messages[0][0] += ': ' + ', '.join(names)
    return summarise(results, messages=messages,
                     redirect=build_url('emissionspec.overview',
                                        active_version=version)
                     if names else None)
```
`redirect=None` is ignored by `submit_and_redirect` (it falls back to its target).

- [ ] **Step 4: Route** (`radiopurity.py`; `from . import jobs as appjobs`; drop `check_writable`, `Assay` and `ValidationError` imports if unused):

```python
    @bp.post('/radiopurity')
    def import_selected():
        appjobs.reject_read_only(flask.g.active_version)
        term, synonyms = get_query()
        selected = flask.request.form.getlist('id')
        back = flask.url_for('.search', q=term,
                             include_synonyms=synonyms or None)
        if not selected:
            flask.flash("Nothing selected to import", 'warning')
            return flask.redirect(back)
        return appjobs.submit_and_redirect(
            'import_assays',
            {'version': flask.g.active_version, 'term': term,
             'synonyms': synonyms, 'selected': selected},
            flask.g.active_version, back)
```

- [ ] **Step 5: Run** the new tests and `$BGX_PYTEST tests/test_app_radiopurity.py -v`. Expected: pass.

- [ ] **Step 6: Commit** — `git add -A src tests && git commit -m "The radiopurity import is an EDIT job"`

---

### Task 10: `reject_read_only` everywhere, and the guard test

**Files:** `blueprints.py`, `versions.py`, `radiopurity.py` (already done there), `tests/test_jobs_edits.py`, new `tests/test_no_request_mutations.py`.

- [ ] **Step 1: Tests for the lock path of the routes that were already jobs.** Add to `ThreadedEditCase`-based `TestEditsInTheBackground` in `tests/test_jobs_edits.py`:

```python
    def test_an_edit_waits_for_a_lock_held_by_another_operation(self):
        """ `hold_locks` lets this thread through; a merge in another
        process does not, and the edit must queue, not get a 403 """
        from bgexplorer.versioning.locks import acquire_lock, release_lock
        url = self.url('component.edit', 'b', object=self.c1)
        token = acquire_lock('b', 'a merge')
        try:
            response = self.client.post(url, data={'description': 'later'})
            self.assertEqual(response.status_code, 303)
            self.assertEqual(self.client.get(url).status_code, 200)
        finally:
            release_lock('b', token)
        self.assertEqual(self.finish(only_job().id).status, 'succeeded')

    def test_delete_clone_and_settings_wait_too(self):
        from bgexplorer.versioning.locks import acquire_lock, release_lock
        token = acquire_lock('b', 'a merge')
        try:
            for url in (self.url('component.delete', 'b', object=self.c1),
                        self.url('component.clone', 'b', object=self.c1),
                        self.url('edit_settings', 'b')):
                response = self.client.post(url, data={'description': 'x'})
                self.assertEqual(response.status_code, 303, url)
        finally:
            release_lock('b', token)
        for job in models.Job.objects:
            self.assertEqual(self.finish(job.id).status, 'succeeded')

    def test_a_tag_is_still_a_403_that_says_why(self):
        """ Read-only is a permission, not a wait: tags are refused at once,
        in the page and in JSON, and the text says so """
        vc.create_tag('t', 'b')
        url = self.url('component.edit', 't', object=self.c1)
        for headers in ({}, {'Accept': 'application/json'}):
            response = self.client.post(url, data={'description': 'x'},
                                        headers=headers)
            self.assertEqual(response.status_code, 403)
            self.assertIn(b'permission', response.data)
        self.assertEqual(models.Job.objects.count(), 0)
```

Run: `$BGX_PYTEST tests/test_jobs_edits.py -k "lock or tag" -v`; the lock tests fail (403 instead of 303), the tag test fails on the missing "permission" text.

- [ ] **Step 2: Replace the calls.** `grep -n "check_writable(" src/bgexplorer/application/*.py` lists the remaining request-side uses (the 14 in `blueprints.py` that Tasks 2-9 did not already replace, `versions.py:174`). Replace each `check_writable(flask.g.active_version)` / `check_writable(tag)` by `appjobs.reject_read_only(...)` (in `versions.py` import `reject_read_only` from `.jobs`), and remove the `check_writable` import where it is no longer used. Do not touch `job_kinds.py`: inside a job `check_writable` is right, because `VersionLockedError` there means "retry". The API's `check_editable` (`api.py`) already tests only `record.editable`, so the API did not have this problem; check that no other API endpoint calls `check_writable` in the request (`grep -n "check_writable" src/bgexplorer/application/api.py src/bgexplorer/application/*_api.py`).

- [ ] **Step 3: Guard test** — `tests/test_no_request_mutations.py`. Routes may read; any call that changes a document belongs in a job kind:

```python
""" Nothing in a request handler changes a document: that is done by a job
kind, which the version lock and the job queue then serialise """
import ast
import pathlib
import unittest

FORBIDDEN = {'save', 'delete', 'clone', 'modify', 'add_spectrum',
             'rename_spectrum', 'remove_spectrum', 'make_specific',
             'import_document', 'import_documents', 'check_writable'}
ROOT = pathlib.Path(__file__).resolve().parent.parent / 'src' / 'bgexplorer'
FILES = ['application/blueprints.py', 'application/radiopurity.py',
         'application/versions.py']


class TestNoRequestMutations(unittest.TestCase):
    def test_request_handlers_only_submit_jobs(self):
        found = []
        for name in FILES:
            tree = ast.parse((ROOT / name).read_text())
            for node in ast.walk(tree):
                if isinstance(node, ast.Call):
                    func = node.func
                    called = (func.attr if isinstance(func, ast.Attribute)
                              else getattr(func, 'id', None))
                    if called in FORBIDDEN:
                        found.append(f"{name}:{node.lineno} {called}()")
        self.assertEqual(found, [], "mutations in the request thread: "
                         + ", ".join(found))


if __name__ == '__main__':
    unittest.main()
```
Run it. If it lists a call, read the line: if it is a mutation Tasks 2-9 missed, convert it with the same pattern (and say so in the commit); if it is a read that happens to share a name (for example a `.delete` on a plain dict or `.save` of a non-document), narrow the test by naming that exact `file:function` in a small `ALLOWED` set with a one-line reason.

- [ ] **Step 4: Run the touched test modules once, one at a time:**
`$BGX_PYTEST tests/test_job_items.py tests/test_jobs_bulk.py tests/test_jobs_mutations.py tests/test_no_request_mutations.py -v`, then `tests/test_jobs_edits.py`, `tests/test_jobs_app.py`, `tests/test_app_components.py`, `tests/test_app_emissionspec.py`, `tests/test_app_hiteff.py`, `tests/test_app_radiopurity.py`, `tests/test_import_document.py`, `tests/test_lock_leases.py`, `tests/test_app.py` (each its own command). Expected: all pass. Then run the full suite once (about 14 minutes) and drop the scratch database.

- [ ] **Step 5: Commit** — `git add -A src tests && git commit -m "Locked versions queue edits instead of answering 403; guard test for request-thread mutations"`

---

## Self-Review

- **Coverage of the brief:** `bulk/delete|clone` (T2), `sourceterms/bulk/*` (T3), `attachments/add|delete` (T4), `makespecific` (T5), `spectra/import|rename|delete` (T6), `import_from` (T7, EDIT, with the reason), plus two found by the guard grep: `/import` (T8) and the radiopurity import `POST` (T9; its search `GET` stays synchronous). Contract kind names are used as given; `import_documents` and `import_assays` are additions.
- **Per kind, tests for:** success, a failing item with the rest done and the failure reported (bulk kinds and `import_documents`/`import_assays` per item; single-item kinds as a failed job with the error flashed), locked version (every kind has a background test using `acquire_lock`; the bulk ones also check the retry rule), read-only (every kind: 403 and no job), and serial execution (two bulk deletes, and a delete with a clone, in T2).
- **Success path identical in eager mode:** redirects and flash texts of attachments, make-specific, spectra, import-from are unchanged and pinned by the existing tests that stay in the plan's test runs. New flashes appear only where the old page said nothing and hid failures (bulk) or showed escaped tags (T8, T9).
- **No placeholders:** the only unfilled spots are the two payload fixtures in T8, the stub setup in T9 and the spectrum file in T6, each marked with the exact existing test to copy from (they are data fixtures that already exist in the repo and are not worth duplicating here).
- **Type consistency:** `run_items(version, ids, action, stage)`, `summarise(results, **extra)`, `report_messages(verb, past, results, noun)`, `item_ok/item_failed`, `consumed_upload(path)`, `reject_read_only(version)`, `submit_for_json(kind, params, scope)` are defined in T1/T2 and used with those signatures in T3-T10. Seams for tests: `_delete_one`, `_clone_one` are module-level in `job_kinds`.
- **Layering:** `job_kinds.py` gains no import of `blueprints` (`parse_spectrum` is moved out, `DOCUMENT_CLASSES` and `load_document` come from `documents.py` of plan 03; there is no `loads`, `deferred_fields` or `DEFERRED_FIELDS` left to import or mention after plan 02, and every kind that needs spectra or attachment data loads with `whole=True` / `.all_fields()`); `blueprints.py` imports `job_kinds` for `Reported` and `shared_spec`.

## Open questions (for the user)

1. **Extra kinds.** `import_documents` (`/import`) and `import_assays` (radiopurity) are not in the contract's list. They are request-thread mutations, so they are included. The radiopurity question is settled: `GET /radiopurity` (search) stays synchronous and only the import `POST` is an `EDIT` job; because the job repeats the HTTP search, it holds up other edits of that version for that time, which was accepted as less disruptive than tying up a web worker.
2. **Flash escaping.** `base.html` prints `{{ message }}` escaped, so the existing flashes built with `<ul><li>` (import report, radiopurity, `import_from` missing references) show literal tags. T8 and T9 emit plain text; T7 leaves the `import_from` flash as it is because `tests/test_import_document.py` pins it. Fixing the display (an `|safe` on a message list, or a structured `messages` entry) is separate work.
3. **`reject_read_only` on existing routes (T10)** changes locked-version behaviour from 403 to "queue and wait" for edit, delete, clone, settings and import. That is what the `EDIT` kinds were declared for. Decided in review: keep it, provided that the refusal for tags and other read-only versions stays a clear 403 that says it is a permissions matter (the message and its test are in T1).
