""" Computed tables (contributions, bill of materials, source terms), built
from the models (no blueprints), and the helpers they share """
import flask
import mongoengine as me
import numpy as np
import pint
from mongoengine import fields as mf
from mongoengine.base import BaseField
from mongoengine.errors import LookUpError
from ..models.budget import bom, table as budget_table
from ..models.budget.requirements import Requirements
from ..models.emissionspec import Multiplier
from ..models.fields import RawDictField
from ..models.sourceterm import find_sourceterms, listed_sourceterms
from . import table_data as td
from .documents_api import COLLECTIONS, INTERNAL
from .plotting import scalar_json, unit_str

# the collections that have table data (a SourceTerm collection, if plan 05
# lists one in COLLECTIONS, is not a table of documents)
TABLE_COLLECTIONS = ('component', 'emission', 'hiteff', 'activation')

# collection (the UI's url prefix) -> endpoint (blueprint name) of its pages
VIEW_ENDPOINTS = {'component': 'component', 'emission': 'emissionspec',
                  'hiteff': 'hitefficiency', 'activation': 'activatedmaterial'}

# endpoint (blueprint name) -> collection: what a reference field's `endpoint=` shows
ENDPOINT_COLLECTIONS = {endpoint: collection
                        for collection, endpoint in VIEW_ENDPOINTS.items()}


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


# values a table cannot show: maps and binary data
UNSUPPORTED = (mf.DictField, mf.MapField, mf.BinaryField, RawDictField)


def resolve_path(cls, path):
    """ The chain of fields a dotted ``path`` leads through in ``cls`` (for
    ``sources.rate``: the list of sources, then its rate). A ValueError if the
    path leads nowhere a table can show a value. Fields that only a subclass
    has (``sample`` of an Assay) resolve on the base class; a document that
    lacks them has an empty cell. """
    names = path.split('.')
    if not all(names) or any(name.startswith('_') for name in names):
        raise ValueError(f'Bad field name {path!r}')
    if names[0] in INTERNAL:
        # `id` would be the storage id (the copy's, in a branch), not the one
        # of the document's URL
        raise ValueError(f'{path!r} is not a table field; the id of each row '
                         "is the document's id")
    try:
        chain = cls._lookup_field(names)
    except (LookUpError, KeyError, AttributeError) as error:
        raise ValueError(f'{cls.__name__} has no field {path!r}') from error
    # a dynamic embedded document (a source) answers any name with a string
    if not all(isinstance(field, BaseField) for field in chain):
        raise ValueError(f'{cls.__name__} has no field {path!r}')
    if any(isinstance(field, UNSUPPORTED) for field in chain):
        raise ValueError(f'{path!r} is a map or binary value; tables show '
                         'scalars, quantities and lists of them')
    last = chain[-1]
    if (isinstance(last, mf.EmbeddedDocumentField)
            or isinstance(getattr(last, 'field', None),
                          mf.EmbeddedDocumentField)):
        raise ValueError(f'{path!r} is an embedded document; ask for its '
                         f'fields ({path}.<name>)')
    return chain


def _path_value(value, names):
    """ What ``names`` lead to below ``value``; lists are mapped over, a
    missing value is None, so lists of paths stay parallel """
    if isinstance(value, list):
        return [_path_value(item, names) for item in value]
    if not names or value is None:
        return value
    return _path_value(getattr(value, names[0], None), names[1:])


def _value_cell(value, fmt):
    if isinstance(value, list):
        items = [_value_cell(item, fmt) for item in value]
        text = ', '.join(item['text'] for item in items if item['text'])
        return td.cell(text, text, sort=text.lower(), items=items)
    if hasattr(value, 'original_id'):          # a referenced document
        text = getattr(value, 'name', None) or str(value.original_id)
        try:
            href = view_url(collection_of(value), value)
        except ValueError:                     # a class without pages
            href = None
        return td.link_cell(text, href)
    result = td.format_cell(value, fmt)
    if hasattr(value, 'm') and hasattr(value, 'units'):
        # sort keys in base units, so 10 mBq/kg and 1 Bq/kg compare
        try:
            result['sort'] = td.sort_value(value.to_base_units())
        except (AttributeError, ValueError, pint.errors.PintError):
            pass
    return result


def field_cell(doc, path, fmt):
    """ The typed cell of the value at the dotted ``path`` of ``doc`` """
    return _value_cell(_path_value(doc, path.split('.')), fmt)


def field_row(collection, doc, paths, fmt):
    return {'id': str(doc.original_id), 'url': view_url(collection, doc),
            'class': type(doc).__name__.lower(),
            'cells': {path: field_cell(doc, path, fmt) for path in paths}}


def contribution_columns(columns):
    """ Columns of the contributions table for ``table_headings`` or
    ``table()['columns']`` (dict(key, name, units)); the label is first """
    return [td.column('component', 'Component', sortable=False)] + [
        td.column(c['key'], f"{c['name']} [{unit_str(c['units'])}]",
                  sortable=False)
        for c in columns]


def contributions(obj, filters, relativeto, fmt):
    """ budget.table as a data table, for the source terms passing
    ``filters``, every level of placements; the id of a row is its dotted path
    of placement ids. Raises ValueError for an unknown root or bad units """
    result = budget_table(obj, filters, relativeto=relativeto, depth=None)
    rows = []
    for entry in result['rows']:
        cells = [td.format_cell(entry['label'], fmt)]
        for column in result['columns']:
            value = entry['values'][column['key']]
            if value is None:
                cells.append(td.cell(None, ''))
            else:
                # a limit is exported as its 90 % upper limit, with no 1 sigma
                one = scalar_json(value)
                errors = {} if one['is_limit'] else dict(
                    err_minus=td.finite(one['err_minus']),
                    err_plus=td.finite(one['err_plus']))
                cells.append(td.cell(td.mode_of(value),
                                     td.magnitude_text(value.m, fmt),
                                     sort=td.sort_value(value), **errors))
        rows.append(td.row('.'.join(entry['path']) or None, cells,
                           css=f"component depth{entry['depth']}"))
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


REQUIREMENT_UNIT = f'{Multiplier.mass.valid_units:~P}'


def _requirement_cell(requirement, fmt):
    if requirement.required is None:
        return td.cell(None, requirement.note, css='text-muted')
    text = td.magnitude_text(requirement.required.m, fmt)
    return td.cell(td.mode_of(requirement.required),
                   f'> {text}' if requirement.is_limit else text,
                   css='bom-number', title=requirement.note or None)


def requirements_table(result: Requirements, fmt):
    columns = [td.column('component', 'Component', sortable=False),
               td.column('copies', 'Copies', sortable=False)]
    columns += [td.column(f'source:{name}', f'{name} [{REQUIREMENT_UNIT}]',
                          sortable=False) for name in result.sources]
    rows = []
    for i, r in enumerate(result.rows):
        cells = [td.parts_cell([link_part(r.component)], 'lines',
                               r.component.text),
                 td.format_cell(r.copies, fmt)]
        cells += [_requirement_cell(r.cells[name], fmt)
                  for name in result.sources]
        rows.append(td.row(str(i), cells))
    return td.envelope(fmt, columns, rows, roi=result.roi,
                       target=td.quantity_text(result.target, fmt),
                       sources=list(result.sources))


# the stored fields of a source term the database can order and search by
SOURCETERM_ORDER = ('assemblyPathStr', 'source.name', 'location')


def _path_cell(st, fmt, active_id):
    root = st.assemblyRoot
    parts = [td.part(root.name, view_url('component', root),
                     active=root.original_id == active_id)]
    for placement in st.assemblyPath:
        weight = placement.weight
        parts.append(td.part(
            placement.name, view_url('component', placement.component),
            note=f' ({weight:g})' if weight != 1 else None,
            active=placement.component.original_id == active_id))
    return td.parts_cell(parts, 'breadcrumb',
                         ' / '.join(part['text'] for part in parts))


def _source_cell(st, fmt, active_id):
    name = st.source.name
    return td.cell(name, f'{name}: {td.quantity_text(st.source.rate, fmt)}',
                   sort=name.lower())


def _location_cell(st, fmt, active_id):
    location = st.location or ''
    return td.cell(location, location, sort=location.lower(),
                   css='manual' if st.location_overridden else None,
                   title=st.location_origin or None)


def _hiteffs_cell(st, fmt, active_id):
    livetimes = list(st.livetimes or [])
    parts = []
    for i, hit in enumerate(st.hiteffs):
        livetime = livetimes[i] if i < len(livetimes) else None
        parts.append(td.part(
            f'{hit.source}, {hit.location}', view_url('hiteff', hit),
            note=(': ' + td.quantity_text(livetime, fmt, unit='year')
                  if livetime else None)))
    if not parts:
        parts = [td.part(f'no match for {st.source.name} at {st.location}',
                         css='text-secondary')]
    return td.parts_cell(parts, 'semicolon',
                         '; '.join(p['text'] + p.get('note', '')
                                   for p in parts),
                         css=None if st.hiteffs_auto else 'manual')


# what a heading's `data-field` can ask of a source term:
# path -> builder(listed term, fmt, original_id of the page's object) -> cell
SOURCETERM_CELLS = {
    'assemblyPath': _path_cell,
    'spec': lambda st, fmt, active_id: td.link_cell(
        st.spec.name, view_url('emission', st.spec)),
    'source': _source_cell,
    'emissionrate': lambda st, fmt, active_id: td.format_cell(
        st.emissionrate, fmt),
    'location': _location_cell,
    'hiteffs': _hiteffs_cell}


def sourceterms(obj, relativeto, version, fmt, paths, draw=0, start=0,
                length=100, search='', order=None, nohiteff=False):
    """ One page of the source terms of ``obj`` (optionally relative to an
    assembly), the cells ``paths`` of each, in the shape of DataTables'
    server-side processing. ``order`` is ``(field, 'asc' | 'desc')``; raises
    ValueError for a path or an order field the table does not have """
    for path in paths:
        if path not in SOURCETERM_CELLS:
            raise ValueError(f'Source terms have no field {path!r} (they have '
                             f"{', '.join(SOURCETERM_CELLS)})")
    keys = ['id']
    if order is not None:
        field, direction = order
        if field not in SOURCETERM_ORDER:
            raise ValueError(f'Source terms cannot be ordered by {field!r} '
                             f"(only by {', '.join(SOURCETERM_ORDER)})")
        if direction not in ('asc', 'desc'):
            raise ValueError("order[0][dir] must be 'asc' or 'desc'")
        keys.insert(0, ('-' if direction == 'desc' else '')
                    + field.replace('.', '__'))
    terms = find_sourceterms(obj, relativeto, version)
    total = terms.count()
    if nohiteff:
        terms = terms.filter(me.Q(hiteffs__exists=False) |
                             me.Q(hiteffs__size=0))

    if search:
        terms = terms.filter(
            me.Q(assemblyPathStr__icontains=search) |
            me.Q(source__name__icontains=search) |
            me.Q(location__icontains=search))
    filtered = terms.count()
    page = listed_sourceterms(terms.order_by(*keys).skip(start).limit(length))
    active_id = getattr(obj, 'original_id', None)
    rows = [td.row(str(st.original_id),
                   {path: SOURCETERM_CELLS[path](st, fmt, active_id)
                    for path in paths}, css='sourceterm')
            for st in page]
    return {'version': version, 'format': fmt, 'draw': draw,
            'recordsTotal': total, 'recordsFiltered': filtered, 'data': rows}
