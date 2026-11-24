""" Table data endpoints, under the collection they belong to:
``/versions/<v>/<collection>/tabledata`` (Task 4) and
``/versions/<v>/<collection>/<objid>/tabledata/<table>`` (see tables.py) """
import functools
import bson.errors
import flask
from ..models.budget import BudgetFilter
from ..models.component import Component
from . import tables
from .api import APIError
from .documents import load_document
from .documents_api import COLLECTIONS
from .table_data import check_format

# table name -> (handler(doc, fmt, version), collections it applies to)
OBJECT_TABLES = {}


def object_table(name, collections):
    def decorator(handler):
        OBJECT_TABLES[name] = (handler, tuple(collections))
        return handler
    return decorator


def api_errors(view):
    """ A ValueError (bad parameter, unit mismatch) is the client's fault """
    @functools.wraps(view)
    def wrapper(*args, **kwargs):
        try:
            return view(*args, **kwargs)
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


def register(api):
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
        """ URL of the table of a whole collection (Task 4 adds the route) """
        return flask.url_for(
            'api.collection_tabledata', active_version=flask.g.active_version,
            collection=collection, **query)
