""" Computed tables (contributions, bill of materials, source terms), built
from the models (no blueprints), and the helpers they share """
import flask
from .documents_api import COLLECTIONS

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
