""" The versioned document classes that the application serves, and how to
find them by name or id. The views, the jobs and the API all need these, so
they live here and not in a module of views.
"""
import mongoengine as me
from bson import ObjectId
from bson.errors import InvalidId
from ..models.component import Component
from ..models.emissionspec import EmissionSpec
from ..models.hiteff import HitEfficiency
from ..models.cosmogenic import ActivatedMaterial

# versioned classes that documents refer to, and their blueprints
REFERENCED_CLASSES = ((Component, 'component'),
                      (EmissionSpec, 'emissionspec'),
                      (HitEfficiency, 'hitefficiency'),
                      (ActivatedMaterial, 'activatedmaterial'))

DOCUMENT_CLASSES = {cls.__name__: cls for cls, _ in REFERENCED_CLASSES}

def subclass_named(cls, name: str):
    """ The subclass of `cls` (or `cls`) with the lowercase class `name`,
    e.g. 'assembly' """
    classes = {full.rsplit('.', 1)[-1].lower(): full
               for full in cls._subclasses}
    if name.lower() not in classes:
        raise ValueError(f"Unknown type '{name}'")
    return me.base.get_document(classes[name.lower()])


def load_document(cls, version: str, objid: str, whole: bool = False):
    """ The document `objid` (its `original_id`, as a string) of `cls` in
    `version`. The class's default query leaves out the large fields (e.g.
    attachment data, spectra); with `whole` they are loaded too. Raises
    LookupError if there is no such document
    """
    queryset = cls.select_version(version)
    if whole:
        queryset = queryset.all_fields()
    try:
        return queryset.get(original_id=ObjectId(objid))
    except (cls.DoesNotExist, InvalidId):
        raise LookupError(f"No {cls.__name__} with id {objid} in "
                          f"'{version}'; it may have been deleted") from None
