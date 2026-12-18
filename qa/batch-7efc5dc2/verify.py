from pathlib import Path as P
import os,json,subprocess as sp,hashlib,gzip,base64,shutil
assert __debug__
repo='1281504089-cell/kaixin-k12-tutor'
assert os.environ['GITHUB_REPOSITORY']==repo and os.environ['GITHUB_REF']=='refs/heads/codex/desktop-batch-7efc5dc2'
here=P(__file__).resolve().parent
raw=gzip.decompress(base64.b64decode(b''.join(part.read_bytes() for part in sorted(here.glob('data-*.b64'))),validate=True))
assert len(raw)<4*1024**2
plan=json.loads(raw)
work=P(os.environ['RUNNER_TEMP'])/'scholar-signed-batch'
work.mkdir()
def gh(*args):return json.loads(sp.check_output(['gh','api',*args]))
draft=gh('repos/'+repo+'/releases/'+str(plan['draft']))
assert draft['draft'] and draft['prerelease'] and draft['tag_name']==plan['tag'] and draft['id']==plan['draft']
items={a['name']:a for a in draft['assets']}
assert len(plan['archives'])==15
assert shutil.disk_usage(work).free>sum(x['bytes'] for x in plan['archives'])+1024**3
for a in plan['archives']:
 name=a['name'];remote=items[name]
 assert name==P(name).name and '7efc5dc2' in name and name.endswith('.tar.gz')
 assert remote['state']=='uploaded' and remote['digest']=='sha256:'+a['sha256'] and remote['size']==a['bytes']
 file=work/name
 with file.open('xb') as f:
  sp.run(['gh','api','-H','Accept: application/octet-stream',f"repos/{repo}/releases/assets/{remote['id']}"],stdout=f,check=True,timeout=840)
 with file.open('rb') as f:
  assert file.stat().st_size==a['bytes'] and hashlib.file_digest(f,'sha256').hexdigest()==a['sha256']
 print('Verified frozen archive',name,flush=True)
os.environ.pop('GH_TOKEN',None)
results={}
for channel in ['cos','github']:
 directory=work/channel
 directory.mkdir()
 for a in plan['archives']:os.link(work/a['name'],directory/a['name'])
 for file,data in plan['channels'][channel].items():
  assert file==P(file).name and file.startswith('runtime-') and file.endswith('.json')
  (directory/file).write_bytes(data.encode())
 assert len(plan['channels'][channel])==130
 args=['node',str(here/'scripts/check-update-batch.mjs'),str(directory)]
 for n,old in enumerate(plan['baselines']):
  f=directory/f'baseline-{n}.json'
  f.write_bytes(old.encode())
  args+=['--delta-from',str(f)]
 row=json.loads(sp.check_output(args,timeout=750))
 assert row['passed'] and row['commit']==plan['commit'] and len(row['targets'])==3 and row['deltaBaselines']==len(plan['baselines'])
 results[channel]=row
 print(channel,row,flush=True)
P('signed-batch.json').write_text(json.dumps(dict(passed=True,commit=plan['commit'],archives=plan['archives'],channels=results,plan_sha256=hashlib.sha256(raw).hexdigest(),run=os.environ['GITHUB_RUN_ID'],workflow_sha=os.environ['GITHUB_SHA']),indent=2))
