---
title: Versions
nav_order: 6
---

# Versions
{: .no_toc }

1. TOC
{:toc}

A model lives in a *version*. Versions work much like git branches and tags,
but inside the database:

- A **branch** can be edited by editors.
- A **tag** is a read-only snapshot. Only admins can create tags, and they can't
  be deleted from the web interface.

The version you are looking at is part of every URL, e.g.
`/explore/main/component/...`, and is shown in the navigation bar. The default
branch is `main`. Version names can't contain `/`.

## How documents are shared

Every document (component, emission spec, hit efficiency or activated
material) belongs to a list of versions. When you create a branch from another
version, the new branch shares all of its documents; nothing is copied. As
soon as you change a document in one branch, that branch gets its own copy, and
the other versions keep the old one. The copy is made first and only then taken
out of the original, so an interrupted edit can't lose a document; if one is
left behind, the administrator's *Delete orphans* action restores or discards it.

All copies of the same item share an `original_id`, and references between
documents use it. That's why a component in a new branch still finds "its"
emission spec, even after the spec has been edited there.

## Creating and deleting versions

The **Versions** page lists all versions with their descriptions and when they
were last changed. From there you can:

- create a new branch or tag from an existing version;
- import a whole version from a file (see [Export and import](#export-and-import));
- delete a branch. Deleting removes the version's own copies of documents, but
  never documents that other versions still use.

Each version also has its own [settings](settings.html), edited from its
overview page.

## Comparing versions

The overview of a version can compare it with any other version. Items are
listed as changed, only in one of the versions, or the same.

Each item has a **diff** page showing the field-by-field differences between
its two copies. It's linked from the "Other versions" table at the bottom of
each item's page, which lists every version that has a copy of the item.

## Importing a single document

On the diff page you can import an item from the other version, replacing the
copy in this one. Only that document is imported, so everything it refers to
(e.g. a component's emission specs) must already be in this version. The
model's SourceTerms are updated to use it.

## Merging

**Merge into** on a branch's overview merges another version into it:

- Items only in the other version are added.
- Nothing is ever removed, including items that were deleted from the branch
  but still exist in the version being merged in.
- For items that differ between the two versions, and for the settings, one
  rule decides which copy is kept:

  | Rule | Keeps |
  |------|-------|
  | `newest` | the copy changed last. For the settings, those of whichever version changed last |
  | `source` | the copy in the version being merged in |
  | `target` | the copy in the branch being merged into |

The version's own name, description and editability are always kept.

The merge page previews exactly what will happen. Confirming carries it out,
unless either version changed after the preview was made, in which case you
are asked to review it again.

While a merge runs, both versions are locked so nobody else can change them.
Creating, deleting and importing into a version lock the versions involved
too. Only the operation that took a lock can write to the version. Locks
expire a few minutes after they were last renewed, and running operations
renew them automatically, so a crash doesn't leave versions locked for long.

The target branch is backed up as a tag first and restored from it if anything
goes wrong; the backup is deleted afterwards. If even restoring fails, the
backup tag is kept and named in the error message, and the target stays locked
without an expiry. An admin can clear a lock from the version's overview, and
site admins can see and clear all locks, or only the expired ones, on the
**Maintenance** page. Only clear a lock if its operation is no longer running.

The JSON API can plan and run merges too, see [API](api.html#versions).

## Export and import

A whole version can be saved to a file, e.g. to move it to another server or
keep a backup, and imported again under a new name. Which of these do you need?

- **Move a version to another server, or keep a backup.** **Export** the
  version, then **Import** the file where you want it. No code or JSON is
  involved, see [Export a version](#export-a-version-in-the-web-interface) and
  [Import a file](#import-a-file-in-the-web-interface).
- **Add your own assays or hit efficiencies to a version.** Don't make a
  version file. Use the **Import** button on a collection's overview, see
  [Importing data](import.html#documents).
- **A program makes whole versions** (for example a tool from another group).
  See [Making a file from your own program](#making-a-file-from-your-own-program),
  and [What is inside](#what-is-inside) for the format.

### Export a version in the web interface

1. On the index page, click the version's name.
2. On its overview, click **Actions**, then **Export**.
3. Your browser downloads `NAME.bgx.tar.gz`. Keep the file as it is; don't
   unpack it.

### Import a file in the web interface

You need to be an editor, and an admin to make a tag.

1. On the index page, click **New version**, then the link **Import a version
   from a file** under the form.
2. Fill in the form:
   - **Version file**: the `.tar.gz` file.
   - **New name**: letters, digits, `.`, `_` and `-`, starting with a letter or
     digit. It can't be the name of a version that already exists.
   - **Description**: optional. If you leave it empty, it says where the file
     came from.
   - **Type**: **Branch (editable)**, or **Tag (read-only snapshot)**, which
     only admins see.
3. Click **Import**.

When it works, you land on the new version's overview with a green message
"Imported 'NAME'", and its **History** lists the import. When it doesn't, you
stay on the form and a red list gives each problem with its file and line (see
[If the file is refused](#if-the-file-is-refused)). Nothing is created unless
the whole file passes.

Imported documents keep their `original_id`, so the new version can be compared
with, and merged into, the versions it came from.

### Try it with the example model

This needs the `examples-qis` version, see
[Getting started](getting-started.html#load-the-example-model).

1. Export `examples-qis`, as above.
2. Import the file as a branch named `qis-copy`.
3. On `qis-copy`'s overview click **Compare**, then **with examples-qis**. No
   item is listed as changed, because an import keeps each item's `original_id`.
4. To remove the copy, click **Actions**, then **Delete** on `qis-copy`.

### From a program or the command line

The [API](api.html#versions) can export and import too. On the
[command line](cli.html#bgexplorer-versions), use two commands:

```sh
bgexplorer-versions --uri mongodb://HOST/DATABASE export NAME -o NAME.bgx.tar.gz
bgexplorer-versions --uri mongodb://HOST/DATABASE import NAME.bgx.tar.gz --name NEW [--tag]
```

`export` saves the version `NAME` to a file. `import` makes the version `NEW`
from a file, as a branch or, with `--tag`, as a tag.

**Which database?** Replace `HOST/DATABASE` with your own MongoDB server and
database name, e.g. `mongodb://localhost:27017/bgexplorer`, which
[Getting started](getting-started.html#load-the-example-model) uses. Setting
the `FLASK_MONGODB_URI` environment variable once saves typing `--uri` each
time. Don't leave both out: the command then silently uses
`mongodb://127.0.0.1:27017/bgexplorer3_testing`, a different database from
yours, and an import would succeed there. To move a version from one database
to another, give each command its own `--uri`. The web page and the API use the
database the server is set up with.

**If your data isn't in MongoDB.** BgExplorer keeps everything in MongoDB and
can't use another database, and neither the Import page nor `import` reads
anything but a version file. If your numbers are in something else (a
spreadsheet, SQL, simulation output), have a program write them out:

- for a few assays, components or hit efficiencies, as JSON for the **Import**
  button of a collection, see [Importing data](import.html#documents);
- for a whole version, as a version file, see
  [Making a file from your own program](#making-a-file-from-your-own-program).

What each needs:

| What you do | What it needs |
|---|---|
| Import a file | MongoDB, and for the page or the API the running server too, see [Getting started](getting-started.html) |
| Export a version | The same |
| Make a file with the example script and check it | BgExplorer installed, but no MongoDB |
| Make a file from your own program with `make_version_file` | The same |

### What is inside

A `.tar.gz` file (not `.zip`) with these files at its top level, not inside a
folder. Only `manifest.json` is required; a file that is left out counts as
having no documents.

| File | Holds |
|---|---|
| `manifest.json` | What the file is, and how many documents it has |
| `component.jsonl` | Components and Assemblies |
| `emission_spec.jsonl` | Assays and other emission specs |
| `hit_efficiency.jsonl` | Hit efficiencies |
| `activated_material.jsonl` | Activated materials |
| `version_settings.jsonl` | The version's settings |

`manifest.json` is the table of contents:

```json
{"format": "bgexplorer-version",
 "format_version": 1,
 "version_tag": "example_script",
 "exported": "2026-12-23T14:35:30",
 "counts": {"Component": 2, "EmissionSpec": 1, "HitEfficiency": 1}}
```

`format` and `format_version` stay as they are. `counts` gives the number of
documents (lines) in each file, by the name of its main class, with 0 for a
file that is left out. `version_tag` and `exported` are optional; they word the
description and the history of the imported version.

Each of the other files has one document per line, in MongoDB Extended JSON,
so `{"$oid": "..."}` stands for an id. Here are two lines made by the example
script below, shortened and spread over several lines. The first is in
`emission_spec.jsonl` and the second in `component.jsonl`:

```json
{"_cls": "EmissionSpec.Assay",
 "original_id": {"$oid": "6b2c4cb2921840cdf4b216b3"},
 "name": "steel", "category": "assay",
 "sources": [{"id": {"$oid": "6b2c4cb2921840cdf4b216b4"},
              "name": "U238", "category": "assay", "multiplier": "mass",
              "rate": {"str": "130 mBq/kg",
                       "id": "6b2c4cb2921840cdf4b216b5"}}]}

{"_cls": "Component.Assembly",
 "original_id": {"$oid": "6b2c4cb2921840cdf4b216bc"},
 "name": "fridge", "mass": {"value": 42.0, "units": "kg"},
 "hierarchy_level": 2,
 "children": [{"id": {"$oid": "6b2c4cb2921840cdf4b216bd"},
               "component": {"$oid": "6b2c4cb2921840cdf4b216b9"},
               "weight": 2.0}]}
```

The rules:

- `_cls` names the exact class, e.g. `Component` or `Component.Assembly`; a
  document in the wrong file is refused.
- Every document has an `original_id`, unique within its file. It is the
  document's identity in the version history.
- A reference to another document, such as the `component` in the assembly
  above, holds that document's `original_id`. Everything referred to must be in
  the file.
- `_id` and `version_tags` are ignored; every import gets new ones.
- SourceTerms aren't in the file; they are rebuilt on import.

{: .note }
The import checks the documents but doesn't recompute what saving normally
fills in, such as each source's `multiplier` and `category` above, or an
assembly's mass and `hierarchy_level`. So copy lines from an Export or build
them with the example script or with
[`make_version_file`](#making-a-file-from-your-own-program), which do this,
rather than typing them.

### Making a file with the example script

`examples/version_file/make_version_file.py` writes a small version file and
checks it. It needs BgExplorer installed but no MongoDB. The `examples` folder
isn't installed with the package, so run it from a copy of the repository:

```sh
python examples/version_file/make_version_file.py example_script.bgx.tar.gz
```

Change the values at the top of the script (the assay, the component, the
assembly and the hit efficiency) to make your own file. It ends by checking the
file the way the server does, and prints either `OK` and the counts, or each
problem it found. Then import the file as above.

To build the file from your own data instead of editing that script, see
[Making a file from your own program](#making-a-file-from-your-own-program).

### Making a file from your own program

Use this when your numbers are in a spreadsheet, a SQL database or simulation
output, and you want a whole version made from them. You write a short Python
program that makes the documents, and `make_version_file` writes the file. It
needs BgExplorer installed but no MongoDB. (To add a few assays or hit
efficiencies to a version that exists, use the collection's **Import** button
instead, see [Importing data](import.html#documents).)

There are four steps:

1. Make the documents in Python: `Assay`, `Component`, `Assembly` with its
   `Placement`s, `HitEfficiency`, and if you need them `ActivatedMaterial` with
   `CosmogenicActivation`, and `VersionSettings`.
2. Call `make_version_file(fileobj, version_tag, documents)`.
3. Check the file with `read_version_file`, which is what the server does first.
4. Import the file: the **Import** page, the API, or the command line.

Here is a complete program. It makes an assay, a component made of it, an
assembly of two of those components, and a hit efficiency, and it writes
`my_model.bgx.tar.gz` in the folder you run it from:

```python
from bgexplorer.models.assay import Assay
from bgexplorer.models.component import Assembly, Component, Placement
from bgexplorer.models.hiteff import HitEfficiency
from bgexplorer.models.versionfile import make_version_file
from bgexplorer.versioning.archive import VersionFileError, read_version_file

steel = Assay(name='steel',
              sources=dict(U238='130 mBq/kg', K40='10 +- 1 mBq/kg'))
flange = Component(name='flange', mass='21 kg', location='flange',
                   specs=[steel])
fridge = Assembly(name='fridge',
                  children=[Placement(component=flange, weight=2)])
hiteff = HitEfficiency(source='K40', location='flange',
                       scalars=dict(countrate='0.1 +- 0.01 dru/mBq'))

# the order doesn't matter: the fridge may come before its flange
documents = [fridge, flange, steel, hiteff]
with open('my_model.bgx.tar.gz', 'wb') as f:
    manifest = make_version_file(f, 'my_model', documents)
print(manifest['counts'])

# check the file the way the server does
try:
    with open('my_model.bgx.tar.gz', 'rb') as f:
        read_version_file(f)
except VersionFileError as e:
    print(e)
    for problem in e.problems:
        print(' ', problem)
else:
    print('OK')
```

It prints the number of documents of each kind, then `OK`. Import the file into
your database with the command line (replace the `--uri` with your own, see
[Which database?](#from-a-program-or-the-command-line)):

```sh
bgexplorer-versions --uri mongodb://localhost:27017/bgexplorer import my_model.bgx.tar.gz --name my-model
```

The new version `my-model` has the assay, the flange, a `fridge` of mass 42 kg,
the hit efficiency, and its **History** says it was imported from a file of
`my_model`.

**What `make_version_file` does for you.** It fills in what saving a document
would, so you don't:

- gives every document its `original_id`, which the others refer to it by;
- fills in each source's `multiplier` and `category`, and adds the sources the
  version's settings generate: with the default settings the assay above also
  gets `U235` and `Ra226` from its `U238`;
- gives an assembly its mass and `hierarchy_level`, from its children, whatever
  order you list the documents in;
- fills in each hit efficiency's list of scalars and spectra, and the version
  settings' display units and bins from the hit efficiencies;
- writes one `VersionSettings`: the one you put in `documents`, for example
  `VersionSettings(addsources=[])` to switch off the generated sources, or the
  defaults if you give none.

**What you must do.**

- List every document that another one refers to: an assembly's components, a
  component's assays, an activation's material. Otherwise the check says "refers
  to documents that aren't in the file".
- Give at most one `VersionSettings`, and no `SourceTerm`s, which are rebuilt on
  import.
- The second argument, `'my_model'` above, is only the text **History** shows
  ("imported from a file of my_model"). The version's name is the one you give
  when you import.
- The documents are kept in memory while the file is made, so a model far
  larger than the example below needs the memory for it.

**If it raises.** A `ValueError` means a document can't be in a version file,
or there are two `VersionSettings`. A `ValidationError` names the document and
what is wrong with it, for example a hit efficiency whose unit doesn't fit the
others'; no file is written in that case. Anything else wrong with the file is
listed by `read_version_file` with its file and line, as in
[If the file is refused](#if-the-file-is-refused).

**A bigger model.** The repository's `examples/qis/qis.py` builds the QIS
example this way, about 220 documents with 153 hit efficiencies. Run it from a
copy of the repository, with no database, to get a file you can import:

```sh
python examples/qis/qis.py qis.bgx.tar.gz
bgexplorer-versions --uri mongodb://localhost:27017/bgexplorer import qis.bgx.tar.gz --name big
```

{: .note }
The function `make_version_file` here and the script
`examples/version_file/make_version_file.py` above share a name but are
different things: the script writes the file by hand, the function does it for
any documents you give it.

### If the file is refused

The file is checked as a whole, so nothing is created if it is refused. The
page, the API and the command line list each problem with its file and line
number, up to 20. The usual causes are:

- files inside a folder, or an archive wrapped around the right one: the
  message lists the names that are allowed, at the top level;
- a count in `manifest.json` that doesn't match the number of lines;
- a reference to an `original_id` that isn't in the file.

## History

Creating, deleting, importing into and merging versions is recorded, and shown
as the **History** on each version's overview. There are no commits: tags are
the only snapshots, so make a tag before a change you may want to go back to.
