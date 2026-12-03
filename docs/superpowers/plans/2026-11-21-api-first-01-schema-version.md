# Schema Version, Explicit Migrations and Index Sync Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The database records which schema version wrote it. Every server start brings the *indexes* up to what the models declare, but never touches data: a data migration runs only when an operator runs `bgexplorer-schema upgrade`, and a server refuses to start on a database that is older (a migration is pending) or newer (written by a newer bgexplorer) than its code, saying what to do and changing nothing.

**Architecture:** One new module, `bgexplorer/models/schema.py`, holds `SCHEMA_VERSION`, `BASELINE_VERSION`, a `@migration(from_version)` registry, `ensure_schema()` (indexes only, run by every worker), `upgrade_schema()` (migrations, then `ensure_schema()`; only the CLI calls it) and `check_schema()` (dry run). The version lives in a one-document collection `version_info` (`_id: 'schema'`); a compare-and-swap lock on that document makes sure only one process migrates, and a second `upgrade` fails at once with a message rather than waiting. Indexes are discovered from the models' mongoengine `meta` (every `Document` subclass defined in `bgexplorer.*`, grouped by collection), created if missing, and dropped if no model declares them. `ensure_schema` runs in `create_app`; `bgexplorer-schema status|upgrade` and a button on the maintenance page are the other entry points.

**Tech Stack:** Python 3.13, mongoengine 0.29.3, pymongo 4.18.3, MongoDB 9.0.4, Flask, click, `unittest`.

**Spec:** `docs/superpowers/notes/2026-11-19-prebeta-review.md` section 3 item 2 and section 6 step 2; the 2026-11-21 decisions in `docs/superpowers/plans/2026-11-21-api-first-00-overview.md` (contract table row "bgexplorer/models/schema.py"); the user's decision D2 (migration is always explicit unless only indexes change) and D6 (plans run in order 1-6; plan 02 owns `SCHEMA_VERSION` 1 -> 2). Executors read both documents.

## Global Constraints

- Run tests with `PYTHONPATH=src BGEXPLORER_TEST_MONGODB_URI=mongodb://127.0.0.1:27017/<db> /home/agent/workspace/.venv/bin/python -m pytest <path> -v` from the repository root of the worktree. The server at 127.0.0.1:27017 is the user's to use. Never run two pytest sessions at once; they share the database named in the URI and drop it. The full suite takes about 14 minutes; run it once at the end of a plan, not per task.
- Tests are `unittest.TestCase` classes using `tests/dbutil.py` and `reset_database()` from `tests/test_app.py`, with the app fixture of `tests/test_api_versions.py`: `create_app(config={'MONGODB_URI': TEST_MONGODB_URI, 'TESTING': True, 'LOGIN_DISABLED': True, 'WTF_CSRF_ENABLED': False})`.
- Existing tests are the regression oracle; change one only where the plan says the behaviour it pins is replaced.
- Layering: `models` and `versioning` import nothing from `application`; `application/job_kinds.py` imports nothing from `blueprints` after plan 3.
- No storage ids (`_id`, collection names, payload ids) in any API request or response. `original_id` is the public identity, as a string.
- Job `params` and `result` are JSON-serialisable only. Uploaded files are passed by path, as `import_version` does.
- Work on a feature branch off `develop`, commit after each task, never push.
- Python 3.13, line length as the surrounding file, no new dependencies.
- **Data is never migrated at server start.** Nothing in `create_app`, the maintenance page or any request path may call `upgrade_schema` or run a migration.

In this plan the test database is `bgx_plan01_tests`, so every test command is

`env PYTHONPATH=src BGEXPLORER_TEST_MONGODB_URI=mongodb://127.0.0.1:27017/bgx_plan01_tests /home/agent/workspace/.venv/bin/python -m pytest <path> -v`

and is written out in full in each step. Each test starts from an empty database and builds the declared indexes (about 40), so expect one to three seconds per test.

## Review Focus

These follow from the spec ("every deployment already differs", "refuse a newer database", "migration is always explicit") but a first implementation would not exercise them. Each line names the test that pins it.

1. **The server never migrates, and a refusal changes nothing.** On a database that needs a migration, `ensure_schema` raises `MigrationPendingError` naming `bgexplorer-schema upgrade`; it runs no migration, creates no collection, drops and creates no index, and does not even stamp a version on an unversioned database (so `upgrade` later finds the database exactly as it was). Pinned by `TestPendingMigration` (Task 3: `test_database_with_a_recorded_version_is_refused`, `test_database_with_no_version_is_refused_and_not_stamped`) and `TestSchemaAtStart.test_refuses_to_start_while_a_migration_is_pending` (Task 6).
2. **A database written by a newer bgexplorer is refused before anything changes**: no collection created, no index dropped, no version rewritten, and a message saying which version it is at and what to do. Pinned by `TestNewerDatabase.test_is_refused_and_not_changed` (Task 3), `TestCheckSchema.test_newer_database_is_refused` (Task 4), `TestSchemaCli.test_newer_database_is_an_error_not_a_traceback` (Task 5) and `TestSchemaAtStart.test_refuses_to_start_on_a_newer_database` (Task 6).
3. **A database with no recorded version**: with no data of the models' it is new and is marked current; with data it is taken to be at `BASELINE_VERSION`, indexes are synced, and a later migration starts from the baseline. Pinned by `TestSchemaVersion.test_new_database_is_marked_current`, `test_database_with_data_and_no_version_is_taken_as_the_baseline` (Task 3), `TestMigrations.test_database_with_no_version_migrates_from_the_baseline` and `test_new_database_runs_no_migration` (Task 4).
4. **Several workers starting at once** (gunicorn workers, containers) on a database that needs only index work: nobody fails and the version is stamped once. Pinned by `TestSchemaVersion.test_servers_starting_together_on_an_old_database` (Task 3). **Two operators running `upgrade` at once**: one migrates, the other stops at once with "Another process has been migrating the database since ...", no waiting. Pinned by `TestMigrations.test_concurrent_upgrades_migrate_once` and `test_refuses_while_another_process_migrates` (Task 4).
5. **An index that cannot be built** (e.g. a unique index over data that already has duplicates) stops with a `SchemaError` naming the collection, and is tried again at the next start rather than being recorded as done. Pinned by `TestEnsureSchema.test_index_that_cannot_be_built_is_reported_and_retried` (Task 2).
6. **Things the models don't own are left alone**: `_id_`, collections no model uses, and indexes an administrator added by hand when `SCHEMA_DROP_STALE_INDEXES` is false (config or `FLASK_SCHEMA_DROP_STALE_INDEXES=false`). Pinned by `test_assembly_index_is_kept_and_id_index_and_foreign_collections_untouched` and `test_stale_indexes_can_be_kept` (Task 2), `test_stale_indexes_are_kept_if_configured` and `test_environment_can_keep_stale_indexes` (Task 6).
7. **A migration that raises, or a process that dies while migrating**, must not block every later `upgrade` forever: a failed migration releases the lock and the version stays where it was; a lock left by a dead process expires after `LOCK_TIMEOUT` seconds. Pinned by `TestMigrations.test_failed_migration_keeps_version_and_releases_lock` and `test_takes_over_an_expired_lock` (Task 4).

---

## Decisions and findings

**Measured on a copy of the real database.** `bexplorer3_testing_cdms` was copied to a scratch database `bgx_plan01` (source_term 47,631 documents, hit_efficiency 4,202, component 816, emission_spec 126; the copy has only the `_id` indexes), the three known stale indexes were created, and `version_info` was absent. With the finished code (Tasks 1-4), on the development machine with nothing else running:

| What | Result |
|---|---|
| Stale indexes found (all in `source_term`) | `assemblyPath_1`, `source.id_1`, `placement_ids_1` |
| `check_schema()` (dry run) | 0.012 s |
| First `ensure_schema()`: stamp the baseline, create all 42 declared indexes, drop the 3 stale ones | 2.323 s |
| Second `ensure_schema()`: nothing to do | 0.010 s |
| `upgrade_schema()` on a current database | 0.010 s |
| `check_schema()` afterwards | 0.007 s |
| Rebuilding all 42 declared indexes from nothing, on the copy | 2.364 s |
| `create_app` on an empty database | 1.667 s (measured before the migrate/refuse design; the index work it does is unchanged; Task 8 repeats the five lines above, not this one) |

An earlier measurement, on a busier machine and with 41 indexes, gave 7.454 s for the rebuild, so the build time varies with load. So the check done at every start costs about 10 ms on a current database; the one-off cost is dropping three indexes (a database that already has its indexes pays nothing else); and a deployment that lost its indexes would wait a few seconds for them to be rebuilt.

**The review note is wrong about one stale index.** It lists `component._cls_1_children.component_1` as stale. It isn't: `Assembly` (a subclass of `Component`, stored in the same `component` collection, `component.py:301`) declares `'indexes': ['children.component']`, which mongoengine builds as `_cls_1_children.component_1`. `Component` itself doesn't declare it, so only a sync that looks at every class of the collection sees that a model declares it. The sync therefore plans indexes per collection from the union of all owned classes' declarations and keeps it (`test_assembly_index_is_kept_and_id_index_and_foreign_collections_untouched`). Task 8 corrects the note.

**`source__id` has no index and doesn't need one.** The note asks to verify the `source__id` query at `sourceterm.py:261`. That branch of `find_sourceterms` is taken only when the argument is an `EmissionSource`; every caller (`blueprints.py:284` and `:681`, `signals.py:184`, `budget/terms.py:170`) passes a versioned document (the one being viewed, deleted or budgeted: a `Component`, `EmissionSpec` or `HitEfficiency`), never an `EmissionSource`, which is embedded in an `EmissionSpec` and has no page of its own. No other query uses `source__id` or `source.id`. The branch is dead, `source.id_1` is a leftover of an older design, and it is dropped. No index is added. (Removing the dead branch is a separate cleanup and not in this plan.)

**What may change at server start, and what may not (decision D2).** Index changes are safe to make by every worker at start, whoever gets there first: creating an index changes no data, dropping an unused one changes none, and both can be repeated. Everything else (a changed field, a backfill, a re-encoded value) can destroy data, can't be undone and must not race with running servers, so it is run by a person: back up, stop the servers, `bgexplorer-schema upgrade`, start the servers. That is what `SCHEMA_VERSION` means: it is raised *only* for a change that needs a data migration, never for an index change.

**Where it runs.**
- `create_app` calls `ensure_schema(drop_stale_indexes=config['SCHEMA_DROP_STALE_INDEXES'])` right after `mongoengine.connect`, before anything reads the database (Task 6). Starting on a newer database raises `SchemaTooNewError`, and starting on one that needs a migration raises `MigrationPendingError`, out of `create_app`, so gunicorn exits with the message (which says what to run). Both leave the database untouched.
- `bgexplorer-schema status` (dry run) and `bgexplorer-schema upgrade [--keep-stale-indexes]` (Task 5): `upgrade` is the **only** caller of `upgrade_schema`, the only code that migrates data (`TestOnlyTheCommandMigrates` fails if any other module in the package refers to `upgrade_schema` or `_migrate`).
- The other command-line tools (`bgexplorer-users`, `-versions`, `-jobs`) do not call `create_app`, so they call `require_current_schema()` after connecting (Task 5): the same refusals, no changes. `bgexplorer-versions import` in particular writes documents. The job workers (`application/jobs.py`) start through `create_app`, so they are covered by Task 6.
- A server that is already running is checked only when it starts. If the database is restored from an older backup or migrated while a server is up, that server is not stopped (a per-request check would cost a read per request); the release procedure stops the servers first, and the maintenance page shows the state.
- The maintenance page shows `check_schema()` and has an **Update the indexes** button that calls `ensure_schema()` (Task 7), which matters when `SCHEMA_DROP_STALE_INDEXES` is false and the start no longer drops indexes. If a migration is pending the page shows that instead of a button; it can only be reached then if the database changed after the server started (a restore from an older backup, say), because a server doesn't start on such a database.

**The unversioned database (decision D2).** A database with no `version_info` document is told apart by whether it holds any document of a collection the models own:
- no data: it is *new*; `ensure_schema` stamps it with `SCHEMA_VERSION`, and no migration will ever run on it;
- data: it was written before versions were recorded. It is taken to be at `BASELINE_VERSION` (1), the data layout of the last release before this plan, and documented as such. At this plan `BASELINE_VERSION == SCHEMA_VERSION`, so a start stamps it and syncs indexes. Once a later plan raises `SCHEMA_VERSION`, the same database is refused until `upgrade` has migrated it from 1. There is deliberately no migration "0 -> 1": the baseline layout is the current layout, there is nothing to migrate, and an empty step would only invent a version no database was ever written at.
- The stamp is written only after the checks pass, so a refused start leaves an unversioned database unversioned.
- Two processes stamping at once are resolved by the unique `_id` (`DuplicateKeyError` is ignored). `_read_state` reads the version before and after looking at the data, so a process that sees data written by another's first index sync does not mistake the database for an old one.

**Lock design (only `upgrade` takes it).** `_migrate` takes a lock stored on the version document with one compare-and-swap `update_one` on `{'_id': 'schema', 'version': v, '$or': [{'lock': None}, {'lock.at': {'$lt': expired}}]}`. If it wins it runs the migration `v -> v+1`, writes the new version and clears the lock in one update, and repeats until `SCHEMA_VERSION`. If it loses because another process holds a live lock it **raises at once** ("Another process has been migrating the database since <time> UTC. If it died, its lock expires 3600 s after that.") rather than polling: the operator stopped the servers and can see the other `upgrade`, and a polling wait would only hide a stuck one. If the lock was released or the version moved between the attempt and the re-read, it looks again. A lock older than `LOCK_TIMEOUT` (3600 s) is taken over, so migrations must be safe to run again. A migration that raises releases the lock and surfaces as `SchemaError("The migration from schema version N failed: ... The database is still at version N.")`; the version is not advanced, and `upgrade` can be run again once the cause is fixed. `ensure_schema` does not take the lock; it only reads it, to say "a migration is in progress" instead of "run upgrade" when it refuses.

**Index sync design.**
- Indexes are read with pymongo's `index_information()`, not mongoengine's `list_indexes()`, because the latter creates the indexes it expects as a side effect.
- Declared indexes are compared by key, `unique`, `sparse` and `expireAfterSeconds`; a different key means a different index, and an existing index with different options is replaced.
- Every owned class has its own `ensure_indexes()` called, because mongoengine only creates the indexes of the class it is called on (`Assembly` is a subclass of `Component` in the same collection).
- New indexes are created *before* stale or replaced ones are dropped, so a collection is never without an index it needs while the server runs. `_id_` is never listed, and a collection is only touched if some owned model uses it.
- `IndexNotFound` (code 27) when dropping is ignored (another process got there first).
- A failure to build an index raises `SchemaError("Can't create the indexes of collection '<name>': ...")` and the version is not affected, so the next start tries again.
- `SCHEMA_DROP_STALE_INDEXES = False` only affects what happens at start. `bgexplorer-schema upgrade` drops unless given `--keep-stale-indexes`, and the maintenance button always drops.

## How a later plan adds a migration

Order of the plans is strictly 1, 2, 3, 4, 5, 6 (decision D6). **This plan stays at `SCHEMA_VERSION = 1` with an empty migration registry**; its tests exercise the registry with test-only migrations (`with_migrations`), which patch `schema._migrations` and `schema.SCHEMA_VERSION` and so never leak. Plan 02 owns the first real one, 1 -> 2 (the `spectra_digest` backfill); a later plan that needs another continues from there. To add one, in `src/bgexplorer/models/schema.py`:

1. Change `SCHEMA_VERSION = 1` to `SCHEMA_VERSION = 2` (one more than the current value).
2. Add, below `_check_registry`'s section header ("migrations"), a function that takes the pymongo database and moves data from version 1 to 2:

```python
@migration(1)
def _example(db) -> None:
    # illustrative only: move a field in every document of a collection
    db['source_term'].update_many({'old_name': {'$exists': True}},
                                  {'$rename': {'old_name': 'new_name'}})
```

3. Add a test that builds a database at version 1 holding documents in the old layout (`self.at_version(1)` and `insert_one`), calls `upgrade_schema()`, and checks the documents, the recorded version, and that a second call changes nothing.

Because `ensure_schema`, `check_schema` and `upgrade_schema` all call `_check_registry()` first, forgetting step 2 raises `SchemaError` ("No migration from schema version(s) [1]") in every test that starts the application. A migration must be safe to run again, because a process that dies after the work but before the version is recorded runs it a second time, and `upgrade` takes the lock over an hour later. After step 1, every deployment's servers refuse to start until `bgexplorer-schema upgrade` has run; that is the intended release procedure (stop, back up, upgrade, start) and the release notes of that plan must say so. Do not raise `SCHEMA_VERSION` for an index-only change.

---

## File Structure

| File | Responsibility |
|---|---|
| `src/bgexplorer/models/schema.py` (create) | everything of this plan: `SCHEMA_VERSION`, `BASELINE_VERSION`, `owned_classes`, `declared_indexes`, `SchemaError`, `SchemaTooNewError`, `MigrationPendingError`, `SchemaReport`, `migration`, `ensure_schema`, `upgrade_schema`, `check_schema` |
| `tests/test_schema.py` (create) | unit tests of the module, on the real MongoDB (35 tests) |
| `tests/test_schema_startup.py` (create) | `create_app` syncs the indexes, or refuses; and a static test that only the command can migrate (8 tests) |
| `tests/test_cli.py` (modify) | `TestSchemaCli`; `TestOtherCommandsCheckTheSchema` (the users, versions and jobs commands refuse an unmigrated or newer database) |
| `tests/test_admin.py` (modify) | `TestAdminSchema` |
| `src/bgexplorer/cli.py` (modify) | `schema_cli`, `schema_main` |
| `pyproject.toml` (modify) | the `bgexplorer-schema` script |
| `src/bgexplorer/application/app.py` (modify) | call `ensure_schema` in `create_app` |
| `src/bgexplorer/application/config_default.py` (modify) | `SCHEMA_DROP_STALE_INDEXES = True` |
| `src/bgexplorer/application/admin.py` (modify) | show the report, `sync_schema` route |
| `src/bgexplorer/application/templates/admin_maintenance.html` (modify) | the Schema section |
| `docs/cli.md`, `docs/admin.md` (modify) | the command, the maintenance item, the config setting |
| `docs/superpowers/notes/2026-11-19-prebeta-review.md` (modify, Task 8) | correct the stale-index claim |

`schema.py` is one module of about 470 lines. It is not split because its parts (discovery, plan, version, migrate, apply) share the same few types and are only used through `ensure_schema`/`upgrade_schema`/`check_schema`.

It imports `bgexplorer.versioning` and `bgexplorer.jobs.models` (relatively, with `# noqa: F401`) only so that every model class has been defined when `owned_classes()` walks `Document.__subclasses__()`; there is no import cycle because neither imports `models.schema`.

---

### Task 1: Discover the declared indexes

**Files:**
- Create: `src/bgexplorer/models/schema.py`
- Create: `tests/test_schema.py`

**Interfaces:**
- Consumes: mongoengine `Document._meta['index_specs']` and `_get_collection_name()`.
- Produces (used by Tasks 2-7):
  - `SCHEMA_VERSION: int = 1`, `BASELINE_VERSION: int = 1`, `INFO_COLLECTION = 'version_info'`, `SCHEMA_ID = 'schema'`, `LOCK_TIMEOUT: float`, `INDEX_NOT_FOUND = 27`
  - `Key = Tuple[Tuple[str, Any], ...]`, an index key as `(('field', direction), ...)`
  - `owned_classes() -> Dict[str, List[type]]`: collection name to the non-abstract `Document` subclasses of `bgexplorer.*` stored in it, sorted by class name
  - `declared_indexes(classes: List[type]) -> Dict[Key, tuple]`: key to `(unique, sparse, expireAfterSeconds)`
  - `_existing_indexes(collection) -> Dict[Key, Tuple[str, tuple]]`: key to `(index name, options)`, without `_id_`
  - test helper `SchemaTestCase` (fresh scratch database in `self.db`, `make_old_database()`, `index_names(collection)`, `all_indexes()`)

- [ ] **Step 1: Write the failing tests**

Create `tests/test_schema.py` with:

```python
""" Tests of the schema version, migrations and index synchronisation """
import unittest

import mongoengine
from mongoengine import Document, StringField

from bgexplorer.models import schema
from bgexplorer.models.schema import declared_indexes, owned_classes
from tests.dbutil import check_test_db, connect_test_db


class _ScratchDoc(Document):
    """ Not part of bgexplorer, so its collection must be left alone """
    name = StringField()
    meta = {'collection': 'scratch_doc', 'indexes': ['name']}


class SchemaTestCase(unittest.TestCase):
    """ An empty database, connected to mongoengine, with `self.db` for
    changing it behind the models' backs
    """
    @classmethod
    def setUpClass(cls):
        check_test_db()

    def setUp(self):
        connect_test_db()
        self.addCleanup(mongoengine.disconnect)
        self.db = mongoengine.get_db()
        self.db.client.drop_database(self.db.name)

    def make_old_database(self):
        """ What a database from before `version_info` looks like: data, and
        indexes that no model declares. Returns the stale index names.
        """
        self.db['user'].insert_one({'name': 'someone'})
        self.db['source_term'].insert_one({'version_tags': ['v'], 'x': 1})
        self.db['source_term'].create_index('placement_ids')
        self.db['source_term'].create_index('source.id')
        self.db['source_term'].create_index('assemblyPath')
        return ['placement_ids_1', 'source.id_1', 'assemblyPath_1']

    def index_names(self, collection):
        return set(self.db[collection].index_information())

    def all_indexes(self):
        return {name: self.index_names(name)
                for name in self.db.list_collection_names()}


class TestDeclaredIndexes(SchemaTestCase):
    def test_owned_classes_are_grouped_by_collection(self):
        owned = owned_classes()
        for name in ('component', 'emission_spec', 'hit_efficiency', 'jobs',
                     'source_term', 'user', 'version_event', 'version_record',
                     'version_settings', 'calc_token'):
            self.assertIn(name, owned)
        names = {cls.__name__ for cls in owned['component']}
        self.assertIn('Assembly', names)
        self.assertIn('Component', names)

    def test_classes_outside_bgexplorer_are_not_owned(self):
        self.assertNotIn('scratch_doc', owned_classes())
        self.assertNotIn('version_info', owned_classes())

    def test_assembly_children_index_is_declared(self):
        # the review note called this index stale; Assembly.meta declares it
        declared = declared_indexes(owned_classes()['component'])
        self.assertIn((('_cls', 1), ('children.component', 1)), declared)

    def test_declared_indexes_are_what_mongoengine_creates(self):
        for name, classes in owned_classes().items():
            for cls in classes:
                cls.ensure_indexes()
            existing = {key: options for key, (_, options)
                        in schema._existing_indexes(self.db[name]).items()}
            self.assertEqual(existing, declared_indexes(classes), name)

    def test_options_are_compared(self):
        jobs = declared_indexes(owned_classes()['jobs'])
        self.assertEqual(jobs[(('slot', 1),)], (True, True, None))
        self.assertEqual(jobs[(('expires_at', 1),)], (False, False, 0))
        records = declared_indexes(owned_classes()['version_record'])
        self.assertEqual(records[(('version_tag', 1),)], (True, False, None))
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `env PYTHONPATH=src BGEXPLORER_TEST_MONGODB_URI=mongodb://127.0.0.1:27017/bgx_plan01_tests /home/agent/workspace/.venv/bin/python -m pytest tests/test_schema.py -v`
Expected: collection error `ModuleNotFoundError: No module named 'bgexplorer.models.schema'`

- [ ] **Step 3: Write the implementation**

Create `src/bgexplorer/models/schema.py` with:

```python
""" The version of the database schema, and what brings a database up to it:
data migrations, which are run explicitly, and the indexes the models declare,
which the server synchronises itself.

The version is kept in one document, `{_id: 'schema', version: N}`, in the
collection `version_info`.

* `ensure_schema` runs when the server starts. It creates the indexes the
  models declare and drops the ones they don't, and changes no data. If the
  database is older than `SCHEMA_VERSION` (a data migration is pending) or
  newer, it raises and changes nothing.
* `upgrade_schema` is what `bgexplorer-schema upgrade` runs: the pending
  migrations, one process at a time, then `ensure_schema`. Nothing else ever
  migrates.
* A database with no version document is either new, and stamped with the
  current version, or has data from before versions were recorded, and is
  taken to be at `BASELINE_VERSION`.

To change the data layout: raise `SCHEMA_VERSION` by one and add a function
decorated with `@migration(<the old version>)`. To add, change or remove an
index, change the model's `meta`; the indexes are synchronised from it.
"""
import datetime
import logging
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Tuple

import mongoengine
from mongoengine import Document
from pymongo.errors import DuplicateKeyError, OperationFailure

# importing these defines every model that the application stores
from .. import versioning as _versioning  # noqa: F401
from ..jobs import models as _job_models  # noqa: F401

log = logging.getLogger(__name__)

# Increase when a change needs a migration, and add the `@migration` for it.
# Index changes don't: they are synchronised from the models' `meta`.
SCHEMA_VERSION = 1
# The version of a database that has data but no recorded version. It is the
# data layout of the last release before versions were recorded, so a
# migration from it is a migration from that layout.
BASELINE_VERSION = 1
INFO_COLLECTION = 'version_info'
SCHEMA_ID = 'schema'
# a migration whose process died is taken over after this long, so
# migrations must be safe to run again from the start
LOCK_TIMEOUT = 3600.0
# server error code: the index to drop does not exist
INDEX_NOT_FOUND = 27


# ----------------------------------------------------------------- indexes

Key = Tuple[Tuple[str, Any], ...]


def owned_classes() -> Dict[str, List[type]]:
    """ The concrete document classes of bgexplorer by collection name; the
    classes that share a collection are together. Collections that no model
    here owns are never looked at.
    """
    found: Dict[str, List[type]] = {}

    def walk(parent):
        for cls in parent.__subclasses__():
            walk(cls)
            if (cls._meta.get('abstract')
                    or not cls.__module__.startswith('bgexplorer.')):
                continue
            found.setdefault(cls._get_collection_name(), []).append(cls)

    walk(Document)
    for classes in found.values():
        classes.sort(key=lambda cls: cls.__name__)
    return dict(sorted(found.items()))


def _key(fields) -> Key:
    return tuple((name, int(way) if isinstance(way, (int, float)) else way)
                 for name, way in fields)


def _options(opts: dict) -> tuple:
    return (bool(opts.get('unique')), bool(opts.get('sparse')),
            opts.get('expireAfterSeconds'))


def _name(key: Key) -> str:
    """ The name the server gives an index """
    return '_'.join(f'{name}_{way}' for name, way in key)


def declared_indexes(classes: List[type]) -> Dict[Key, tuple]:
    """ The indexes that the models of one collection declare in their
    `meta`, as {keys: (unique, sparse, expireAfterSeconds)}. This is what
    `ensure_indexes` of the classes creates.
    """
    declared: Dict[Key, tuple] = {}
    for cls in classes:
        index_opts = cls._meta.get('index_opts') or {}
        cls_indexed = False
        for spec in cls._meta['index_specs']:
            key = _key(spec['fields'])
            cls_indexed = cls_indexed or key[0][0] == '_cls'
            declared.setdefault(key, _options({**index_opts, **spec}))
        if (cls._meta.get('index_cls', True) and not cls_indexed
                and cls._meta.get('allow_inheritance')):
            declared.setdefault((('_cls', 1),), _options(index_opts))
    return declared


def _existing_indexes(collection) -> Dict[Key, Tuple[str, tuple]]:
    """ {keys: (name, options)} of the indexes on a collection, except the
    one on _id, which can't be dropped. Empty if there is no collection.
    """
    return {_key(info['key']): (name, _options(info))
            for name, info in collection.index_information().items()
            if name != '_id_'}
```

(`datetime`, `logging`, `uuid`, `dataclass`, `field`, `Callable`, `Optional`, `DuplicateKeyError`, `OperationFailure` and `log` are imported now and used in Tasks 2-4; flake8 reports them as unused until then, so don't run flake8 before Task 8.)

- [ ] **Step 4: Run the tests to verify they pass**

Run: `env PYTHONPATH=src BGEXPLORER_TEST_MONGODB_URI=mongodb://127.0.0.1:27017/bgx_plan01_tests /home/agent/workspace/.venv/bin/python -m pytest tests/test_schema.py -v`
Expected: 5 passed

- [ ] **Step 5: Commit**

```bash
git add src/bgexplorer/models/schema.py tests/test_schema.py
git commit -m "Add models.schema: discover the indexes the models declare"
```

---

### Task 2: Sync the indexes

**Files:**
- Modify: `src/bgexplorer/models/schema.py` (append)
- Modify: `tests/test_schema.py` (imports, append)

**Interfaces:**
- Consumes: `owned_classes`, `declared_indexes`, `_existing_indexes`, `Key`, `INDEX_NOT_FOUND` from Task 1.
- Produces (used by Tasks 3-7):
  - `class SchemaError(RuntimeError)`
  - `SchemaReport` dataclass with `found: Optional[int]`, `version: Optional[int]`, `fresh: bool`, `migrations: List[int]`, `created`, `replaced`, `dropped`, `kept: List[str]` (entries like `'source_term.placement_ids_1'`), `applied: bool = True`; property `changed -> bool`; method `lines() -> List[str]` (past tense when `applied`, else "Would ...")
  - `_plan_indexes(db, owned) -> List[_IndexPlan]`, `_record(plans, report, drop_stale)`, `_apply_indexes(db, plans, drop_stale)`
  - `ensure_schema(*, drop_stale_indexes: bool = True) -> SchemaReport`, index-only for now (Task 3 replaces the function and two members of `SchemaReport`)

- [ ] **Step 1: Write the failing tests**

In `tests/test_schema.py` replace the module docstring and import block at the top (everything above `class _ScratchDoc`) with:

```python
""" Tests of the schema version, migrations and index synchronisation """
import unittest

import mongoengine
from mongoengine import Document, StringField

from bgexplorer.models import schema
from bgexplorer.models.schema import (
    SchemaError, declared_indexes, ensure_schema, owned_classes)
from tests.dbutil import check_test_db, connect_test_db
```

Append to the end of the file, after two blank lines:

```python
class TestEnsureSchema(SchemaTestCase):
    def test_stale_indexes_are_dropped_and_declared_ones_created(self):
        stale = self.make_old_database()
        report = ensure_schema()
        self.assertCountEqual(
            report.dropped, [f'source_term.{name}' for name in stale])
        names = self.index_names('source_term')
        for name in stale:
            self.assertNotIn(name, names)
        self.assertIn('assemblyRoot_1', names)
        self.assertIn('version_tags_1_original_id_1', names)
        self.assertIn('version_record.version_tag_1', report.created)
        self.assertTrue(self.db['version_record'].index_information()
                        ['version_tag_1']['unique'])
        self.assertEqual(self.db['source_term'].count_documents({}), 1)

    def test_second_run_changes_nothing(self):
        self.make_old_database()
        ensure_schema()
        indexes = self.all_indexes()
        report = ensure_schema()
        self.assertFalse(report.changed)
        self.assertEqual(len(report.lines()), 1)
        self.assertEqual(self.all_indexes(), indexes)

    def test_assembly_index_is_kept_and_id_index_and_foreign_collections_untouched(self):
        self.make_old_database()
        self.db['component'].create_index(
            [('_cls', 1), ('children.component', 1)])
        self.db['scratch_doc'].insert_one({'name': 'a'})
        self.db['scratch_doc'].create_index('name')
        self.db['scratch_doc'].create_index('other')
        ensure_schema()
        self.assertIn('_cls_1_children.component_1',
                      self.index_names('component'))
        self.assertEqual(self.index_names('scratch_doc'),
                         {'_id_', 'name_1', 'other_1'})
        for name in self.db.list_collection_names():
            self.assertIn('_id_', self.index_names(name))

    def test_stale_indexes_can_be_kept(self):
        stale = self.make_old_database()
        report = ensure_schema(drop_stale_indexes=False)
        self.assertEqual(report.dropped, [])
        self.assertCountEqual(report.kept,
                              [f'source_term.{name}' for name in stale])
        self.assertLessEqual(set(stale), self.index_names('source_term'))
        self.assertIn('assemblyRoot_1', self.index_names('source_term'))

    def test_index_with_other_options_is_replaced(self):
        self.db['version_record'].insert_one({'version_tag': 'a'})
        self.db['version_record'].create_index('version_tag')
        report = ensure_schema()
        self.assertEqual(report.replaced, ['version_record.version_tag_1'])
        self.assertTrue(self.db['version_record'].index_information()
                        ['version_tag_1']['unique'])

    def test_index_that_cannot_be_built_is_reported_and_retried(self):
        self.db['version_record'].insert_many(
            [{'version_tag': 'same'}, {'version_tag': 'same'}])
        with self.assertRaisesRegex(SchemaError, 'version_record'):
            ensure_schema()
        self.db['version_record'].delete_one({'version_tag': 'same'})
        report = ensure_schema()
        self.assertIn('version_record.version_tag_1', report.created)
        self.assertTrue(self.db['version_record'].index_information()
                        ['version_tag_1']['unique'])
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `env PYTHONPATH=src BGEXPLORER_TEST_MONGODB_URI=mongodb://127.0.0.1:27017/bgx_plan01_tests /home/agent/workspace/.venv/bin/python -m pytest tests/test_schema.py -v`
Expected: collection error `ImportError: cannot import name 'SchemaError' from 'bgexplorer.models.schema'`

- [ ] **Step 3: Write the implementation**

Append to the end of `src/bgexplorer/models/schema.py`, after two blank lines:

```python
class SchemaError(RuntimeError):
    """ The database can't be brought up to this version of the schema """


@dataclass
class SchemaReport:
    """ What `ensure_schema` or `upgrade_schema` did, or what `check_schema`
    says they would do
    """
    # the version the database recorded, None if it recorded none
    found: Optional[int] = None
    # the version it is at afterwards
    version: Optional[int] = None
    # it had no data, so was marked as current
    fresh: bool = False
    # the `from_version` of each migration run, or still to run
    migrations: List[int] = field(default_factory=list)
    # '<collection>.<index name>' of each index
    created: List[str] = field(default_factory=list)
    replaced: List[str] = field(default_factory=list)
    dropped: List[str] = field(default_factory=list)
    # no model declares them, but they were not dropped
    kept: List[str] = field(default_factory=list)
    # False for `check_schema`, which changes nothing
    applied: bool = True

    @property
    def changed(self) -> bool:
        return bool(self.fresh or self.migrations or self.created
                    or self.replaced or self.dropped)

    def lines(self) -> List[str]:
        def say(past, future):
            return past if self.applied else future
        found = 'none recorded' if self.found is None else self.found
        lines = [f"Database schema version: {found}; "
                 f"this bgexplorer: {SCHEMA_VERSION}"]
        if self.fresh:
            lines.append(say("The database is new, so is marked as current",
                             "The database is new, so would be marked as "
                             "current"))
        lines += [f"{say('Ran', 'Would run')} migration {v} -> {v + 1}"
                  for v in self.migrations]
        for items, past, future in ((self.created, 'Created', 'Would create'),
                                    (self.replaced, 'Replaced', 'Would replace'),
                                    (self.dropped, 'Dropped', 'Would drop')):
            lines += [f"{say(past, future)} index {name}" for name in items]
        lines += [f"Kept index {name}, which no model declares"
                  for name in self.kept]
        return lines


@dataclass
class _IndexPlan:
    collection: str
    classes: List[type]
    create: List[str] = field(default_factory=list)
    replace: List[str] = field(default_factory=list)
    stale: List[str] = field(default_factory=list)


def _plan_indexes(db, owned: Dict[str, List[type]]) -> List[_IndexPlan]:
    plans = []
    for name, classes in owned.items():
        declared = declared_indexes(classes)
        existing = _existing_indexes(db[name])
        plan = _IndexPlan(name, classes)
        for key, options in declared.items():
            if key not in existing:
                plan.create.append(_name(key))
            elif existing[key][1] != options:
                plan.replace.append(existing[key][0])
        plan.stale = [index for key, (index, _) in existing.items()
                      if key not in declared]
        plans.append(plan)
    return plans


def _record(plans: List[_IndexPlan], report: SchemaReport,
            drop_stale: bool) -> None:
    for plan in plans:
        report.created += [f'{plan.collection}.{n}' for n in plan.create]
        report.replaced += [f'{plan.collection}.{n}' for n in plan.replace]
        (report.dropped if drop_stale else report.kept).extend(
            f'{plan.collection}.{n}' for n in plan.stale)


def _drop_index(collection, name: str) -> None:
    try:
        collection.drop_index(name)
    except OperationFailure as e:
        # another process dropped it first
        if e.code != INDEX_NOT_FOUND:
            raise


def _apply_indexes(db, plans: List[_IndexPlan], drop_stale: bool) -> None:
    for plan in plans:
        collection = db[plan.collection]
        for name in plan.replace:
            _drop_index(collection, name)
        if plan.create or plan.replace:
            try:
                for cls in plan.classes:
                    cls.ensure_indexes()
            except OperationFailure as e:
                raise SchemaError(
                    f"Can't create the indexes of collection "
                    f"'{plan.collection}': {e}") from e
        # after creating, so that there is never a time without an index
        if drop_stale:
            for name in plan.stale:
                _drop_index(collection, name)


def ensure_schema(*, drop_stale_indexes: bool = True) -> SchemaReport:
    """ Create the indexes that the models declare in the connected database
    and, if `drop_stale_indexes`, drop the ones that no model declares from
    the collections that the models own.
    """
    db = mongoengine.get_db()
    report = SchemaReport()
    plans = _plan_indexes(db, owned_classes())
    _record(plans, report, drop_stale_indexes)
    _apply_indexes(db, plans, drop_stale_indexes)
    return report
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `env PYTHONPATH=src BGEXPLORER_TEST_MONGODB_URI=mongodb://127.0.0.1:27017/bgx_plan01_tests /home/agent/workspace/.venv/bin/python -m pytest tests/test_schema.py -v`
Expected: 11 passed

- [ ] **Step 5: Commit**

```bash
git add src/bgexplorer/models/schema.py tests/test_schema.py
git commit -m "Create the indexes the models declare and drop the ones they don't"
```

---

### Task 3: The version, the refusals and the migration registry

`ensure_schema` becomes the function every worker runs at start: it reads the version, refuses (changing nothing) if the database is newer or needs a migration, stamps an unversioned database, and syncs the indexes. No migration runs here; the migration runner is Task 4.

**Files:**
- Modify: `src/bgexplorer/models/schema.py` (two edits to `SchemaReport`, replace `ensure_schema`, add the version section)
- Modify: `tests/test_schema.py` (imports, helpers, append)

**Interfaces:**
- Consumes: Tasks 1-2.
- Produces (used by Tasks 4-7):
  - `class SchemaTooNewError(SchemaError)` with `found`, `expected`; `class MigrationPendingError(SchemaError)` with `found`, `expected`, `running: bool`
  - `migration(from_version) -> decorator`, `_migrations: Dict[int, Callable]`, `_check_registry()` (raises `SchemaError` if some version in `range(BASELINE_VERSION, SCHEMA_VERSION)` has no migration)
  - `_now()`, `_lock_is_live(lock)`, `_has_data(db, owned)`, `_record_version(db) -> Optional[int]`, `_read_state(db, owned) -> (found, version, fresh)`, `_stamp(db, version)`, `_require_current(db, version)`
  - `require_current_schema() -> None`: the read-only half of `ensure_schema`. Raises `SchemaTooNewError` / `MigrationPendingError` (and `SchemaError` for a registry gap) exactly as `ensure_schema` does, and otherwise returns having changed nothing: it stamps no version, creates no collection or index. For the entry points that use the models without `create_app` (Task 5)
  - the final `ensure_schema`: `found is None` is also a change (`SchemaReport.changed`), and `SchemaReport.lines()` explains the baseline
  - test helpers: `self.calls`, `at_version(version, **extra)`, `with_migrations(*from_versions)`, `_info(db)`

- [ ] **Step 1: Write the failing tests**

In `tests/test_schema.py` replace the import block at the top (everything above `class _ScratchDoc`) with:

```python
""" Tests of the schema version, migrations and index synchronisation """
import datetime
import threading
import unittest
from unittest import mock

import mongoengine
from mongoengine import Document, StringField

from bgexplorer.models import schema
from bgexplorer.models.schema import (
    BASELINE_VERSION, SCHEMA_VERSION, MigrationPendingError, SchemaError,
    SchemaTooNewError, declared_indexes, ensure_schema, owned_classes,
    require_current_schema)
from tests.dbutil import check_test_db, connect_test_db
```

Between `_ScratchDoc` and `class SchemaTestCase` add:

```python
def _info(db):
    return db['version_info'].find_one({'_id': 'schema'})
```

In `SchemaTestCase.setUp`, after `self.db.client.drop_database(self.db.name)` add `self.calls = []`. After the method `all_indexes` add:

```python
    def at_version(self, version, **extra):
        self.db['version_info'].replace_one(
            {'_id': 'schema'},
            {'_id': 'schema', 'version': version, 'lock': None, **extra},
            upsert=True)

    def with_migrations(self, *from_versions):
        """ Make the schema as many versions newer as there are migrations,
        each one recording in `self.calls` that it ran and inserting a
        document into the collection `migrated`
        """
        def make(v):
            def run(db):
                self.calls.append(v)
                db['migrated'].insert_one({'from': v})
            return run
        for patch in (
                mock.patch.dict(schema._migrations,
                                {v: make(v) for v in from_versions}),
                mock.patch.object(schema, 'SCHEMA_VERSION',
                                  max(from_versions) + 1)):
            patch.start()
            self.addCleanup(patch.stop)
```

Append to the end of the file, after two blank lines:

```python
class TestSchemaVersion(SchemaTestCase):
    def test_new_database_is_marked_current(self):
        report = ensure_schema()
        self.assertTrue(report.fresh)
        self.assertIsNone(report.found)
        self.assertEqual(report.version, SCHEMA_VERSION)
        self.assertEqual(report.migrations, [])
        self.assertEqual(_info(self.db)['version'], SCHEMA_VERSION)
        self.assertIsNone(_info(self.db)['lock'])

    def test_database_with_data_and_no_version_is_taken_as_the_baseline(self):
        stale = self.make_old_database()
        report = ensure_schema()
        self.assertFalse(report.fresh)
        self.assertIsNone(report.found)
        self.assertTrue(report.changed)
        self.assertTrue(any('baseline' in line for line in report.lines()))
        self.assertEqual(_info(self.db)['version'], BASELINE_VERSION)
        self.assertFalse(set(stale) & self.index_names('source_term'))

    def test_second_run_changes_nothing(self):
        self.make_old_database()
        ensure_schema()
        before = _info(self.db)
        report = ensure_schema()
        self.assertFalse(report.changed)
        self.assertEqual(report.found, SCHEMA_VERSION)
        self.assertEqual(report.lines(), [
            f"Database schema version: {SCHEMA_VERSION}; "
            f"this bgexplorer: {SCHEMA_VERSION}"])
        self.assertEqual(_info(self.db), before)

    def test_servers_starting_together_on_an_old_database(self):
        stale = self.make_old_database()
        errors = []

        def run():
            try:
                ensure_schema()
            except Exception as e:  # reported by the assertion below
                errors.append(e)
        threads = [threading.Thread(target=run) for _ in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(errors, [])
        self.assertEqual(_info(self.db)['version'], BASELINE_VERSION)
        self.assertFalse(set(stale) & self.index_names('source_term'))
        self.assertIn('assemblyRoot_1', self.index_names('source_term'))


class TestNewerDatabase(SchemaTestCase):
    def setUp(self):
        super().setUp()
        self.make_old_database()
        self.newer = {'_id': 'schema', 'version': SCHEMA_VERSION + 1,
                      'lock': None}
        self.db['version_info'].insert_one(dict(self.newer))

    def test_is_refused_and_not_changed(self):
        before = self.all_indexes()
        with self.assertRaises(SchemaTooNewError) as caught:
            ensure_schema()
        message = str(caught.exception)
        self.assertIn(str(SCHEMA_VERSION + 1), message)
        self.assertIn(str(SCHEMA_VERSION), message)
        self.assertEqual(caught.exception.found, SCHEMA_VERSION + 1)
        self.assertEqual(_info(self.db), self.newer)
        self.assertEqual(self.all_indexes(), before)


class TestPendingMigration(SchemaTestCase):
    """ The server never migrates; it refuses and says what to run """
    def assert_refused_and_unchanged(self):
        before = self.all_indexes()
        info = _info(self.db)
        with self.assertRaises(MigrationPendingError) as caught:
            ensure_schema()
        self.assertEqual(caught.exception.found, 1)
        self.assertEqual(caught.exception.expected, 2)
        self.assertIn('bgexplorer-schema upgrade', str(caught.exception))
        self.assertIn('version 1', str(caught.exception))
        self.assertEqual(self.calls, [])
        self.assertEqual(_info(self.db), info)
        self.assertEqual(self.all_indexes(), before)
        self.assertNotIn('migrated', self.db.list_collection_names())

    def test_database_with_a_recorded_version_is_refused(self):
        self.make_old_database()
        self.at_version(1)
        self.with_migrations(1)
        self.assert_refused_and_unchanged()

    def test_database_with_no_version_is_refused_and_not_stamped(self):
        self.make_old_database()
        self.with_migrations(1)
        self.assert_refused_and_unchanged()
        self.assertIsNone(_info(self.db))

    def test_says_when_a_migration_is_running(self):
        self.at_version(1, lock={'owner': 'other', 'at': schema._now()})
        self.with_migrations(1)
        with self.assertRaises(MigrationPendingError) as caught:
            ensure_schema()
        self.assertTrue(caught.exception.running)
        self.assertIn('in progress', str(caught.exception))

    def test_an_expired_lock_is_not_a_running_migration(self):
        long_ago = schema._now() - datetime.timedelta(
            seconds=schema.LOCK_TIMEOUT + 60)
        self.at_version(1, lock={'owner': 'dead', 'at': long_ago})
        self.with_migrations(1)
        with self.assertRaises(MigrationPendingError) as caught:
            ensure_schema()
        self.assertFalse(caught.exception.running)

    def test_a_version_without_a_migration_is_a_registry_error(self):
        with mock.patch.object(schema, 'SCHEMA_VERSION', 2):
            with self.assertRaisesRegex(SchemaError, r'No migration.*\[1\]'):
                ensure_schema()

    def test_migration_cannot_be_registered_twice(self):
        with mock.patch.dict(schema._migrations, {}, clear=True):
            schema.migration(1)(lambda db: None)
            with self.assertRaises(ValueError):
                schema.migration(1)(lambda db: None)


class TestRequireCurrentSchema(SchemaTestCase):
    """ What the command-line tools check: the same refusals as
    `ensure_schema`, and never a change """
    def snapshot(self):
        return self.db.list_collection_names(), self.all_indexes()

    def assert_unchanged(self, before):
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.calls, [])

    def test_new_database_passes_and_is_left_alone(self):
        before = self.snapshot()
        require_current_schema()
        self.assert_unchanged(before)
        self.assertIsNone(_info(self.db))

    def test_current_database_passes(self):
        ensure_schema()
        before = self.snapshot()
        require_current_schema()
        self.assert_unchanged(before)

    def test_unversioned_data_passes_while_no_migration_is_needed(self):
        self.make_old_database()
        before = self.snapshot()
        with mock.patch.object(schema, 'SCHEMA_VERSION', BASELINE_VERSION):
            require_current_schema()
        self.assert_unchanged(before)
        self.assertIsNone(_info(self.db))

    def test_pending_migration_is_refused_and_nothing_runs(self):
        self.make_old_database()
        self.at_version(1)
        self.with_migrations(1)
        before = self.snapshot()
        with self.assertRaisesRegex(MigrationPendingError,
                                    'bgexplorer-schema upgrade'):
            require_current_schema()
        self.assert_unchanged(before)

    def test_newer_database_is_refused(self):
        self.at_version(SCHEMA_VERSION + 1)
        before = self.snapshot()
        with self.assertRaises(SchemaTooNewError):
            require_current_schema()
        self.assert_unchanged(before)
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `env PYTHONPATH=src BGEXPLORER_TEST_MONGODB_URI=mongodb://127.0.0.1:27017/bgx_plan01_tests /home/agent/workspace/.venv/bin/python -m pytest tests/test_schema.py -v`
Expected: collection error `ImportError: cannot import name 'MigrationPendingError' from 'bgexplorer.models.schema'`

- [ ] **Step 3: Write the implementation**

In `src/bgexplorer/models/schema.py`, in `SchemaReport`, replace

```python
    @property
    def changed(self) -> bool:
        return bool(self.fresh or self.migrations or self.created
                    or self.replaced or self.dropped)
```

with

```python
    @property
    def changed(self) -> bool:
        # a database with no recorded version gets one
        return bool(self.found is None or self.migrations or self.created
                    or self.replaced or self.dropped)
```

and in `SchemaReport.lines`, replace

```python
        if self.fresh:
            lines.append(say("The database is new, so is marked as current",
                             "The database is new, so would be marked as "
                             "current"))
```

with

```python
        if self.fresh:
            lines.append(say("The database is new, so is marked as current",
                             "The database is new, so would be marked as "
                             "current"))
        elif self.found is None:
            lines.append(
                f"No version was recorded, so the database is taken to be "
                f"at the baseline version {BASELINE_VERSION}")
```

Delete the Task 2 `ensure_schema` function (the last function of the file) and append, after two blank lines:

```python
# ----------------------------------------------------------------- version

class SchemaTooNewError(SchemaError):
    """ The database was written by a newer bgexplorer than this one """
    def __init__(self, found: int, expected: int):
        super().__init__(
            f"The database is at schema version {found}, but this bgexplorer "
            f"only knows versions up to {expected}. Run the bgexplorer that "
            "wrote it, or upgrade this one. The database has not been "
            "changed.")
        self.found = found
        self.expected = expected


class MigrationPendingError(SchemaError):
    """ The database is older than this bgexplorer needs, and only
    `bgexplorer-schema upgrade` migrates data
    """
    def __init__(self, found: int, expected: int, running: bool = False):
        if running:
            how = ("A migration is in progress. Wait for "
                   "`bgexplorer-schema upgrade` to finish, then start again.")
        else:
            how = ("Servers don't migrate data. Stop them, back up the "
                   "database, run `bgexplorer-schema upgrade` (with the same "
                   "--uri) and start them again.")
        super().__init__(
            f"The database is at schema version {found}, but this bgexplorer "
            f"needs version {expected}. {how} The database has not been "
            "changed.")
        self.found = found
        self.expected = expected
        self.running = running


Migration = Callable[[Any], None]
_migrations: Dict[int, Migration] = {}


def migration(from_version: int) -> Callable[[Migration], Migration]:
    """ Register `func(db)`, which moves the data of the pymongo database
    `db` from schema version `from_version` to `from_version + 1`. It may be
    run again after being interrupted, so it must leave the data right if
    it finds some of its work already done.
    """
    def register(func: Migration) -> Migration:
        if from_version in _migrations:
            raise ValueError(f"There is already a migration from version "
                             f"{from_version}")
        _migrations[from_version] = func
        return func
    return register


def _check_registry() -> None:
    missing = [v for v in range(BASELINE_VERSION, SCHEMA_VERSION)
               if v not in _migrations]
    if missing:
        raise SchemaError(f"No migration from schema version(s) {missing}")


def _now() -> datetime.datetime:
    return datetime.datetime.now(datetime.UTC).replace(tzinfo=None)


def _lock_is_live(lock: Optional[dict]) -> bool:
    return bool(lock) and lock['at'] >= _now() - datetime.timedelta(
        seconds=LOCK_TIMEOUT)


def _has_data(db, owned: Dict[str, List[type]]) -> bool:
    return any(db[name].find_one({}, {'_id': 1}) is not None
               for name in owned)


def _record_version(db) -> Optional[int]:
    doc = db[INFO_COLLECTION].find_one({'_id': SCHEMA_ID})
    return None if doc is None else doc['version']


def _read_state(db, owned: Dict[str, List[type]]
                ) -> Tuple[Optional[int], int, bool]:
    """ (the recorded version or None, the version the database is to be
    taken as, whether it is new). Changes nothing.
    """
    found = _record_version(db)
    if found is not None:
        return found, found, False
    has_data = _has_data(db, owned)
    # Data without a version is only older than the version if it was there
    # before any process wrote one, so look again, after looking at the data
    found = _record_version(db)
    if found is not None:
        return found, found, False
    return None, (BASELINE_VERSION if has_data else SCHEMA_VERSION), \
        not has_data


def _stamp(db, version: int) -> None:
    try:
        db[INFO_COLLECTION].insert_one(
            {'_id': SCHEMA_ID, 'version': version, 'lock': None,
             'updated': _now()})
    except DuplicateKeyError:
        pass  # another process did


def _require_current(db, version: int) -> None:
    if version > SCHEMA_VERSION:
        raise SchemaTooNewError(version, SCHEMA_VERSION)
    if version < SCHEMA_VERSION:
        doc = db[INFO_COLLECTION].find_one({'_id': SCHEMA_ID}) or {}
        raise MigrationPendingError(
            version, SCHEMA_VERSION, running=_lock_is_live(doc.get('lock')))


def ensure_schema(*, drop_stale_indexes: bool = True) -> SchemaReport:
    """ Create the indexes that the models declare in the connected database
    and, if `drop_stale_indexes`, drop the ones that no model declares from
    the collections that the models own. Records the version of a database
    that has none. Never changes data, and is safe to call in several
    processes at once and cheap when there is nothing to do.

    Raises, before changing anything, SchemaTooNewError if the database is
    newer than this code and MigrationPendingError if it is older; and
    SchemaError if an index can't be built.
    """
    _check_registry()
    db = mongoengine.get_db()
    owned = owned_classes()
    found, version, fresh = _read_state(db, owned)
    _require_current(db, version)
    if found is None:
        _stamp(db, version)
    report = SchemaReport(found=found, version=SCHEMA_VERSION, fresh=fresh)
    plans = _plan_indexes(db, owned)
    _record(plans, report, drop_stale_indexes)
    _apply_indexes(db, plans, drop_stale_indexes)
    return report


def require_current_schema() -> None:
    """ Raise what `ensure_schema` would raise if the connected database is
    newer than this code or needs a migration, and otherwise return. Changes
    nothing, not even to record a version, so it is safe for the tools that
    open the database without starting the application (`bgexplorer-users`,
    `-versions`, `-jobs`): writing with this code into a layout it doesn't
    expect is what the refusal prevents.
    """
    _check_registry()
    db = mongoengine.get_db()
    _, version, _ = _read_state(db, owned_classes())
    _require_current(db, version)
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `env PYTHONPATH=src BGEXPLORER_TEST_MONGODB_URI=mongodb://127.0.0.1:27017/bgx_plan01_tests /home/agent/workspace/.venv/bin/python -m pytest tests/test_schema.py -v`
Expected: 27 passed (the 11 of Task 2 still pass: `TestEnsureSchema` never sees a version because the `version_info` it stamps is created by the first call)

- [ ] **Step 5: Commit**

```bash
git add src/bgexplorer/models/schema.py tests/test_schema.py
git commit -m "Record the schema version; refuse a newer or unmigrated database"
```

---

### Task 4: Migrations, `upgrade_schema` and `check_schema`

**Files:**
- Modify: `src/bgexplorer/models/schema.py` (append)
- Modify: `tests/test_schema.py` (imports, append)

**Interfaces:**
- Consumes: Tasks 1-3.
- Produces (used by Tasks 5, 7):
  - `_migrate(db, found, version) -> List[int]`: runs the migrations from `version` up to `SCHEMA_VERSION` under the lock; returns the versions migrated from
  - `upgrade_schema(*, drop_stale_indexes: bool = True) -> SchemaReport`: the only function that migrates data
  - `check_schema() -> SchemaReport`: what `upgrade_schema` would do, `applied=False`, `migrations` lists the pending ones; changes nothing

- [ ] **Step 1: Write the failing tests**

In `tests/test_schema.py` change the import of `bgexplorer.models.schema` to:

```python
from bgexplorer.models.schema import (
    BASELINE_VERSION, SCHEMA_VERSION, MigrationPendingError, SchemaError,
    SchemaTooNewError, check_schema, declared_indexes, ensure_schema,
    owned_classes, require_current_schema, upgrade_schema)
```

Append to the end of the file, after two blank lines:

```python
class TestMigrations(SchemaTestCase):
    def setUp(self):
        super().setUp()
        self.at_version(1)

    def test_pending_migrations_run_in_order_once(self):
        self.with_migrations(1, 2)
        report = upgrade_schema()
        self.assertEqual(self.calls, [1, 2])
        self.assertEqual(report.found, 1)
        self.assertEqual(report.migrations, [1, 2])
        self.assertEqual(_info(self.db)['version'], 3)
        self.assertIsNone(_info(self.db)['lock'])
        report = upgrade_schema()
        self.assertEqual(self.calls, [1, 2])
        self.assertEqual(report.migrations, [])
        self.assertFalse(report.changed)

    def test_upgrade_makes_the_server_start(self):
        self.with_migrations(1)
        with self.assertRaises(MigrationPendingError):
            ensure_schema()
        upgrade_schema()
        report = ensure_schema()
        self.assertFalse(report.changed)

    def test_database_with_no_version_migrates_from_the_baseline(self):
        self.db['version_info'].drop()
        stale = self.make_old_database()
        self.with_migrations(BASELINE_VERSION)
        report = upgrade_schema()
        self.assertIsNone(report.found)
        self.assertEqual(report.migrations, [BASELINE_VERSION])
        self.assertEqual(self.calls, [BASELINE_VERSION])
        self.assertEqual(_info(self.db)['version'], BASELINE_VERSION + 1)
        self.assertFalse(set(stale) & self.index_names('source_term'))

    def test_new_database_runs_no_migration(self):
        self.db['version_info'].drop()
        self.with_migrations(1)
        report = upgrade_schema()
        self.assertTrue(report.fresh)
        self.assertEqual(self.calls, [])
        self.assertEqual(_info(self.db)['version'], 2)

    def test_failed_migration_keeps_version_and_releases_lock(self):
        self.with_migrations(1)
        failing = mock.Mock(side_effect=ValueError('boom'))
        with mock.patch.dict(schema._migrations, {1: failing}):
            with self.assertRaisesRegex(SchemaError, 'version 1.*boom'):
                upgrade_schema()
        info = _info(self.db)
        self.assertEqual(info['version'], 1)
        self.assertIsNone(info['lock'])
        upgrade_schema()
        self.assertEqual(_info(self.db)['version'], 2)

    def test_refuses_while_another_process_migrates(self):
        self.with_migrations(1)
        started = schema._now()
        self.at_version(1, lock={'owner': 'other', 'at': started})
        with self.assertRaisesRegex(SchemaError, 'Another process'):
            upgrade_schema()
        self.assertEqual(self.calls, [])
        info = _info(self.db)
        self.assertEqual((info['version'], info['lock']['owner']),
                         (1, 'other'))

    def test_takes_over_an_expired_lock(self):
        self.with_migrations(1)
        long_ago = schema._now() - datetime.timedelta(
            seconds=schema.LOCK_TIMEOUT + 60)
        self.at_version(1, lock={'owner': 'dead', 'at': long_ago})
        report = upgrade_schema()
        self.assertEqual(self.calls, [1])
        self.assertEqual(report.migrations, [1])
        self.assertIsNone(_info(self.db)['lock'])

    def test_a_version_without_a_migration_is_a_registry_error(self):
        with mock.patch.object(schema, 'SCHEMA_VERSION', 2):
            with self.assertRaisesRegex(SchemaError, 'No migration'):
                check_schema()
            with self.assertRaisesRegex(SchemaError, 'No migration'):
                upgrade_schema()
        self.assertEqual(_info(self.db)['version'], 1)

    def test_concurrent_upgrades_migrate_once(self):
        self.with_migrations(1)
        original = schema._migrations[1]

        def migrate(db):
            threading.Event().wait(0.3)
            original(db)
        errors, reports = [], []

        def run():
            try:
                reports.append(upgrade_schema())
            except Exception as e:  # checked by the assertions below
                errors.append(e)
        with mock.patch.dict(schema._migrations, {1: migrate}):
            threads = [threading.Thread(target=run) for _ in range(3)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
        self.assertEqual(self.calls, [1])
        self.assertEqual(sum(bool(r.migrations) for r in reports), 1)
        for error in errors:
            self.assertRegex(str(error), 'Another process')
        self.assertEqual(len(errors) + len(reports), 3)
        self.assertEqual(_info(self.db)['version'], 2)


class TestCheckSchema(SchemaTestCase):
    def test_reports_without_changing_anything(self):
        stale = self.make_old_database()
        before = self.all_indexes()
        report = check_schema()
        self.assertFalse(report.applied)
        self.assertEqual(report.migrations, [])
        self.assertCountEqual(
            report.dropped, [f'source_term.{name}' for name in stale])
        self.assertTrue(any('Would drop' in line for line in report.lines()))
        self.assertIsNone(_info(self.db))
        self.assertEqual(self.all_indexes(), before)

    def test_reports_the_migrations_that_upgrade_would_run(self):
        self.make_old_database()
        self.with_migrations(1, 2)
        report = check_schema()
        self.assertEqual(report.migrations, [1, 2])
        self.assertIn('Would run migration 1 -> 2', report.lines())
        self.assertIn('Would run migration 2 -> 3', report.lines())
        self.assertEqual(self.calls, [])
        self.assertIsNone(_info(self.db))

    def test_new_database_needs_no_migration(self):
        self.with_migrations(1)
        report = check_schema()
        self.assertTrue(report.fresh)
        self.assertEqual(report.migrations, [])
        self.assertEqual(self.db.list_collection_names(), [])

    def test_newer_database_is_refused(self):
        self.db['version_info'].insert_one(
            {'_id': 'schema', 'version': SCHEMA_VERSION + 1, 'lock': None})
        with self.assertRaises(SchemaTooNewError):
            check_schema()
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `env PYTHONPATH=src BGEXPLORER_TEST_MONGODB_URI=mongodb://127.0.0.1:27017/bgx_plan01_tests /home/agent/workspace/.venv/bin/python -m pytest tests/test_schema.py -v`
Expected: collection error `ImportError: cannot import name 'check_schema' from 'bgexplorer.models.schema'`

- [ ] **Step 3: Write the implementation**

Append to the end of `src/bgexplorer/models/schema.py`, after two blank lines:

```python
# -------------------------------------------------------------- migrations

def _migrate(db, found: Optional[int], version: int) -> List[int]:
    """ Run the migrations from `version` to `SCHEMA_VERSION` in this process
    only: the process that wins the lock runs a migration, and any other
    that finds the lock held stops with an error. Returns the versions that
    were migrated from.
    """
    info = db[INFO_COLLECTION]
    if found is None:
        _stamp(db, version)
    owner = uuid.uuid4().hex
    ran: List[int] = []
    while True:
        current = info.find_one({'_id': SCHEMA_ID})['version']
        if current > SCHEMA_VERSION:
            raise SchemaTooNewError(current, SCHEMA_VERSION)
        if current == SCHEMA_VERSION:
            return ran
        now = _now()
        expired = now - datetime.timedelta(seconds=LOCK_TIMEOUT)
        claimed = info.update_one(
            {'_id': SCHEMA_ID, 'version': current,
             '$or': [{'lock': None}, {'lock.at': {'$lt': expired}}]},
            {'$set': {'lock': {'owner': owner, 'at': now}}}).matched_count
        if not claimed:
            latest = info.find_one({'_id': SCHEMA_ID})
            if latest['version'] != current or not latest['lock']:
                continue  # another process moved it on, or let go; look again
            raise SchemaError(
                f"Another process has been migrating the database since "
                f"{latest['lock']['at']:%Y-%m-%d %H:%M:%S} UTC. If it died, "
                f"its lock expires {LOCK_TIMEOUT:.0f} s after that.")
        log.info("Migrating the database from schema version %d", current)
        try:
            _migrations[current](db)
        except BaseException as e:
            info.update_one({'_id': SCHEMA_ID, 'lock.owner': owner},
                            {'$set': {'lock': None}})
            if isinstance(e, Exception):
                raise SchemaError(f"The migration from schema version "
                                  f"{current} failed: {e}. The database is "
                                  f"still at version {current}.") from e
            raise
        info.update_one({'_id': SCHEMA_ID, 'lock.owner': owner},
                        {'$set': {'version': current + 1, 'lock': None,
                                  'updated': _now()}})
        ran.append(current)


def upgrade_schema(*, drop_stale_indexes: bool = True) -> SchemaReport:
    """ Run the migrations the database still needs, then `ensure_schema`.
    This is the only function that migrates data, and only
    `bgexplorer-schema upgrade` calls it. The servers should be stopped.

    Raises SchemaTooNewError, before changing anything, if the database is
    newer than this code, and SchemaError if another process is migrating or
    a migration fails (it is then safe to run again once the cause is fixed).
    """
    _check_registry()
    db = mongoengine.get_db()
    found, version, _ = _read_state(db, owned_classes())
    if version > SCHEMA_VERSION:
        raise SchemaTooNewError(version, SCHEMA_VERSION)
    ran = _migrate(db, found, version) if version < SCHEMA_VERSION else []
    report = ensure_schema(drop_stale_indexes=drop_stale_indexes)
    report.found = found
    report.migrations = ran
    return report


def check_schema() -> SchemaReport:
    """ What `upgrade_schema()` would do to the connected database, without
    changing anything. Raises SchemaTooNewError like `ensure_schema`, but
    reports pending migrations instead of raising.
    """
    _check_registry()
    db = mongoengine.get_db()
    owned = owned_classes()
    found, version, fresh = _read_state(db, owned)
    if version > SCHEMA_VERSION:
        raise SchemaTooNewError(version, SCHEMA_VERSION)
    report = SchemaReport(found=found, version=SCHEMA_VERSION, fresh=fresh,
                          migrations=list(range(version, SCHEMA_VERSION)),
                          applied=False)
    _record(_plan_indexes(db, owned), report, drop_stale=True)
    return report
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `env PYTHONPATH=src BGEXPLORER_TEST_MONGODB_URI=mongodb://127.0.0.1:27017/bgx_plan01_tests /home/agent/workspace/.venv/bin/python -m pytest tests/test_schema.py -v`
Expected: 40 passed

- [ ] **Step 5: Commit**

```bash
git add src/bgexplorer/models/schema.py tests/test_schema.py
git commit -m "Add upgrade_schema, the explicit migration runner, and check_schema"
```

---

### Task 5: The `bgexplorer-schema` command

**Files:**
- Modify: `src/bgexplorer/cli.py`
- Modify: `pyproject.toml`
- Modify: `tests/test_cli.py`
- Modify: `docs/cli.md`

**Interfaces:**
- Consumes: `check_schema`, `upgrade_schema`, `SchemaError` from Tasks 2-4.
- Produces: console script `bgexplorer-schema` (`schema_main`), click group `schema_cli` with `status` and `upgrade [--keep-stale-indexes]`. `upgrade` is the only code path that migrates data.

- [ ] **Step 1: Write the failing tests**

In `tests/test_cli.py` replace the line `from bgexplorer.cli import cli, versions_cli` with

```python
from unittest import mock
from bgexplorer.cli import cli, jobs_cli, schema_cli, versions_cli
from bgexplorer.models import schema
from bgexplorer.models.schema import SCHEMA_VERSION
```

(keep the other existing imports, and the existing `check_test_db` and `TEST_MONGODB_URI` imports of the file). Append to the end of the file, after two blank lines:

```python
class TestSchemaCli(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        check_test_db()

    def setUp(self):
        # the same connection settings as the commands use
        mongoengine.connect(host=TEST_MONGODB_URI)
        self.addCleanup(mongoengine.disconnect)
        self.db = mongoengine.get_db()
        self.db.client.drop_database(self.db.name)
        self.db['user'].insert_one({'name': 'someone'})
        self.db['source_term'].insert_one({'version_tags': ['v']})
        self.db['source_term'].create_index('placement_ids')

    def invoke(self, *args):
        return CliRunner().invoke(schema_cli,
                                  ['--uri', TEST_MONGODB_URI, *args])

    def with_migration(self):
        """ Pretend that this bgexplorer is one version newer and needs a data
        migration, which adds a document to the collection `migrated`
        """
        def migrate(db):
            db['migrated'].insert_one({'ran': True})
        for patch in (mock.patch.dict(schema._migrations, {1: migrate}),
                      mock.patch.object(schema, 'SCHEMA_VERSION', 2)):
            patch.start()
            self.addCleanup(patch.stop)

    def test_status_changes_nothing(self):
        result = self.invoke('status')
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertIn('taken to be at the baseline', result.output)
        self.assertIn('Would drop index source_term.placement_ids_1',
                      result.output)
        self.assertIsNone(self.db['version_info'].find_one())
        self.assertIn('placement_ids_1',
                      self.db['source_term'].index_information())

    def test_status_says_a_migration_is_pending(self):
        self.with_migration()
        result = self.invoke('status')
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertIn('Would run migration 1 -> 2', result.output)
        self.assertIn("refuse to start until you run "
                      "'bgexplorer-schema upgrade'", result.output)
        self.assertNotIn('migrated', self.db.list_collection_names())
        self.assertIsNone(self.db['version_info'].find_one())

    def test_upgrade_then_up_to_date(self):
        result = self.invoke('upgrade')
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertIn('Dropped index source_term.placement_ids_1',
                      result.output)
        self.assertNotIn('placement_ids_1',
                         self.db['source_term'].index_information())
        result = self.invoke('upgrade')
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertIn('Already up to date', result.output)
        result = self.invoke('status')
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertIn('Up to date', result.output)

    def test_upgrade_runs_pending_migrations(self):
        self.with_migration()
        result = self.invoke('upgrade')
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertIn('Ran migration 1 -> 2', result.output)
        self.assertEqual(self.db['migrated'].count_documents({}), 1)
        self.assertEqual(self.db['version_info'].find_one()['version'], 2)
        self.assertIn('Already up to date', self.invoke('upgrade').output)
        self.assertEqual(self.db['migrated'].count_documents({}), 1)

    def test_upgrade_can_keep_stale_indexes(self):
        result = self.invoke('upgrade', '--keep-stale-indexes')
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertIn('Kept index source_term.placement_ids_1', result.output)
        self.assertIn('placement_ids_1',
                      self.db['source_term'].index_information())

    def test_newer_database_is_an_error_not_a_traceback(self):
        self.db['version_info'].insert_one(
            {'_id': 'schema', 'version': SCHEMA_VERSION + 1, 'lock': None})
        for command in ('status', 'upgrade'):
            result = self.invoke(command)
            self.assertNotEqual(result.exit_code, 0)
            self.assertIn(f'schema version {SCHEMA_VERSION + 1}',
                          result.output)
            self.assertNotIn('Traceback', result.output)


class TestOtherCommandsCheckTheSchema(unittest.TestCase):
    """ The commands that open the database without starting the server
    (users, versions, jobs) must not write into one that needs a migration or
    is newer than this bgexplorer, and must say what to do """
    COMMANDS = (
        (cli, ['create', 'someone', '--password', 'correct-horse-battery']),
        (versions_cli, ['list']),
        (jobs_cli, ['list']))

    @classmethod
    def setUpClass(cls):
        check_test_db()

    def setUp(self):
        mongoengine.connect(host=TEST_MONGODB_URI)
        self.addCleanup(mongoengine.disconnect)
        self.db = mongoengine.get_db()
        self.db.client.drop_database(self.db.name)
        self.db['source_term'].insert_one({'version_tags': ['v']})

    def run_commands(self):
        for group, args in self.COMMANDS:
            result = CliRunner().invoke(group, ['--uri', TEST_MONGODB_URI,
                                                *args])
            yield group.name, result

    def test_a_pending_migration_is_refused(self):
        with mock.patch.dict(schema._migrations, {1: lambda db: None}), \
                mock.patch.object(schema, 'SCHEMA_VERSION', 2):
            for name, result in self.run_commands():
                with self.subTest(command=name):
                    self.assertNotEqual(result.exit_code, 0, result.output)
                    self.assertIn('bgexplorer-schema upgrade', result.output)
                    self.assertNotIn('Traceback', result.output)
        self.assertEqual(self.db['user'].count_documents({}), 0)
        self.assertIsNone(self.db['version_info'].find_one())

    def test_a_newer_database_is_refused(self):
        self.db['version_info'].insert_one(
            {'_id': 'schema', 'version': SCHEMA_VERSION + 1, 'lock': None})
        for name, result in self.run_commands():
            with self.subTest(command=name):
                self.assertNotEqual(result.exit_code, 0, result.output)
                self.assertIn(f'schema version {SCHEMA_VERSION + 1}',
                              result.output)
        self.assertEqual(self.db['user'].count_documents({}), 0)

    def test_a_current_database_works(self):
        # recorded as current, so that this holds after SCHEMA_VERSION rises
        self.db['version_info'].insert_one(
            {'_id': 'schema', 'version': SCHEMA_VERSION, 'lock': None})
        for name, result in self.run_commands():
            with self.subTest(command=name):
                self.assertEqual(result.exit_code, 0, result.output)
        self.assertEqual(self.db['user'].count_documents({}), 1)
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `env PYTHONPATH=src BGEXPLORER_TEST_MONGODB_URI=mongodb://127.0.0.1:27017/bgx_plan01_tests /home/agent/workspace/.venv/bin/python -m pytest tests/test_cli.py -v`
Expected: collection error `ImportError: cannot import name 'schema_cli' from 'bgexplorer.cli'`

- [ ] **Step 3: Write the implementation**

In `src/bgexplorer/cli.py`:

1. In the module docstring, after the line `    bgexplorer-jobs [--uri URI] list` add:

```
    bgexplorer-schema [--uri URI] status
    bgexplorer-schema [--uri URI] upgrade
```

2. After the line `from .models.users import User, Role` add:

```python
from .models.schema import (SchemaError, check_schema, require_current_schema,
                            upgrade_schema)
```

3. Make the three existing groups check the schema before they do anything. After the definition of `uri_option` add:

```python
def _connect(uri):
    """ Connect, and stop if the database needs a migration or is newer than
    this bgexplorer. Changes nothing: these commands write with this code's
    idea of the data layout, so they must not run on another one. """
    mongoengine.connect(host=uri)
    try:
        require_current_schema()
    except SchemaError as e:
        raise click.ClickException(str(e))
```

and in the bodies of `cli`, `versions_cli` and `jobs_cli` replace `mongoengine.connect(host=uri)` with `_connect(uri)` (three replacements; `schema_cli` keeps its plain `mongoengine.connect`, because it is what repairs the database).

4. Immediately above `def main():` (after `clear_jobs`) insert:

```python
@click.group()
@uri_option
def schema_cli(uri):
    """ Check or update the database's schema: its version and indexes """
    mongoengine.connect(host=uri)


@schema_cli.command('status')
def schema_status():
    """ Show what 'upgrade' would change, without changing anything """
    try:
        report = check_schema()
    except SchemaError as e:
        raise click.ClickException(str(e))
    for line in report.lines():
        click.echo(line)
    if report.migrations:
        click.echo("Servers will refuse to start until you run "
                   "'bgexplorer-schema upgrade'")
    elif not report.changed:
        click.echo("Up to date")


@schema_cli.command('upgrade')
@click.option('--keep-stale-indexes', is_flag=True,
              help="Don't drop indexes that no model declares")
def schema_upgrade(keep_stale_indexes):
    """ Run pending data migrations, then bring the indexes in line with the
    models. This is the only thing that migrates data: stop the servers and
    back up the database first.
    """
    try:
        report = upgrade_schema(drop_stale_indexes=not keep_stale_indexes)
    except SchemaError as e:
        raise click.ClickException(str(e))
    for line in report.lines():
        click.echo(line)
    if not report.changed:
        click.echo("Already up to date")


```

5. After `jobs_main` add (keeping two blank lines between functions):

```python
def schema_main():
    schema_cli()
```

In `pyproject.toml`, in `[project.scripts]`, after `bgexplorer-jobs = "bgexplorer.cli:jobs_main"` add:

```toml
bgexplorer-schema = "bgexplorer.cli:schema_main"
```

Run `/home/agent/workspace/.venv/bin/pip install -e . --no-deps` so that the console script exists (tests don't need it; they call `schema_cli`).

In `docs/cli.md` change `Three commands are installed with the package.` to `Four commands are installed with the package.` and append to the end of the file:

````markdown

## bgexplorer-schema

Check or update the database's schema, which is its version and its indexes.

```sh
bgexplorer-schema [--uri URI] status
bgexplorer-schema [--uri URI] upgrade [--keep-stale-indexes]
```

- `status` lists what `upgrade` would do, and changes nothing.
- `upgrade` runs the pending data migrations, one process at a time, then
  creates the indexes that the models declare and drops the ones that no model
  declares. With `--keep-stale-indexes` it doesn't drop any. If a migration
  fails the database stays at the version it started from; fix the cause and
  run `upgrade` again.

`upgrade` is the only thing that migrates data. When a new version of
bgexplorer needs a data migration, **stop the servers, back up the database,
run `upgrade`, then start the new servers**: until then they refuse to start,
and change nothing, with a message that says so. The other commands
(`bgexplorer-users`, `bgexplorer-versions`, `bgexplorer-jobs`) refuse to run
on such a database in the same way. With Docker Compose,
`docker compose run --rm web bgexplorer-schema upgrade` runs it in a one-off
container. A new version that only changes indexes needs no `upgrade`: the
server creates and drops the indexes itself when it starts.

A database that has data but no recorded version is taken to be at version 1,
the data layout of the last release before versions were recorded. A database
that was written by a newer bgexplorer is refused, and left unchanged, by every
command and by the server. Collections that bgexplorer doesn't use, and the
`_id` index, are never touched.
````

- [ ] **Step 4: Run the tests to verify they pass**

Run: `env PYTHONPATH=src BGEXPLORER_TEST_MONGODB_URI=mongodb://127.0.0.1:27017/bgx_plan01_tests /home/agent/workspace/.venv/bin/python -m pytest tests/test_cli.py -v`
Expected: all of `test_cli.py` passes, including the 6 tests of `TestSchemaCli` and the 3 of `TestOtherCommandsCheckTheSchema`

- [ ] **Step 5: Commit**

```bash
git add src/bgexplorer/cli.py pyproject.toml docs/cli.md tests/test_cli.py
git commit -m "Add the bgexplorer-schema command, the only way to migrate data"
```

---

### Task 6: Sync the indexes when the server starts

**Files:**
- Modify: `src/bgexplorer/application/app.py`
- Modify: `src/bgexplorer/application/config_default.py`
- Create: `tests/test_schema_startup.py`
- Modify: `docs/admin.md`

**Interfaces:**
- Consumes: `ensure_schema`, `SchemaReport.changed`, `SchemaReport.lines()`, `SchemaTooNewError`, `MigrationPendingError`, `upgrade_schema` from Tasks 2-4.
- Produces: config key `SCHEMA_DROP_STALE_INDEXES` (default `True`, also `FLASK_SCHEMA_DROP_STALE_INDEXES`); `create_app` raises `SchemaTooNewError` on a newer database and `MigrationPendingError` on one that needs a migration, in both cases having changed nothing; it never migrates.

- [ ] **Step 1: Write the failing tests**

Create `tests/test_schema_startup.py` with:

```python
""" The server syncs the indexes when it starts, and refuses to start if the
data needs a migration or is newer than the code. It never migrates.
"""
import ast
import os
import pathlib
import unittest
from unittest import mock

import mongoengine
import pymongo

from bgexplorer.application.app import create_app
from bgexplorer.models import schema
from bgexplorer.models.schema import (
    SCHEMA_VERSION, MigrationPendingError, SchemaTooNewError)
from tests.dbutil import TEST_MONGODB_URI, check_test_db
from tests.test_app import reset_database


class TestSchemaAtStart(unittest.TestCase):
    config = {'MONGODB_URI': TEST_MONGODB_URI, 'TESTING': True,
              'LOGIN_DISABLED': True, 'WTF_CSRF_ENABLED': False}

    @classmethod
    def setUpClass(cls):
        check_test_db()

    def setUp(self):
        reset_database()
        self.addCleanup(mongoengine.disconnect)
        client = pymongo.MongoClient(TEST_MONGODB_URI)
        self.addCleanup(client.close)
        self.db = client.get_default_database()

    def make_old_database(self):
        self.db['user'].insert_one({'name': 'someone'})
        self.db['source_term'].insert_one({'version_tags': ['v']})
        self.db['source_term'].create_index('placement_ids')

    def collections_and_indexes(self):
        return {name: set(self.db[name].index_information())
                for name in self.db.list_collection_names()}

    def test_new_database_is_marked_current_with_indexes(self):
        create_app(config=self.config)
        self.assertEqual(self.db['version_info'].find_one()['version'],
                         SCHEMA_VERSION)
        self.assertIn('slot_1', self.db['jobs'].index_information())

    def test_old_database_is_taken_as_the_baseline_and_loses_stale_indexes(
            self):
        self.make_old_database()
        create_app(config=self.config)
        names = self.db['source_term'].index_information()
        self.assertNotIn('placement_ids_1', names)
        self.assertIn('assemblyRoot_1', names)
        self.assertEqual(self.db['version_info'].find_one()['version'],
                         schema.BASELINE_VERSION)

    def test_stale_indexes_are_kept_if_configured(self):
        self.make_old_database()
        create_app(config={**self.config, 'SCHEMA_DROP_STALE_INDEXES': False})
        names = self.db['source_term'].index_information()
        self.assertIn('placement_ids_1', names)
        self.assertIn('assemblyRoot_1', names)

    def test_environment_can_keep_stale_indexes(self):
        self.make_old_database()
        with mock.patch.dict(
                os.environ, {'FLASK_SCHEMA_DROP_STALE_INDEXES': 'false'}):
            create_app(config=self.config)
        self.assertIn('placement_ids_1',
                      self.db['source_term'].index_information())

    def test_refuses_to_start_on_a_newer_database(self):
        self.make_old_database()
        self.db['version_info'].insert_one(
            {'_id': 'schema', 'version': SCHEMA_VERSION + 1, 'lock': None})
        before = self.collections_and_indexes()
        with self.assertRaisesRegex(SchemaTooNewError,
                                    f'version {SCHEMA_VERSION + 1}'):
            create_app(config=self.config)
        self.assertEqual(self.collections_and_indexes(), before)

    def test_refuses_to_start_while_a_migration_is_pending(self):
        """ and changes nothing: the old database stays unversioned, with
        its stale indexes, so that `bgexplorer-schema upgrade` finds it
        exactly as it was
        """
        self.make_old_database()
        before = self.collections_and_indexes()
        ran = []
        with mock.patch.dict(schema._migrations, {1: ran.append}), \
                mock.patch.object(schema, 'SCHEMA_VERSION', 2):
            with self.assertRaisesRegex(MigrationPendingError,
                                        'bgexplorer-schema upgrade'):
                create_app(config=self.config)
        self.assertEqual(ran, [])
        self.assertEqual(self.collections_and_indexes(), before)
        self.assertNotIn('version_info', self.db.list_collection_names())

    def test_starts_after_the_migration_was_run(self):
        self.make_old_database()
        mongoengine.connect(host=TEST_MONGODB_URI)
        with mock.patch.dict(schema._migrations, {1: lambda db: None}), \
                mock.patch.object(schema, 'SCHEMA_VERSION', 2):
            schema.upgrade_schema()
            create_app(config=self.config)
        self.assertEqual(self.db['version_info'].find_one()['version'], 2)


class TestOnlyTheCommandMigrates(unittest.TestCase):
    """ Nothing that runs when a server starts, or while it serves, may
    migrate data. Besides `schema.py` itself, only the module of the
    `bgexplorer-schema` command may use the functions that do.
    """
    MIGRATING = {'upgrade_schema', '_migrate'}
    ALLOWED = {'models/schema.py', 'cli.py'}

    def test_no_other_module_can_migrate(self):
        root = pathlib.Path(schema.__file__).parents[1]
        found = {}
        for path in root.rglob('*.py'):
            relative = path.relative_to(root).as_posix()
            for node in ast.walk(ast.parse(path.read_text())):
                if isinstance(node, ast.Name):
                    name = node.id
                elif isinstance(node, ast.Attribute):
                    name = node.attr
                elif isinstance(node, ast.alias):
                    name = node.name.split('.')[-1]
                else:
                    continue
                if name in self.MIGRATING:
                    found.setdefault(relative, set()).add(name)
        self.assertEqual(set(found) - self.ALLOWED, set(), found)
        # the command does use it, so the test is not vacuous
        self.assertIn('upgrade_schema', found.get('cli.py', ()))
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `env PYTHONPATH=src BGEXPLORER_TEST_MONGODB_URI=mongodb://127.0.0.1:27017/bgx_plan01_tests /home/agent/workspace/.venv/bin/python -m pytest tests/test_schema_startup.py -v`
Expected: 5 failed and 3 passed (the static test passes already, because Task 5 put `upgrade_schema` in `cli.py`; it guards every later change). `test_environment_can_keep_stale_indexes` passes already, vacuously, because nothing drops indexes yet, and `test_starts_after_the_migration_was_run` passes because `upgrade_schema` already works; the other five fail on missing `version_info`, a stale index that is still there, or an exception that is not raised.

- [ ] **Step 3: Write the implementation**

In `src/bgexplorer/application/app.py`, after `from ..models.common import UnitMismatchError` add:

```python
from ..models.schema import ensure_schema
```

and replace

```python
    app.db = mongoengine.connect(host=app.config.get('MONGODB_URI'))
```

with

```python
    app.db = mongoengine.connect(host=app.config.get('MONGODB_URI'))
    # syncs indexes only; refuses to start if the data needs a migration
    # (`bgexplorer-schema upgrade`) or was written by a newer bgexplorer
    report = ensure_schema(drop_stale_indexes=app.config.get(
        'SCHEMA_DROP_STALE_INDEXES', True))
    if report.changed:
        for line in report.lines():
            log.info(line)
```

In `src/bgexplorer/application/config_default.py`, after the line `SECRET_KEY = None` (and the comment above it, so the setting follows the existing block) add:

```python
# At start, indexes that no model declares are dropped from the collections
# bgexplorer owns, so that they don't slow writes. Set False to keep them, e.g.
# if you added your own. This only changes what happens at start: the
# maintenance page and `bgexplorer-schema upgrade` still offer to drop them.
SCHEMA_DROP_STALE_INDEXES = True
```

In `docs/admin.md`, in the settings table, after the `FLASK_JOBS_FILES_DIR` row add:

```markdown
| `FLASK_SCHEMA_DROP_STALE_INDEXES` | `true` | at start, drop indexes that no bgexplorer model declares from bgexplorer's collections; `false` keeps them. The server never migrates data: it refuses to start if `bgexplorer-schema upgrade` has to run first |
```

- [ ] **Step 4: Run the tests to verify they pass, and the app tests**

Run: `env PYTHONPATH=src BGEXPLORER_TEST_MONGODB_URI=mongodb://127.0.0.1:27017/bgx_plan01_tests /home/agent/workspace/.venv/bin/python -m pytest tests/test_schema_startup.py -v`
Expected: 8 passed

Run: `env PYTHONPATH=src BGEXPLORER_TEST_MONGODB_URI=mongodb://127.0.0.1:27017/bgx_plan01_tests /home/agent/workspace/.venv/bin/python -m pytest tests/test_app.py tests/test_admin.py tests/test_cli.py tests/test_api_versions.py -v`
Expected: all pass (some skipped), about 40 s. Every one of them now runs `ensure_schema` in `create_app`, which is the regression check that nothing else depended on indexes that are now dropped.

- [ ] **Step 5: Commit**

```bash
git add src/bgexplorer/application/app.py src/bgexplorer/application/config_default.py tests/test_schema_startup.py docs/admin.md
git commit -m "Sync the indexes when the server starts; refuse an unmigrated database"
```

---

### Task 7: Show the schema on the maintenance page

**Files:**
- Modify: `src/bgexplorer/application/admin.py`
- Modify: `src/bgexplorer/application/templates/admin_maintenance.html`
- Modify: `tests/test_admin.py`
- Modify: `docs/admin.md`

**Interfaces:**
- Consumes: `check_schema() -> SchemaReport`, `ensure_schema()`, `SchemaError` from Tasks 2-4.
- Produces: endpoint `admin.sync_schema` (`POST /maintenance/schema`, site admins only like the rest of the blueprint; it calls `ensure_schema()`, so it syncs indexes and never migrates); the maintenance template variable `schema_report` (a `SchemaReport` or `None`).

- [ ] **Step 1: Write the failing tests**

In `tests/test_admin.py`, after the line `import io` add `from unittest import mock`, and after the line `from bgexplorer.models.settings import ApplicationSettings` add `from bgexplorer.models import schema`. Append to the end of the file, after two blank lines:

```python
class TestAdminSchema(AppTestCase):
    def maintenance(self):
        return self.html(self.client.get(self.url('admin.maintenance_page')))

    def test_stale_index_is_listed_and_can_be_dropped(self):
        collection = SourceTerm._get_collection()
        collection.create_index('placement_ids')
        page = self.maintenance()
        self.assertIn('id="syncschema"', page)
        self.assertIn('Would drop index source_term.placement_ids_1', page)
        response = self.client.post(self.url('admin.sync_schema'),
                                    follow_redirects=True)
        self.assertEqual(response.status_code, 200)
        page = self.html(response)
        self.assertIn('Indexes are up to date', page)
        self.assertNotIn('placement_ids_1', collection.index_information())
        self.assertIn('id="schemainsync"', page)
        self.assertNotIn('id="syncschema"', page)

    def test_pending_migration_is_shown_without_a_button(self):
        with mock.patch.dict(schema._migrations, {1: lambda db: None}), \
                mock.patch.object(schema, 'SCHEMA_VERSION', 2):
            page = self.maintenance()
            self.assertIn('id="schemamigrate"', page)
            self.assertIn('bgexplorer-schema upgrade', page)
            self.assertNotIn('id="syncschema"', page)
            response = self.client.post(self.url('admin.sync_schema'),
                                        follow_redirects=True)
            self.assertIn('bgexplorer-schema upgrade', self.html(response))
        info = SourceTerm._get_collection().database['version_info']
        self.assertEqual(info.find_one()['version'], 1)
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `env PYTHONPATH=src BGEXPLORER_TEST_MONGODB_URI=mongodb://127.0.0.1:27017/bgx_plan01_tests /home/agent/workspace/.venv/bin/python -m pytest tests/test_admin.py -k TestAdminSchema -v`
Expected: both FAIL, the first with `AssertionError: 'id="syncschema"' not found in ...` (the second on its `id="schemamigrate"` assertion)

- [ ] **Step 3: Write the implementation**

In `src/bgexplorer/application/admin.py`, after `from ..models.sourceterm import clear_calculation_cache` add:

```python
from ..models.schema import SchemaError, check_schema, ensure_schema
```

Replace

```python
    @bp.get('/maintenance')
    def maintenance_page():
        return flask.render_template('admin_maintenance.html',
                                     stats=maintenance.database_stats(),
```

with

```python
    @bp.get('/maintenance')
    def maintenance_page():
        try:
            schema_report = check_schema()
        except SchemaError as e:
            flask.flash(str(e), 'danger')
            schema_report = None
        return flask.render_template('admin_maintenance.html',
                                     schema_report=schema_report,
                                     stats=maintenance.database_stats(),
```

and, after the `clear_cache` route (before `@bp.post('/maintenance/rebuild')`), add:

```python
    @bp.post('/maintenance/schema')
    def sync_schema():
        try:
            report = ensure_schema()
        except SchemaError as e:
            flask.flash(str(e), 'danger')
        else:
            flask.flash(f"Indexes are up to date: {len(report.created)} "
                        f"created, {len(report.replaced)} replaced, "
                        f"{len(report.dropped)} dropped", 'success')
        return flask.redirect(flask.url_for('.maintenance_page'))

```

In `src/bgexplorer/application/templates/admin_maintenance.html`, between the end of the `clearcache` form (`</form>`) and `<h2>Versions</h2>`, insert:

```html
<h2>Schema</h2>
{% if schema_report %}
{% set lines = schema_report.lines() %}
<p id="schemaversion">{{ lines[0] }}</p>
{% if schema_report.migrations %}
<p id="schemamigrate" class="text-danger">Data migrations are pending, which only <code>bgexplorer-schema upgrade</code> runs, with the servers stopped.</p>
{% elif schema_report.changed %}
<ul id="schemapending">
    {% for line in lines[1:] %}<li>{{ line }}</li>{% endfor %}
</ul>
<form method="POST" id="syncschema" action="{{ url_for('admin.sync_schema') }}" class="mb-4">
    <input type="hidden" name="csrf_token" value="{{ csrf_token() }}">
    <button type="submit" class="btn btn-warning">Update the indexes</button>
    <span class="form-text">The server does this when it starts. Dropping an index never changes data.</span>
</form>
{% else %}
<p id="schemainsync">The indexes match the models.</p>
{% endif %}
{% endif %}

```

In `docs/admin.md`, in the Maintenance list, after the **Clear calculation cache** bullet (which ends `recalculated when next viewed.`) add:

```markdown
- **Schema**: the version of the database's schema and the index changes the
  server would make. **Update the indexes** makes them; the server also does
  this when it starts. The server never migrates data: if a migration is
  pending it refuses to start, and this page says so and has no button. See
  [bgexplorer-schema](cli.html#bgexplorer-schema) for the command that runs it.
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `env PYTHONPATH=src BGEXPLORER_TEST_MONGODB_URI=mongodb://127.0.0.1:27017/bgx_plan01_tests /home/agent/workspace/.venv/bin/python -m pytest tests/test_admin.py -v`
Expected: all pass, including the 2 tests of `TestAdminSchema`

- [ ] **Step 5: Commit**

```bash
git add src/bgexplorer/application/admin.py src/bgexplorer/application/templates/admin_maintenance.html tests/test_admin.py docs/admin.md
git commit -m "Show the schema on the maintenance page, with an index update button"
```

---

### Task 8: Verify on real data, correct the note, run everything once

**Files:**
- Modify: `docs/superpowers/notes/2026-11-19-prebeta-review.md` (lines 151-153)
- Modify: this plan's measurement table, if the numbers differ

**Interfaces:**
- Consumes: the finished feature of Tasks 1-7.
- Produces: nothing for other plans; they rely on `SCHEMA_VERSION`, `ensure_schema`, `upgrade_schema` and `migration` as listed in the overview.

- [ ] **Step 1: Measure on a copy of the real database**

Create the file `/tmp/measure_schema.py` (any scratch path outside the repository) with:

```python
"""Usage: measure_schema.py DB -- Task 8's measurement, on a database copy"""
import sys
import time

import mongoengine

from bgexplorer.models import schema

db_name = sys.argv[1]
mongoengine.connect(host=f'mongodb://127.0.0.1:27017/{db_name}')
db = mongoengine.get_db()

# put the copy back in the state of an unversioned database with stale indexes
db['version_info'].drop()
for name in ('placement_ids', 'source.id', 'assemblyPath'):
    db['source_term'].create_index(name)
print('documents:', {n: db[n].estimated_document_count()
                     for n in ('source_term', 'hit_efficiency', 'component',
                               'emission_spec')})

for label, call in (('check', schema.check_schema),
                    ('first ensure', schema.ensure_schema),
                    ('second ensure', schema.ensure_schema),
                    ('upgrade', schema.upgrade_schema),
                    ('check after', schema.check_schema)):
    start = time.perf_counter()
    report = call()
    took = time.perf_counter() - start
    print(f'--- {label}: {took:.3f} s')
    print('\n'.join(report.lines()))

# the cost of rebuilding every declared index from nothing
for name in schema.owned_classes():
    db[name].drop_indexes()
start = time.perf_counter()
report = schema.ensure_schema()
print(f'--- rebuild all: {time.perf_counter() - start:.3f} s, '
      f'{len(report.created)} indexes created')
```

Copy the documents of the real database to a scratch one (the script adds the stale indexes itself). Create `/tmp/copy_db.py` with:

```python
import pymongo

client = pymongo.MongoClient('mongodb://127.0.0.1:27017')
src, dst = client['bexplorer3_testing_cdms'], client['bgx_plan01']
client.drop_database('bgx_plan01')
for name in src.list_collection_names():
    batch = []
    for doc in src[name].find():
        batch.append(doc)
        if len(batch) == 500:
            dst[name].insert_many(batch)
            batch = []
    if batch:
        dst[name].insert_many(batch)
```

Run: `/home/agent/workspace/.venv/bin/python /tmp/copy_db.py`

Run: `env PYTHONPATH=src /home/agent/workspace/.venv/bin/python /tmp/measure_schema.py bgx_plan01`
Expected: the first line lists the document counts; `check` reports "No version was recorded, so the database is taken to be at the baseline version 1" and the 3 stale indexes as "Would drop" (plus "Would create" for every declared index, because the copy has none); the first `ensure` stamps version 1, creates the declared indexes and drops `source_term.assemblyPath_1`, `source_term.source.id_1` and `source_term.placement_ids_1` (and nothing else); the second `ensure`, `upgrade` and `check after` report only "Database schema version: 1; this bgexplorer: 1"; all but the first `ensure` and the rebuild take well under 0.1 s. If the numbers differ much from the table under "Decisions and findings", replace the table's numbers. Then drop the scratch database `bgx_plan01` and delete the two scratch files.

- [ ] **Step 2: Correct the review note**

In `docs/superpowers/notes/2026-11-19-prebeta-review.md` replace lines 151-153 (from `` and drops indexes not in `meta`. `` through `` Verify `source__id` query ... still has an index. ``) with:

```markdown
   and drops indexes not in `meta`. Stale indexes already exist in real DBs (`source_term`: `assemblyPath_1`, `placement_ids_1`, `source.id_1`), so every
   deployment already differs. (`component._cls_1_children.component_1` is declared by `Assembly` and is not stale.) Data migrations are never run by the
   server, only by `bgexplorer-schema upgrade`; the server only syncs indexes and refuses a database that needs a migration or is newer. That is where
   one-time backfills (term stamps) belong, and where legacy `.npz` array decoding could be retired. The `source__id` query (`sourceterm.py:261`) is dead
   code: nothing passes an `EmissionSource`, so `source.id_1` is dropped and no index is added. Implemented: `models/schema.py`, plan 1.
```

(Keep the line breaks of the surrounding text; the point is the corrections: the Assembly index is not stale, migrations are explicit, `source__id` is dead.)

- [ ] **Step 3: Run the new tests together, then the whole suite once**

Run: `env PYTHONPATH=src BGEXPLORER_TEST_MONGODB_URI=mongodb://127.0.0.1:27017/bgx_plan01_tests /home/agent/workspace/.venv/bin/python -m pytest tests/test_schema.py tests/test_schema_startup.py -v`
Expected: 42 passed

Run (one session, about 14 minutes; nothing else may use the test database meanwhile): `env PYTHONPATH=src BGEXPLORER_TEST_MONGODB_URI=mongodb://127.0.0.1:27017/bgx_plan01_tests /home/agent/workspace/.venv/bin/python -m pytest tests -q`
Expected: no failures. The suite is slightly slower than before because every `create_app` on an emptied database now builds the declared indexes (about 1.7 s, which the lazy first-use creation paid before anyway); note the new total next to the old 14 minutes in the commit message.

- [ ] **Step 4: Lint**

Run: `/home/agent/workspace/.venv/bin/python -m flake8 src/bgexplorer/models/schema.py src/bgexplorer/cli.py src/bgexplorer/application/app.py src/bgexplorer/application/admin.py tests/test_schema.py tests/test_schema_startup.py tests/test_cli.py tests/test_admin.py`
Expected: no output from the files this plan adds or changes. `app.py` already has a F401 (line 37) and an E306 (line 102) that exist before this plan; leave them.

- [ ] **Step 5: Commit**

```bash
git add docs/superpowers/notes/2026-11-19-prebeta-review.md
git commit -m "Record the schema measurements and correct the review note"
```

(If the measurement table changed, add this plan file too.)

---

## Open questions for the user

1. **An index that cannot be built stops the server.** A unique index over duplicate data raises `SchemaError` out of `create_app`. The alternative is to log it and start anyway, which hides a broken guarantee. This plan refuses; say if you prefer a warning.
2. **A database user without the `dropIndex` privilege** gets a raw `OperationFailure` at start. The workaround is `FLASK_SCHEMA_DROP_STALE_INDEXES=false`; it could instead be turned into a `SchemaError` with that advice. Not done, since no deployment is known to restrict it.
3. **Every worker runs `ensure_schema` at start, and only syncs indexes.** It is about 10 ms on a current database and safe to run in parallel, so this is harmless. With a pending migration every worker refuses, so a release that needs one has this procedure: stop the servers, back up the database, run `bgexplorer-schema upgrade`, start the servers. There is no rolling deploy across a migration, and old code that predates this plan does not check the version at all, so it must be stopped before `upgrade` too.
4. **The baseline is a claim.** An unversioned database with data is taken to be at version 1, the layout of the last release before this plan. If some deployment holds data older than that, no code can tell; the first real migration (plan 02's 1 -> 2) should be written to tolerate documents that already have the new shape.
5. **Cold start of an empty database now costs about 1.7 s** (the declared indexes are built at start instead of at first use), and a deployment that lost its indexes waits a few seconds for them (2.4 s for all 42 on the real-data copy, up to 7.5 s on a busy machine).
6. **With `SCHEMA_DROP_STALE_INDEXES=false` the maintenance page still lists the stale indexes** as "Would drop ..." and offers the button. That is intended (it is the only place to drop them later) but may look like a warning to someone who kept them on purpose.
7. **The review note was wrong about `component._cls_1_children.component_1`** (it is `Assembly`'s declared index). Task 8 corrects the note.

## Self-review

**Spec coverage** (review note section 3 item 2 and section 6 step 2, overview contract table, decisions D2 and D6):
- one-document `version_info` collection with `_id: 'schema'`: Tasks 1 and 3 (`INFO_COLLECTION`, `SCHEMA_ID`, `_record_version`, `_stamp`).
- `ensure_indexes` and dropping indexes not in `meta`: Task 2.
- a startup function that only creates or drops indexes, and otherwise fails with a message saying what to run (D2): Tasks 3 and 6 (`ensure_schema`, `MigrationPendingError`, `SchemaTooNewError` in `create_app`).
- migrations only via an explicit command, never at startup (D2): Tasks 4 and 5 (`upgrade_schema`, `bgexplorer-schema upgrade`); pinned by `test_refuses_to_start_while_a_migration_is_pending`.
- a fresh empty database is stamped current; an existing database with data and no version has a documented baseline (D2): Task 3 (`BASELINE_VERSION`), "The unversioned database", `docs/cli.md`.
- a stored version above the code's raises `SchemaTooNewError` (D2): Tasks 3-7.
- plan order and which plan owns which schema version (D6): "How a later plan adds a migration"; this plan has an empty registry and tests it with test-only migrations.
- a home for one-time backfills and `@migration(from_version)`: Task 3 and "How a later plan adds a migration".
- verify the `source__id` index: "Decisions and findings" (dead branch, no index).
- CLI and admin page: Tasks 5 and 7.
- measure on a copy of `bexplorer3_testing_cdms`: "Decisions and findings" and Task 8.
- contract rows (for the overview to update): `SCHEMA_VERSION` unchanged; `ensure_schema(*, drop_stale_indexes: bool = True) -> SchemaReport` **now index-only and raises** instead of migrating; `@migration(from_version)` unchanged. Additions: `upgrade_schema`, `check_schema`, `BASELINE_VERSION`, `SchemaError`, `SchemaTooNewError`, `MigrationPendingError`, `declared_indexes`, `owned_classes`. Removed from the earlier draft of this plan: `POLL_SECONDS`, the `_baseline` 0 -> 1 migration, and `ensure_schema` running migrations.

**Placeholder scan:** every code step contains the code. *Added in the last revision and not run:* `require_current_schema` and its 5 tests (Task 3), `_connect` and `TestOtherCommandsCheckTheSchema` (Task 5), `TestOnlyTheCommandMigrates` (Task 6), and the counts that changed with them (27, 40, 8). The rest: the final state of the module and of all five test files was run against the real MongoDB in a scratch copy of the source tree: `tests/test_schema.py` 35 passed, `tests/test_schema_startup.py` 7 passed, the whole of `tests/test_cli.py` including the 6 tests of `TestSchemaCli`, `tests/test_admin.py` 10 passed, and flake8 clean on the changed code apart from the two pre-existing `app.py` warnings. **Not run:** the intermediate states between tasks. The "Expected" counts after Tasks 1-4 (5, 11, 22, 35) and every "fail first" message are derived from the final state, not observed; an executor who sees a different count at a step should check the step's edit before the code. The one illustrative snippet (`_example` under "How a later plan adds a migration") is labelled as such and is not a task step. The `docker compose run --rm web ...` form in `docs/cli.md` was not tried.

**Type consistency:** `SchemaReport` fields (`found`, `version`, `fresh`, `migrations`, `created`, `replaced`, `dropped`, `kept`, `applied`) are the ones used by `check_schema`, `upgrade_schema`, `lines()`, the CLI, the admin route and template, and the tests; `ensure_schema` keeps the keyword-only `drop_stale_indexes` of the overview; `_read_state` returns `(Optional[int], int, bool)` and is consumed that way in `ensure_schema`, `upgrade_schema` and `check_schema`; `Key` and the `(unique, sparse, expireAfterSeconds)` option tuple are the same in `declared_indexes` and `_existing_indexes`.

**Review Focus:** all seven lines name a test in the task that owns the code.
