# Background Explorer

A web application for building and tracking the radioactive background model
of a radiation detector. The full documentation is at
<https://bloer.github.io/bgexplorer3/> (source in [docs/](docs/)).

## Running a server

The simplest way is with docker compose, which runs the web server and a
MongoDB database whose data are kept in the `mongo-data` volume:

```sh
docker compose up -d
docker compose logs web | grep token  # the one-time setup token
```

Then open http://localhost:8000 and follow the setup link to create the first
site admin (see below). Set `BGEXPLORER_PORT` to use another port.

The server is configured with environment variables. Any Flask setting can be
given as `FLASK_<NAME>`:

- `FLASK_MONGODB_URI`: the database, e.g. `mongodb://mongo:27017/bgexplorer`.
- `FLASK_SECRET_KEY`: optional, see below.
- `FLASK_SESSION_COOKIE_SECURE=true`: when users reach the server over https,
  e.g. through a reverse proxy, which should also handle TLS.
- `FLASK_APPLICATION_ROOT`, `FLASK_PROXY_COUNT` and `FLASK_TRUSTED_HOSTS`: for
  a reverse proxy that serves it at a path such as `/bgexplorer`, see
  [Running behind a reverse proxy](docs/admin.md#running-behind-a-reverse-proxy).
- `FLASK_PROXY_AUTH_SECRET`: lets the reverse proxy log the users in, see
  [Logging users in at the proxy](docs/admin.md#logging-users-in-at-the-proxy).
- `GUNICORN_CMD_ARGS`: gunicorn's options, by default
  `--workers 2 --threads 4 --timeout 120 --access-logfile -`.

Without docker, install with `pip install '.[server]'` and run e.g.
`gunicorn --bind 0.0.0.0:8000 'bgexplorer:create_app()'`. The user commands
also work inside the container, e.g.
`docker compose exec web bgexplorer-users create NAME --role site_admin`.

For backups, export versions (see "Versions"), or back up the whole database
with `mongodump`, which also keeps the users and site settings.

## Users and login

The server has local user accounts, each with one role. Roles include the
ones before them:

- `viewer`: read everything. Only needed when anonymous viewing is off.
- `editor`: change documents, and create, edit and delete branches.
- `admin`: also create tags, which are read-only snapshots, and delete them one at a time by typing the tag's name to confirm.
- `site_admin`: also change the site settings, run maintenance and manage
  users, on the `/admin` pages.

Anyone can view the models without logging in, unless "allow anon view" is
turned off in the site settings.

A `SECRET_KEY` protects the login sessions. If one isn't configured, e.g. with
the `FLASK_SECRET_KEY` environment variable, the server generates one the first
time it starts and keeps it in the database's `server_secrets` collection, so
it stays the same across restarts and is shared by every worker. Anyone who
can read the database can then forge logins, but they could already add users.
To end everyone's sessions, delete that document (or change the configured
key) and restart.

Until there is a site admin, every page links to `/setup`, which creates the
first one. It asks for a one-time setup token, which the server writes to its
log when it starts, so only someone who can see the log can claim a new
server. They can then add other users through the web interface.

Users can also be managed on the command line; `create` asks for a
password. The commands only
connect to the database, given by `--uri` or the `FLASK_MONGODB_URI`
environment variable (`python -m bgexplorer.cli` also works when the package
isn't installed):

```sh
bgexplorer-users --uri mongodb://HOST/DATABASE create NAME --role site_admin
bgexplorer-users set-password NAME  # if a password is forgotten
```

Set `LOGIN_DISABLED = True` in the configuration to give everyone every role,
e.g. for a server only you can reach.

## Versions

A model is one version: a branch, which can be edited, or a tag, a read-only
snapshot. Each document (component, emission spec, hit efficiency or
activated material) belongs to a list of versions. Versions share a copy of a
document until one of them changes it. All copies of an item have the same
`original_id`, which references use.

- **Compare**: the overview of a version compares it with any other. Items
  are listed as changed, only in one version, or the same. Each item has a
  diff page that shows the differences between its copies, linked from the
  "other versions" table on its page.
- **Import**: the diff page can import one item from the other version,
  replacing the copy in this version. Only that document is imported, so
  everything it refers to must already be in this version.
- **Merge**: "Merge into" on a branch's overview merges another version into
  it. Items only in the other version are added, and nothing is removed.
  For items that are different in both, and for the settings, one rule
  decides which copy is kept: `newest` (changed last; for the settings,
  whichever version changed last), `source` (the version merged in) or
  `target` (the branch merged into). The version's name, description and
  editability are always kept. The page previews the result; confirming
  merges it, unless either version changed since the preview. The JSON API
  has the same, at `/api/v1/versions/<version>/merge`.

MongoDB transactions need a replica set, so merges don't use them. Instead,
both versions are locked while merging, and nobody else can change them.
Creating, deleting and importing into versions lock them the same way. A lock
belongs to the operation that took it, and expires a few minutes after the
last time it was renewed; running operations renew their locks automatically,
so a crashed one frees its versions on its own. The target is backed up as a
tag first, and restored from it if the merge fails; the backup is deleted
afterwards. If even restoring fails, the backup tag is kept and named in the
error, and the target stays locked, without an expiry, until an admin clears
the lock from the version's overview or the site's maintenance page.

A whole version can be exported to a file, e.g. to move it to another
server or keep a backup, and imported under a new name: "Export" on its
overview, "Import a version from a file" on the new-version page, the API
(`GET /api/v1/versions/<version>/export`, and a multipart
`POST /api/v1/versions/import` with `file`, `version_tag`, `type` and
`description`), or the command line:

```sh
bgexplorer-versions --uri mongodb://HOST/DATABASE export NAME -o NAME.bgx.tar.gz
bgexplorer-versions --uri mongodb://HOST/DATABASE import NAME.bgx.tar.gz --name NEW [--tag]
```

The file is a gzipped tar of `manifest.json` and one JSON lines file per
collection (the version's settings are in `version_settings.jsonl`), in
MongoDB Extended JSON. Imported documents get new copies, but keep their
`original_id`, so references still work and the new version can be compared
with and merged into versions it came from. The whole file is checked before
anything is created. SourceTerms aren't exported; they are rebuilt on import.
The format is described in `docs/versions.md`, and
`examples/version_file/make_version_file.py` writes a small file.

Creating, deleting, importing into and merging versions is recorded in a
log, shown as the History on each version's overview. There are no commits:
tags are the only snapshots.

## Uncertainties and correlations

Rates, hit efficiencies and results are `AsymmetricUncertainty` values
(`bgexplorer/models/asymmetric.py`): a mode with separate lower and upper
standard deviations. Upper limits, common for assays, are represented as
`0 +s1 -0`. They combine so that a sum of limits is still a limit, and adding
a limit to a measurement doesn't raise the measurement's lower bound. The
sigmas propagate as if gaussian, so this is a practical convention rather
than a strict statistical model.

### What is correlated

Independent random variables ("leaves") are values that were entered or
measured:

- the rates of emission sources entered in a spec, e.g. an assay's U238;
- each scalar and spectrum of each hit efficiency;
- each isotope's activation rate in an activated material;
- the radon level of each period of a radon exposure.

Everything else is calculated from these by sums and products, and keeps
track of the leaves it depends on. Uncertainties from a shared leaf add
linearly rather than in quadrature, e.g.:

- one assay used by several components, or placed several times in an
  assembly;
- one hit efficiency used by several sources or components;
- activations of the same material, which share its activation rates, even
  with different exposure histories;
- sources generated by the version settings and the source they come from,
  e.g. Ra226 in equilibrium with U238.

Only sums and products are tracked. Division by an uncertain value and other
nonlinear operations treat their inputs as independent, with a warning, as do
a few array operations, such as slicing a spectrum or integrating it.

### Storing correlated values

Each leaf has an id, made when it is created (a bson ObjectId), which is
stored with its value. A leaf loaded again, e.g. the same hit efficiency in
two calculations, is the same variable. AsymmetricUncertainties can't be
changed once made, so an id always stands for one value. Editing a value
makes a new leaf, and the model recalculates and clears whatever depended on
the old one.

Calculated values are stored with their expression: the terms they're made
of, by the ids of their leaves, with the leaves' values. A loaded value is
then correlated with everything else sharing its leaves:

- computed source rates (activations, radon, generated sources) keep theirs
  inline.

Budget results aren't stored: the budget pages sum in memory.

Expressions are much bigger than the values: a spectrum's expression includes
each hit efficiency spectrum it was made from. Results that are only shown,
like the spectra plots, are loaded without them. Such values can be shown and
scaled, e.g. to convert units, but combining them with other uncertain values
raises `CorrelationsNotLoaded`, rather than wrongly treating them as
independent.

Stored leaves are repeated in each expression that uses them, so the largest
stored values grow with the number of hit efficiency spectra they include,
towards MongoDB's 16 MB document limit for big models. `LeafStore` is the
interface for keeping leaves in one place instead; so far there is only an
in-memory implementation.

### Caching budget calculations

The budget pages calculate in memory; there are three levels of caching, all
per process and lost on restart:

- results of whole assemblies and the filtered tables built from them, keyed
  by the version's `cache_token`, which is replaced by every change to the
  version;
- the scalar values of each SourceTerm, keyed by the SourceTerm's `stamp`
  and the version's `calc_token`. The stamp is a hash of everything stored on
  the SourceTerm that its values depend on (source, weight, multiplier,
  material, rating, placements and HitEfficiencies), so editing a component
  only recalculates its own SourceTerms. The `calc_token` is replaced by
  changes that could affect any SourceTerm's value (HitEfficiencies, version
  settings, merges), but not by edits to components, specs or SourceTerms;
- SourceTerms saved before stamps existed get theirs the first time they are
  used.

Every cache is bounded by memory as well as by entry count. Each process
(gunicorn runs several) may use `BGEXPLORER_CACHE_MB` megabytes (default 512)
for its caches, divided between results (20%), tables of scalar values (20%),
tables of spectra (30%), filtered tables (10%) and SourceTerm records (20%);
the least recently used entries go first. Entries of replaced cache tokens are
purged as soon as a newer token is seen, and a SourceTerm has only one record
whatever number of times it is edited. A cold load calculates SourceTerms in
chunks, so it never holds more than a chunk's HitEfficiencies at once. Sizes are
estimates, not exact.

Each SourceTerm is reduced to its weights on the independent emission rates
and hit efficiencies it uses, with the hit efficiencies' scalars, ROIs and
spectra converted to the display units once, by `TermCalculator`
(`models/termcalc.py`). A component's `TermTable`
(`models/budget/termtable.py`) keeps these as flat arrays, and any group of
SourceTerms is summed in a few sparse matrix products (`models/bilinear.py`),
with the correlations from shared rates and hit efficiencies accounted for.
The one approximation: a rate that is calculated from several variables
other than by adding and scaling, or whose correlations aren't loaded, is a
single independent variable per EmissionSource. Every scalar, spectrum and ROI
has a display unit in the version settings, meaning the unit of the hit
efficiency value times its norm.

Unit mismatches are caught when data is saved, rather than when results are
calculated: `SourceTerm.clean` and `HitEfficiency.clean` dry-run the
conversion and raise a `ValidationError`. Imports and merges write directly
and defer these checks (`unit_checks_deferred`); `check_version_units` then
audits the version, logs warnings and reports `unit_problems` in the history
event without blocking. Data that is still mismatched raises
`UnitMismatchError` (a `ValueError`) when calculated, which the app shows as
an error page rather than an unexplained 500.

## Running tests

Install with the development extras, then run pytest:

```sh
pip install -e '.[dev]'
python -m pytest
```

Most tests need a running MongoDB server, since mongomock doesn't support
the aggregations used for version control. Tests that need it are skipped if
the server isn't available. For example, to start a temporary server with
docker:

```sh
docker run --rm -d -p 127.0.0.1:27017:27017 --name bgx-test-mongo mongo
```

Environment variables:

- `BGEXPLORER_TEST_MONGODB_URI`: server and database to use, default
  `mongodb://127.0.0.1:27017/bgexplorer3_unittest`. **All collections in
  this database are dropped by the tests.**
- `BGEXPLORER_TEST_REQUIRE_DB`: if set, fail instead of skipping when the
  server isn't available.
- `BGEXPLORER_TEST_EXAMPLES`: if set, also run the web app tests against the
  full example models. These take a few minutes.
