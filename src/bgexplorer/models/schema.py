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
