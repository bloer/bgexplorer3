""" Table data endpoints, under the collection they belong to:
``/versions/<v>/<collection>/tabledata`` and
``/versions/<v>/<collection>/<objid>/tabledata/<table>`` (see tables.py) """
import functools
import operator
import bson.errors
import flask
from mongoengine import Q
from mongoengine import fields as mf
from ..models.budget import BudgetFilter
from ..models.budget.requirements import activity_requirements, parse_rate
from ..models.common import UnitMismatchError
from ..models.component import Component
from . import tables
from .api import APIError
from .documents import load_document, subclass_named
from .documents_api import COLLECTIONS, fields_query, query_int, resolve
from .table_data import check_format

# table name -> (handler(doc, fmt, version), collections it applies to)
OBJECT_TABLES = {}


def object_table(name, collections):
    def decorator(handler):
        OBJECT_TABLES[name] = (handler, tuple(collections))
        return handler
    return decorator


def api_errors(view):
    """ A ValueError (a bad parameter) is the client's fault; a unit mismatch
    in the saved data is not, and goes on to the app's 500 handler
    """
    @functools.wraps(view)
    def wrapper(*args, **kwargs):
        try:
            return view(*args, **kwargs)
        except UnitMismatchError:
            raise
        except ValueError as error:
            raise APIError(str(error), status=400) from error
    return wrapper


def collection_class(collection):
    """ The document class of a collection that has tables, else a 404 """
    if collection not in tables.TABLE_COLLECTIONS:
        raise APIError(f'Unknown collection {collection!r} (tables exist for '
                       f"{', '.join(tables.TABLE_COLLECTIONS)})", status=404)
    return COLLECTIONS[collection]


def load(cls, version, objid):
    try:
        return load_document(cls, version, objid)
    except (LookupError, bson.errors.InvalidId) as error:
        raise APIError(f'There is no {cls.__name__} {objid!r} in version '
                       f'{version!r}', status=404) from error


def requested_format():
    return check_format(flask.request.args.get('format', 'plain'))


def relativeto(version):
    """ The component the page is relative to (``?relativeto=<id>``), or None """
    objid = flask.request.args.get('relativeto')
    return load(Component, version, objid) if objid else None


MAX_FIELDS = 40
# The most rows of a table in one request. The document API's MAX_PAGE (500)
# bounds whole documents; a table row holds only the requested fields, and the
# one-request client-side tables fetch everything, so this page is larger.
MAX_TABLE_PAGE = 1000

# stored fields the database can order by (quantities are not among them:
# they are text in the database)
SORTABLE = (mf.StringField, mf.IntField, mf.FloatField, mf.DateTimeField,
            mf.DateField, mf.BooleanField, mf.EnumField)


def split_fields(raw):
    """ The distinct paths of a ``fields`` parameter """
    paths = list(dict.fromkeys(
        path.strip() for path in (raw or '').split(',') if path.strip()))
    if not paths:
        raise ValueError('fields is required: a comma-separated list of '
                         'field paths, e.g. fields=name,mass')
    if len(paths) > MAX_FIELDS:
        raise ValueError(f'at most {MAX_FIELDS} fields per request, not '
                         f'{len(paths)}')
    return paths


def parse_fields(cls, raw):
    """ ``(paths, {path: field chain})`` of a ``fields`` parameter """
    paths = split_fields(raw)
    return paths, {path: tables.resolve_path(cls, path) for path in paths}


def in_list(chain):
    return any(isinstance(field, mf.ListField) for field in chain)


def search_filter(paths, resolved, term):
    """ Case-insensitive text search over the text fields of ``fields`` """
    clauses = [Q(**{path.replace('.', '__') + '__icontains': term})
               for path in paths
               if isinstance(resolved[path][-1], mf.StringField)
               and not in_list(resolved[path])]
    if not clauses:
        raise ValueError('search needs at least one single-valued text '
                         'field in fields')
    return functools.reduce(operator.or_, clauses)


RESULT_COLLECTIONS = ('component', 'emission', 'hiteff')


@object_table('contributions', RESULT_COLLECTIONS)
def contributions_table(obj, fmt, version):
    relative = relativeto(version)
    if not isinstance(obj, Component) and relative is None:
        raise APIError('Choose a component to show these results relative to',
                       status=400)
    filters = BudgetFilter.from_json(flask.request.args.get('filters'))
    return tables.contributions(obj, filters, relative, fmt)


@object_table('billofmaterials', ('component',))
def billofmaterials_table(obj, fmt, version):
    return tables.bom_table(obj, fmt)


@object_table('activityrequirements', ('component',))
def activityrequirements_table(obj, fmt, version):
    args = flask.request.args
    roi, rate = args.get('roi'), args.get('rate')
    if not roi or not rate:
        raise APIError('Choose an ROI and enter a target rate', status=400)
    result = activity_requirements(
        obj, roi, parse_rate(rate), relativeto(version),
        args.get('hit_basis') or 'nominal',
        [s for s in args.getlist('sources') if s], version)
    return tables.requirements_table(result, fmt)


@object_table('sourceterms', RESULT_COLLECTIONS)
def sourceterms_table(obj, fmt, version):
    args = flask.request.args
    field = args.get('order[0][field]')
    return tables.sourceterms(
        obj, relativeto(version), version, fmt,
        split_fields(args.get('fields')), draw=query_int('draw', 0, 0),
        start=query_int('start', 0, 0),
        length=query_int('length', 100, 1, MAX_TABLE_PAGE),
        search=args.get('search[value]', '').strip(),
        order=(field, args.get('order[0][dir]', 'asc')) if field else None,
        nohiteff=args.get('nohiteff') == '1',
        )


def register(api):
    @api.get('/versions/<active_version>/<collection>/tabledata')
    @api_errors
    def collection_tabledata(collection):
        collection_class(collection)           # a 404 if it has no tables
        cls, version = resolve(collection)     # a 404 for an unknown version
        fmt = requested_format()
        paths, resolved = parse_fields(cls, flask.request.args.get('fields'))
        name = flask.request.args.get('type')
        if name:
            cls = subclass_named(cls, name)    # a ValueError is a 400
        docs = cls.select_version(version)
        if (collection == 'emission' and
                flask.request.args.get('owned') not in ('1', 'true')):
            docs = docs(owner=None)
        total = docs.count()
        term = flask.request.args.get('search[value]', '')
        if term:
            docs = docs.filter(search_filter(paths, resolved, term))
        filtered = docs.count() if term else total
        keys = ['original_id']
        field = flask.request.args.get('order[0][field]')
        if field:
            direction = flask.request.args.get('order[0][dir]', 'asc')
            if direction not in ('asc', 'desc'):
                raise ValueError("order[0][dir] must be 'asc' or 'desc'")
            chain = resolved.get(field)
            if chain is None:
                raise ValueError(f'cannot order by {field!r}: it is not in '
                                 'fields')
            if in_list(chain) or not isinstance(chain[-1], SORTABLE):
                raise ValueError(
                    f'cannot order by {field!r}: the server orders only '
                    'single-valued text, number, date and boolean fields')
            keys.insert(0, ('-' if direction == 'desc' else '')
                        + field.replace('.', '__'))
        docs = docs.order_by(*keys)
        start = query_int('start', 0, 0)
        length = query_int('length', None, 1, MAX_TABLE_PAGE)
        draw = query_int('draw', 0, 0)
        docs = docs.skip(start)
        if length:
            docs = docs.limit(length)
        docs = fields_query(docs, paths)
        return flask.jsonify({
            'version': version, 'format': fmt, 'draw': draw,
            'recordsTotal': total, 'recordsFiltered': filtered,
            'data': [tables.field_row(collection, doc, paths, fmt)
                     for doc in docs]})

    @api.get('/versions/<active_version>/<collection>/<objid:objid>/tabledata/'
             '<table>')
    @api_errors
    def object_tabledata(collection, objid, table):
        cls = collection_class(collection)
        handler, collections = OBJECT_TABLES.get(table, (None, ()))
        if handler is None or collection not in collections:
            raise APIError(f'There is no {table!r} table for {collection!r}',
                           status=404)
        fmt = requested_format()
        version = flask.g.active_version
        return flask.jsonify(handler(load(cls, version, objid), fmt, version))

    @api.app_template_global()
    def object_table_url(obj, table, **query):
        """ URL of a table of ``obj``; the page's ``relativeto`` is carried """
        page_relativeto = flask.g.get('relativeto')
        if 'relativeto' not in query and page_relativeto is not None:
            query['relativeto'] = str(page_relativeto.original_id)
        return flask.url_for(
            'api.object_tabledata', active_version=flask.g.active_version,
            collection=tables.collection_of(obj), objid=str(obj.original_id),
            table=table, **query)

    @api.app_template_global()
    def collection_table_url(collection, **query):
        """ URL of the table of a whole collection """
        return flask.url_for(
            'api.collection_tabledata', active_version=flask.g.active_version,
            collection=collection, **query)

    @api.app_template_global()
    def table_field_ok(collection, path):
        """ Whether the collection's table can show the field ``path``: a
        heading that asks for one it can't would blank the whole table """
        if ',' in path:
            return False
        try:
            tables.resolve_path(COLLECTIONS[collection], path)
        except ValueError:
            return False
        return True

    @api.app_template_global()
    def picker_collection(endpoint):
        """ The collection a reference field's `endpoint=` lists """
        return tables.ENDPOINT_COLLECTIONS[endpoint]
