"""Keep the exact verified archive in the isolated draft for the subsequent release job."""
import json, os, hashlib, subprocess as sp
from pathlib import Path as P
assert __debug__
repo='1281504089-cell/kaixin-k12-tutor'
here=P(__file__).resolve().parent
read=lambda p:json.loads(p.read_bytes())
root=P(os.environ['RUNNER_TEMP']).resolve()
e=P('bridge-native-evidence')
proof=read(e/'bridge-acceptance.json')
target=os.environ['QA_TARGET']
assert proof['target']==target and proof['passed'] and proof['native']['native_window']
assert proof['workflow_sha']==os.environ['GITHUB_SHA'] and proof['run_id']==os.environ['GITHUB_RUN_ID']
assert os.environ['GITHUB_REPOSITORY']==repo
lock=read(here.with_name('native-'+proof['commit'][:8])/'input-lock.json')
assert os.environ['GITHUB_REF']=='refs/heads/'+lock['draft_branch'] and lock['source_commit']==proof['commit']
b,=[v for v in read(here/'bridges.json') if v['target']==target]
assert proof['archive']==dict(file=b['name'],bytes=b['bytes'],sha256=b['sha256'])
name=b['name']
assert name==P(name).name and name.startswith('kaixin-bridge-') and name.endswith('.tar.gz')
file=root/name
assert file.resolve(strict=True)==file and file.stat().st_size==b['bytes']<2**31
with file.open('rb') as f:assert hashlib.file_digest(f,'sha256').hexdigest()==b['sha256']
def lookup():
 r=json.loads(sp.check_output(['gh','api',f"repos/{repo}/releases/{lock['draft_id']}"]))
 assert r['draft'] and r['prerelease'] and r['name']==lock['draft_title'] and r['tag_name']==lock['draft_tag']
 return next((a for a in r['assets'] if a['name']==name),None)
if lookup() is None:
 sp.run(['gh','release','upload',lock['draft_tag'],str(file),'--repo',repo],check=True,timeout=2100)
r=lookup()
assert r['state']=='uploaded' and r['digest']=='sha256:'+b['sha256'] and r['size']==b['bytes']
(e/'bridge-archive.json').write_text(json.dumps({k:r[k] for k in ('id','name','size','state','digest')},indent=2))
