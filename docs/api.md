---
title: JSON API
nav_order: 12
---

# JSON API
{: .no_toc }

1. TOC
{:toc}

{: .warning }
The API is at version `v1` and still incomplete: versions and documents can be
managed; attachments, spectra and importing files go through the web pages.
Expect changes while Background Explorer is in alpha.

## Authentication

The API uses the same login sessions as the web pages: log in through
`/login` with a client that keeps cookies. If the administrator has a reverse
proxy [log the users in](admin.html#logging-users-in-at-the-proxy), there is
no `/login`: give the proxy your credentials instead, such as
`curl -u name:password`, and add a header such as `X-Requested-With: curl` to
importing a version and cancelling a job, the two requests that aren't JSON.

- `GET`, `HEAD` and `OPTIONS` need the `viewer` role, i.e. no login if
  anonymous viewing is allowed.
- Everything else needs `editor`, or more where noted.
- Without a login, a request that needs one gets `401`; with too low a role,
  `403`.

Request bodies must be JSON (`Content-Type: application/json`, otherwise
`415`), except file uploads. JSON bodies can't be sent cross-site without
CORS, so the API doesn't need CSRF tokens.

Errors are returned as:

```json
{"error": {"message": "...", "fields": {...}, "problems": [...]}}
```

with `fields` (validation errors per field) and `problems` (e.g. why a merge
can't be done) only when relevant. Unknown versions give `404`.

## Versions

All paths are under `/api/v1`.

| Method and path | Body or parameters | Response |
|-----------------|--------------------|----------|
| `GET /versions` | | `{"versions": [{version_tag, description, editable, type, modified, url}]}` |
| `POST /versions` | `{version_tag, description?, from?, type?: "branch" or "tag"}`. A tag needs `from` and the `admin` role | `201` with the new version's settings, and a `Location` header. `409` if the name is taken |
| `GET /versions/<v>` | | the version's settings |
| `PATCH /versions/<v>` | any of `description`, `addsources`, `hiteffdbconfig` (`rois`, `display_scalars`, `display_spectra`, `extra_columns`) | the updated settings |
| `DELETE /versions/<v>` | A tag needs `?confirm=<v>`, its own name, and the `admin` role | `204`. The default version is refused. `400` for a tag without a matching `confirm`; `403` without the `admin` role. Deleting a tag can't be undone, and there is no way to delete several versions at once |
| `GET /versions/<v>/merge` | `?source=<version>&rule=newest\|source\|target` | the merge plan, see below |
| `POST /versions/<v>/merge` | `{source, rule?, fingerprint?}` | the plan carried out. `409` if the merge can't be done or the fingerprint is stale |
| `GET /versions/<v>/export` | | the version file, `<v>.bgx.tar.gz` |
| `POST /versions/import` | multipart form: `file`, `version_tag`, `type`, `description`. A tag needs `admin` | `201` with the new version's settings |

A merge plan has the `source`, `target`, `rule`, a `fingerprint` of both
versions' state, any `problems`, whether there are `changes`, whether the
settings are replaced (`replace_settings`) and how (`settings`), and per
collection (`classes`) the items to `add`, `replace`, `keep`, and those only in
the target (`target_only`). To merge only what you reviewed, pass the plan's
`fingerprint` to the `POST`.

`GET /versions/<v>` also has `pending_jobs`: the edits of that version that are
queued or running, each with its `id`, `kind`, `status` and `percent`.

`PATCH`, `merge`, `export`, `import` and `DELETE` of a version run as
[background jobs](#jobs), and may answer `202` instead of the result.

### Example

```sh
# make a branch of main
curl -b cookies.txt -H 'Content-Type: application/json' \
     -d '{"version_tag": "test", "from": "main"}' \
     http://localhost:8000/api/v1/versions

# preview, then merge it back
curl -b cookies.txt 'http://localhost:8000/api/v1/versions/main/merge?source=test'
curl -b cookies.txt -H 'Content-Type: application/json' \
     -d '{"source": "test", "fingerprint": "..."}' \
     http://localhost:8000/api/v1/versions/main/merge
```

## Jobs

Changes that can take minutes on a large model run as background jobs, so that
a request doesn't time out. The request waits for its job for up to
`JOBS_API_WAIT_SECONDS` (100 by default, see [Administration](admin.html#background-jobs)).
If the job has finished by then, you get the usual response. If it hasn't, you
get `202 Accepted` with the job as the body, a `Location` header with its URL
and `Retry-After: 2`; poll the job until it has finished. If the job fails
you get the error as for any other request (`409` if it was cancelled).

The `Prefer` request header changes how long to wait:

- `Prefer: respond-async` answers `202` at once.
- `Prefer: wait=N` waits for up to N seconds (at most 3600).

The response has `Preference-Applied` with the preference that was used.

| Method and path | Response |
|-----------------|----------|
| `GET /jobs` | `{"jobs": [...]}`, newest first. Filters: `status`, `kind`, `version`, `limit` (default 100, at most 500). You see your own jobs; a site admin sees everyone's |
| `GET /jobs/<id>` | the job |
| `POST /jobs/<id>/cancel` | cancels a queued job (`200`), or asks a running one to stop at its next safe point (`202`). `409` if it has finished |

A job is:

```json
{"id": "...", "kind": "rebuild", "label": "Rebuild source terms",
 "status": "running", "finished": false, "percent": 40,
 "done": 2, "total": 5, "elapsed": "1 min 05 s", "since": "it started",
 "stage": "...", "message": "...",
 "error": null, "error_type": null, "user": "ed", "scope": "main",
 "cancel_requested": false,
 "created_at": "2026-11-16T10:00:00Z", "started_at": "...", "finished_at": null,
 "result": null}
```

`status` is `queued`, `running`, `succeeded`, `failed`, `cancelled` or
`abandoned`; `result` is set once the job has finished. `percent` is `null`
for a job that can't tell how much work it has, such as saving a document,
where `elapsed` (as text) since `it was queued` or `it started` is all there is
to show. A finished export
job's file is downloaded from `/jobs/<id>/download` (not under `/api/v1`).

Jobs of one version run one at a time, in the order they were submitted.

### Stale results

While edits of a version are queued or running, reading its results gives the
results as they were before the edits. Responses that read a version with edits
in progress have the header `X-Bgexplorer-Stale`, with the ids of those jobs
separated by commas. The web pages show a banner with the same information.

```sh
# start an edit and don't wait for it
curl -b cookies.txt -X PATCH -H 'Prefer: respond-async' \
     -H 'Content-Type: application/json' \
     -d '{"description": "new"}' http://localhost:8000/api/v1/versions/test
# follow the job at the URL in the Location header
curl -b cookies.txt http://localhost:8000/api/v1/jobs/<id>
```

## Documents

Components and assemblies, emission specs, hit efficiencies and activated
materials can be listed, read, created, changed, replaced, deleted and cloned.
Source terms can be listed and read, and deleted or cloned in bulk. Not yet
possible through the API: attachments (their metadata is shown, nothing else),
importing and editing spectra, making a component-specific spec, and importing
files; use the web pages for those.

### All endpoints

All paths are under `/api/v1`. `<v>` is a version, `<c>` a collection (below)
and `<id>` the document's `id`.

| Method and path | Purpose |
|-----------------|---------|
| `GET /versions`, `POST /versions` | list versions, create one |
| `GET`, `PATCH`, `DELETE /versions/<v>` | read, change and delete a version |
| `GET`, `POST /versions/<v>/merge` | the merge plan, the merge |
| `GET /versions/<v>/export`, `POST /versions/import` | export and import a version |
| `GET /jobs`, `GET /jobs/<id>`, `POST /jobs/<id>/cancel` | background jobs |
| `GET /versions/<v>/<c>` | list the documents of a collection |
| `POST /versions/<v>/<c>` | create a document |
| `GET /versions/<v>/<c>/<id>` | read a document |
| `PATCH /versions/<v>/<c>/<id>` | change fields of a document (merge patch) |
| `PUT /versions/<v>/<c>/<id>` | replace a document's fields |
| `DELETE /versions/<v>/<c>/<id>` | delete a document from this version |
| `POST /versions/<v>/<c>/<id>/clone` | copy a document |
| `POST /versions/<v>/<c>/bulk/delete`, `.../bulk/clone` | delete or copy many documents |
| `GET /versions/<v>/<c>/tabledata` | the rows of a collection as table cells, see [Table data](#table-data) |
| `GET /versions/<v>/<c>/<id>/tabledata/<table>` | a table of one document, see [Table data](#table-data) |

Reads need the `viewer` role, everything else `editor`. Every write to a
document is a [background job](#jobs), so any of them may answer `202` instead
of the result (see
[Concurrency and background jobs](#concurrency-and-background-jobs)).

### Collections

The collection names are those of the web pages' URLs (`/explore/main/component/...`
and `/api/v1/versions/main/component/...` share the noun).

| Collection | Holds, as `type` | Writes |
|------------|------------------|--------|
| `component` | `component`, `assembly` | all |
| `emission` | `emissionspec`, `cosmogenicactivation`, `assay`, `radonexposure` | all |
| `hiteff` | `hitefficiency` | all |
| `activation` | `activatedmaterial` | all |
| `sourceterm` | `sourceterm` | none, except bulk delete and clone: source terms are derived from the components and specs |

A document's `type` is not the name of the collection: it is the lowercased
class name, and picks the subclass inside a collection. Send `"type":
"assembly"` when you create a document in `component` to get an assembly; leave
it out for the collection's base class. A `type` that doesn't belong to the
collection is a `400` on `type`.

`id` is the document's public id, 24 hex digits, and the only id there is. It is
the same in every version that has the document, and every reference in a
document (the `component` of a placement, the `spec` of a spec entry) is such an
id. Clients can't choose the id of a new document: an `id` in the body of a
create is a `400` on `id` ("not allowed when creating"). An unknown or malformed
id is a `404`.

### The JSON of a document

```json
{"id": "6b05472ba5186314e0c6fd8a", "type": "component", "name": "c1",
 "mass": {"value": 2.0, "units": "kg", "str": "2 kg", "display": "2 kg"},
 "revision": 1, "modified": "2026-11-24T08:13:31.121000",
 "spec_entries": [{"id": "6b05472ba5186314e0c6fd89", "location_mode": "replace",
                   "spec": "6b05472aa5186314e0c6fd83"}],
 "hierarchy_level": 1, "attachments": [], "...": "..."}
```

- A document shows the fields of its class. Internal and storage keys (anything
  that starts with `_`, the storage id, the version tags) never appear. A
  source term shows only `assemblyRoot`, `assemblyPath`, `spec`, `source`,
  `weight`, `rate_multiplier`, `location`, `location_auto`, `location_origin`,
  `hiteffs`, `hiteffs_auto` and `livetimes`, besides `id` and `type`.
- A quantity is `{value, units, display, str}`, with `sigma` and `sigmaup` if it
  has an uncertainty. `str` is what was typed, and what to send back to set it
  (a plain string such as `"3 kg"` or `"10 +- 1 mBq/kg"` works too); `value`,
  `units` and `display` (a short form for people) are output only. A quantity
  that is computed has no `str`.
- `modified` is a date-time without a time zone. `NaN` and infinities, which JSON
  does not have, are shown as `null`.
- `attachments` are metadata (file name, size, ...) without the bytes.
- A hit efficiency's `spectra` are in the JSON of a single `GET`, as
  `{bins, binsunit, value, sigma, sigmaup, units}` per spectrum name. The list
  leaves them out (`spectra_keys` names them) unless you ask with `fields`.
- The fields that you can't change are `id`, `type`, `revision`, `modified`,
  `enteredby`, `owner`, `attachments` and the derived fields (`hierarchy_level`
  of components; `scalars_keys`, `spectra_keys`, `spectra_digest` and `rois` of
  hit efficiencies). Sending them back unchanged is fine (so that the body of a
  `GET` is a valid body for a `PUT`); changing them is a `400` with
  `"read-only"` for that field. Names that are not fields are `400` too
  (`"unknown field"`).

### List

`GET /versions/<v>/<c>` returns `{"items": [...], "total": N, "limit": N,
"offset": N}`, where `total` counts the whole collection in the version.

| Parameter | |
|-----------|-|
| `limit` | documents per page, 1 to 500; default 100 |
| `offset` | documents to skip; default 0 |
| `sort` | `modified` or `-modified` (newest first, the default); ties are in id order |
| `fields` | comma-separated names; only those (and `id`) are returned. `fields=spectra` loads whole spectra for every row, and `fields=attachments` loads the attachments' bytes from the database (they are not sent, but the query is heavy); keep `limit` small |

Any other value of these is a `400` with the parameter in `fields` (an empty
`fields`, or a name that no document of the collection has, too).

```sh
curl -b cookies.txt \
  'http://localhost:8000/api/v1/versions/main/component?fields=name,mass&limit=1&sort=-modified'
```

```json
{"items": [{"id": "6b05472ba5186314e0c6fd91", "name": "a1",
            "mass": {"value": 4.0, "units": "kg", "display": "4 kg"}}],
 "total": 2, "limit": 1, "offset": 0}
```

(`a1` is an assembly, whose mass is computed, so it has no `str`.)

`fields=source,spectra` on `hiteff` gives each row's `id`, `source` and
`spectra`. The list has an `ETag`, the same as the web pages of the version
have: it changes with every change to the version (and depends on who is logged
in), and the list answers `If-None-Match` with `304`.

### Read

```sh
curl -i -b cookies.txt http://localhost:8000/api/v1/versions/main/component/6b05472ba5186314e0c6fd8a
```

```
HTTP/1.1 200 OK
ETag: W/"6798c6e981c66ec2"
Last-Modified: Tue, 24 Nov 2026 08:13:31 GMT
Cache-Control: private, no-cache

{"id": "6b05472ba5186314e0c6fd8a", "type": "component", "name": "c1", ...}
```

The `ETag` changes with every change to the document. Send it back as
`If-None-Match` to be told whether it changed:

```sh
curl -i -b cookies.txt -H 'If-None-Match: W/"6798c6e981c66ec2"' \
     http://localhost:8000/api/v1/versions/main/component/6b05472ba5186314e0c6fd8a
# HTTP/1.1 304 Not Modified, no body, with the ETag
```

Only the `ETag` is a validator: `If-Modified-Since` is ignored (the answer is
`200`). A source term has no `ETag` of its own, only that of its version's state.

### Create

```sh
curl -i -b cookies.txt -H 'Content-Type: application/json' \
     -d '{"type": "assembly", "name": "a2"}' \
     http://localhost:8000/api/v1/versions/main/component
```

```
HTTP/1.1 201 CREATED
ETag: W/"0ddb2cdbab18b4d3"
Location: /api/v1/versions/main/component/6b05472ba5186314e0c6fdab

{"id": "6b05472ba5186314e0c6fdab", "type": "assembly", "name": "a2", ...}
```

The response is the new document, as a `GET` would give it. A missing required
field, a value that doesn't parse, an `id`, or a `type` that is not in the
collection is a `400` that names the field:

```json
{"error": {"message": "Invalid document", "fields": {"name": "Field is required"}}}
```

### Change: `PATCH`

`PATCH` is a JSON merge patch ([RFC 7396](https://www.rfc-editor.org/rfc/rfc7396))
of the fields that you may change: objects are merged key by key, `null` removes
a key (or resets the field), and anything else, lists included, replaces the
value as a whole. The response is the document as it is afterwards. A body that
changes nothing (for instance the `GET` body of the document) does not save: no
new revision is made, and the `ETag` stays the same.

```sh
curl -i -b cookies.txt -X PATCH -H 'Content-Type: application/json' \
     -d '{"comment": "hello", "mass": "2.5 kg"}' \
     http://localhost:8000/api/v1/versions/main/component/6b05472ba5186314e0c6fd8a
# 200, the document with "comment": "hello", "mass": {"value": 2.5, "str": "2.5 kg", ...},
# "revision": 2, and a new ETag

curl -b cookies.txt -X PATCH -H 'Content-Type: application/json' \
     -d '{"comment": null}' \
     http://localhost:8000/api/v1/versions/main/component/6b05472ba5186314e0c6fd8a
# 200, the document without "comment"
```

Quantities are set by their `str` (or a plain string). A body that gives only
`value`, `units` or `display` of a quantity that has a `str` is ignored, not an
error. A required field can't be removed (`{"name": null}` is a `400`
naming `name`). A `PATCH` that is a `400` changes nothing.

In a branch, changing a document that the branch shares with its parent makes
the branch's own copy; the `id` stays the same.

### Replace: `PUT`

`PUT` sets every field that you may change to the value in the body, and
**resets those that the body leaves out** to their default (as a new
document would have them). The body of a `GET` of the document is a valid `PUT`
body, so the usual way is to read, change and send it back. Without the
required fields it is a `400`, and nothing changes. A body that changes nothing
doesn't save either.

```sh
curl -b cookies.txt -X PUT -H 'Content-Type: application/json' \
     -d '{"name": "c1", "mass": "2 kg", "spec_entries": [...]}' \
     http://localhost:8000/api/v1/versions/main/component/6b05472ba5186314e0c6fd8a
# 200, the document: a "comment" that it had is gone
```

### Delete

```sh
curl -i -b cookies.txt -X DELETE \
     http://localhost:8000/api/v1/versions/main/component/6b05472ba5186314e0c6fd8a
# HTTP/1.1 204 NO CONTENT
```

This removes the document from this version only; other versions keep it. A
second `DELETE` is a `404`.

### Clone

`POST .../<id>/clone` makes a copy named like the original with ` (copy)` added
(an assembly is copied as an assembly) in the same version. Like every other
`POST` it needs a JSON body: send `{}`.

```sh
curl -i -b cookies.txt -H 'Content-Type: application/json' -d '{}' \
     http://localhost:8000/api/v1/versions/main/component/6b05472ba5186314e0c6fd8a/clone
```

The answer is `201`, the copy as `GET` shows it (its `name` is `c1 (copy)`), its
`ETag`, and a `Location` header with its URL.

### Bulk

`POST /versions/<v>/<c>/bulk/delete` and `.../bulk/clone` take `{"ids": [...]}`:
a non-empty list of ids, at most 1000. A list that is empty, too long or not a
list of strings is a `400` on `ids`. The response is `200` as soon as the
request was valid, even if some of the documents could not be changed: the
outcome of each is in `results`, in the order of `ids`. For a clone, `copy` is
the id of the copy.

```sh
curl -b cookies.txt -H 'Content-Type: application/json' \
     -d '{"ids": ["6b05472ba5186314e0c6fd91", "666666666666666666666666", "nonsense"]}' \
     http://localhost:8000/api/v1/versions/main/component/bulk/delete
```

```json
{"succeeded": 1, "failed": 2,
 "results": [
  {"id": "6b05472ba5186314e0c6fd91", "ok": true, "error": null},
  {"id": "666666666666666666666666", "ok": false,
   "error": "No Component with id 666666666666666666666666 in 'main'; it may have been deleted"},
  {"id": "nonsense", "ok": false,
   "error": "No Component with id nonsense in 'main'; it may have been deleted"}]}
```

```json
{"succeeded": 1, "failed": 0,
 "results": [{"id": "6b05472ba5186314e0c6fd8a", "ok": true, "error": null,
              "copy": "6b05472ba5186314e0c6fe04"}]}
```

A clone can also take the documents from another version:
`{"ids": [...], "from_version": "other"}` copies the documents with these ids
in `other` into `<v>` as new documents (not for `sourceterm`; `other` must exist
and differ from `<v>`, else `404` or `400`). Links among the copied documents
point to the copies. A link to a document that `<v>` does not have is dropped,
and listed in the answer as `dropped_refs`: pairs of the document and the
link. A component is copied without the specs it owns, and keeps a link to a
shared spec only if `<v>` has it. Here the `id` of a result is the id of the
copy, not of the original, and there is no `copy`; an id that is not in `other`
fails on its own.

Bulk works on `sourceterm` too, which is the only write that collection has.

### Errors

| Status | When |
|--------|------|
| `400` | the body is not a JSON object, or a field is read-only, unknown, missing or invalid (`fields` says which); a bad query parameter; a bad `ids` |
| `403` | the version is a tag, i.e. read-only: no write is possible. For a bulk request this is answered before anything is done |
| `404` | no such version, collection or document |
| `405` | a write to `sourceterm` other than bulk, with an `Allow` header |
| `409` | a job that you waited for was cancelled, or a merge can't be done |
| `412` | `If-Match` does not match the document (below) |
| `415` | a `POST`, `PUT` or `PATCH` without `Content-Type: application/json` |
| `500` | a job failed unexpectedly, or the saved data has units that don't fit together |

### Concurrency and background jobs

`If-Match` is optional on `PATCH`, `PUT` and `DELETE`. Send the `ETag` of the
document as you read it to be sure that you don't overwrite someone else's
change: if the document has changed since, you get `412` and nothing is done.
Without `If-Match` the request is accepted and the last writer wins, as on the
web pages; there is no `428`. Where the check fails at once, the `412` has the
current `ETag` (and `Last-Modified`) of the document. The check is repeated when
the job runs, because another change can come in while it waits; a `412` from
there has no `ETag`, so read the document again. (An `If-None-Match` that
matches the current `ETag` on a write is a `412` too.)

```sh
curl -i -b cookies.txt -X PATCH -H 'Content-Type: application/json' \
     -H 'If-Match: W/"6798c6e981c66ec2"' -d '{"comment": "two"}' \
     http://localhost:8000/api/v1/versions/main/component/6b05472ba5186314e0c6fd8a
```

```
HTTP/1.1 412 PRECONDITION FAILED
ETag: W/"24b750dad653fc12"

{"error": {"message": "The document has changed since you read it; get it again and repeat your change"}}
```

Writes run as [jobs](#jobs) in the order they were made, one at a time per
version, and the request waits for its job. `Prefer: respond-async` answers
`202` at once, and `Prefer: wait=N` waits up to N seconds (see [Jobs](#jobs)).
If the job has not finished by then, the answer is `202` with the job as the
body and a `Location` header with **the job's URL** (not the document's: there
may be no document yet). When the job has succeeded, `result.id` is the id of
the document that was created, changed or copied; for a bulk request,
`result` has the `results`, `succeeded` and `failed` that are given above (and
some more keys for the web pages). A version that another operation has
locked (such as a merge) does not refuse the edit: it is queued behind that
operation, and you get `202` and the job to follow.

```sh
curl -i -b cookies.txt -H 'Prefer: respond-async' -H 'Content-Type: application/json' \
     -d '{"name": "c9", "mass": "1 kg"}' \
     http://localhost:8000/api/v1/versions/main/component
# HTTP/1.1 202 ACCEPTED, Location: /api/v1/jobs/<job id>, Retry-After: 2,
# Preference-Applied: respond-async; the body is the job
```

### Limits

- Offset paging is not stable while documents are being changed: a document can
  appear twice or be skipped. Without writes, a repeated request gives the same
  page.
- A request body can be up to 16 MB, because it is stored with its job.
- Values that JSON does not have (`NaN`, infinities) are shown as `null`.
- A `PATCH` that changes only `value`, `units` or `display` of a quantity that
  has a `str` changes nothing; set `str`.
- A stale `PATCH` that echoes an old `modified` or `revision` back, without
  `If-Match`, is a `400` ("read-only") and not a `412`. Send `If-Match`.

## Table data

Every table of the web pages (the overviews, the reference pickers, the
contributions of the Results tab, the bill of materials and the source terms)
is filled from these endpoints, so a client can show the same tables. They
return typed cells rather than documents: each value comes with the text to
show, a key to sort by and, where the page has one, a link. All paths are under
`/api/v1`, need the `viewer` role, and answer `GET` only. The collections are
`component`, `emission`, `hiteff` and `activation`; for any other collection
(`sourceterm` too) they are a `404`.

| Method and path | Purpose |
|-----------------|---------|
| `GET /versions/<v>/<c>/tabledata` | one row per document of the collection, with the cells you ask for |
| `GET /versions/<v>/<c>/<id>/tabledata/contributions` | the background contributions of a component, emission spec or hit efficiency (`component`, `emission`, `hiteff`) |
| `GET /versions/<v>/<c>/<id>/tabledata/billofmaterials` | the bill of materials of a component or assembly (`component` only) |
| `GET /versions/<v>/<c>/<id>/tabledata/activityrequirements` | the specific activity of each part of a component that would give a target rate, one column per source (`component` only; see [Activity requirements](activity-requirements.md)) |
| `GET /versions/<v>/<c>/<id>/tabledata/sourceterms` | the source terms of a component, emission spec or hit efficiency (`component`, `emission`, `hiteff`) |

### Cells

```json
{"v": 2.0, "text": "2 kg", "sort": 2.0, "href": null, "unit": "kg"}
```

`v` is the typed value (a number, a string, `null` for an empty cell; dates are
ISO text, enumerations their value), `text` what a page shows, `sort` what to
order the column by, and `href` a link or `null`. A quantity's `sort` is its
most likely value, or the 90 % quantile if it is an upper limit; in a
collection's table it is in base units, so `10 mBq/kg` and `1 Bq/kg` compare.
`NaN` and infinities are `null`. A cell may also have `unit` (a quantity's
unit), `err_minus` and `err_plus` (the lower and upper 1σ uncertainty, in
the cell's unit, on the value cells of `contributions`; absent for an upper
limit), `class` or `title` (styling hints), `items` (the cells of the entries of
a list field, with `text` the entries joined) and `parts` with a `layout`
(`breadcrumb`, `semicolon` or `lines`), a cell made of several links, each
`{text, href?, class?, note?, active?, external?}`. A client that reads only
`v`, `text`, `sort` and `href` is right for every cell.

`format` is `plain` (the default) or `latex`. With `latex`, numbers and units
are wrapped in `\(...\)` for MathJax; with `plain` the same values are text
only. Any other `format` is a `400`.

### The rows of a collection

`GET /versions/<v>/<c>/tabledata?fields=name,mass,sources.rate`

| Parameter | |
|-----------|-|
| `fields` | required: the comma-separated paths of the cells to return, at most 40, repeated paths count once. A path is a field of the collection's documents, dotted for fields of embedded documents (`sources.rate`, `purchaseinfo.vendor`). A name that no document has, a map or binary field, and an embedded document as a whole (ask for its fields instead) are a `400`. A field that only some classes have (`sample` of an assay) gives an empty cell for the others. `id`, `original_id` and `version_tags` are not fields here (a `400`); a row's `id` is the document's id |
| `format` | `plain` or `latex`, see above |
| `type` | only the documents of this class and its subclasses (the lowercased class name, as in a document's `type`); an unknown one is a `400` |
| `owned` | `emission` only. The default is to leave out the specs that belong to one component; `owned=1` (or `true`) lists them too |
| `start` | rows to skip; default 0 |
| `length` | rows to return, 1 to 1000. Without `length` the response has all the rows from `start` on. A `length` that is 0, negative, not a number or above 1000 (`MAX_TABLE_PAGE`) is a `400` with `length` in `fields` |
| `search[value]` | keeps the documents with this text (case-insensitive) in any of the single-valued text fields of `fields`; a `400` if `fields` has none |
| `order[0][field]`, `order[0][dir]` | order by this field (`asc`, the default, or `desc`); the field has to be one of `fields`, and single-valued text, a number, a date or a boolean: quantities and list fields can't be ordered by the server (a `400`). Without it, the order is that of the documents' ids |
| `draw` | a number that is echoed back; default 0 |

The names `start`, `length`, `search[value]`, `order[0][...]` and `draw` are
those of DataTables' server-side processing, except that an order names a field
and not a column index.

```json
{"version": "main", "format": "plain", "draw": 0,
 "recordsTotal": 5, "recordsFiltered": 1,
 "data": [{"id": "6b056d0ca0b7564e22ddadb9", "class": "component",
           "url": "/explore/main/component/6b056d0ca0b7564e22ddadb9",
           "cells": {"name": {"v": "c1", "text": "c1", "sort": "c1", "href": null},
                     "mass": {"v": 2.0, "text": "2 kg", "sort": 2.0, "href": null,
                              "unit": "kg"}}}]}
```

`recordsTotal` counts the documents of the collection in the version (after
`type` and `owned`), `recordsFiltered` those that `search[value]` keeps. A row has
the document's `id`, the `url` of its page, its `class` (the lowercased class
name) and the `cells` by path. The response has the `ETag` of the version's
state, like the web pages, and answers `If-None-Match` with `304`.

### The tables of one document

`GET /versions/<v>/<c>/<id>/tabledata/<table>` takes `format`, and `relativeto`
(the id of a component of the version; a `404` if there is none) for the tables
that can be shown relative to a component. It answers with `format`, `columns`
and `data`:

- `contributions` also takes `filters`, the JSON of the budget filters
  (see [Results and exports](#results-and-exports)). A component's rows are the
  contributions to it; for an emission spec or hit efficiency, `relativeto` is
  required (a `400` without). The `columns` are `{key, title, sortable,
  searchable, visible}`, the first the component and the others one per result
  shown by the version's settings. Each row is `{id, class, cells}`, `cells` a
  list in the order of `columns`, and the response also has `count`, `ntotal`
  and `filtered`. The rows are every level of the placements below the
  component (or below `root` of the filters), each followed by its own, and
  the `class` of a row a CSS string such as `component depth2`, with its depth.
  A row's `id` is its placement path, the ids of the placements from the
  component joined by dots (also below a `root`, whose own row is the first),
  and `null` for the component's own row, which has no placement (a
  contribution is not a document).
- `billofmaterials` has the same shape; its columns also have `group` and
  `units`, and an assembly's rows `class: "bom-assembly"`. A row's `id` is its
  placement path: the ids of the placements from the root, then the id of the
  component, joined by dots.
- `activityrequirements` requires `roi` and `rate` (a quantity with the units
  of the ROI, e.g. `5 mdru`) and takes `relativeto`, `hit_basis` (`nominal`,
  the default, or `upper90`) and `sources` (repeatable; the default is all).
  Its columns are `component`, `copies` and `source:<name>` (title `<name>
  [mBq/kg]`), one row per leaf of the component, and it also has `roi`,
  `target` and `sources`. A source cell with no value has `v: null` and the
  reason as its text; a bound has a `> ` prefix in its text.
- `sourceterms` is paged and ordered by the server like a collection, and
  answers the same envelope (`draw`, `recordsTotal`, `recordsFiltered`,
  `data`), with `cells` by path as above. It takes `relativeto`, `start`,
  `length` (1 to 1000; the default is 100), `search[value]`, `order[0][...]` and
  `draw`, and `fields`, required, from `assemblyPath`, `spec`, `source`,
  `emissionrate`, `location` and `hiteffs`. The only fields to order by are
  `assemblyPathStr`, `source.name` and `location`, and the search is in those
  three. A row's `id` is the id of the source term (the one the
  [bulk](#bulk) endpoints take) and its `class` is `sourceterm`.

### Errors

The body is `{"error": {"message": "..."}}` as elsewhere (with `fields` for
a bad `start`, `length` or `draw`).

| Status | When |
|--------|------|
| `400` | `fields` missing, empty, with more than 40 paths or naming no field; a `format`, `type`, `start`, `length`, `draw` or order that is not allowed; a `search` without a text field; `filters` that are not valid JSON or name a placement that does not exist; `contributions` of a spec or hit efficiency without `relativeto` |
| `404` | no such version, collection (or one without tables), document or table, a table that the collection does not have (`billofmaterials` of `emission`), or a `relativeto` that is not a component of the version |
| `500` | the saved data has units that don't fit together (the message says which); fix the data and ask again |

```sh
curl -b cookies.txt \
  'http://localhost:8000/api/v1/versions/main/component/tabledata?fields=name,mass&length=1&order[0][field]=name&order[0][dir]=desc'
curl -b cookies.txt \
  'http://localhost:8000/api/v1/versions/main/component/6b056d0ca0b7564e22ddadb9/tabledata/sourceterms?fields=source,location&length=10'
```

## Results and exports

These endpoints are part of the web pages, not of the API proper (they are not
under `/api/v1`), under `/explore/<version>/<collection>/`, where the
collection is `component`, `emission`, `hiteff` or `activation`. They need the
`viewer` role. To read and change the documents themselves, use the
[Documents](#documents) endpoints.

| Path | Response |
|------|----------|
| `api/<id>` | the document's JSON, as on its Export tab: it starts with an `_export` block (`producer`, `producer_version`, `version_tag`, `version_modified`) that the [Documents](#documents) endpoints do not have |
| `<id>/spectra.json` | a hit efficiency's or component's displayed spectra, by display name. For components this is legacy: the Results tab uses `spectrum.json` |
| `<id>/dashboard.json` | a component's budget breakdown, as used by the Results tab |
| `<id>/spectrum.json` | a component's spectrum breakdown |
| `../hitefflocations` | the list of hit efficiency locations in the version |

`dashboard.json` takes `scalar` (the result to show), `unit`, `relativeto`
and `filters`. `spectrum.json` takes `spectrum`, `groupby` (`component`,
`isotope`, `material` or `category`), `relativeto` and `filters`. `filters`
is JSON:

```json
{"root": ["<placement id>", "..."],
 "material": [{"key": "copper", "exclude": false}],
 "isotope": [{"key": "K40", "exclude": true}]}
```

`root` drills into the component tree by placement ids. For `component`
filters, the keys are lists of placement ids.

The `component` rows of `dashboard.json` are every level of placements below
the root, each followed by its own, with `depth` counting from 0. Each row
also has `confidence`: `{"mean": 4.2, "unrated":
0.1}`, the size-weighted mean confidence rating of the source terms passing the
filters (`null` if none is rated) and the fraction of their size that is
unrated. See [Results](results.md).

Values are returned as:

```json
{"value": 1.2, "err_minus": 0.1, "err_plus": 0.2,
 "is_limit": false, "upper_limit": 1.5, "units": "1/kg/day"}
```

where `upper_limit` is the 90% upper limit. Spectra have `bins` and
`binsunit`, and the same keys with one entry per bin, except `units`.
