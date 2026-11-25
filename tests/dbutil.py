""" Shared MongoDB connection handling for tests

Tests run against a real mongod, since mongomock doesn't support the
$merge aggregations used by version control. Set
BGEXPLORER_TEST_MONGODB_URI to choose the server and database (all
collections in it will be dropped!). If the server can't be reached, tests
that need it are skipped, unless BGEXPLORER_TEST_REQUIRE_DB is set, in which
case they fail.

The tests create and drop many collections. Give mongod enough file
descriptors or it will crash with "Too many open files", e.g.
    docker run -d --ulimit nofile=64000:64000 -p 127.0.0.1:27017:27017 mongo
"""
import os
import unittest
from mongoengine import connect, disconnect
from pymongo.errors import PyMongoError

TEST_MONGODB_URI = os.environ.get(
    'BGEXPLORER_TEST_MONGODB_URI',
    'mongodb://127.0.0.1:27017/bgexplorer3_unittest')
if bool(os.environ.get('BGEXPLORER_TEST_DBURI_APPENDWORKER', False)):
    WORKER = os.environ.get('PYTEST_XDIST_WORKER', '')
    if WORKER:
        TEST_MONGODB_URI = f'{TEST_MONGODB_URI}_{WORKER}'
REQUIRE_DB = bool(os.environ.get('BGEXPLORER_TEST_REQUIRE_DB'))

# only wait for the server timeout once per test run
_unavailable = None


def check_test_db():
    """ Raise unittest.SkipTest if the test database can't be reached """
    global _unavailable
    if _unavailable is None:
        try:
            connect_test_db(check=False).admin.command('ping')
            _unavailable = ''
        except PyMongoError as e:
            _unavailable = f"MongoDB not available at {TEST_MONGODB_URI}: {e}"
        finally:
            disconnect()
    if _unavailable:
        if REQUIRE_DB:
            raise RuntimeError(_unavailable)
        raise unittest.SkipTest(_unavailable)


def reset_collections(*classes):
    """ Empty the collections of the given document classes. Much faster than
    `drop_collection`, which also throws away the indexes. Indexes are
    ensured again in case another test dropped the database.
    """
    for cls in classes:
        cls._get_collection().delete_many({})
        cls.ensure_indexes()


def reset_versioned():
    """ Empty everything that holds versions: records, settings, events and
    every versioned document class
    """
    from bgexplorer.versioning.verdoc import versioned_classes
    from bgexplorer.versioning.record import VersionRecord
    from bgexplorer.versioning.history import VersionEvent
    from bgexplorer.models.settings import VersionSettings
    reset_collections(VersionRecord, VersionSettings, VersionEvent,
                      *versioned_classes())


def connect_test_db(check=True):
    """ Connect mongoengine to the test database. If `check`, first make sure
    it's available, see `check_test_db`
    """
    if check:
        check_test_db()
    return connect(host=TEST_MONGODB_URI, uuidRepresentation='standard',
                   serverSelectionTimeoutMS=2000)
