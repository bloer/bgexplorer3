""" Export a whole version to a file, and import it as a new version

The file is a gzipped tar archive of:
    manifest.json: what the file holds, see `configure`
    <collection>.jsonl: one MongoDB Extended JSON document per line, for each
        versioned class except those whose documents are derived from the
        others, which receivers of `hooks.version_imported` rebuild

Documents keep their `original_id`, so the imported version's items are the
same items as the exported ones, and references between them still work.
Each copy gets a new `_id`, and belongs only to the imported version.
"""
import datetime
import io
import json
import logging
import tarfile
import tempfile
from typing import IO, Dict, Iterable, List, Optional

from bson import ObjectId, json_util
from mongoengine.base import get_document
from mongoengine.errors import (ValidationError, InvalidDocumentError,
                                NotUniqueError, FieldDoesNotExist)

from . import control as vc
from . import hooks
from .history import EventAction, log_event
from .locks import new_lock, holding
from .record import VersionRecord, get_record
from .verdoc import current_user_name, primary_classes
from .diff import find_refs
log = logging.getLogger(__name__)

FORMAT_VERSION = 1
# the manifest's 'format', and who wrote the file, see `configure`
_format = dict(name='version-archive', producer=None, producer_version=None)
MANIFEST_NAME = 'manifest.json'
# fields that identify a copy in its database
COPY_FIELDS = ('_id', 'version_tags')
JSON_OPTIONS = json_util.RELAXED_JSON_OPTIONS
INSERT_BATCH = 500
# report at most this many problems with a file
MAX_PROBLEMS = 20


def configure(format_name: str, producer: Optional[str] = None,
              producer_version: Optional[str] = None) -> None:
    """ Name the file format, so that only files written by applications that
    use the same name are read, and record who wrote them in the manifest
    """
    _format.update(name=format_name, producer=producer,
                   producer_version=producer_version)


class VersionFileError(ValueError):
    """ Raised when a version file can't be imported. `problems` lists the
    reasons
    """
    def __init__(self, message: str, problems: Optional[List[str]] = None):
        super().__init__(message)
        self.problems = problems or []


def _classes() -> Dict[str, type]:
    """ {tar member name: class} for the exported classes """
    return {f"{cls._get_collection_name()}.jsonl": cls
            for cls in primary_classes()}


def _add_member(tar: tarfile.TarFile, name: str, fileobj: IO[bytes],
                size: int) -> None:
    info = tarfile.TarInfo(name)
    info.size = size
    info.mtime = int(datetime.datetime.now().timestamp())
    info.mode = 0o644
    fileobj.seek(0)
    tar.addfile(info, fileobj)


def write_version_file(fileobj: IO[bytes], version_tag: str,
                       sons: Dict[type, Iterable[dict]],
                       description: Optional[str] = None) -> dict:
    """ Write a version file to `fileobj` holding `sons`, {class: documents
    as dicts, as `to_mongo` returns them}, for the classes `export_version`
    writes. `version_tag` names what the file was made from. Returns the
    manifest. Raises ValueError for any other class
    """
    classes = _classes()
    if unknown := [cls.__name__ for cls in sons if cls not in classes.values()]:
        raise ValueError(f"Not a class the file holds: {', '.join(unknown)}")
    counts = {}
    with tarfile.open(fileobj=fileobj, mode='w|gz') as tar:
        for name, cls in classes.items():
            count = 0
            with tempfile.SpooledTemporaryFile(max_size=2**24) as tmp:
                for son in sons.get(cls, ()):
                    son = {k: v for k, v in son.items()
                           if k not in COPY_FIELDS}
                    tmp.write(json_util.dumps(son, json_options=JSON_OPTIONS)
                              .encode() + b'\n')
                    count += 1
                _add_member(tar, name, tmp, tmp.tell())
            counts[cls.__name__] = count
        manifest = dict(format=_format['name'],
                        format_version=FORMAT_VERSION,
                        producer=_format['producer'],
                        producer_version=_format['producer_version'],
                        version_tag=version_tag, description=description,
                        exported=datetime.datetime.now().isoformat(
                            timespec='seconds'),
                        counts=counts)
        data = json.dumps(manifest, indent=1).encode()
        _add_member(tar, MANIFEST_NAME, io.BytesIO(data), len(data))
    return manifest


def export_version(version_tag: str, fileobj: IO[bytes]) -> dict:
    """ Write `version_tag` to `fileobj` as a gzipped tar archive. Returns
    the manifest. Raises KeyError if the version doesn't exist
    """
    vc.verify_version(version_tag)
    manifest = write_version_file(
        fileobj, version_tag,
        {cls: cls._get_collection().find({'version_tags': version_tag}
                                         ).sort('original_id')
         for cls in _classes().values()},
        get_record(version_tag).description)
    log.info(f"Exported version '{version_tag}': {manifest['counts']}")
    return manifest


def read_version_file(fileobj: IO[bytes]) -> tuple:
    """ Read and check a version file without changing the database.
    Returns (manifest, {class: [raw documents]}). Raises
    VersionFileError listing everything wrong with it
    """
    classes = _classes()
    members = {}
    try:
        with tarfile.open(fileobj=fileobj, mode='r|*') as tar:
            for member in tar:
                if member.name in members:
                    raise VersionFileError(f"'{member.name}' is in the file "
                                           "twice")
                allowed = set(classes) | {MANIFEST_NAME}
                if not member.isfile() or member.name not in allowed:
                    raise VersionFileError(
                        f"Unexpected '{member.name}' in the file. It may "
                        f"hold only {', '.join(sorted(allowed))}, at the top "
                        "level (no folder)")
                members[member.name] = tar.extractfile(member).read()
    except (tarfile.TarError, EOFError, OSError) as e:
        raise VersionFileError(f"Not a version file: {e}") from e
    if MANIFEST_NAME not in members:
        raise VersionFileError(f"Not a version file: no {MANIFEST_NAME}")
    try:
        manifest = json.loads(members.pop(MANIFEST_NAME))
    except (ValueError, UnicodeDecodeError, RecursionError) as e:
        raise VersionFileError(f"Not a version file: {e}") from e
    if not isinstance(manifest, dict) \
            or manifest.get('format') != _format['name']:
        raise VersionFileError("Not a version file: unknown format")
    if not isinstance(manifest.get('counts', {}), dict):
        raise VersionFileError(
            "Not a version file: 'counts' must be an object")
    fileversion = manifest.get('format_version')
    if not isinstance(fileversion, int) or fileversion > FORMAT_VERSION:
        raise VersionFileError(f"The file has format version {fileversion}; "
                               f"this server reads up to {FORMAT_VERSION}")

    problems = []
    docs = {}
    for name, cls in classes.items():
        docs[cls] = []
        seen = set()
        for lineno, line in enumerate(members.get(name, b'').splitlines(), 1):
            where = f"{name} line {lineno}"
            if not line.strip():
                continue
            try:
                son = json_util.loads(line)
            except (ValueError, UnicodeDecodeError, RecursionError) as e:
                problems.append(f"{where}: not valid JSON ({e})")
                continue
            if not isinstance(son, dict):
                problems.append(f"{where}: not a JSON object")
                continue
            clsname = son.get('_cls', cls._class_name)
            if clsname not in cls._subclasses:
                problems.append(f"{where}: a {clsname} isn't a "
                                f"{cls.__name__}")
                continue
            original_id = son.get('original_id')
            if not isinstance(original_id, ObjectId):
                problems.append(f"{where}: no original_id")
                continue
            if original_id in seen:
                problems.append(f"{where}: {original_id} is in the file "
                                "twice")
                continue
            seen.add(original_id)
            for key in COPY_FIELDS:
                son.pop(key, None)
            try:
                doc = get_document(clsname)._from_son(dict(son))
                doc.validate(clean=False)
            except (ValidationError, InvalidDocumentError, FieldDoesNotExist,
                    ValueError, TypeError, KeyError) as e:
                problems.append(f"{where} ({son.get('name') or original_id})"
                                f": {e}")
                continue
            docs[cls].append(son)
        expected = manifest.get('counts', {}).get(cls.__name__, 0)
        if len(seen) != expected:
            problems.append(f"{name}: the manifest lists {expected} "
                            f"documents, but there are {len(seen)}")
    # everything referred to must be in the file
    ids = {son['original_id'] for sons in docs.values() for son in sons}
    for cls, sons in docs.items():
        for son in sons:
            if missing := set(find_refs(son)) - ids:
                problems.append(
                    f"{cls.__name__} {son.get('name') or son['original_id']}"
                    f" refers to documents that aren't in the file: "
                    + ', '.join(sorted(map(str, missing))))
    if problems:
        more = len(problems) - MAX_PROBLEMS
        problems = problems[:MAX_PROBLEMS] + (
            [f"and {more} more"] if more > 0 else [])
        raise VersionFileError("The file can't be imported", problems)
    return manifest, docs


def import_version(fileobj: IO[bytes], version_tag: str,
                   editable: bool = True,
                   description: Optional[str] = None) -> VersionRecord:
    """ Create the new version `version_tag` from a file written by
    `export_version`, then let receivers of `hooks.version_imported` rebuild
    what is derived from it. Raises ValueError for a bad name, KeyError if
    the version exists and VersionFileError if the file can't be imported;
    the database is unchanged in all cases
    """
    vc.validate_version_name(version_tag)
    vc.verify_version(version_tag, want_exists=False)
    manifest, docs = read_version_file(fileobj)
    source = manifest.get('version_tag')
    if description is None:
        description = f"Imported from '{source}' ({manifest.get('exported')})"
    # the new version is locked from the start, until it is complete
    lock = new_lock("an import", current_user_name())
    try:
        VersionRecord(version_tag=version_tag, editable=True,
                      description=description, lock=lock).save()
    except NotUniqueError as e:
        raise KeyError(f"Version/tag {version_tag} already exists in the DB"
                       ) from e
    counts = {cls.__name__: len(sons) for cls, sons in docs.items()}
    try:
        with holding({version_tag: lock.token}):
            for cls, sons in docs.items():
                coll = cls._get_collection()
                for start in range(0, len(sons), INSERT_BATCH):
                    batch = sons[start:start + INSERT_BATCH]
                    for son in batch:
                        son['_id'] = ObjectId()
                        son['version_tags'] = [version_tag]
                    coll.insert_many(batch)
            # the documents were written without being validated
            warnings = hooks.send_collecting_warnings(
                hooks.version_imported, version_tag, manifest=manifest,
                counts=counts)
            if not editable:
                VersionRecord._get_collection().update_one(
                    {'version_tag': version_tag},
                    {'$set': {'editable': False}})
    except Exception as e:
        log.exception(f"Importing '{version_tag}' failed, removing it")
        vc.purge_version(version_tag)
        raise VersionFileError(f"Importing failed: {e}", [str(e)]) from e
    log_event(EventAction.import_version, version_tag, source,
              message=', '.join(f"{n} {name}" for name, n in counts.items()
                                if n),
              counts=counts, exported=manifest.get('exported'),
              editable=editable, warnings=warnings)
    return get_record(version_tag)
