import flask
from datetime import datetime, timezone
from .. import __version__
from ..versioning.record import get_record


def export_metadata(obj=None):
    """The `_export` block of a JSON export; no export time, a 304 would repeat the first one"""
    tag = flask.g.active_version
    modified = get_record(tag).modified.astimezone(timezone.utc)
    meta = dict(producer='bgexplorer', producer_version=__version__,
                version_tag=tag,
                version_modified=modified.isoformat(timespec='seconds'))
    if obj is not None:
        meta['object'] = dict(id=str(obj.original_id),
                              name=getattr(obj, 'name', str(obj)))
    return meta


def pretty_date(time=None):
    """
    Get a datetime object or a int() Epoch timestamp and return a
    pretty string like 'an hour ago', 'Yesterday', '3 months ago',
    'just now', etc
    stolen from https://stackoverflow.com/questions/1551382/user-friendly-time-format-in-python
    """
    now = datetime.now()
    if time is None:
        time = datetime.now()
    if type(time) is int:
        time = datetime.fromtimestamp(time)
    try:
        diff = now - time
    except TypeError: # try to correct naive type
        diff = now.astimezone() - time

    second_diff = diff.seconds
    day_diff = diff.days

    if day_diff < 0:
        return ''

    if day_diff == 0:
        if second_diff < 10:
            return "just now"
        if second_diff < 60:
            return str(second_diff) + " seconds ago"
        if second_diff < 120:
            return "a minute ago"
        if second_diff < 3600:
            return str(second_diff // 60) + " minutes ago"
        if second_diff < 7200:
            return "an hour ago"
        if second_diff < 86400:
            return str(second_diff // 3600) + " hours ago"
    if day_diff == 1:
        return "yesterday"
    return str(time.date())
    if day_diff < 7:
        return str(day_diff) + " days ago"
    if day_diff < 31:
        return str(day_diff // 7) + " weeks ago"
    if day_diff < 365:
        return str(day_diff // 30) + " months ago"
    return str(day_diff // 365) + " years ago"
