""" Typed table cells: one JSON shape for every table the browser renders.

A cell is ``{'v': typed value, 'text': display text, 'sort': sort key,
'href': link or None}``; ``format='latex'`` wraps maths in ``\\(...\\)`` for
MathJax, ``'plain'`` is text only.  Builders may add optional keys (``class``,
``title``, ``note``, ``badge``, ``parts``, ``layout``, ``unit``).
"""
import datetime
import enum
import math
import numpy as np
import pint
from ..models.fields import get_fromstr

FORMATS = ('latex', 'plain')


def check_format(fmt):
    if fmt not in FORMATS:
        raise ValueError(f"format must be one of {', '.join(FORMATS)}, "
                         f"not {fmt!r}")
    return fmt


def finite(x):
    """ float(x), or None when x is not a finite number """
    try:
        x = float(x)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def mode_of(value):
    """ The most likely value of a number, quantity or uncertain number """
    m = getattr(value, 'm', value)
    return finite(getattr(m, 'mode', m))


def sort_value(value):
    """ Sort key: the mode, or the 90 % quantile for an upper limit """
    m = getattr(value, 'm', value)
    if hasattr(m, 'isupperlimit') and m.isupperlimit():
        return finite(m.ppf(0.9))
    return mode_of(value)


def source_sort_value(rate):
    """ Sort key of an emission rate, comparable across units where possible """
    try:
        rate = rate.to('Bq/kg')
    except pint.DimensionalityError:
        pass
    return sort_value(rate)


def magnitude_text(m, fmt):
    """ A number or uncertain number as text (``\\(..\\)`` for latex) """
    if hasattr(m, 'isupperlimit'):
        return f'\\({m:LS}\\)' if fmt == 'latex' else f'{m:S}'
    x = finite(m)
    if x is None:
        return ''
    return f'\\({x:.3g}\\)' if fmt == 'latex' else f'{x:.3g}'


def quantity_text(q, fmt, unit=None):
    """ A pint quantity as text; strings the user typed are kept verbatim """
    original = get_fromstr(q)
    if original:
        return original
    q = q.to(unit) if unit else q.to_reduced_units()
    if fmt == 'plain':
        return '{:.2g~P}'.format(q)
    magnitude = magnitude_text(q.m, 'latex')
    tex = '{:~L}'.format(q.units)
    if not magnitude or not tex:
        return magnitude
    return magnitude[:-2] + '\\,' + tex + '\\)'


def cell(v, text, sort=None, href=None, css=None, **extra):
    """ A typed cell; ``sort`` defaults to ``v``, None extras are dropped """
    result = {'v': v, 'text': text, 'sort': v if sort is None else sort,
              'href': href}
    if css:
        result['class'] = css
    result.update({k: x for k, x in extra.items() if x is not None})
    return result


def format_cell(value, fmt, href=None):
    """ Any scalar, enum, datetime, quantity or string as a typed cell """
    check_format(fmt)
    if value is None:
        return cell(None, '', href=href)
    if isinstance(value, (bool, np.bool_)):
        value = bool(value)
        return cell(value, str(value), sort=int(value), href=href)
    if isinstance(value, enum.Enum):
        return cell(str(value.value), str(value.value), href=href)
    if isinstance(value, (int, np.integer)):
        return cell(int(value), str(int(value)), href=href)
    if isinstance(value, (float, np.floating)):
        x = finite(value)
        return cell(x, '' if x is None else f'{x:.3g}', href=href)
    if isinstance(value, datetime.datetime):
        return cell(value.isoformat(), value.strftime('%Y-%m-%d %H:%M'),
                    sort=value.timestamp(), href=href)
    if hasattr(value, 'm') and hasattr(value, 'units'):
        return cell(mode_of(value), quantity_text(value, fmt),
                    sort=sort_value(value), href=href,
                    unit=f'{value.units:~P}')
    text = get_fromstr(value) or str(value)
    return cell(text, text, sort=text.lower(), href=href)


def link_cell(text, href, css=None, **extra):
    return cell(text, text, sort=text.lower(), href=href, css=css, **extra)


def part(text, href=None, css=None, **extra):
    """ One piece of a multi-part cell; empty/None extras are dropped """
    result = {'text': text}
    if href:
        result['href'] = href
    if css:
        result['class'] = css
    result.update({k: x for k, x in extra.items() if x})
    return result


def parts_cell(parts, layout, text, sort=None, css=None, **extra):
    """ A cell made of links and text; ``text`` is the searchable summary """
    return cell(text, text, sort=text.lower() if sort is None else sort,
                css=css, parts=parts, layout=layout, **extra)


def column(key, title, sortable=True, searchable=True, visible=True, **extra):
    result = {'key': key, 'title': title, 'sortable': sortable,
              'searchable': searchable, 'visible': visible}
    result.update({k: x for k, x in extra.items() if x is not None})
    return result


def row(rowid, cells, css=None):
    return {'id': rowid, 'class': css or '', 'cells': cells}


def envelope(fmt, columns, rows, **extra):
    return {'format': fmt, 'columns': columns, 'data': rows, **extra}
