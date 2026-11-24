""" The JSON API of the documents: serialization (Task 1), writes from a body
(Task 2), loading helpers (Task 3) and the routes (Task 4 on) """
import datetime
import math
import uuid
import zlib
from bson import ObjectId
from mongoengine import EmbeddedDocumentField, ListField, MapField
from mongoengine.queryset.field_list import QueryFieldList
from ..models.arrays import decode_array, is_encoded_array
from ..models.asymmetric import AsymmetricUncertainty
from ..models.fields import (HistogramField, QuantityField, get_fromstr,
                             utostr)
from ..models.sourceterm import SourceTerm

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
    """ True if the query that loaded `doc` did not load the field `name`.
    `to_mongo()` of such a document still emits a default for the field, which
    must not be mistaken for a value. A field that is only partly excluded
    (`attachments__data`) was loaded. Reads MongoEngine's field list, which
    `VersionedDocument` keeps as `_query_fields`. Unlike `is_loaded`, a field
    that was loaded in part counts as loaded here, so it is shown """
    fields = getattr(doc, '_query_fields', None)
    if not fields or not fields.fields:
        return False
    if fields.value == QueryFieldList.ONLY:
        return not any(f == name or f.startswith(name + '.')
                       for f in fields.fields)
    return name in fields.fields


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
