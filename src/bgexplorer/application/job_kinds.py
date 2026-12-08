""" The kinds of background job the application runs. Importing this module
registers them.

The jobs that edit a version are serial: one at a time per version, in the
order they were submitted. They wait, rather than fail, while another
operation such as a merge has the version locked.
"""
import contextlib
import functools
import logging
import os
from typing import Optional
from bson import ObjectId
from bson.errors import InvalidId
from mongoengine import ValidationError
from pint.errors import PintError
from werkzeug.datastructures import MultiDict
from .. import jobs
from ..models import radiopurity as rp, signals
from ..models.component import Component, LocationMode
from ..models.hiteff import reset_binning
from ..models.fields import InlineAttachment
from ..models.hiteff import HitEfficiency
from ..models.importexport import (iter_json_documents,
                                   import_documents as import_docs)
from ..models.settings import get_settings
from ..models.sourceterm import SourceTerm
from ..versioning import archive
from ..versioning import control as vc
from ..versioning.record import get_record
from ..versioning.verdoc import check_writable, VersionLockedError
from .api import APIError, update_settings, plan_to_json, validation_fields
from .documents import DOCUMENT_CLASSES, load_document, subclass_named
from .documents_api import (apply_body, fetch_document, require_current,
                            resolve_type)
from .forms import update_object, list_snapshot, edited_rows
from .jobs import build_url, export_path, remove_upload
from .spectrum_files import parse_spectrum

log = logging.getLogger(__name__)

EDIT = dict(serial=True, retry_on=(VersionLockedError,))
# operations on a whole version wait for everything else to end, and
# everything else for them
WHOLE = dict(serial=True, exclusive=True, retry_on=(VersionLockedError,))


class Reported(Exception):
    """ A failure that the person who asked for the job should be told about
    as it is, with an HTTP `status`, the `fields` of a form to blame and
    `problems` to list. All of it is kept in the failed job's result """
    def __init__(self, message: str, status: int = 400, fields: dict = None,
                 problems: list = None):
        super().__init__(message)
        self.job_data = {'status': status}
        if fields:
            self.job_data['fields'] = fields
        if problems:
            self.job_data['problems'] = list(problems)


def reported(func):
    """ Make a kind raise `Reported` for the failures that are a reply to the
    request rather than a fault. A locked version is passed on so that the job
    waits for it """
    @functools.wraps(func)
    def wrapper(params):
        try:
            return func(params)
        except (Reported, VersionLockedError):
            raise
        except APIError as e:
            raise Reported(e.message, e.status, e.fields, e.problems) from e
        except archive.VersionFileError as e:
            raise Reported(str(e), 400, {'file': str(e)}, e.problems) from e
        except vc.MergeError as e:
            raise Reported(str(e), 409, problems=e.problems) from e
        except PermissionError as e:
            raise Reported(str(e), 403) from e
        except IndexError:              # a LookupError too, but a bug
            raise
        except LookupError as e:        # a KeyError, or a deleted document
            raise Reported(str(e.args[0]) if e.args else "Not found",
                           404) from e
        except ValueError as e:
            raise Reported(str(e), 400) from e
    return wrapper


# failures a bulk message names one by one; the rest are counted
MAX_LISTED = 5


def error_text(error: BaseException) -> str:
    """ What a page shows for an error: its first argument, if it has one,
    so that a KeyError isn't shown in quotes """
    if message := getattr(error, 'message', None):
        return message
    if error.args:
        return str(error.args[0])
    return type(error).__name__


def item_ok(item_id, url: Optional[str] = None, copy=None) -> dict:
    """ A successful item: its `url`, and the id of the `copy` it made """
    row = {'id': str(item_id), 'ok': True, 'error': None, 'url': url}
    if copy is not None:
        row['copy'] = str(copy)
    return row


def item_failed(item_id, error: str) -> dict:
    return {'id': str(item_id), 'ok': False, 'error': error, 'url': None}


def summarise(results: list, **extra) -> dict:
    """ The result of a bulk kind: the outcome of each item and the counts,
    and `extra` keys such as `messages` and `redirect` """
    succeeded = sum(1 for r in results if r['ok'])
    return {'results': results, 'succeeded': succeeded,
            'failed': len(results) - succeeded, **extra}


def report_messages(verb: str, past: str, results: list,
                    noun: str = 'item') -> list:
    """ Flash messages for the results of a bulk job: how many were done and
    which were not, and why. e.g. ('delete', 'Deleted', results, 'document') """
    done = sum(1 for r in results if r['ok'])
    failed = [r for r in results if not r['ok']]
    messages = []
    if done:
        messages.append([f"{past} {done} {noun}{'' if done == 1 else 's'}",
                         'success'])
    for r in failed[:MAX_LISTED]:
        messages.append([f"Could not {verb} {r['id']}: {r['error']}",
                         'danger'])
    if len(failed) > MAX_LISTED:
        messages.append([f"and {len(failed) - MAX_LISTED} more failed",
                         'danger'])
    if not results:
        messages.append(["Nothing was selected", 'warning'])
    return messages


@contextlib.contextmanager
def consumed_upload(path: str):
    """ Remove the uploaded file at `path` when the job is over. Not when it
    is about to be retried because the version is locked, which needs it """
    try:
        yield path
    except VersionLockedError:
        raise
    except BaseException:
        remove_upload(path)
        raise
    else:
        remove_upload(path)


def _view_url(cls, version: str, obj) -> str:
    return build_url(f'{cls.__name__.lower()}.view',
                     objid=str(obj.original_id), active_version=version)


@jobs.job_kind('save_document', label='Saving a document', **EDIT)
def save_document(params):
    """ Apply a submitted form to a document, or to a new one, and save it.
    `params`: cls, version, objid (None for a new document), type (of a new
    one), owner (the id of the component that a new spec belongs to),
    settings (what to attach it with) and form ({field: [values]}) """
    version = params['version']
    cls = DOCUMENT_CLASSES[params['cls']]
    check_writable(version)
    jobs.progress(0, stage='saving')
    owner = None
    if params['objid']:
        obj = load_document(cls, version, params['objid'])
    else:
        klass = subclass_named(cls, params['type']) if params['type'] else cls
        obj = klass(version_tag=version)
        if params['owner']:
            owner = load_document(Component, version, params['owner'])
            obj.owner = owner
    form = MultiDict(params['form'])
    # generated emission sources the user edits become overrides
    if overrides := hasattr(obj, 'mark_overrides'):
        shown = list_snapshot(obj, 'sources', obj.OVERRIDE_FIELDS)
    errors = {}
    obj = update_object(obj, form, errors=errors)
    if overrides:
        obj.mark_overrides(edited_rows(shown, form, 'sources'))
    if errors:
        raise ValidationError("The form does not fit the document any more: "
                              + '; '.join(f'{k}: {v}'
                                          for k, v in errors.items()))
    if owner is not None:
        settings = dict(params['settings'])
        if 'location_mode' in settings:
            settings['location_mode'] = LocationMode(settings['location_mode'])
        owner.add_owned_spec(obj, **settings)
        target = owner
        view = Component
    else:
        obj.save()
        target = obj
        view = cls
    return {'messages': [[f"Successfully saved {obj}", 'success']],
            'redirect': _view_url(view, version, target)}


@jobs.job_kind('delete_document', label='Deleting a document', **EDIT)
@reported
def delete_document(params):
    """ `params`: cls, version, objid, and optionally if_match (an `If-Match`
    header value that the document must still match) """
    version = params['version']
    cls = DOCUMENT_CLASSES[params['cls']]
    check_writable(version)
    obj = fetch_document(cls, version, params['objid'])
    require_current(obj, params.get('if_match'))
    # only removes it from this version
    obj.delete()
    return {'messages': [[f"Deleted {obj} from {version}", 'success']],
            'redirect': build_url(f'{cls.__name__.lower()}.overview',
                                  active_version=version)}


@jobs.job_kind('clone_document', label='Copying a document', **EDIT)
@reported
def clone_document(params):
    """ `params`: cls, version, objid. The result has the `id` of the copy """
    version = params['version']
    cls = DOCUMENT_CLASSES[params['cls']]
    check_writable(version)
    original = fetch_document(cls, version, params['objid'], whole=True)
    copy = _clone_one(original)
    return {'id': str(copy.original_id),
            'messages': [[f"Created {copy} as a copy of {original}",
                          'success']],
            'redirect': build_url(f'{cls.__name__.lower()}.edit',
                                  objid=str(copy.original_id),
                                  active_version=version)}


ITEM_ERRORS = (LookupError, InvalidId, ValueError, PermissionError,
               ValidationError, PintError)


def run_items(version: str, ids: list, action, stage: str) -> list:
    """ Call `action(objid)` for each of `ids` and return the result of each
    item. `action` returns the item's url or None, or a `(url, copy_id)` for
    a clone, and raises for a failure. A version that is locked makes the
    whole job retry, but only while no item has been done, because a retry
    starts again from the first """
    check_writable(version)
    total = len(ids)
    jobs.progress(0, total, stage=stage)
    results = []
    for n, objid in enumerate(ids, 1):
        jobs.check_cancelled()
        try:
            outcome = action(objid)
            url, copy = (outcome if isinstance(outcome, tuple)
                         else (outcome, None))
            results.append(item_ok(objid, url, copy))
        except VersionLockedError as e:
            if not any(r['ok'] for r in results):
                raise
            results.append(item_failed(objid, error_text(e)))
        except ITEM_ERRORS as e:
            results.append(item_failed(objid, error_text(e)))
        except Exception as e:
            log.exception("%s failed for %s", stage, objid)
            results.append(item_failed(objid, f"Unexpected error: {e}"))
        jobs.progress(n, total)
    return results


def _delete_one(doc) -> None:
    doc.delete()


def _clone_one(doc):
    copy = doc.clone()
    if hasattr(copy, 'name'):
        copy.name = f"{doc.name} (copy)"
    copy.save()
    return copy


@jobs.job_kind('bulk_delete', label='Deleting documents', **EDIT)
@reported
def bulk_delete(params):
    """ `params`: cls, version, ids (original ids). Removes each from the
    version, as `delete_document` does for one """
    version = params['version']
    cls = DOCUMENT_CLASSES[params['cls']]

    def delete(objid):
        _delete_one(load_document(cls, version, objid))
    results = run_items(version, params['ids'], delete, 'deleting')
    return summarise(results, messages=report_messages(
        'delete', 'Deleted', results, 'document'))


@jobs.job_kind('bulk_clone', label='Copying documents', **EDIT)
@reported
def bulk_clone(params):
    """ `params`: cls, version, ids. Each copy is named like the original
    with " (copy)" and is in the same version """
    version = params['version']
    cls = DOCUMENT_CLASSES[params['cls']]

    def clone(objid):
        copy = _clone_one(load_document(cls, version, objid, whole=True))
        return _view_url(cls, version, copy), str(copy.original_id)
    results = run_items(version, params['ids'], clone, 'copying')
    return summarise(results, messages=report_messages(
        'clone', 'Cloned', results, 'document'))


@jobs.job_kind('sourceterms_bulk_delete', label='Deleting source terms',
               **EDIT)
@reported
def sourceterms_bulk_delete(params):
    """ `params`: version, ids (original ids of source terms) """
    version = params['version']

    def delete(stid):
        _delete_one(load_document(SourceTerm, version, stid))
    results = run_items(version, params['ids'], delete, 'deleting')
    return summarise(results, messages=report_messages(
        'delete', 'Deleted', results, 'source term'))


@jobs.job_kind('sourceterms_bulk_clone', label='Copying source terms',
               **EDIT)
@reported
def sourceterms_bulk_clone(params):
    """ `params`: version, ids """
    version = params['version']

    def clone(stid):
        copy = load_document(SourceTerm, version, stid).clone().save()
        return None, str(copy.original_id)
    results = run_items(version, params['ids'], clone, 'copying')
    return summarise(results, messages=report_messages(
        'clone', 'Cloned', results, 'source term'))


@jobs.job_kind('add_attachment', label='Adding an attachment', **EDIT)
@reported
def add_attachment(params):
    """ `params`: cls, version, objid, path (of the uploaded file, which is
    removed), filename, mimetype, description """
    version = params['version']
    # everything that can fail is inside, so that the file is removed
    # (unless the version is only locked, when the job is retried)
    with consumed_upload(params['path']):
        cls = DOCUMENT_CLASSES[params['cls']]
        check_writable(version)
        doc = load_document(cls, version, params['objid'])
        with open(params['path'], 'rb') as fileobj:
            data = fileobj.read()
        attachment = InlineAttachment(
            data=data, filename=params['filename'],
            mimetype=params['mimetype'], description=params['description'])
        attachment.clean()
        doc.modify(push__attachments=attachment)
    return summarise([item_ok(params['filename'])])


@jobs.job_kind('delete_attachment', label='Removing an attachment', **EDIT)
@reported
def delete_attachment(params):
    """ `params`: cls, version, objid, attachment_id """
    version = params['version']
    cls = DOCUMENT_CLASSES[params['cls']]
    check_writable(version)
    doc = load_document(cls, version, params['objid'])
    attachment = next((a for a in doc.attachments
                       if str(a.id) == params['attachment_id']), None)
    if attachment is None:
        raise Reported("No such attachment", 404)
    # a versioned modify, so other versions keep it
    doc.modify(pull__attachments__id=attachment.id)
    return summarise([item_ok(params['attachment_id'])], messages=[
        [f"Removed attachment {attachment.filename}", 'success']])


def shared_spec(component, specid: str):
    """ The spec of `component` with original id `specid`, if it can be
    replaced by a copy of the component's own; `Reported` 404 or 400 if not """
    spec = next((s for s in component.specs
                 if str(getattr(s, 'original_id', '')) == specid), None)
    if spec is None:
        raise Reported("No such spec on this component", 404)
    if spec.owner is not None:
        raise Reported(f"{spec.name} already belongs to {component.name}",
                       400)
    return spec


@jobs.job_kind('make_specific', label='Copying a spec for a component',
               **EDIT)
@reported
def make_specific(params):
    """ `params`: version, objid (of the component), specid """
    version = params['version']
    check_writable(version)
    component = load_document(Component, version, params['objid'],
                              whole=True)
    spec = shared_spec(component, params['specid'])
    copy = component.make_specific(spec)
    url = build_url('emissionspec.edit', objid=str(copy.original_id),
                    active_version=version)
    return summarise(
        [item_ok(params['specid'], url)],
        messages=[[f"{component.name} now has its own copy of {spec.name}",
                   'success']],
        redirect=url)


SPECTRUM_ERRORS = (KeyError, ValueError, ValidationError, PintError)


@contextlib.contextmanager
def replying(*errors):
    """ Make `errors` raised inside a reply to the person who asked, as the
    spectra pages always showed them """
    try:
        yield
    except errors as e:
        raise Reported(error_text(e), 400) from e


def _spectrum_target(params):
    """ The hit efficiency with its spectra: the default query leaves them
    out, and saving a document that was loaded without them would not touch
    them, so import, rename and delete must load them (`whole=True` is
    `.all_fields()`) """
    check_writable(params['version'])
    return load_document(HitEfficiency, params['version'], params['objid'],
                         whole=True)


@jobs.job_kind('import_spectrum', label='Importing a spectrum', **EDIT)
@reported
def import_spectrum(params):
    """ `params`: version, objid, path (of the uploaded file, which is
    removed), filename, name ('' for the file's name), units, binsunit
    ('' for none), overwrite """
    # everything that can fail is inside, so that the file is removed
    # (unless the version is only locked, when the job is retried)
    with consumed_upload(params['path']):
        doc = _spectrum_target(params)
        name = params['name'].strip() or params['filename'].rsplit('.', 1)[0]
        with replying(*SPECTRUM_ERRORS):
            with open(params['path'], 'rb') as fileobj:
                hist = parse_spectrum(fileobj.read(), params['filename'],
                                      params['units'] or None,
                                      params['binsunit'] or None)
            doc.add_spectrum(name, hist, overwrite=params['overwrite'])
    return summarise([item_ok(name)], messages=[
        [f"Imported spectrum '{name}'", 'success']])


@jobs.job_kind('rename_spectrum', label='Renaming a spectrum', **EDIT)
@reported
def rename_spectrum(params):
    """ `params`: version, objid, name, newname """
    doc = _spectrum_target(params)
    with replying(*SPECTRUM_ERRORS):
        doc.rename_spectrum(params['name'], params['newname'])
    return summarise([item_ok(params['newname'].strip())], messages=[
        [f"Renamed spectrum '{params['name']}' to "
         f"'{params['newname'].strip()}'", 'success']])


@jobs.job_kind('delete_spectrum', label='Deleting a spectrum', **EDIT)
@reported
def delete_spectrum(params):
    """ `params`: version, objid, name """
    doc = _spectrum_target(params)
    with replying(*SPECTRUM_ERRORS):
        doc.remove_spectrum(params['name'])
    return summarise([item_ok(params['name'])], messages=[
        [f"Deleted spectrum '{params['name']}'", 'success']])


@jobs.job_kind('import_item', label='Importing a document from a version',
               **EDIT)
@reported
def import_item(params):
    """ `params`: cls, version (the destination), from_version, objid.
    Replaces the destination's copy with the copy in `from_version` """
    version, source = params['version'], params['from_version']
    cls = DOCUMENT_CLASSES[params['cls']]
    jobs.progress(0, stage='importing')
    try:
        doc = vc.import_document(cls, params['objid'], source, version)
    except InvalidId as e:
        raise Reported(f"No {cls.__name__} with id {params['objid']}",
                       404) from e
    except KeyError as e:
        raise Reported(f"Version {e} does not exist", 404) from e
    except vc.VersionControlError as e:
        if isinstance(e, vc.MergeError):
            raise
        raise Reported(str(e), 409, problems=e.problems) from e
    name = getattr(doc, 'name', None) or params['objid']
    url = build_url(f'{cls.__name__.lower()}.view',
                    objid=str(doc.original_id), active_version=version)
    return summarise([item_ok(params['objid'], url)],
                     messages=[[f"Imported {name} from '{source}'",
                                'success']], redirect=url)


def import_report_messages(report) -> list:
    """ Flash messages for an `ImportReport`, in plain text """
    messages = []
    if report.created:
        messages.append([f"Imported {len(report.created)} documents",
                         'success'])
    if report.dropped_refs:
        messages.append(["Dropped references to documents not in this "
                         "version: " + '; '.join(f"{label}: {ref}"
                                                for label, ref in
                                                report.dropped_refs),
                         'warning'])
    if report.errors:
        messages.append(["Not imported: " + '; '.join(
            f"{label}: {error}" for label, error in report.errors),
            'danger'])
    if not (report.created or report.errors):
        messages.append(["Nothing to import", 'warning'])
    return messages


@jobs.job_kind('import_documents', label='Importing documents from a file',
               **EDIT)
@reported
def import_documents_file(params):
    """ `params`: cls, version, path (of the uploaded file, which is
    removed), filename """
    version = params['version']
    cls = DOCUMENT_CLASSES[params['cls']]
    # everything that can fail is inside, so that the file is removed
    # (unless the version is only locked, when the job is retried)
    with consumed_upload(params['path']):
        check_writable(version)
        try:
            with open(params['path'], 'rb') as fileobj:
                docs = list(iter_json_documents(fileobj, params['filename']))
        except (ValueError, OSError) as e:
            raise Reported(f"Can't read {params['filename']}: {e}",
                           400) from e
        jobs.progress(0, len(docs), stage='importing')
        report = import_docs(cls, docs, version)
    results = [item_ok(doc.original_id,
                       build_url(f'{cls.__name__.lower()}.view',
                                 objid=str(doc.original_id),
                                 active_version=version))
               for doc in report.created]
    results += [item_failed(label, error) for label, error in report.errors]
    return summarise(results, messages=import_report_messages(report),
                     redirect=build_url(f'{cls.__name__.lower()}.overview',
                                        active_version=version))


@jobs.job_kind('clone_from_version', label='Copying documents from a version',
               **EDIT)
@reported
def clone_from_version(params):
    """ `params`: cls, version (the destination), from_version, ids (original
    ids). Saves a new copy of each document in `version`. Links among the
    copies are kept, and links to documents `version` lacks are dropped """
    version, source = params['version'], params['from_version']
    cls = DOCUMENT_CLASSES[params['cls']]
    check_writable(version)
    jobs.progress(0, len(params['ids']), stage='copying')
    wanted, results = {}, []
    for objid in params['ids']:
        try:
            wanted[ObjectId(objid)] = objid
        except InvalidId:
            results.append(item_failed(objid, "Not a document id"))
    # all fields: the default query leaves the spectra out of the copy
    docs = list(cls.select_version(source).all_fields()
                .filter(original_id__in=list(wanted)))
    found = {doc.original_id for doc in docs}
    results += [item_failed(objid, f"Not in '{source}'")
                for oid, objid in wanted.items() if oid not in found]
    messages = [[f"Could not copy {r['id']}: {r['error']}", 'danger']
                for r in results]
    report = import_docs(cls, [doc.to_mongo() for doc in docs], version)
    results += [item_ok(doc.original_id, _view_url(cls, version, doc))
                for doc in report.created]
    results += [item_failed(label, error) for label, error in report.errors]
    return summarise(results,
                     messages=import_report_messages(report) + messages,
                     dropped_refs=report.dropped_refs,
                     redirect=build_url(f'{cls.__name__.lower()}.overview',
                                        active_version=version))


@jobs.job_kind('import_assays', label='Importing assays from radiopurity.org',
               **EDIT)
@reported
def import_assays(params):
    """ `params`: version, term, synonyms, selected (record ids). The search
    is made again here rather than trusting values sent by the client """
    version = params['version']
    check_writable(version)
    jobs.progress(0, stage='searching')
    try:
        records, _ = rp.search(params['term'], params['synonyms'])
    except rp.RadiopurityError as e:
        raise Reported(str(e), 502) from e
    byid = {r.id: r for r in records}
    names = []

    def one(recid):
        record = byid.get(recid)
        if record is None:
            raise LookupError("no longer in the search results")
        assay = record.to_assay(version)
        assay.save()
        names.append(assay.name)
        return build_url('emissionspec.view', objid=str(assay.original_id),
                         active_version=version)
    results = run_items(version, params['selected'], one, 'importing')
    messages = report_messages('import', 'Imported', results, 'assay')
    if names and messages and messages[0][1] == 'success':
        messages[0][0] += ': ' + ', '.join(names)
    return summarise(results, messages=messages,
                     redirect=build_url('emissionspec.overview',
                                        active_version=version)
                     if names else None)


@jobs.job_kind('save_settings', label='Saving version settings', **EDIT)
def save_settings(params):
    """ `params`: version, form ({field: [values]}, already limited to the
    fields that can be edited). Saving evaluates the ROIs for all the hit
    efficiencies, which is what takes the time """
    tag = params['version']
    check_writable(tag)
    jobs.progress(0, stage='saving')
    form = MultiDict(params['form'])
    settings = get_settings(tag, create=False)
    record = get_record(tag)
    errors = {}
    update_object(settings, form, errors=errors)
    update_object(record, form, errors=errors)
    if errors:
        raise ValidationError("The form does not fit the settings any more: "
                              + '; '.join(f'{k}: {v}'
                                          for k, v in errors.items()))
    settings.save()
    record.save()
    return {'messages': [['Settings saved', 'success']],
            'redirect': build_url('overview', active_version=tag)}


@jobs.job_kind('save_json', label='Saving a document', **EDIT)
@reported
def save_json(params):
    """ `params`: cls, version, mode ('create', 'patch' or 'put'), objid (not
    for create), type (create only; a subclass name or None), body (the JSON
    object), if_match (the `If-Match` header or None). A document that the
    body leaves as it is is not saved, because a save is a new revision """
    version = params['version']
    cls = DOCUMENT_CLASSES[params['cls']]
    check_writable(version)
    jobs.progress(0, stage='saving')
    if params['mode'] == 'create':
        doc = resolve_type(cls, params.get('type'))(version_tag=version)
    else:
        doc = fetch_document(cls, version, params['objid'], whole=True)
        require_current(doc, params.get('if_match'))
    changed = apply_body(doc, params['body'],
                         replace=params['mode'] != 'patch')
    if params['mode'] == 'create' or changed:
        try:
            doc.save()
        except ValidationError as e:
            raise Reported("Invalid document", 400,
                           validation_fields(e)) from e
    return {'id': str(doc.original_id), 'changed': changed}


@jobs.job_kind('update_version', label='Updating a version', **EDIT)
@reported
def update_version(params):
    """ `params`: version, body (the changes, as for PATCH of the API) """
    tag = params['version']
    check_writable(tag)
    update_settings(get_record(tag), params['body'])
    return {'version': tag}


@jobs.job_kind('reset_binning', label='Resetting spectrum binning', **EDIT)
@reported
def reset_spectrum_binning(params):
    """ `params`: version, key (of the spectrum) """
    tag, key = params['version'], params['key']
    check_writable(tag)
    try:
        reset_binning(get_settings(tag, create=False), key)
    except ValidationError as e:
        raise Reported(e.message, 409,
                       {f'hiteffdbconfig.display_spectra.{key}': e.message}
                       ) from e
    return {'messages': [[f"The next spectrum '{key}' sets its binning",
                          'success']],
            'redirect': build_url('edit_settings', active_version=tag)}


@jobs.job_kind('rebuild', label='Rebuilding source terms', **EDIT)
@reported
def rebuild(params):
    """ `params`: version """
    version = params['version']
    check_writable(version)
    count = signals.rebuild_sourceterms(version)
    return {'messages': [[f"Rebuilt {count} source terms in '{version}'",
                          'success']],
            'redirect': build_url('admin.maintenance_page')}


@jobs.job_kind('merge', label='Merging versions', **WHOLE)
@reported
def merge(params):
    """ `params`: version (the target), source, rule (its value) and
    fingerprint (of the plan that was shown, or None) """
    target = params['version']
    jobs.progress(0, stage='merging')
    plan = vc.merge_version(params['source'], target,
                            vc.MergeRule(params['rule']),
                            params['fingerprint'])
    source = params['source']
    text = (f"Merged '{source}' into '{target}': {vc._merge_summary(plan)}"
            if plan.changes else f"Nothing to merge from '{source}'")
    return {'plan': plan_to_json(plan), 'messages': [[text, 'success']],
            'redirect': build_url('overview', active_version=target)}


@jobs.job_kind('import_version', label='Importing a version file', **WHOLE)
@reported
def import_version_file(params):
    """ `params`: path (of the uploaded file, which is removed), version_tag,
    editable and description """
    tag = params['version_tag']
    jobs.progress(0, stage='importing')
    with consumed_upload(params['path']):
        with open(params['path'], 'rb') as fileobj:
            try:
                archive.import_version(fileobj, tag,
                                       editable=params['editable'],
                                       description=params['description'])
            except KeyError as e:
                raise Reported(str(e.args[0]), 409,
                               {'version_tag': "already exists"}) from e
    return {'version_tag': tag,
            'messages': [[f"Imported '{tag}'", 'success']],
            'redirect': build_url('overview', active_version=tag)}


@jobs.job_kind('delete_version', label='Deleting a version', **WHOLE)
@reported
def delete_version(params):
    """ `params`: version, and confirm, which must be the name of the version
    to delete it if it is a tag """
    tag = params['version']
    jobs.progress(0, stage='deleting')
    vc.verify_version(tag)
    vc.delete_version(tag, allow_tags=params.get('confirm') == tag)
    return {'messages': [[f"Deleted version '{tag}'", 'success']],
            'redirect': build_url('index')}


@jobs.job_kind('export_version', idempotent=True,
               label='Exporting a version')
@reported
def export_version_file(params):
    """ `params`: version. Leaves the file in the folder for job files, where
    it can be downloaded from the job """
    tag = params['version']
    job_id = jobs.current_job_id()
    path = export_path(job_id)
    jobs.progress(0, stage='writing the file')
    try:
        with open(path, 'wb') as fileobj:
            archive.export_version(tag, fileobj)
    except BaseException:
        try:
            os.remove(path)
        except FileNotFoundError:
            pass
        raise
    return {'filename': f"{tag}.bgx.tar.gz", 'size': os.path.getsize(path),
            'download': build_url('jobs.download', job_id=str(job_id))}
