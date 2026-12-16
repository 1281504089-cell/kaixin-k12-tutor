from pathlib import Path
import os,time,subprocess
from concurrent.futures import ThreadPoolExecutor
from urllib.request import Request
from hashlib import sha256
from deploy import HERE, BUILD, REPO, STUDENT_TAG, STABLE, assets, release, read, match, evidence, net, gh, cos_gate
assert __debug__
assert os.environ['GITHUB_REF']=='refs/heads/codex/desktop-stable-5ca803b8'
out=Path('stable-deployment-evidence')
lock=read(HERE/'deployment-lock.json')
receipt=read(out/'student-github-published.json')
assert receipt['published'] and receipt['source_commit']==BUILD==lock['source_commit']
assert gh('repos/'+REPO+'/releases/latest')['id']==receipt['release_id']==lock['draft_id']
assert gh('repos/'+REPO+'/git/ref/heads/main')['object']['sha']==lock['source_carrier_commit']
cos_gate(lock)
live=assets(release(STABLE))
student=assets(release(STUDENT_TAG))
for a in lock['archives']:
 assert match(live[a['name']],a) and match(student[a['name']],a)
assert set(student).isdisjoint(lock['private_draft_only'])
for a in lock['source_supplements']+[lock['patch']]:assert match(student[a['name']],a)
def check(row):
 name=row['name']
 assert match(live[name],row) and row['bytes']<16384
 url='https://github.com/'+REPO+'/releases/download/'+STABLE+'/'+name
 for i in range(5):
  try:
   with net.open(Request(url,headers={'User-Agent':'Scholar-Public-Readback','Accept-Encoding':'identity','Cache-Control':'no-cache'}),timeout=45) as r:
    assert r.status==200
    body=r.read(row['bytes']+1)
   assert body==(HERE/'feed/github'/name).read_bytes() and len(body)==row['bytes'] and sha256(body).hexdigest()==row['sha256']
   return dict(row,url=url)
  except Exception:
   if i==4:raise RuntimeError('Anonymous readback failed for '+name) from None
   time.sleep(4*(i+1))
with ThreadPoolExecutor(max_workers=4) as pool:rows=list(pool.map(check,lock['feeds']))
assert len(rows)==127
subprocess.run(['node',HERE/'verify.mjs'],check=True)
evidence(out/'github-public-readback.json',dict(passed=True,commit=BUILD,tag=STUDENT_TAG,release_id=receipt['release_id'],source_carrier_commit=lock['source_carrier_commit'],verified_manifests=rows,archives=lock['archives'],latest=True,cos_matches=True,anonymous=True))
