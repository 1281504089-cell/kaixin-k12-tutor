"""Put the exact source restoration patch and metadata on GitHub after COS."""
from base64 import b64encode
import gzip
from hashlib import sha256
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from deploy import API, BUILD, HERE, REPO, assets, cos_gate, draft, download, evidence, gh, read


def write_api(endpoint, payload, method='POST'):
    request=json.dumps(payload,separators=(',',':')).encode()
    return json.loads(subprocess.check_output(['gh','api','--method',method,endpoint,'--input','-'],
                                             input=request,stderr=subprocess.PIPE))


def git_blob(value):
    return sha256(value).hexdigest(),len(value)


lock=read(HERE/'deployment-lock.json')
source_path=HERE/'source-7efc5dc2.json'
record=read(source_path)
assert lock['source_commit']==record['commit']==BUILD and lock['source_tree']==record['tree']
assert not lock['source_carrier_commit']
assert record['runtime_archive']==lock['core']
cos_gate(lock)
current_draft=draft(lock)
assert current_draft['draft'] is True and current_draft['id']==lock['draft_id']
wanted=lock['patch']
with TemporaryDirectory(prefix='scholar-github-source-') as tmp:
    patchfile=Path(tmp)/wanted['name']
    download(assets(draft(lock))[wanted['name']],wanted,patchfile)
    compressed=patchfile.read_bytes()
    with gzip.open(patchfile,'rb') as package:
        patch=package.read(record['expanded_patch']['bytes']+1)
assert git_blob(patch)==(record['expanded_patch']['sha256'],record['expanded_patch']['bytes'])
assert git_blob(compressed)==(record['patch']['sha256'],record['patch']['bytes'])==(wanted['sha256'],wanted['bytes'])
assert record['patch']['file']=='releases/patches/'+wanted['name']
contributions={record['patch']['file']:compressed,'releases/'+source_path.name:source_path.read_bytes()}
base=f'repos/{REPO}/git'
head=gh(f'{base}/ref/heads/main')['object']['sha']
current=gh(f'{base}/commits/{head}')
existing=gh(f'{base}/trees/{current["tree"]["sha"]}?recursive=1')
assert not existing['truncated']
lookup={row['path']:row for row in existing['tree']}
if set(contributions)&set(lookup):
    assert set(contributions)<=set(lookup)
    result=head
else:
    rows=[]
    for path,raw in contributions.items():
        blob=write_api(f'{base}/blobs',{'encoding':'base64','content':b64encode(raw).decode('ascii')})
        rows.append({'path':path,'mode':'100644','type':'blob','sha':blob['sha']})
    tree=write_api(f'{base}/trees',{'base_tree':current['tree']['sha'],'tree':rows})['sha']
    created=write_api(f'{base}/commits',{'message':'Record the 7efc5dc2 desktop source and signed distribution',
                                          'tree':tree,'parents':[head]})['sha']
    assert gh(f'{base}/ref/heads/main')['object']['sha']==head
    result=write_api(f'{base}/refs/heads/main',{'sha':created,'force':False},method='PATCH')['object']['sha']
    assert result==created
assert gh(f'{base}/ref/heads/main')['object']['sha']==result
for name,raw in contributions.items():
    file=gh(f'repos/{REPO}/contents/{name}?ref={result}','--header','Accept: application/vnd.github.object+json')
    digest,length=git_blob(raw)
    assert file['size']==length and file['path']==name
    from urllib.request import urlopen
    url=f'https://raw.githubusercontent.com/{REPO}/{result}/{name}'
    assert file['download_url']==url
    with urlopen(url,timeout=90) as response:
        assert response.url==url and git_blob(response.read(length+1))==(digest,length)
evidence(Path('stable-deployment-evidence/source-carrier.json'),{'passed':True,'main_commit':result,'previous_main_commit':head,
                              'source_commit':BUILD,'tree':record['tree'],'patch':record['patch']})
print(json.dumps({'source_commit':BUILD,'main_commit':result}),flush=True)
