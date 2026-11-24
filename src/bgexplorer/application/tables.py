""" Computed tables (contributions, bill of materials, source terms), built
from the models (no blueprints), and the helpers they share """
import flask
import numpy as np
from ..models.budget import bom, table as budget_table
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


def link_part(link):
    """ A bom ``Link`` as a part: a page of ours, an external page (http/https
    only, whatever the model holds), or plain text """
    if link.endpoint:
        href = flask.url_for(f'{link.endpoint}.{link.view}', objid=link.id,
                             relativeto=link.relativeto)
        return td.part(link.text, href)
    if link.url and link.url.startswith(('http://', 'https://')):
        return td.part(link.text, link.url, external=True)
    return td.part(link.text, css='text-secondary')


def bom_cell(value, fmt):
    """ A bill-of-materials cell: None, text, a number, a Quantity or a tuple
    of Links """
    if value is None or (isinstance(value, tuple) and not value):
        return td.cell(None, '')
    if isinstance(value, str):
        return td.cell(value, value, sort=value.lower(), css='bom-text',
                       title=value)
    if isinstance(value, (int, float, np.integer, np.floating)):
        x = td.finite(value)
        return td.cell(x, '' if x is None else f'{x:.4g}', css='bom-number')
    if hasattr(value, 'm'):
        return td.cell(td.mode_of(value), td.magnitude_text(value.m, fmt),
                       sort=td.sort_value(value), css='bom-number')
    text = '; '.join(link.text for link in value)
    return td.parts_cell([link_part(link) for link in value], 'lines', text,
                         css='bom-text', title=text)


def bom_table(obj, fmt):
    result = bom(obj)
    columns = [td.column(c.key, f'{c.label} [{c.units}]' if c.units else c.label,
                         sortable=False, visible=c.visible, group=c.group,
                         units=c.units)
               for c in result.columns]
    rows = []
    for entry in result.rows:
        cells = [td.cell(entry.outline, entry.outline) if c.key == 'outline'
                 else bom_cell(entry.cells[c.key], fmt)
                 for c in result.columns]
        rows.append(td.row('.'.join((*entry.key.placement_ids,
                                     entry.key.component)),
                           cells, css='bom-assembly' if entry.has_children
                           else None))
    return td.envelope(fmt, columns, rows)
