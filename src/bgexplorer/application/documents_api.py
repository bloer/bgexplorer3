""" The JSON API of the documents: serialization (Task 1), writes from a body
(Task 2), loading helpers (Task 3) and the routes (Task 4 on) """
import datetime
import math
import re
import uuid
import zlib
import flask
from bson import ObjectId
from bson.errors import InvalidId
from mongoengine import EmbeddedDocumentField, ListField, MapField
from werkzeug.routing import BaseConverter
from werkzeug.test import EnvironBuilder
from ..models.arrays import decode_array, is_encoded_array
from ..models.asymmetric import AsymmetricUncertainty
from ..models.fields import (HistogramField, QuantityField, get_fromstr,
                             utostr)
from ..models.sourceterm import SourceTerm
from ..models.spectrafield import SpectraField
from ..versioning.verdoc import derived_fields
from .api import (APIError, check_editable, get_json_object,
                  get_version_record, parse_field, submit_for_api)
from .documents import DOCUMENT_CLASSES, subclass_named
from .etag import add_validators, check_preconditions

# stored keys that are not part of the public document: the public `id` is
# the `original_id`, and a version's tags are the version's business
INTERNAL = ('id', 'original_id', 'version_tags')
# a source term is derived; these are the fields a client can use
SOURCETERM_FIELDS = ('assemblyRoot', 'assemblyPath', 'spec', 'source',
                     'weight', 'rate_multiplier', 'location', 'location_auto',
                     'location_origin', 'hiteffs', 'hiteffs_auto', 'livetimes')


def family(cls) -> list:
    """ `cls` and all its subclasses """
    found = [cls]
    for sub in cls.__subclasses__():
        found.extend(family(sub))
    return found


def public_names(cls) -> list:
    """ The names a document of `cls` shows: an allowlist taken from the
    class's fields, so what a model gains later is shown only if it is a
    field, and an underscore name is never shown """
    if issubclass(cls, SourceTerm):
        return list(SOURCETERM_FIELDS)
    return [name for name in cls._fields
            if not name.startswith('_') and name not in INTERNAL]


def left_out(doc, name: str) -> bool:
    """ True if `name` is a field whose data `doc` did not load, so that
    `to_mongo()`, which still emits an empty value for it, must not be taken
    for the value. Only the spectra can be partly or wholly left out; the
    data of the attachments is shown as loaded """
    field = type(doc)._fields.get(name)
    return (isinstance(field, SpectraField)
            and not getattr(doc, name).is_complete())


ARRAY_KEYS = {'dtype', 'shape', 'data', 'zlib'}


def decoded_array(value: dict):
    """ The list of the array that `value` stores, or None if `value` is not
    an array as `encode_array` stores it. Free-form dicts (`extra_metadata`,
    attachment metadata) can have `dtype` and `data` keys too, so the whole
    shape of the encoding is checked, and a value that still fails to decode
    is not an array """
    if not (is_encoded_array(value) and set(value) <= ARRAY_KEYS
            and isinstance(value['data'], bytes) and 'shape' in value):
        return None
    try:
        return json_value(decode_array(value).tolist())
    except (ValueError, TypeError, KeyError, zlib.error):
        return None


def finite(x):
    """ `x` as a float, or None if it is infinite or not a number: JSON has
    no such values (as for `plotting._tolist`) """
    x = float(x)
    return x if math.isfinite(x) else None


def json_value(value):
    """ `value` (a stored value) made JSON: encoded arrays are lists,
    datetimes ISO strings, ObjectIds and UUIDs strings, raw bytes (in dicts
    and lists) are dropped, and non-finite floats are None """
    if isinstance(value, float):
        return finite(value)
    if isinstance(value, dict):
        decoded = decoded_array(value)
        if decoded is not None:
            return decoded
        return {k: json_value(v) for k, v in value.items()
                if not isinstance(v, bytes)}
    if isinstance(value, (list, tuple)):
        return [json_value(v) for v in value if not isinstance(v, bytes)]
    if isinstance(value, datetime.datetime):
        return value.isoformat()
    if isinstance(value, (ObjectId, uuid.UUID)):
        return str(value)
    return value


def display(quantity) -> str:
    """ The short form for people: what the user typed, else two digits """
    return get_fromstr(quantity) or '{:.2g~P}'.format(
        quantity.to_reduced_units())


def quantity_json(field, stored):
    """ The JSON of a stored quantity: `value` (`sigma`, `sigmaup`), `units`,
    `str` (what to send back) and `display`. A stored dict without `str` (a
    derived value) passes through with `units` and `display` added """
    quantity = field.to_python(
        dict(stored) if isinstance(stored, dict) else stored)
    if quantity is None:
        return None
    if isinstance(stored, dict) and 'str' not in stored:
        out = json_value(stored)
        out.setdefault('units', utostr(quantity.u))
    else:
        magnitude = quantity.m
        if isinstance(magnitude, AsymmetricUncertainty):
            out = {'value': finite(magnitude.nominal_value),
                   'sigma': finite(magnitude.sigma),
                   'sigmaup': finite(magnitude.sigmaup)}
        else:
            out = {'value': finite(magnitude)}
        out['units'] = utostr(quantity.u)
        out['str'] = stored if isinstance(stored, str) else stored['str']
        if isinstance(stored, dict) and 'id' in stored:
            out['id'] = json_value(stored['id'])
    out['display'] = display(quantity)
    return out


def quantity_input(field, value):
    """ A quantity from a body, as the model stores it: with a `str`, only
    `str` (and `id`) count; the rest is output """
    if isinstance(value, dict):
        if 'str' in value:
            return {k: v for k, v in value.items() if k in ('str', 'id')}
        return {k: v for k, v in value.items() if k != 'display'}
    return value


def quantity_key(field, value):
    """ What identifies a quantity when comparing a body with a document """
    if isinstance(value, dict):
        if 'str' in value:
            return value['str']
        return {k: v for k, v in value.items() if k != 'display'}
    return value


def walk(field, value, leaf):
    """ `value` with `leaf(field, v)` applied to every quantity in it, found
    through embedded documents, lists and maps (histograms are left alone) """
    if value is None or isinstance(field, HistogramField):
        return value
    if isinstance(field, QuantityField):
        return leaf(field, value)
    if isinstance(field, EmbeddedDocumentField) and isinstance(value, dict):
        return walk_doc(field.document_type, value, leaf)
    if isinstance(field, ListField) and isinstance(value, list):
        return [walk(field.field, v, leaf) for v in value]
    if isinstance(field, MapField) and isinstance(value, dict):
        return {k: walk(field.field, v, leaf) for k, v in value.items()}
    return value


def walk_doc(cls, values: dict, leaf) -> dict:
    return {key: walk(cls._fields.get(key), value, leaf)
            for key, value in values.items()}


def document_json(doc, fields=None) -> dict:
    """ The public JSON of `doc`: `id` (the `original_id`), `type`, and the
    public names that the document's query loaded, limited to `fields` if
    given (`id` is always there) """
    cls = type(doc)
    son = doc.to_mongo().to_dict()
    result = {'id': str(doc.original_id) if doc.original_id else None}
    if fields is None or 'type' in fields:
        result['type'] = cls.__name__.lower()
    for name in public_names(cls):
        if (name in son and not left_out(doc, name)
                and (fields is None or name in fields)):
            result[name] = son[name]
    return json_value(walk_doc(cls, result, quantity_json))


# set by the server, whatever the body says
SERVER_FIELDS = ('id', 'type', 'revision', 'modified')
# set by the server or by other endpoints (attachments), not by this body
SERVER_SET = ('enteredby', 'owner', 'attachments')


def read_only_names(cls) -> set:
    return set(SERVER_FIELDS) | set(SERVER_SET) | set(derived_fields(cls))


def writable_names(cls) -> list:
    """ The public fields of `cls` that a body may set, in the class's order """
    skip = read_only_names(cls)
    return [name for name in public_names(cls) if name not in skip]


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
    class default). `doc` must be loaded with `.all_fields()`. Returns True if
    anything changed; the caller saves only then. Raises APIError(400) with
    `fields` for what is read-only, unknown or does not parse. Fields whose
    JSON (quantities: `str`) is equal to the current one are not assigned, so
    untouched embedded rows stay as they are """
    cls = type(doc)
    if any(left_out(doc, name) for name in public_names(cls)):
        raise ValueError("apply_body needs a document loaded with "
                         "all_fields()")
    current = document_json(doc)
    allowed = writable_names(cls)
    readonly = (set(public_names(cls)) | set(SERVER_FIELDS)) - set(allowed)
    problems = {}
    for name, value in body.items():
        if name in readonly:
            if value != current.get(name):
                problems[name] = "read-only"
        elif name not in allowed:
            problems[name] = "unknown field"
    if problems:
        raise APIError("Invalid fields: " + ', '.join(sorted(problems)),
                       fields=problems)
    given = {n: body[n] for n in allowed if n in body}
    if replace:
        wanted = given
    else:
        wanted = merge_patch({n: current[n] for n in allowed if n in current},
                             given)
    now = walk_doc(cls, {n: current[n] for n in allowed if n in current},
                   quantity_key)
    then = walk_doc(cls, wanted, quantity_key)
    before = override_state(doc)
    blank = None
    changed = False
    for name in allowed:
        if then.get(name) == now.get(name):
            continue
        changed = True
        if name in wanted:
            value = parse_field(cls, name, walk(
                cls._fields[name], wanted[name], quantity_input))
        else:
            if blank is None:
                blank = cls()
            value = getattr(blank, name)
        setattr(doc, name, value)
    if changed and before is not None:
        doc.mark_overrides(changed_rows(before, override_state(doc)))
    return changed


class ObjectIdConverter(BaseConverter):
    """ `<objid:objid>`: a document id is 24 hex digits, so a path segment
    that is anything else (`tabledata`, `bulk`, `nonsense`) is not an id and
    never captured by a document route. Register it in `create_app` """
    regex = '[0-9a-fA-F]{24}'


# the URL name of each collection: the UI's route prefix. `type` is another
# thing (the lowercased class name, which picks the subclass in a collection)
COLLECTIONS = {
    'component': DOCUMENT_CLASSES['Component'],
    'emission': DOCUMENT_CLASSES['EmissionSpec'],
    'hiteff': DOCUMENT_CLASSES['HitEfficiency'],
    'activation': DOCUMENT_CLASSES['ActivatedMaterial'],
    'sourceterm': SourceTerm,
}
MAX_PAGE = 500
MAX_BULK = 1000

# the collection each class (by its `type`) belongs to
COLLECTION_OF = {member.__name__.lower(): name
                 for name, cls in COLLECTIONS.items()
                 for member in family(cls)}


def visible_names(cls) -> set:
    """ The keys a document of `cls` or a subclass can show: what `fields=`
    may name """
    names = {'id', 'type'}
    for member in family(cls):
        names |= set(public_names(member))
    return names


def fetch_document(cls, version: str, objid: str, whole: bool = False):
    """ The document of `cls` that has `original_id` `objid` in `version`,
    loaded by the class's default query, or with every field if `whole`
    (`.all_fields()`; a write or a single read needs that). Raises
    APIError(404) """
    query = cls.select_version(version)
    if whole:
        query = query.all_fields()
    try:
        return query.get(original_id=ObjectId(objid))
    except (cls.DoesNotExist, InvalidId):
        raise APIError(f"No such {cls.__name__.lower()}: {objid}",
                       404) from None


def fields_query(qs, fields):
    """ `qs` loading only `fields` (the names a client asked for) and the
    `original_id` that ids come from; `qs` itself if `fields` is None. The
    `.all_fields()` first matters: under a default exclude a bare
    `.only('spectra')` silently loads nothing for `spectra`. The
    `version_tags` are loaded too: a document is given its active version
    when loaded, which fails for any version but the default without them """
    if fields is None:
        return qs
    names = (set(fields) - {'id', 'type'}) | {'original_id', 'version_tags'}
    if 'spectra' in names:
        # which spectra there are: without it the field counts as left out
        names.add('spectra_keys')
    return qs.all_fields().only(*sorted(names))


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
    # int() alone would take ' 5' and '1_000'
    value = int(raw) if re.fullmatch(r'-?[0-9]+', raw) else None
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


def bulk_source(action: str, cls, tag: str):
    """ The `from_version` of a bulk request, the version that a clone copies
    its documents from, or None """
    source = get_json_object().get('from_version')
    if source is None:
        return None
    if action != 'clone' or cls.VERSION_DERIVED:
        raise APIError("from_version only applies to cloning documents",
                       fields={'from_version': "not allowed here"})
    if not isinstance(source, str):
        raise APIError("from_version must be a version name",
                       fields={'from_version': "must be a string"})
    get_version_record(source)
    if source == tag:
        raise APIError("Choose another version to clone from",
                       fields={'from_version': "must be another version"})
    return source


def bulk_result(result: dict) -> dict:
    """ The public form of a bulk kind's result: the outcome of each item
    (and the id of the copy a clone made), without the page urls and flash
    messages the kinds also return. A clone from another version lists the
    copies by their own ids, and what it dropped """
    rows = []
    for item in result['results']:
        row = {'id': item['id'], 'ok': item['ok'], 'error': item['error']}
        if item.get('copy'):
            row['copy'] = item['copy']
        rows.append(row)
    public = {'results': rows, 'succeeded': result['succeeded'],
              'failed': result['failed']}
    if 'dropped_refs' in result:
        public['dropped_refs'] = result['dropped_refs']
    return public


def resolve(collection: str):
    """ (class, version tag) for a request, or APIError(404) for a version
    that does not exist """
    tag = flask.g.active_version
    get_version_record(tag)
    return COLLECTIONS[collection], tag


def document_response(doc, status: int = 200):
    response = flask.jsonify(document_json(doc))
    response.status_code = status
    return response if doc.VERSION_DERIVED else add_validators(response, doc)


def writable(collection: str):
    """ (class, version tag) for a request that changes documents: a 403 for
    a tag, a 405 for the derived source terms """
    cls, tag = resolve(collection)
    if cls.VERSION_DERIVED:
        raise APIError(f"{collection} documents are derived from the "
                       "components and can't be changed one by one", 405,
                       headers={'Allow': 'GET, HEAD, OPTIONS'})
    check_editable(tag)
    return cls, tag


def created(collection, cls, tag, objid):
    doc = fetch_document(cls, tag, objid, whole=True)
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
    doc = fetch_document(cls, tag, objid, whole=True)
    check_preconditions(doc, flask.request)
    job, early = submit_for_api('save_json', {
        'cls': cls.__name__, 'version': tag, 'mode': mode, 'objid': objid,
        'type': None, 'body': body,
        'if_match': flask.request.headers.get('If-Match')}, tag)
    return early or document_response(
        fetch_document(cls, tag, objid, whole=True))


def add_document_routes(api):
    """ Add the routes of the documents to the API blueprint `api`. Call
    before the blueprint is registered, and after the `objid` converter is """
    base = ('/versions/<active_version>/<any('
            + ','.join(COLLECTIONS) + '):collection>')
    one = base + '/<objid:objid>'

    @api.get(base)
    def list_documents(collection):
        cls, tag = resolve(collection)
        asked = requested_fields(visible_names(cls))
        limit = query_int('limit', 100, 1, MAX_PAGE)
        offset = query_int('offset', 0, 0)
        sort = flask.request.args.get('sort', '-modified')
        if sort not in ('modified', '-modified'):
            raise APIError("sort must be 'modified' or '-modified'",
                           fields={'sort': "must be 'modified' or "
                                           "'-modified'"})
        query = cls.select_version(tag)
        total = query.count()
        rows = fields_query(query, asked).order_by(
            sort, 'id').skip(offset).limit(limit)
        return flask.jsonify({
            'items': [document_json(doc, asked) for doc in rows],
            'total': total, 'limit': limit, 'offset': offset})

    @api.get(one)
    def get_document(collection, objid):
        cls, tag = resolve(collection)
        doc = fetch_document(cls, tag, objid, whole=True)
        if not cls.VERSION_DERIVED:
            check_preconditions(doc, flask.request)
        return document_response(doc)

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

    @api.delete(one)
    def delete_document(collection, objid):
        cls, tag = writable(collection)
        doc = fetch_document(cls, tag, objid)
        check_preconditions(doc, flask.request)
        job, early = submit_for_api('delete_document', {
            'cls': cls.__name__, 'version': tag, 'objid': objid,
            'if_match': flask.request.headers.get('If-Match')}, tag)
        return early or flask.Response(status=204)

    @api.post(one + '/clone')
    def clone_document(collection, objid):
        cls, tag = writable(collection)
        fetch_document(cls, tag, objid)
        job, early = submit_for_api('clone_document', {
            'cls': cls.__name__, 'version': tag, 'objid': objid}, tag)
        return early or created(collection, cls, tag, job.result['id'])

    @api.post(base + '/bulk/<any(delete,clone):action>')
    def bulk_documents(collection, action):
        cls, tag = resolve(collection)
        check_editable(tag)
        ids = bulk_ids()
        source = bulk_source(action, cls, tag)
        if source:
            kind, params = 'clone_from_version', {
                'cls': cls.__name__, 'version': tag, 'from_version': source,
                'ids': ids}
        elif cls.VERSION_DERIVED:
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

    @api.patch(one)
    def patch_document(collection, objid):
        return change(collection, objid, 'patch')

    @api.put(one)
    def put_document(collection, objid):
        return change(collection, objid, 'put')
