# Schema Version, Migrations and Index Sync Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The database records which schema version wrote it, and every server start (and a CLI command, and the maintenance page) brings the indexes and data up to what the models declare, refusing to run on a database written by a newer bgexplorer.

**Architecture:** One new module, `bgexplorer/models/schema.py`, holds `SCHEMA_VERSION`, a `@migration(from_version)` registry, and `ensure_schema()`. The version lives in a one-document collection `version_info` (`_id: 'schema'`); a compare-and-swap lock on that document makes concurrent server starts safe. Indexes are discovered from the models' mongoengine `meta` (every `Document` subclass defined in `bgexplorer.*`, grouped by collection), created if missing, and dropped if no model declares them. It runs in `create_app`, in a new `bgexplorer-schema` command and from a button on the maintenance page.

**Tech Stack:** Python 3.13, mongoengine 0.29.3, pymongo 4.18.3, MongoDB 9.0.4, Flask, click, `unittest`.

**Spec:** `docs/superpowers/notes/2026-11-19-prebeta-review.md` section 3 item 2 and section 6 step 2; the 2026-11-21 decisions in `docs/superpowers/plans/2026-11-21-api-first-00-overview.md` (contract table row "bgexplorer/models/schema.py"). Executors read both.

## Global Constraints

- Run tests with `PYTHONPATH=src BGEXPLORER_TEST_MONGODB_URI=mongodb://127.0.0.1:27017/<db> /home/agent/workspace/.venv/bin/python -m pytest <path> -v` from the repository root of the worktree. The server at 127.0.0.1:27017 is the user's to use. Never run two pytest sessions at once; they share the database named in the URI and drop it. The full suite takes about 14 minutes; run it once at the end of a plan, not per task.
- Tests are `unittest.TestCase` classes using `tests/dbutil.py` and `reset_database()` from `tests/test_app.py`, with the app fixture of `tests/test_api_versions.py`: `create_app(config={'MONGODB_URI': TEST_MONGODB_URI, 'TESTING': True, 'LOGIN_DISABLED': True, 'WTF_CSRF_ENABLED': False})`.
- Existing tests are the regression oracle; change one only where the plan says the behaviour it pins is replaced.
- Layering: `models` and `versioning` import nothing from `application`; `application/job_kinds.py` imports nothing from `blueprints` after plan 3.
- No storage ids (`_id`, collection names, payload ids) in any API request or response. `original_id` is the public identity, as a string.
- Job `params` and `result` are JSON-serialisable only. Uploaded files are passed by path, as `import_version` does.
- Work on a feature branch off `develop`, commit after each task, never push.
- Python 3.13, line length as the surrounding file, no new dependencies.

In this plan the test database is `bgx_plan01_tests`, so every test command is

`env PYTHONPATH=src BGEXPLORER_TEST_MONGODB_URI=mongodb://127.0.0.1:27017/bgx_plan01_tests /home/agent/workspace/.venv/bin/python -m pytest <path> -v`

and is written out in full in each step. Each test starts from an empty database and builds the declared indexes (about 40), so expect one to three seconds per test.

## Review Focus

These follow from the spec ("every deployment already differs", "refuse a newer database") but a first implementation would not exercise them. Each line names the test that pins it.

1. **A database written by a newer bgexplorer is refused before anything changes**: no collection created, no index dropped, no version rewritten, and a message saying which version it is at and what to do. Pinned by `TestNewerDatabase.test_is_refused_and_not_changed` (Task 3), `TestCheckSchema.test_newer_database_is_refused` (Task 4), `TestSchemaCli.test_newer_database_is_an_error_not_a_traceback` (Task 4) and `TestSchemaAtStart.test_refuses_to_start_on_a_newer_database` (Task 5).
2. **Several servers (gunicorn workers, containers) starting at once on an old database**: the migration runs once, nobody sees a half-migrated database, and nobody fails. Pinned by `TestSchemaVersion.test_servers_starting_together_on_an_old_database` and `TestMigrations.test_concurrent_processes_migrate_once` (Task 3).
3. **An index that cannot be built** (e.g. a unique index over data that already has duplicates) stops with a `SchemaError` naming the collection, and is tried again at the next start rather than being recorded as done. Pinned by `TestEnsureSchema.test_index_that_cannot_be_built_is_reported_and_retried` (Task 2).
4. **Things the models don't own are left alone**: `_id_`, collections no model uses, and indexes an administrator added by hand when `SCHEMA_DROP_STALE_INDEXES` is false (config or `FLASK_SCHEMA_DROP_STALE_INDEXES=false`). Pinned by `test_assembly_index_is_kept_and_id_index_and_foreign_collections_untouched` and `test_stale_indexes_can_be_kept` (Task 2), `test_stale_indexes_are_kept_if_configured` and `test_environment_can_keep_stale_indexes` (Task 5).
5. **A migration that raises, or a process that dies while migrating**, must not leave every later start waiting forever: a failed migration releases the lock and the version stays where it was; a lock left by a dead process expires after `LOCK_TIMEOUT` seconds. Pinned by `TestMigrations.test_failed_migration_keeps_version_and_releases_lock` and `test_takes_over_an_expired_lock` (Task 3).

---

## Decisions and findings

**Measured on a copy of the real database.** `bexplorer3_testing_cdms` was copied to a scratch database `bgx_plan01` (source_term 47,631 documents, hit_efficiency 4,202, component 816, emission_spec 126), the three known stale indexes were created or kept, and `version_info` was absent. With the code of Tasks 1-4:

| What | Result |
|---|---|
| Stale indexes found (all in `source_term`) | `assemblyPath_1`, `source.id_1`, `placement_ids_1` |
| `check_schema()` (dry run) | 0.011 s |
| First `ensure_schema()`: migration 0 -> 1, drop the 3 stale indexes | 0.042 s (0.051 s in an earlier run) |
| Second `ensure_schema()`: nothing to do | 0.011 s (0.015 s) |
| `check_schema()` afterwards | 0.009 s |
| Rebuilding all 41 declared indexes from nothing, on the copy | 7.454 s |
| `create_app` on an empty database (creates all declared indexes) | 1.667 s |

So the check done at every start costs about 10 ms on a current database; the one-off cost is dropping three indexes; and a deployment that lost its indexes would wait about 7 s for them to be rebuilt. Task 7 repeats the measurement and records the numbers again.

**The review note is wrong about one stale index.** It lists `component._cls_1_children.component_1` as stale. It isn't: `Assembly` (a subclass of `Component`, stored in the same `component` collection, `component.py:301`) declares `'indexes': ['children.component']`, which mongoengine builds as `_cls_1_children.component_1`. `Component` itself doesn't declare it, so only a sync that looks at every class of the collection sees that a model declares it. The sync therefore plans indexes per collection from the union of all owned classes' declarations and keeps it (`test_assembly_index_is_kept_and_id_index_and_foreign_collections_untouched`). Task 7 corrects the note.

**`source__id` has no index and doesn't need one.** The note asks to verify the `source__id` query at `sourceterm.py:261`. That branch of `find_sourceterms` is taken only when the argument is an `EmissionSource`; every caller (`blueprints.py:284` and `:681`, `signals.py:184`, `budget/terms.py:170`) passes a versioned document (the one being viewed, deleted or budgeted: a `Component`, `EmissionSpec` or `HitEfficiency`), never an `EmissionSource`, which is embedded in an `EmissionSpec` and has no page of its own. No other query uses `source__id` or `source.id`. The branch is dead, `source.id_1` is a leftover of an older design, and it is dropped. No index is added. (Removing the dead branch is a separate cleanup and not in this plan.)

**Where it runs.**
- `create_app` calls `ensure_schema(drop_stale_indexes=config['SCHEMA_DROP_STALE_INDEXES'])` right after `mongoengine.connect`, before anything reads the database (Task 5). Starting on a newer database raises `SchemaTooNewError` out of `create_app`, so gunicorn exits with the message.
- `bgexplorer-schema status` (dry run) and `bgexplorer-schema upgrade [--keep-stale-indexes]` (Task 4), for operators who run the commands before deploying, and as the only way to see what a server will do.
- The maintenance page shows `check_schema()` and has an **Update the schema** button (Task 6), which matters when `SCHEMA_DROP_STALE_INDEXES` is false and the start no longer drops indexes.

**Lock design.** The first process to find an old database takes a lock stored on the version document with one compare-and-swap `update_one` on `{'_id': 'schema', 'version': v, '$or': [{'lock': None}, {'lock.at': {'$lt': expired}}]}`. If it wins it migrates `v -> v+1`, writes the new version and clears the lock in one update; if it loses it polls every `POLL_SECONDS` (0.5 s) and re-reads the version. A lock older than `LOCK_TIMEOUT` (3600 s) is taken over. A migration that raises releases the lock and surfaces as `SchemaError`; the version is not advanced. A database with no `version_info` that holds no data of the models' is *fresh* and is marked current without running migrations; one that holds data is version 0 and runs the baseline migration `0 -> 1`. Two processes inserting the first version document at once are resolved by the unique `_id` (`DuplicateKeyError` is caught and the document re-read).

**Index sync design.**
- Indexes are read with pymongo's `index_information()`, not mongoengine's `list_indexes()`, because the latter creates the indexes it expects as a side effect.
- Declared indexes are compared by key, `unique`, `sparse` and `expireAfterSeconds`; a different key means a different index, and an existing index with different options is replaced.
- Every owned class has its own `ensure_indexes()` called, because mongoengine only creates the indexes of the class it is called on (`Assembly` is a subclass of `Component` in the same collection).
- New indexes are created *before* stale or replaced ones are dropped, so a collection is never without an index it needs while the server runs. `_id_` is never listed, and a collection is only touched if some owned model uses it.
- `IndexNotFound` (code 27) when dropping is ignored (another process got there first).
- A failure to build an index raises `SchemaError("Can't create the indexes of collection '<name>': ...")` and the version is not affected, so the next start tries again.
- `SCHEMA_DROP_STALE_INDEXES = False` only affects what happens at start. `bgexplorer-schema upgrade` drops unless given `--keep-stale-indexes`, and the maintenance button always drops.

## How a later plan adds a migration

Plans 2-6 that need a one-off data change do exactly this in `src/bgexplorer/models/schema.py`, and add a test in `tests/test_schema.py`'s `TestMigrations` style:

1. Change `SCHEMA_VERSION = 1` to `SCHEMA_VERSION = 2`.
2. Add, below `_baseline`, a function that takes the pymongo database and moves data from version 1 to 2:

```python
@migration(1)
def _example(db) -> None:
    # illustrative only: move a field in every document of a collection
    db['source_term'].update_many({'old_name': {'$exists': True}},
                                  {'$rename': {'old_name': 'new_name'}})
```

`_check_registry()` runs at the start of every `ensure_schema()` and `check_schema()` and raises `SchemaError` if there is no migration for some version below `SCHEMA_VERSION`, so forgetting step 2 fails every test that calls them (`TestMigrations` shows how a test registers its own migrations). A migration must be safe to run again, because a process that dies after the work but before the version is recorded runs it a second time.

---

## File Structure

| File | Responsibility |
|---|---|
| `src/bgexplorer/models/schema.py` (create) | everything of this plan: `SCHEMA_VERSION`, `owned_classes`, `declared_indexes`, `SchemaError`, `SchemaTooNewError`, `SchemaReport`, `migration`, `ensure_schema`, `check_schema` |
| `tests/test_schema.py` (create) | unit tests of the module, on the real MongoDB |
| `tests/test_schema_startup.py` (create) | `create_app` brings the schema up to date, or refuses |
| `tests/test_cli.py` (modify) | `TestSchemaCli` |
| `tests/test_admin.py` (modify) | `TestAdminSchema` |
| `src/bgexplorer/cli.py` (modify) | `schema_cli`, `schema_main` |
| `pyproject.toml` (modify) | the `bgexplorer-schema` script |
| `src/bgexplorer/application/app.py` (modify) | call `ensure_schema` in `create_app` |
| `src/bgexplorer/application/config_default.py` (modify) | `SCHEMA_DROP_STALE_INDEXES = True` |
| `src/bgexplorer/application/admin.py` (modify) | show the report, `sync_schema` route |
| `src/bgexplorer/application/templates/admin_maintenance.html` (modify) | the Schema section |
| `docs/cli.md`, `docs/admin.md` (modify) | the command, the maintenance item, the config setting |
| `docs/superpowers/notes/2026-11-19-prebeta-review.md` (modify, Task 7) | correct the stale-index claim |

`schema.py` is one module of about 370 lines. It is not split because its parts (discovery, plan, migrate, apply) share the same few types and are only used through `ensure_schema`/`check_schema`.

It imports `bgexplorer.versioning` and `bgexplorer.jobs.models` (relatively, with `# noqa: F401`) only so that every model class has been defined when `owned_classes()` walks `Document.__subclasses__()`; there is no import cycle because neither imports `models.schema`.

---

### Task 1: Discover the declared indexes

**Files:**
- Create: `src/bgexplorer/models/schema.py`
- Create: `tests/test_schema.py`

**Interfaces:**
- Consumes: mongoengine `Document._meta['index_specs']` and `_get_collection_name()`.
- Produces (used by Tasks 2-6):
  - `SCHEMA_VERSION: int = 1`, `INFO_COLLECTION = 'version_info'`, `SCHEMA_ID = 'schema'`, `LOCK_TIMEOUT: float`, `POLL_SECONDS: float`, `INDEX_NOT_FOUND = 27`
  - `Key = Tuple[Tuple[str, Any], ...]`, an index key as `(('field', direction), ...)`
  - `owned_classes() -> Dict[str, List[type]]`: collection name to the non-abstract `Document` subclasses of `bgexplorer.*` stored in it, base class first
  - `declared_indexes(classes: List[type]) -> Dict[Key, tuple]`: key to `(unique, sparse, expireAfterSeconds)`
  - `_existing_indexes(collection) -> Dict[Key, Tuple[str, tuple]]`: key to `(index name, options)`, without `_id_`
  - test helpers `SchemaTestCase` (fresh scratch database in `self.db`, `make_old_database()`, `index_names(collection)`)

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
data migrations and the indexes the models declare.

The version is kept in one document, `{_id: 'schema', version: N}`, in the
collection `version_info`. `ensure_schema` runs when the server starts (and
from `bgexplorer-schema upgrade`); it is safe to run in several processes at
once. A database with no such document is either new, and stamped with the
current version, or older than this module, and migrated from version 0.

To change the data layout: raise `SCHEMA_VERSION` by one and add a function
decorated with `@migration(<the old version>)`. To add, change or remove an
index, change the model's `meta`; the indexes are synchronised from it.
"""
import datetime
import logging
import time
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
INFO_COLLECTION = 'version_info'
SCHEMA_ID = 'schema'
# a migration whose process died is taken over after this long, so
# migrations must be safe to run again from the start
LOCK_TIMEOUT = 3600.0
POLL_SECONDS = 0.5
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

(`datetime`, `logging`, `time`, `uuid`, `dataclass`, `field`, `DuplicateKeyError` and `OperationFailure` are imported now and used in Tasks 2-3; flake8 reports them as unused until then, so don't run flake8 before Task 7.)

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
- Produces (used by Tasks 3-6):
  - `class SchemaError(RuntimeError)`
  - `SchemaReport` dataclass with `found: Optional[int]`, `version: int`, `fresh: bool`, `migrations: List[int]`, `created`, `replaced`, `dropped`, `kept: List[str]` (entries like `'source_term.placement_ids_1'`), `applied: bool = True`; property `changed -> bool`; method `lines() -> List[str]` (past tense when `applied`, else "Would ...")
  - `_plan_indexes(db, owned) -> List[_IndexPlan]`, `_record(plans, report, drop_stale)`, `_apply_indexes(db, plans, drop_stale)`
  - `ensure_schema(*, drop_stale_indexes: bool = True) -> SchemaReport`, index-only for now (Task 3 replaces the function)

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
        indexes = {name: self.index_names(name)
                   for name in self.db.list_collection_names()}
        report = ensure_schema()
        self.assertFalse(report.changed)
        self.assertEqual(len(report.lines()), 1)
        self.assertEqual({name: self.index_names(name)
                          for name in self.db.list_collection_names()},
                         indexes)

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
    """ What `ensure_schema` did, or what `check_schema` says it would do """
    # the version the database recorded, None if it recorded none
    found: Optional[int] = None
    # the version it is at afterwards
    version: Optional[int] = None
    # it had no data, so was marked as current without migrations
    fresh: bool = False
    # the `from_version` of each migration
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

### Task 3: Schema version, migrations and the lock

**Files:**
- Modify: `src/bgexplorer/models/schema.py` (replace the end)
- Modify: `tests/test_schema.py` (imports, append)

**Interfaces:**
- Consumes: everything from Tasks 1-2.
- Produces (used by Tasks 4-6, and by later plans):
  - `class SchemaTooNewError(SchemaError)` with `.found` and `.expected`; its message is "The database is at schema version N, but this bgexplorer only knows versions up to M. Run the bgexplorer that wrote it, or upgrade this one. The database has not been changed."
  - `migration(from_version: int)` decorator registering `(db) -> None`; `ValueError` on a second migration for the same version
  - `_baseline` registered for version 0
  - `ensure_schema(*, drop_stale_indexes: bool = True) -> SchemaReport` (final)
  - `_check_registry()`, `_record_version(db) -> Optional[int]`, `_has_data(db, owned) -> bool`, `_upgrade(db, owned, report)` (used by `check_schema` in Task 4)
  - `SchemaReport.found/version/fresh/migrations` are now filled in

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
    SCHEMA_VERSION, SchemaError, SchemaTooNewError, declared_indexes,
    ensure_schema, owned_classes)
from tests.dbutil import check_test_db, connect_test_db
```

Append to the end of the file, after two blank lines:

```python
def _info(db):
    return db['version_info'].find_one({'_id': 'schema'})


class TestSchemaVersion(SchemaTestCase):
    def test_new_database_is_marked_current_without_migrating(self):
        baseline = mock.Mock()
        with mock.patch.dict(schema._migrations, {0: baseline}):
            report = ensure_schema()
        baseline.assert_not_called()
        self.assertTrue(report.fresh)
        self.assertIsNone(report.found)
        self.assertEqual(report.version, SCHEMA_VERSION)
        self.assertEqual(report.migrations, [])
        self.assertEqual(_info(self.db)['version'], SCHEMA_VERSION)
        self.assertIsNone(_info(self.db)['lock'])

    def test_database_without_a_version_is_migrated_from_zero(self):
        stale = self.make_old_database()
        report = ensure_schema()
        self.assertFalse(report.fresh)
        self.assertIsNone(report.found)
        self.assertEqual(report.migrations, [0])
        self.assertEqual(_info(self.db)['version'], SCHEMA_VERSION)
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
        errors, reports = [], []

        def run():
            try:
                reports.append(ensure_schema())
            except Exception as e:  # reported by the assertion below
                errors.append(e)
        with mock.patch.object(schema, 'POLL_SECONDS', 0.02):
            threads = [threading.Thread(target=run) for _ in range(4)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
        self.assertEqual(errors, [])
        self.assertEqual(_info(self.db)['version'], SCHEMA_VERSION)
        self.assertEqual(sum(bool(r.migrations) for r in reports), 1)
        self.assertFalse(set(stale) & self.index_names('source_term'))
        self.assertIn('assemblyRoot_1', self.index_names('source_term'))


class TestNewerDatabase(SchemaTestCase):
    def setUp(self):
        super().setUp()
        self.stale = self.make_old_database()
        self.newer = {'_id': 'schema', 'version': SCHEMA_VERSION + 1,
                      'lock': None}
        self.db['version_info'].insert_one(dict(self.newer))

    def test_is_refused_and_not_changed(self):
        before = {name: self.index_names(name)
                  for name in self.db.list_collection_names()}
        with self.assertRaises(SchemaTooNewError) as caught:
            ensure_schema()
        message = str(caught.exception)
        self.assertIn(str(SCHEMA_VERSION + 1), message)
        self.assertIn(str(SCHEMA_VERSION), message)
        self.assertEqual(caught.exception.found, SCHEMA_VERSION + 1)
        self.assertEqual(_info(self.db), self.newer)
        self.assertEqual({name: self.index_names(name)
                          for name in self.db.list_collection_names()}, before)


class TestMigrations(SchemaTestCase):
    def setUp(self):
        super().setUp()
        self.calls = []
        self.at_version(1)

    def at_version(self, version, **extra):
        self.db['version_info'].replace_one(
            {'_id': 'schema'},
            {'_id': 'schema', 'version': version, 'lock': None, **extra},
            upsert=True)

    def migrations(self, *from_versions):
        """ Replace the migrations by ones that record that they ran, and
        raise SCHEMA_VERSION to follow the last of them
        """
        def make(v):
            def run(db):
                self.calls.append(v)
                db['migrated'].insert_one({'from': v})
            return run
        patched = {v: make(v) for v in from_versions}
        stack = mock.patch.dict(schema._migrations, patched)
        stack.start()
        self.addCleanup(stack.stop)
        version = mock.patch.object(
            schema, 'SCHEMA_VERSION', max(from_versions) + 1)
        version.start()
        self.addCleanup(version.stop)

    def test_pending_migrations_run_in_order_once(self):
        self.migrations(1, 2)
        report = ensure_schema()
        self.assertEqual(self.calls, [1, 2])
        self.assertEqual(report.migrations, [1, 2])
        self.assertEqual(_info(self.db)['version'], 3)
        ensure_schema()
        self.assertEqual(self.calls, [1, 2])

    def test_failed_migration_keeps_version_and_releases_lock(self):
        self.migrations(1)
        failing = mock.Mock(side_effect=ValueError('boom'))
        with mock.patch.dict(schema._migrations, {1: failing}):
            with self.assertRaisesRegex(SchemaError, 'version 1.*boom'):
                ensure_schema()
        info = _info(self.db)
        self.assertEqual(info['version'], 1)
        self.assertIsNone(info['lock'])
        ensure_schema()
        self.assertEqual(_info(self.db)['version'], 2)

    def test_waits_while_another_process_migrates(self):
        self.migrations(1)
        now = datetime.datetime.now(datetime.UTC).replace(tzinfo=None)
        self.at_version(1, lock={'owner': 'other', 'at': now})
        finish = threading.Timer(0.3, lambda: self.db['version_info'].update_one(
            {'_id': 'schema'}, {'$set': {'version': 2, 'lock': None}}))
        finish.start()
        self.addCleanup(finish.join)
        with mock.patch.object(schema, 'POLL_SECONDS', 0.02):
            report = ensure_schema()
        self.assertEqual(self.calls, [])
        self.assertEqual(report.migrations, [])
        self.assertEqual(_info(self.db)['version'], 2)

    def test_takes_over_an_expired_lock(self):
        self.migrations(1)
        long_ago = (datetime.datetime.now(datetime.UTC).replace(tzinfo=None)
                    - datetime.timedelta(seconds=schema.LOCK_TIMEOUT + 60))
        self.at_version(1, lock={'owner': 'dead', 'at': long_ago})
        report = ensure_schema()
        self.assertEqual(self.calls, [1])
        self.assertEqual(report.migrations, [1])
        self.assertIsNone(_info(self.db)['lock'])

    def test_concurrent_processes_migrate_once(self):
        self.migrations(1)
        original = schema._migrations[1]

        def migrate(db):
            threading.Event().wait(0.2)
            original(db)
        schema._migrations[1] = migrate
        errors, reports = [], []

        def run():
            try:
                reports.append(ensure_schema())
            except Exception as e:  # reported by the assertion below
                errors.append(e)
        with mock.patch.object(schema, 'POLL_SECONDS', 0.02):
            threads = [threading.Thread(target=run) for _ in range(3)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
        self.assertEqual(errors, [])
        self.assertEqual(self.calls, [1])
        self.assertEqual(sum(bool(r.migrations) for r in reports), 1)
        self.assertEqual(_info(self.db)['version'], 2)
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `env PYTHONPATH=src BGEXPLORER_TEST_MONGODB_URI=mongodb://127.0.0.1:27017/bgx_plan01_tests /home/agent/workspace/.venv/bin/python -m pytest tests/test_schema.py -v`
Expected: collection error `ImportError: cannot import name 'SCHEMA_VERSION' from 'bgexplorer.models.schema'`

- [ ] **Step 3: Write the implementation**

In `src/bgexplorer/models/schema.py` delete the whole index-only `ensure_schema` function at the end of the file (from `def ensure_schema(` to `return report`), then append, after two blank lines:

```python
# -------------------------------------------------------------- migrations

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


@migration(0)
def _baseline(db) -> None:
    """ Databases from before the schema had a version need no change to
    their data; their indexes are brought up to date after the migrations
    """


def _check_registry() -> None:
    missing = [v for v in range(SCHEMA_VERSION) if v not in _migrations]
    if missing:
        raise SchemaError(f"No migration from schema version(s) {missing}")


def _now() -> datetime.datetime:
    return datetime.datetime.now(datetime.UTC).replace(tzinfo=None)


def _has_data(db, owned: Dict[str, List[type]]) -> bool:
    return any(db[name].find_one({}, {'_id': 1}) is not None
               for name in owned)


def _record_version(db) -> Optional[int]:
    doc = db[INFO_COLLECTION].find_one({'_id': SCHEMA_ID})
    return None if doc is None else doc['version']


def _upgrade(db, owned: Dict[str, List[type]], report: SchemaReport) -> None:
    """ Run the migrations the database still needs, in only one process at
    a time: the process that wins the lock runs a migration and the others
    wait for it, then see that it is done
    """
    info = db[INFO_COLLECTION]
    owner = uuid.uuid4().hex
    while True:
        doc = info.find_one({'_id': SCHEMA_ID})
        if doc is None:
            fresh = not _has_data(db, owned)
            try:
                info.insert_one({'_id': SCHEMA_ID, 'lock': None,
                                 'version': SCHEMA_VERSION if fresh else 0,
                                 'updated': _now()})
                report.fresh = fresh
            except DuplicateKeyError:
                pass
            continue
        version = doc['version']
        if version > SCHEMA_VERSION:
            raise SchemaTooNewError(version, SCHEMA_VERSION)
        if version == SCHEMA_VERSION:
            return
        now = _now()
        expired = now - datetime.timedelta(seconds=LOCK_TIMEOUT)
        claimed = info.update_one(
            {'_id': SCHEMA_ID, 'version': version,
             '$or': [{'lock': None}, {'lock.at': {'$lt': expired}}]},
            {'$set': {'lock': {'owner': owner, 'at': now}}}).matched_count
        if not claimed:
            time.sleep(POLL_SECONDS)
            continue
        log.info("Migrating the database from schema version %d", version)
        try:
            _migrations[version](db)
        except BaseException as e:
            info.update_one({'_id': SCHEMA_ID, 'lock.owner': owner},
                            {'$set': {'lock': None}})
            if isinstance(e, Exception):
                raise SchemaError(f"The migration from schema version "
                                  f"{version} failed: {e}") from e
            raise
        info.update_one({'_id': SCHEMA_ID, 'lock.owner': owner},
                        {'$set': {'version': version + 1, 'lock': None,
                                  'updated': _now()}})
        report.migrations.append(version)


def ensure_schema(*, drop_stale_indexes: bool = True) -> SchemaReport:
    """ Bring the connected database up to `SCHEMA_VERSION`: run the
    migrations it needs, create the indexes that the models declare and, if
    `drop_stale_indexes`, drop the ones that no model declares from the
    collections that the models own. Safe to call in several processes at
    once, and cheap when there is nothing to do.

    Raises SchemaTooNewError, before changing anything, if the database is
    newer than this code, and SchemaError if it can't be brought up to date.
    """
    _check_registry()
    db = mongoengine.get_db()
    owned = owned_classes()
    report = SchemaReport(found=_record_version(db), version=SCHEMA_VERSION)
    _upgrade(db, owned, report)
    plans = _plan_indexes(db, owned)
    _record(plans, report, drop_stale_indexes)
    _apply_indexes(db, plans, drop_stale_indexes)
    return report
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `env PYTHONPATH=src BGEXPLORER_TEST_MONGODB_URI=mongodb://127.0.0.1:27017/bgx_plan01_tests /home/agent/workspace/.venv/bin/python -m pytest tests/test_schema.py -v`
Expected: 21 passed (the concurrency and lock tests wait for each other, so this takes up to a minute)

- [ ] **Step 5: Commit**

```bash
git add src/bgexplorer/models/schema.py tests/test_schema.py
git commit -m "Record a schema version, run migrations under a lock, refuse newer databases"
```

---

### Task 4: `check_schema` and the `bgexplorer-schema` command

**Files:**
- Modify: `src/bgexplorer/models/schema.py` (append)
- Modify: `tests/test_schema.py` (imports, append)
- Modify: `src/bgexplorer/cli.py`
- Modify: `tests/test_cli.py`
- Modify: `pyproject.toml`
- Modify: `docs/cli.md`

**Interfaces:**
- Consumes: `_check_registry`, `_record_version`, `_has_data`, `_plan_indexes`, `_record`, `SchemaReport`, `SchemaTooNewError`, `ensure_schema` from Tasks 1-3.
- Produces:
  - `check_schema() -> SchemaReport`: what `ensure_schema()` would do (with `drop_stale_indexes=True`), `applied=False`, changes nothing, raises `SchemaTooNewError`. Used by the CLI here and by the admin page in Task 6.
  - `schema_cli` click group (`status`, `upgrade [--keep-stale-indexes]`) and `schema_main()`, the `bgexplorer-schema` console script.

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
    SCHEMA_VERSION, SchemaError, SchemaTooNewError, check_schema,
    declared_indexes, ensure_schema, owned_classes)
from tests.dbutil import check_test_db, connect_test_db
```

Append to the end of `tests/test_schema.py`, after two blank lines:

```python
class TestCheckSchema(SchemaTestCase):
    def test_reports_without_changing_anything(self):
        stale = self.make_old_database()
        before = {name: self.index_names(name)
                  for name in self.db.list_collection_names()}
        report = check_schema()
        self.assertFalse(report.applied)
        self.assertEqual(report.migrations, [0])
        self.assertCountEqual(
            report.dropped, [f'source_term.{name}' for name in stale])
        self.assertTrue(any('Would drop' in line for line in report.lines()))
        self.assertIsNone(_info(self.db))
        self.assertEqual({name: self.index_names(name)
                          for name in self.db.list_collection_names()}, before)

    def test_new_database_needs_no_migration(self):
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

In `tests/test_cli.py` replace the line `from bgexplorer.cli import cli, versions_cli` with

```python
from bgexplorer.cli import cli, schema_cli, versions_cli
from bgexplorer.models.schema import SCHEMA_VERSION
```

and append to the end of `tests/test_cli.py`, after two blank lines:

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
        return CliRunner().invoke(
            schema_cli, ['--uri', TEST_MONGODB_URI, *args],
            env={'FLASK_SECRET_KEY': None, 'BGEXPLORER_CONFIG': None})

    def test_status_changes_nothing(self):
        result = self.invoke('status')
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertIn('Would run migration 0 -> 1', result.output)
        self.assertIn('Would drop index source_term.placement_ids_1',
                      result.output)
        self.assertIsNone(self.db['version_info'].find_one())
        self.assertIn('placement_ids_1',
                      self.db['source_term'].index_information())

    def test_upgrade_then_up_to_date(self):
        result = self.invoke('upgrade')
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertIn('Ran migration 0 -> 1', result.output)
        self.assertIn('Dropped index source_term.placement_ids_1',
                      result.output)
        self.assertNotIn('placement_ids_1',
                         self.db['source_term'].index_information())
        for command in ('upgrade', 'status'):
            result = self.invoke(command)
            self.assertEqual(result.exit_code, 0, result.output)
            self.assertIn('Up to date' if command == 'status'
                          else 'Already up to date', result.output)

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
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `env PYTHONPATH=src BGEXPLORER_TEST_MONGODB_URI=mongodb://127.0.0.1:27017/bgx_plan01_tests /home/agent/workspace/.venv/bin/python -m pytest tests/test_schema.py -v`
Expected: collection error `ImportError: cannot import name 'check_schema' from 'bgexplorer.models.schema'`

Run: `env PYTHONPATH=src BGEXPLORER_TEST_MONGODB_URI=mongodb://127.0.0.1:27017/bgx_plan01_tests /home/agent/workspace/.venv/bin/python -m pytest tests/test_cli.py -v`
Expected: collection error `ImportError: cannot import name 'schema_cli' from 'bgexplorer.cli'`

- [ ] **Step 3: Write the implementation**

Append to the end of `src/bgexplorer/models/schema.py`, after two blank lines:

```python
def check_schema() -> SchemaReport:
    """ What `ensure_schema()` would do to the connected database, without
    changing anything. Raises SchemaTooNewError like `ensure_schema`.
    """
    _check_registry()
    db = mongoengine.get_db()
    owned = owned_classes()
    found = _record_version(db)
    report = SchemaReport(found=found, version=SCHEMA_VERSION, applied=False)
    if found is None:
        report.fresh = not _has_data(db, owned)
        found = SCHEMA_VERSION if report.fresh else 0
    elif found > SCHEMA_VERSION:
        raise SchemaTooNewError(found, SCHEMA_VERSION)
    report.migrations = list(range(found, SCHEMA_VERSION))
    _record(_plan_indexes(db, owned), report, drop_stale=True)
    return report
```

In `src/bgexplorer/cli.py`:

1. In the module docstring, after the line `    bgexplorer-jobs [--uri URI] list` add:

```
    bgexplorer-schema [--uri URI] status
    bgexplorer-schema [--uri URI] upgrade
```

2. After the line `from .models.users import User, Role` add:

```python
from .models.schema import SchemaError, check_schema, ensure_schema
```

3. Immediately above `def main():` (after `clear_jobs`) insert:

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
    if not report.changed:
        click.echo("Up to date")


@schema_cli.command('upgrade')
@click.option('--keep-stale-indexes', is_flag=True,
              help="Don't drop indexes that no model declares")
def schema_upgrade(keep_stale_indexes):
    """ Run pending migrations and bring the indexes in line with the
    models. The server does this at start; use this to do it, or to see it
    done, before starting.
    """
    try:
        report = ensure_schema(drop_stale_indexes=not keep_stale_indexes)
    except SchemaError as e:
        raise click.ClickException(str(e))
    for line in report.lines():
        click.echo(line)
    if not report.changed:
        click.echo("Already up to date")


```

4. After `jobs_main` add (keeping two blank lines between functions):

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
- `upgrade` runs the pending migrations, creates the indexes that the models
  declare and drops the ones that no model declares. With
  `--keep-stale-indexes` it doesn't drop any.

The server does the same when it starts, so you only need this to see what a
new version will do before you deploy it. A database that was written by a
newer bgexplorer is refused, and left unchanged, by both. Collections that
bgexplorer doesn't use, and the `_id` index, are never touched.
````

- [ ] **Step 4: Run the tests to verify they pass**

Run: `env PYTHONPATH=src BGEXPLORER_TEST_MONGODB_URI=mongodb://127.0.0.1:27017/bgx_plan01_tests /home/agent/workspace/.venv/bin/python -m pytest tests/test_schema.py -v`
Expected: 24 passed

Run: `env PYTHONPATH=src BGEXPLORER_TEST_MONGODB_URI=mongodb://127.0.0.1:27017/bgx_plan01_tests /home/agent/workspace/.venv/bin/python -m pytest tests/test_cli.py -v`
Expected: all of `test_cli.py` passes, including the 4 tests of `TestSchemaCli`

- [ ] **Step 5: Commit**

```bash
git add src/bgexplorer/models/schema.py src/bgexplorer/cli.py pyproject.toml docs/cli.md tests/test_schema.py tests/test_cli.py
git commit -m "Add check_schema and the bgexplorer-schema command"
```

---

### Task 5: Run it when the server starts

**Files:**
- Modify: `src/bgexplorer/application/app.py`
- Modify: `src/bgexplorer/application/config_default.py`
- Create: `tests/test_schema_startup.py`
- Modify: `docs/admin.md`

**Interfaces:**
- Consumes: `ensure_schema`, `SchemaReport.changed`, `SchemaReport.lines()`, `SchemaTooNewError` from Tasks 2-3.
- Produces: config key `SCHEMA_DROP_STALE_INDEXES` (default `True`, also `FLASK_SCHEMA_DROP_STALE_INDEXES`); `create_app` raises `SchemaTooNewError` on a newer database.

- [ ] **Step 1: Write the failing tests**

Create `tests/test_schema_startup.py` with:

```python
""" The schema is brought up to date when the application starts """
import os
import unittest
from unittest import mock

import mongoengine
import pymongo

from bgexplorer.application.app import create_app
from bgexplorer.models.schema import SCHEMA_VERSION, SchemaTooNewError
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

    def test_new_database_is_marked_current_with_indexes(self):
        create_app(config=self.config)
        self.assertEqual(self.db['version_info'].find_one()['version'],
                         SCHEMA_VERSION)
        self.assertIn('slot_1', self.db['jobs'].index_information())

    def test_old_database_loses_its_stale_indexes(self):
        self.make_old_database()
        create_app(config=self.config)
        names = self.db['source_term'].index_information()
        self.assertNotIn('placement_ids_1', names)
        self.assertIn('assemblyRoot_1', names)
        self.assertEqual(self.db['version_info'].find_one()['version'],
                         SCHEMA_VERSION)

    def test_stale_indexes_are_kept_if_configured(self):
        self.make_old_database()
        create_app(config={**self.config, 'SCHEMA_DROP_STALE_INDEXES': False})
        self.assertIn('placement_ids_1',
                      self.db['source_term'].index_information())
        self.assertIn('assemblyRoot_1',
                      self.db['source_term'].index_information())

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
        with self.assertRaisesRegex(SchemaTooNewError,
                                    f'version {SCHEMA_VERSION + 1}'):
            create_app(config=self.config)
        self.assertCountEqual(self.db.list_collection_names(),
                              ['user', 'source_term', 'version_info'])
        self.assertIn('placement_ids_1',
                      self.db['source_term'].index_information())
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `env PYTHONPATH=src BGEXPLORER_TEST_MONGODB_URI=mongodb://127.0.0.1:27017/bgx_plan01_tests /home/agent/workspace/.venv/bin/python -m pytest tests/test_schema_startup.py -v`
Expected: 4 failed and 1 passed. `test_environment_can_keep_stale_indexes` passes already, vacuously, because nothing drops indexes yet; the other four fail on missing `version_info`, a stale index that is still there, or `SchemaTooNewError` not raised.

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
    # refuses to start on a database written by a newer bgexplorer
    report = ensure_schema(drop_stale_indexes=app.config.get(
        'SCHEMA_DROP_STALE_INDEXES', True))
    if report.changed:
        for line in report.lines():
            log.info(line)
```

In `src/bgexplorer/application/config_default.py`, after the line `SECRET_KEY = None` add:

```python
# At start, indexes that no model declares are dropped from the collections
# bgexplorer owns, so that they don't slow writes. Set False to keep them, e.g.
# if you added your own. This only changes what happens at start: the
# maintenance page and `bgexplorer-schema upgrade` still offer to drop them.
SCHEMA_DROP_STALE_INDEXES = True
```

In `docs/admin.md`, in the settings table, after the `FLASK_JOBS_FILES_DIR` row add:

```markdown
| `FLASK_SCHEMA_DROP_STALE_INDEXES` | `true` | at start, drop indexes that no bgexplorer model declares from bgexplorer's collections; `false` keeps them |
```

- [ ] **Step 4: Run the tests to verify they pass, and the app tests**

Run: `env PYTHONPATH=src BGEXPLORER_TEST_MONGODB_URI=mongodb://127.0.0.1:27017/bgx_plan01_tests /home/agent/workspace/.venv/bin/python -m pytest tests/test_schema_startup.py -v`
Expected: 5 passed

Run: `env PYTHONPATH=src BGEXPLORER_TEST_MONGODB_URI=mongodb://127.0.0.1:27017/bgx_plan01_tests /home/agent/workspace/.venv/bin/python -m pytest tests/test_app.py tests/test_admin.py tests/test_cli.py tests/test_api_versions.py -v`
Expected: all pass (some skipped), about 40 s. Every one of them now runs `ensure_schema` in `create_app`, which is the regression check that nothing else depended on indexes that are now dropped.

- [ ] **Step 5: Commit**

```bash
git add src/bgexplorer/application/app.py src/bgexplorer/application/config_default.py tests/test_schema_startup.py docs/admin.md
git commit -m "Bring the schema up to date when the server starts"
```

---

### Task 6: Show the schema on the maintenance page

**Files:**
- Modify: `src/bgexplorer/application/admin.py`
- Modify: `src/bgexplorer/application/templates/admin_maintenance.html`
- Modify: `tests/test_admin.py`
- Modify: `docs/admin.md`

**Interfaces:**
- Consumes: `check_schema() -> SchemaReport`, `ensure_schema()`, `SchemaError` from Tasks 2-4.
- Produces: endpoint `admin.sync_schema` (`POST /maintenance/schema`, site admins only like the rest of the blueprint); the maintenance template variable `schema_report` (a `SchemaReport` or `None`).

- [ ] **Step 1: Write the failing test**

Append to the end of `tests/test_admin.py`, after two blank lines (no new imports needed):

```python
class TestAdminSchema(AppTestCase):
    def test_stale_index_is_listed_and_can_be_dropped(self):
        collection = SourceTerm._get_collection()
        collection.create_index('placement_ids')
        page = self.html(self.client.get(
            self.url('admin.maintenance_page')))
        self.assertIn('id="syncschema"', page)
        self.assertIn('Would drop index source_term.placement_ids_1', page)
        response = self.client.post(self.url('admin.sync_schema'),
                                    follow_redirects=True)
        self.assertEqual(response.status_code, 200)
        page = self.html(response)
        self.assertIn('Schema is up to date', page)
        self.assertNotIn('placement_ids_1', collection.index_information())
        self.assertIn('id="schemainsync"', page)
        self.assertNotIn('id="syncschema"', page)
```

- [ ] **Step 2: Run the test to verify it fails**

Run: `env PYTHONPATH=src BGEXPLORER_TEST_MONGODB_URI=mongodb://127.0.0.1:27017/bgx_plan01_tests /home/agent/workspace/.venv/bin/python -m pytest tests/test_admin.py -k TestAdminSchema -v`
Expected: FAIL with `AssertionError: 'id="syncschema"' not found in ...`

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
            flask.flash(f"Schema is up to date: {len(report.created)} "
                        f"index(es) created, {len(report.replaced)} "
                        f"replaced, {len(report.dropped)} dropped",
                        'success')
        return flask.redirect(flask.url_for('.maintenance_page'))

```

In `src/bgexplorer/application/templates/admin_maintenance.html`, between the end of the `clearcache` form (`</form>`) and `<h2>Versions</h2>`, insert:

```html
<h2>Schema</h2>
{% if schema_report %}
{% set lines = schema_report.lines() %}
<p id="schemaversion">{{ lines[0] }}</p>
{% if schema_report.changed %}
<ul id="schemapending">
    {% for line in lines[1:] %}<li>{{ line }}</li>{% endfor %}
</ul>
<form method="POST" id="syncschema" action="{{ url_for('admin.sync_schema') }}" class="mb-4">
    <input type="hidden" name="csrf_token" value="{{ csrf_token() }}">
    <button type="submit" class="btn btn-warning">Update the schema</button>
    <span class="form-text">The server does this when it starts. Dropping an index never changes data.</span>
</form>
{% else %}
<p id="schemainsync">The indexes match the models.</p>
{% endif %}
{% endif %}

```

In `docs/admin.md`, in the Maintenance list, after the **Clear calculation cache** bullet (which ends `recalculated when next viewed.`) add:

```markdown
- **Schema**: the version of the database's schema and the changes the server
  would make to it: migrations to run, and indexes to create, replace or drop.
  **Update the schema** makes them. The server does this itself when it starts,
  and refuses to start on a database written by a newer bgexplorer; see
  [bgexplorer-schema](cli.html#bgexplorer-schema) for the command line.
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `env PYTHONPATH=src BGEXPLORER_TEST_MONGODB_URI=mongodb://127.0.0.1:27017/bgx_plan01_tests /home/agent/workspace/.venv/bin/python -m pytest tests/test_admin.py -v`
Expected: all pass, including `TestAdminSchema.test_stale_index_is_listed_and_can_be_dropped`

- [ ] **Step 5: Commit**

```bash
git add src/bgexplorer/application/admin.py src/bgexplorer/application/templates/admin_maintenance.html tests/test_admin.py docs/admin.md
git commit -m "Show the schema on the maintenance page, with an update button"
```

---

### Task 7: Verify on real data, correct the note, run everything once

**Files:**
- Modify: `docs/superpowers/notes/2026-11-19-prebeta-review.md` (lines 151-153)
- Modify: this plan's measurement table, if the numbers differ

**Interfaces:**
- Consumes: the finished feature of Tasks 1-6.
- Produces: nothing for other plans; they rely on `SCHEMA_VERSION`, `ensure_schema` and `migration` as listed in the overview.

- [ ] **Step 1: Measure on a copy of the real database**

Create the file `/tmp/measure_schema.py` (any scratch path outside the repository) with:

```python
"""Usage: measure_schema.py DB -- Task 7's measurement, on a database copy"""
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
                    ('check after', schema.check_schema)):
    start = time.perf_counter()
    report = call()
    took = time.perf_counter() - start
    print(f'--- {label}: {took:.3f} s')
    print('\n'.join(report.lines()))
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
Expected: the first line lists the document counts; `check` and the second `ensure` report "Up to date"-style output with no changes after the first one; the first `ensure` runs migration 0 -> 1 and drops `source_term.assemblyPath_1`, `source_term.source.id_1` and `source_term.placement_ids_1` (and nothing else); each call takes well under 0.1 s. If the numbers differ much from the table under "Decisions and findings", replace the table's numbers. Then drop the scratch database `bgx_plan01` and delete the two scratch files.

- [ ] **Step 2: Correct the review note**

In `docs/superpowers/notes/2026-11-19-prebeta-review.md` replace lines 151-153 (from `` and drops indexes not in `meta`. `` through `` Verify `source__id` query ... still has an index. ``) with:

```markdown
   and drops indexes not in `meta`. Stale indexes already exist in real DBs (`source_term`: `assemblyPath_1`, `placement_ids_1`, `source.id_1`), so every
   deployment already differs. (`component._cls_1_children.component_1` is declared by `Assembly` and is not stale.) The same step is where one-time
   backfills (term stamps) belong, and where legacy `.npz` array decoding could be retired. The `source__id` query (`sourceterm.py:261`) is dead
   code: nothing passes an `EmissionSource`, so `source.id_1` is dropped and no index is added. Implemented: `models/schema.py`, plan 1.
```

(Keep the line breaks of the surrounding text; the point is the three corrections.)

- [ ] **Step 3: Run the new tests together, then the whole suite once**

Run: `env PYTHONPATH=src BGEXPLORER_TEST_MONGODB_URI=mongodb://127.0.0.1:27017/bgx_plan01_tests /home/agent/workspace/.venv/bin/python -m pytest tests/test_schema.py tests/test_schema_startup.py -v`
Expected: 29 passed

Run (one session, about 14 minutes; nothing else may use the test database meanwhile): `env PYTHONPATH=src BGEXPLORER_TEST_MONGODB_URI=mongodb://127.0.0.1:27017/bgx_plan01_tests /home/agent/workspace/.venv/bin/python -m pytest tests -q`
Expected: no failures. The suite is slightly slower than before because every `create_app` on an emptied database now builds the declared indexes (about 1.7 s, which the lazy first-use creation paid before anyway); note the new total next to the old 14 minutes in the commit message.

- [ ] **Step 4: Lint**

Run: `/home/agent/workspace/.venv/bin/python -m flake8 src/bgexplorer/models/schema.py src/bgexplorer/cli.py src/bgexplorer/application/app.py src/bgexplorer/application/admin.py tests/test_schema.py tests/test_schema_startup.py tests/test_cli.py tests/test_admin.py`
Expected: no output. (If the repository has no flake8 configuration the default line length of 79 applies; the code above fits.)

- [ ] **Step 5: Commit**

```bash
git add docs/superpowers/notes/2026-11-19-prebeta-review.md
git commit -m "Record the schema measurements and correct the review note"
```

---

## Open questions for the user

1. **An index that cannot be built stops the server.** A unique index over duplicate data raises `SchemaError` out of `create_app`. The alternative is to log it and start anyway, which hides a broken guarantee. This plan refuses; say if you prefer a warning.
2. **A database user without the `dropIndex` privilege** gets a raw `OperationFailure` at start. The workaround is `FLASK_SCHEMA_DROP_STALE_INDEXES=false`; it could instead be turned into a `SchemaError` with that advice. Not done, since no deployment is known to restrict it.
3. **Every worker runs `ensure_schema` at start.** It is about 10 ms and lock-protected, so this is harmless, but a deployment might rather run `bgexplorer-schema upgrade` once before the workers start. Both work.
4. **Cold start of an empty database now costs about 1.7 s** (the declared indexes are built at start instead of at first use), and a deployment that lost its indexes waits about 7 s for them.
5. **With `SCHEMA_DROP_STALE_INDEXES=false` the maintenance page still lists the stale indexes** as "Would drop ..." and offers the button. That is intended (it is the only place to drop them later) but may look like a warning to someone who kept them on purpose.
6. **The review note was wrong about `component._cls_1_children.component_1`** (it is `Assembly`'s declared index). Task 7 corrects the note.

## Self-review

**Spec coverage** (review note section 3 item 2 and section 6 step 2, overview contract table):
- one-document `version_info` collection with `_id: 'schema'`: Tasks 1 and 3 (`INFO_COLLECTION`, `SCHEMA_ID`, `_record_version`).
- `ensure_indexes` and dropping indexes not in `meta`: Task 2.
- a startup function: Tasks 3 and 5 (`ensure_schema` in `create_app`).
- a home for one-time backfills and `@migration(from_version)`: Task 3 and "How a later plan adds a migration".
- verify the `source__id` index: "Decisions and findings" (dead branch, no index).
- refuse a newer database: Tasks 3-6.
- CLI and admin page: Tasks 4 and 6.
- measure on a copy of `bexplorer3_testing_cdms`: "Decisions and findings" and Task 7.
- contract rows `SCHEMA_VERSION`, `ensure_schema(*, drop_stale_indexes: bool = True) -> SchemaReport`, `@migration(from_version)`: unchanged. Extras not in the table (`check_schema`, `SchemaError`, `SchemaTooNewError`, `declared_indexes`, `owned_classes`) are additions only.

**Placeholder scan:** every code step contains the code; the code blocks of Tasks 1-6 are the ones that were run against the real MongoDB, with the fail-first and pass results quoted in each task. The one illustrative snippet (`_example` under "How a later plan adds a migration") is labelled as such and is not a task step.

**Type consistency:** `SchemaReport` fields (`found`, `version`, `fresh`, `migrations`, `created`, `replaced`, `dropped`, `kept`, `applied`) are the ones used by `check_schema`, `lines()`, the CLI, the admin route and the tests; `ensure_schema` keeps the keyword-only `drop_stale_indexes` of the overview; `_record_version` returns `Optional[int]` and is consumed that way in `ensure_schema` and `check_schema`; `Key` and the `(unique, sparse, expireAfterSeconds)` option tuple are the same in `declared_indexes` and `_existing_indexes`.

**Review Focus:** all five lines name a test in the task that owns the code.
