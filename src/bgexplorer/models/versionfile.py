""" Make a version file from documents in memory, without a database """
from typing import IO, Iterable, Optional

from bson import ObjectId
from mongoengine import ValidationError

from ..versioning import archive
from ..versioning.verdoc import primary_classes
from .component import Component
from .cosmogenic import ActivatedMaterial
from .emissionspec import EmissionSpec
from .hiteff import HitEfficiency
from .settings import VersionSettings, SETTINGS_ORIGINAL_ID, using_settings

__all__ = ['make_version_file']


def _children_first(components: list) -> list:
    """ `components`, each after the children of the assemblies among them """
    listed = {id(c) for c in components}
    seen, ordered = set(), []

    def visit(component):
        if id(component) in seen:
            return
        seen.add(id(component))
        for placement in getattr(component, 'children', ()):
            visit(placement.component)
        if id(component) in listed:
            ordered.append(component)
    for component in components:
        visit(component)
    return ordered


def _clean(document) -> None:
    try:
        document.clean()
    except ValidationError as e:
        raise ValidationError(f"{type(document).__name__} {document}: {e}"
                              ) from e


def make_version_file(fileobj: IO[bytes], version_tag: str,
                      documents: Iterable, description: Optional[str] = None
                      ) -> dict:
    """ Write `documents`, in any order, as a version file to `fileobj`, which
    `archive.import_version` and `bgexplorer-versions import` accept. The
    documents are given what saving them would, without a database: ids, the
    sources the version settings add, an assembly's mass and level, and what
    the hit efficiencies add to the settings. `documents` may have one
    VersionSettings, and has the defaults if it has none. `version_tag` names
    what the file was made from. Returns the manifest. Raises ValueError for a
    document that can't be in the file, and ValidationError for one that is
    not valid
    """
    groups = {cls: [] for cls in primary_classes()}
    for doc in documents:
        for cls, group in groups.items():
            if isinstance(doc, cls):
                group.append(doc)
                break
        else:
            raise ValueError(
                f"A {type(doc).__name__} can't be in a version file, which "
                f"holds only {', '.join(c.__name__ for c in groups)}; the "
                "rest is rebuilt when it is imported")
    if len(groups[VersionSettings]) > 1:
        raise ValueError("A version has one VersionSettings, not "
                         f"{len(groups[VersionSettings])}")
    vsettings = (groups[VersionSettings] or [VersionSettings()])[0]
    groups[VersionSettings] = [vsettings]
    for group in groups.values():
        for doc in group:
            if doc.original_id is None:
                doc.original_id = ObjectId()
    # not VersionSettings.clean, which asks the database about the settings
    vsettings.original_id = SETTINGS_ORIGINAL_ID

    with using_settings(vsettings):
        for doc in groups[ActivatedMaterial] + groups[EmissionSpec]:
            _clean(doc)
        for hiteff in groups[HitEfficiency]:
            _clean(hiteff)
            vsettings.hiteffdbconfig.update_from(hiteff)
        for component in _children_first(groups[Component]):
            _clean(component)
    return archive.write_version_file(
        fileobj, version_tag,
        {cls: [doc.to_mongo() for doc in group]
         for cls, group in groups.items()}, description)
