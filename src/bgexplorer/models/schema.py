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
