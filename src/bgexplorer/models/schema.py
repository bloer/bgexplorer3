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
SCHEMA_VERSION = 3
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
        # a database with no recorded version gets one
        return bool(self.found is None or self.migrations or self.created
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
        elif self.found is None:
            lines.append(
                f"No version was recorded, so the database is taken to be "
                f"at the baseline version {BASELINE_VERSION}")
        lines += [f"{say('Ran', 'Would run')} migration {v} -> {v + 1}"
                  for v in self.migrations]
        for items, past, future in (
                (self.created, 'Created', 'Would create'),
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


# ------------------------------------------------- the migrations themselves

@migration(1)
def add_spectra_digest(db):
    """ 1 -> 2: store `spectra_digest` on hit efficiencies and drop the
    stored attachment thumbnails. Re-runnable; leaves `modified` and
    `revision` alone, and migrates every stored copy in every version.

    Works on the raw collections, not on the document classes, so that later
    changes to the models can't change what it does. The one thing it takes
    from the application is how a stored spectrum is decoded and hashed.
    """
    from .fields import HistogramField
    from .hiteff import spectrum_digest
    spectrum = HistogramField(allownone=True)
    coll = db['hit_efficiency']
    for doc in coll.find({'spectra_digest': {'$exists': False}},
                         {'spectra': 1}):
        digest = {name: spectrum_digest(None if value is None
                                        else spectrum.to_python(value))
                  for name, value in (doc.get('spectra') or {}).items()}
        coll.update_one({'_id': doc['_id']},
                        {'$set': {'spectra_digest': digest}})
    for name in ('component', 'emission_spec', 'activated_material'):
        db[name].update_many({'attachments.thumbnail': {'$exists': True}},
                             {'$unset': {'attachments.$[].thumbnail': ''}})


@migration(2)
def add_spectra_keys(db):
    """ 2 -> 3: store `spectra_keys` on every hit efficiency that has none (or
    has null, which now means that the names are not known). Re-runnable;
    leaves everything else alone, `modified` and `revision` included, and
    migrates every stored copy in every version. Done by the server, so no
    spectrum is read into this process.
    """
    db['hit_efficiency'].update_many(
        {'spectra_keys': None},
        [{'$set': {'spectra_keys': {'$map': {
            'input': {'$objectToArray': {'$ifNull': ['$spectra', {}]}},
            'in': '$$this.k'}}}}])
