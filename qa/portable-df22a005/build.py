"""Build the separate draft from the two verified inputs already held by GitHub."""
import argparse
from hashlib import file_digest
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import tarfile
import shutil

here=Path(__file__).resolve().parent
sys.path.extend(map(str,[here.parent/'native-17bf2ce',here.parent/'native-67725a69']))
from draft_assets import draft,pinned_draft_asset
from retain_verified_media import upload_one

OLD={'draft_title':'Scholar desktop 67725a69 native QA draft'}
NEXT={'draft_title':'Scholar desktop df22a005 native QA draft'}
PLAN=json.loads((here/'rewrite-locked.json').read_bytes())


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('kind',choices=('update','offline'))
    args=parser.parse_args()
    assert os.environ['GITHUB_REF']=='refs/heads/codex/desktop-native-qa-df22a005'
    previous,assets=draft(OLD)
    new,known=draft(NEXT)
    assert previous['id']==465887654 and previous['draft']
    assert new['id']!=previous['id'] and new['draft']
    old=PLAN['previous'][args.kind]
    with tempfile.TemporaryDirectory(prefix='windows-portable-core-',dir=os.environ['RUNNER_TEMP']) as folder:
        folder=Path(folder)
        source=folder/old['name']
        expected_name=old['name'].replace('67725a69','df22a005')
        assert expected_name!=old['name']
        result=folder/expected_name
        pinned_draft_asset(assets,old,source)
        payload=folder/'payload'
        payload.mkdir()
        shutil.copy2(here/'launcher-manifest.json',payload)
        module=payload/'math_review.py'
        with tarfile.open(source,'r:gz') as archive:
            with archive.extractfile('core/deeptutor/visualizers/math_review.py') as body:
                module.write_bytes(body.read())
        subprocess.run(['patch','--batch','--fuzz=0','--silent',str(module),str(here/'math-review.patch')],check=True)
        raw=subprocess.check_output([sys.executable,str(here/'rewrite-portable-core.py'),str(source),
            str(result),str(here/'rewrite-locked.json'),str(payload),args.kind])
        receipt=json.loads(raw)
        assert receipt['name']==expected_name
        with result.open('rb') as stream:
            assert file_digest(stream,'sha256').hexdigest()==receipt['sha256']
        current=known.get(expected_name)
        if not current:
            asset_id=upload_one(new,{**receipt,'file':expected_name},result)
        else:
            asset_id=current['id']
        value,latest=draft(NEXT)
        actual=latest[expected_name]
        assert value['id']==new['id'] and value['draft']
        assert (actual['id'],actual['state'],actual['size'],actual['digest'])==(
            asset_id,'uploaded',receipt['bytes'],'sha256:'+receipt['sha256'])
        print(json.dumps({'source_commit':PLAN['commit'],'draft_id':new['id'],'kind':args.kind,**receipt,
                         'asset_id':asset_id,'source_asset_id':assets[old['name']]['id']}),flush=True)


if __name__=='__main__':
    main()
