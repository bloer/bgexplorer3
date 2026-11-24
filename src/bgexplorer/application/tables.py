""" Computed tables (contributions, bill of materials, source terms), built
from the models (no blueprints), and the helpers they share """
import flask
from ..models.budget import table as budget_table
from . import table_data as td
from .documents_api import COLLECTIONS
from .plotting import unit_str

# the collections that have table data (a SourceTerm collection, if plan 05
# lists one in COLLECTIONS, is not a table of documents)
TABLE_COLLECTIONS = ('component', 'emission', 'hiteff', 'activation')

# collection (the UI's url prefix) -> endpoint (blueprint name) of its pages
VIEW_ENDPOINTS = {'component': 'component', 'emission': 'emissionspec',
                  'hiteff': 'hitefficiency', 'activation': 'activatedmaterial'}


def collection_of(doc_or_cls):
    """ ``'component'`` for a Component or Assembly, ``'emission'`` for any
    EmissionSpec, etc. """
    cls = doc_or_cls if isinstance(doc_or_cls, type) else type(doc_or_cls)
    for collection in TABLE_COLLECTIONS:
        if issubclass(cls, COLLECTIONS[collection]):
            return collection
    raise ValueError(f'{cls.__name__} has no tables')


def view_url(collection, doc, **query):
    """ The UI page of ``doc``; ``collection`` is ``collection_of(doc)`` """
    return flask.url_for(f'{VIEW_ENDPOINTS[collection]}.view',
                         objid=str(doc.original_id), **query)


def contribution_columns(columns):
    """ Columns of the contributions table for ``table_headings`` or
    ``table()['columns']`` (dict(key, name, units)); the label is first """
    return [td.column('component', 'Component', sortable=False)] + [
        td.column(c['key'], f"{c['name']} [{unit_str(c['units'])}]",
                  sortable=False)
        for c in columns]


def contributions(obj, filters, relativeto, fmt):
    """ budget.table as a data table, for the source terms passing
    ``filters``; raises ValueError for an unknown root or bad units """
    result = budget_table(obj, filters, relativeto=relativeto)
    rows = []
    for entry in result['rows']:
        cells = [td.format_cell(entry['label'], fmt)]
        for column in result['columns']:
            value = entry['values'][column['key']]
            if value is None:
                cells.append(td.cell(None, ''))
            else:
                cells.append(td.cell(td.mode_of(value),
                                     td.magnitude_text(value.m, fmt),
                                     sort=td.sort_value(value)))
        rows.append(td.row(None, cells, css=f"component depth{entry['depth']}"))
    return td.envelope(
        fmt, contribution_columns(result['columns']), rows,
        count=result['count'], ntotal=result['ntotal'],
        filtered=bool(filters.entries or filters.root))
