---
title: Development
nav_order: 13
---

# Development
{: .no_toc }

1. TOC
{:toc}

## Layout

| Path | Contents |
|------|----------|
| `src/bgexplorer/versioning/` | version control for MongoEngine documents, independent of the rest of bgexplorer (see [below](#the-versioning-package)) |
| `src/bgexplorer/models/` | the MongoEngine documents and the calculations: components, emission specs, hit efficiencies, SourceTerms and results, version settings, uncertainties (`asymmetric.py`), histograms and units |
| `src/bgexplorer/application/` | the Flask app: pages (`blueprints.py`), versions, admin, login, JSON API (`api.py`), templates and static files |
| `src/bgexplorer/cli.py` | the `bgexplorer-users` and `bgexplorer-versions` commands |
| `examples/` | example models (`qis`) and scripts; not installed with the package |
| `tests/` | unittest-style tests, run with pytest |
| `tests/versioning/` | tests of the versioning package alone, using toy document classes |
| `scripts/profile_calc.py` | a manual benchmark of the calculations on the example model |

Most documents inherit from `VersionedDocument` (`versioning/verdoc.py`), which
implements in-database version control. Physical quantities are pint
quantities with units, and uncertainties are `AsymmetricUncertainty` values.

## The versioning package

`bgexplorer.versioning` imports nothing else from bgexplorer, flask or pint, so
it could be used on its own; `tests/test_versioning_isolation.py` enforces this,
and also that its code doesn't mention bgexplorer's own concepts. Its parts:

| Module | Contents |
|--------|----------|
| `verdoc` | `VersionedDocument`, the reference and list fields, copy-on-write editing and the registry of versioned classes |
| `record` | `VersionRecord`, one document per version: its existence, description, read-only flag, lock, and a cache token that changes whenever the version's data does |
| `locks` | lease locks that expire unless refreshed, and `hold_locks` |
| `control` | creating, deleting and merging versions |
| `diff`, `archive`, `history`, `maintenance` | comparing versions, files, the event log and repairs |

The application plugs in with:

- MongoEngine's own signals: saving or deleting any `VersionedDocument` touches
  its version's record. Documents that the package writes with queryset
  operations (merge, import) send nothing, so there are two more signals in
  `versioning.hooks`:
  `version_merged(target, source=, plan=)` and
  `version_imported(tag, manifest=, counts=)`. Receivers can return a list of
  warnings, which are shown with the result, or raise to undo the merge or
  import. Connect module-level functions; blinker holds receivers weakly.
  `models/signals.py` has the application's.
- Class attributes and methods of `VersionedDocument` subclasses:
  `VERSION_REGISTER`, `VERSION_DERIVED` (the documents are rebuilt from others,
  so aren't compared, merged or exported), `VERSION_LABEL_FIELDS`,
  `item_label(son)` and `find_dangling(version_tag)`.
- `archive.configure(format_name, producer, producer_version)`, which names the
  file format.

The per-version settings are an ordinary versioned document of the application,
`models/settings.py:VersionSettings`, with one copy per version.

## Partly loaded documents

Large fields (the `data` of attachments, a hit efficiency's `spectra`) are
excluded from queries by default, so a document is often only partly loaded.
There is no general "is this loaded" flag: it can't be kept right across
`reload()` and `.only()`. What needs the data checks for it.

- Spectra are reached only through the `Spectra` facade
  (`models/spectrafield.py`, `doc.spectra`). The names are always known, from
  the stored `spectra_keys`; the data is what was loaded. Asking for data that
  was not loaded raises `SpectrumNotLoaded` (a `ValueError`) when
  `BGEXPLORER_SPECTRA_FETCH=strict`, which the tests set. By default (`lazy`)
  it fetches just that spectrum and logs a warning, so the places that should
  have loaded it can be found. Writes (`set`, `remove`, `rename`, `replace`)
  change only the spectra they name and keep `spectra_keys` and
  `spectra_digest` in step, so a document without its spectra can be edited and
  saved safely. `spectra.is_complete()` and `require_complete()` ask whether all
  of them are in memory. Load them with `with_spectra` or `all_fields()`.
  Don't read `doc._data['spectra']` or `doc.to_mongo()['spectra']`; a test
  checks that.
- Attachments: `InlineAttachment.data` is None when not loaded.
  `attachments_loaded()` says whether all of it is, `load_attachments()`
  reloads the document if not, and `clone()` raises `ValueError` rather than
  copy a document without it.

Conventions:

- A heavy field is excluded by an explicit `objects` manager on the class
  where the field is declared: the `HasAttachments` mixin (`models/fields.py`)
  for attachments, and `HitEfficiency.objects` for spectra. Nothing else
  lists which fields are heavy.
- Managers do not chain. A class that defines its own `objects` replaces the
  inherited one, so it must exclude everything itself.
- Opt in to the excluded fields with `.all_fields()` on the queryset, or
  `doc.reload()` on a document that is already loaded. To select fields with
  `.only()`, start from `.all_fields()`: `.all_fields().only(...)`.
- `derived=True` on a field constructor marks a field that is recomputed from
  others (`derived_fields(cls)` in `versioning/verdoc.py` lists them). An
  import drops them and rebuilds them.
- A stored derived fingerprint (`HitEfficiency.spectra_digest`, which versions
  are compared by instead of the spectra) needs a migration
  (`models/schema.py`) to fill it for existing data, and a rebuild on import
  (`rebuild_spectra_digests` in `models/signals.py`) for archives that
  predate it.

Known gap: when `norm` is edited on a hit efficiency whose spectra are not all
loaded, the check that the ROIs' units still agree with the new `norm` is
skipped, because the ROIs can't be evaluated without the spectra.

## Package version

The version is not written in `pyproject.toml`; `hatch-vcs` takes it from the
latest git tag when the package is built or installed, ignoring a leading `v`
(tag `v3.0a2` gives `3.0a2`; commits after it give e.g. `3.0a3.dev5+g1a2b3c4`).
It is available as `bgexplorer.__version__`. To release, tag the commit
(`git tag v3.0`). An editable install keeps the version it had when it was
installed, so reinstall to refresh it after tagging.

Builds without git history can't detect the version and fail unless
`SETUPTOOLS_SCM_PRETEND_VERSION` is set. Shallow clones (e.g. CI) need the
tags: use `fetch-depth: 0` with `actions/checkout`. The Docker build excludes
`.git`, so it takes the version from the `BGEXPLORER_VERSION` build argument
(default `0+unknown`):

```sh
BGEXPLORER_VERSION=$(uvx setuptools-scm) docker compose build
```

## Running the tests

Install with the development extras, then run pytest:

```sh
pip install -e '.[dev]'
python -m pytest
```

Most tests need a running MongoDB server, since mongomock doesn't support the
aggregations used for version control. Tests that need it are skipped if the
server isn't available. To start a temporary server with docker:

```sh
docker run --rm -d -p 127.0.0.1:27017:27017 --name bgx-test-mongo mongo
```

`pytest tests/versioning` runs only the tests of the versioning package.

Environment variables:

- `BGEXPLORER_TEST_MONGODB_URI`: server and database to use, default
  `mongodb://127.0.0.1:27017/bgexplorer3_unittest`. **All collections in this
  database are dropped by the tests.**
- `BGEXPLORER_TEST_REQUIRE_DB`: if set, fail instead of skipping when the
  server isn't available.
- `BGEXPLORER_TEST_EXAMPLES`: if set, also run the web app tests against the
  full example models. These take a few minutes.
- `BGEXPLORER_BROWSER_LIBS`: a directory of extra shared libraries for the
  playwright browser tests (`tests/test_browser.py`), if chromium can't find
  them on the system.

The browser tests use `playwright`, which is part of the `dev` extra. After
installing it, run `playwright install chromium` to download the browser and
`sudo playwright install-deps chromium` to install its system libraries.

## Running a development server

```sh
flask --app bgexplorer run --debug
```

The database defaults to `mongodb://127.0.0.1:27017/bgexplorer3_testing`; set
`FLASK_MONGODB_URI` to use another.

## These docs

The documentation is in `docs/`, published with GitHub Pages using the
[just-the-docs](https://just-the-docs.com) theme. See `docs/README.md` to
preview it locally.
