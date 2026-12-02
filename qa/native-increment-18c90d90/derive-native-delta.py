"""Retain the already signed native delta if the browser upload has not arrived."""
import gzip
from hashlib import sha256
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile

HERE=Path(__file__).resolve().parents[1]/"portable-18c90d90"
sys.path.insert(0,str(HERE))
from build import OLD, NEXT, PLAN, draft, pinned_draft_asset, upload_one
LOCK=json.loads((HERE.parent/'native-18c90d90/input-lock.json').read_bytes())
EXPECTED=LOCK['targets']['macos-x64']['delta']
PREVIOUS={
    'name':'delta-9719ddda-to-68a6da7e.tar.gz','bytes':13261788,
    'sha256':'444a1bf70b888b1334cded2ff324a49d178671785c01d46470934c10cd418a14',
}
MODULES={
 'core/deeptutor/services/student_learning/study_quiz.py':'study-quiz.patch',
 'core/deeptutor/agents/chat/agentic_pipeline.py':'chat-pipeline.patch',
 'core/deeptutor/services/student_learning/question_grounding.py':'question-grounding.patch',
}
assert os.environ['GITHUB_REF']=='refs/heads/'+LOCK['draft_branch']
release, assets=draft(NEXT)
assert release['id']==LOCK['draft_id'] and release['draft']


def observed(assets):
    item=assets.get(EXPECTED['archive'])
    if not item or item['state']!='uploaded':
        return None
    assert (item['size'],item['digest'])==(EXPECTED['bytes'],'sha256:'+EXPECTED['sha256'])
    return item['id']


if asset_id:=observed(assets):
    print(json.dumps({'draft_id':release['id'],'asset_id':asset_id,'method':'existing signed asset'}))
    raise SystemExit(0)

previous, assets=draft(OLD)
assert previous['id']==465950500 and previous['draft']
with tempfile.TemporaryDirectory(prefix='scholar-native-delta-') as directory:
    room=Path(directory)
    file=room/PREVIOUS['name']
    pinned_draft_asset(assets,PREVIOUS,file)
    destination=room/EXPECTED['archive']
    replacements={
        'BUILD_COMMIT':(PLAN['commit']+'\n').encode(),
        'launcher/manifest.json':(HERE/'launcher-manifest.json').read_bytes(),
    }
    with tarfile.open(file,'r:gz') as before:
        for path, patch in MODULES.items():
            module=room/Path(path).name
            module.write_bytes(before.extractfile(path).read())
            subprocess.run(['patch','--batch','--fuzz=0','--silent',str(module),str(HERE/patch)],check=True)
            replacements[path]=module.read_bytes()
        assert {name:sha256(data).hexdigest() for name,data in replacements.items()}==PLAN['replacements']
        entries=before.getmembers()
        assert entries[0].name=='delta-inventory.json'
        inventory=json.load(before.extractfile(entries[0]))
        assert inventory['fromCoreSha256']==EXPECTED['fromCoreSha256']
        assert inventory['toCoreSha256']==PLAN['previous']['update']['sha256']
        assert set(replacements)<={member.name for member in entries[1:]}
        inventory['toCoreSha256']=EXPECTED['toCoreSha256']
        for row in inventory['files']:
            if (body:=replacements.get(row['file'])) is not None:
                row.update(bytes=len(body),sha256=sha256(body).hexdigest())
        with destination.open('xb') as raw, gzip.GzipFile(filename='',mode='wb',fileobj=raw,mtime=0,compresslevel=6) as compressed, \
              tarfile.open(fileobj=compressed,mode='w|',format=tarfile.PAX_FORMAT) as target:
            descriptor=json.dumps(inventory,separators=(',',':')).encode()
            entry=tarfile.TarInfo('delta-inventory.json')
            entry.size=len(descriptor)
            target.addfile(entry,io.BytesIO(descriptor))
            for entry in entries[1:]:
                if (body:=replacements.get(entry.name)) is not None:
                    entry.size=len(body)
                    target.addfile(entry,io.BytesIO(body))
                else:
                    target.addfile(entry,before.extractfile(entry))
    assert (destination.stat().st_size,sha256(destination.read_bytes()).hexdigest())==(EXPECTED['bytes'],EXPECTED['sha256'])
    _, assets=draft(NEXT)
    if not observed(assets):
        try:
            upload_one(release,{**EXPECTED,'file':destination.name},destination)
        except subprocess.CalledProcessError:
            assert observed(draft(NEXT)[1])
    found=observed(draft(NEXT)[1])
    assert found
    print(json.dumps({'draft_id':release['id'],'asset_id':found,'method':'verified private GitHub reconstruction',
                      'file':destination.name,'sha256':EXPECTED['sha256']}),flush=True)
