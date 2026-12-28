""" Write a small version file and check that a server would accept it

    python examples/version_file/make_version_file.py [FILE]

FILE defaults to example_script.bgx.tar.gz. BgExplorer must be installed, but no
database is needed. To import the file, use the Import page of a running
server. Change the values below to make your own file; see "Export and import"
in docs/versions.md for the format.
"""
import datetime
import io
import json
import sys
import tarfile

from bson import ObjectId, json_util

import bgexplorer.models.signals  # noqa: F401, sets the file format's name
from bgexplorer.models.assay import Assay
from bgexplorer.models.component import Assembly, Component, Placement
from bgexplorer.models.emissionspec import EmissionSpec
from bgexplorer.models.hiteff import HitEfficiency
from bgexplorer.versioning import archive

VERSION_TAG = 'example_script'
ASSAY = dict(name='steel', sources=dict(U238='130 mBq/kg', K40='10 +- 1 mBq/kg'))
COMPONENT = dict(name='flange', mass='21 kg', location='flange')
ASSEMBLY = dict(name='fridge', number_of_flanges=2)
HITEFF = dict(source='K40', location='flange',
              scalars=dict(countrate='0.1 +- 0.01 dru/mBq'))


def add_member(tar, name, data):
    info = tarfile.TarInfo(name)
    info.size = len(data)
    tar.addfile(info, io.BytesIO(data))


def build(fileobj):
    """ Write a version file to `fileobj` """
    # every document needs an original_id; others refer to it by that id
    assay = Assay(original_id=ObjectId(), **ASSAY)
    component = Component(original_id=ObjectId(), specs=[assay], **COMPONENT)
    assembly = Assembly(
        name=ASSEMBLY['name'], original_id=ObjectId(),
        children=[Placement(component=component,
                            weight=ASSEMBLY['number_of_flanges'])])
    hiteff = HitEfficiency(original_id=ObjectId(), **HITEFF)
    # fill in what saving would, as a file has no database to do it: each
    # source's multiplier and category, the assembly's mass and level, and
    # the hit efficiency's list of scalars
    for source in assay.sources:
        source.category = source.category or assay.category
        source.clean()
    component.clean()
    assembly.clean()
    hiteff.scalars_keys = list(hiteff.scalars)
    # an Assembly is a kind of Component, so it goes in the same file
    documents = {Component: [component, assembly], EmissionSpec: [assay],
                 HitEfficiency: [hiteff]}
    manifest = dict(
        format='bgexplorer-version', format_version=archive.FORMAT_VERSION,
        version_tag=VERSION_TAG,
        exported=datetime.datetime.now().isoformat(timespec='seconds'),
        counts={cls.__name__: len(docs) for cls, docs in documents.items()})
    with tarfile.open(fileobj=fileobj, mode='w:gz') as tar:
        for cls, docs in documents.items():
            lines = [json_util.dumps(doc.to_mongo(),
                                     json_options=archive.JSON_OPTIONS)
                     for doc in docs]
            add_member(tar, f"{cls._get_collection_name()}.jsonl",
                       ('\n'.join(lines) + '\n').encode())
        add_member(tar, archive.MANIFEST_NAME, json.dumps(manifest).encode())
    return manifest


def main(path='example_script.bgx.tar.gz'):
    with open(path, 'wb') as f:
        build(f)
    try:
        with open(path, 'rb') as f:
            manifest, _ = archive.read_version_file(f)
    except archive.VersionFileError as e:
        print(f"{path}: {e}")
        for problem in e.problems:
            print(f"  {problem}")
        return 1
    print(f"{path}: OK, {manifest['counts']}")
    return 0


if __name__ == '__main__':
    sys.exit(main(*sys.argv[1:2]))
