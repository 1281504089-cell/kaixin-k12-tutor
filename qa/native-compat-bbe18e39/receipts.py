from pathlib import Path
import os,zipfile,hashlib,subprocess as sp,json
l=json.loads(Path(__file__).with_name('input-lock.json').read_bytes())
env=os.environ
repo=env['GITHUB_REPOSITORY']
assert repo=='1281504089-cell/kaixin-k12-tutor' and env['GITHUB_REF']=='refs/heads/'+l['draft_branch']
target=env['QA_TARGET'];assert target in l['targets']
def api(route):return json.loads(sp.check_output(['gh','api','repos/'+repo+('/'+route if route else '')]))
assert api('')['private']
def catalog():
 r=api('releases/'+str(l['draft_id']))
 assert r['draft'] and r['tag_name']==l['draft_tag'] and r['prerelease']
 return r['assets']
out=Path('native-proof-'+env['GITHUB_RUN_ID']+'-'+env['GITHUB_RUN_ATTEMPT']+'-'+target+'.zip')
assert all(a['name']!=out.name for a in catalog())
root=Path('native-evidence')
with zipfile.ZipFile(out,'x',compression=zipfile.ZIP_DEFLATED) as pack:
 for f in root.rglob('*'):
  if f.is_file() and f.suffix in {'.json','.jsonl','.log','.png'}:
   assert not f.is_symlink() and f.resolve().is_relative_to(root.resolve())
   body=f.read_bytes()
   assert env['GH_TOKEN'].encode() not in body
   pack.writestr(f.relative_to(root).as_posix(),body)
assert out.stat().st_size<128*1024**2
sp.run(['gh','release','upload',l['draft_tag'],out.name,'-R',repo],check=True,timeout=180)
r,=[a for a in catalog() if a['name']==out.name]
assert r['digest']=='sha256:'+hashlib.sha256(out.read_bytes()).hexdigest()
print('Verified test receipts',out.name,r['digest'])
