"""Keep the exact clean-install-tested media in its isolated QA draft."""
import json,hashlib,os,subprocess as sp
from pathlib import Path
assert __debug__
lock=json.loads(Path(__file__).with_name('input-lock.json').read_bytes())
proof=json.loads(Path('native-evidence/native-acceptance.json').read_bytes())
repo='1281504089-cell/kaixin-k12-tutor'
assert os.environ['GITHUB_REPOSITORY']==repo and os.environ['GITHUB_REF']=='refs/heads/'+lock['draft_branch']
assert os.environ['GITHUB_SHA']==proof['workflow_sha'] and proof['run_id']==os.environ['GITHUB_RUN_ID']
assert proof['passed'] and proof['source_commit']==lock['source_commit'] and proof['offline_core']==lock['offline_core']
assert proof['target']==os.environ['QA_TARGET'] and proof['fresh_install']['textbook_originals_verified']==lock['textbook_count']
root=Path(proof['retained_media_path']).resolve(strict=True)
assert root.is_relative_to(Path(os.environ['RUNNER_TEMP']).resolve()) and root.name=='fresh-installer-media'
def catalog():
 data=json.loads(sp.check_output(['gh','api',f"repos/{repo}/releases/{lock['draft_id']}"]))
 assert data['draft'] and data['prerelease'] and data['tag_name']==lock['draft_tag'] and data['name']==lock['draft_title']
 return {r['name']:r for r in data['assets']}
out=[]
for item in proof['installer_media']:
 name=item['file']
 assert name==Path(name).name and name.startswith('Kaixin-Super-Scholar-')
 if '-Runtime.' in name:
  row,=[r for r in lock['targets']['windows-x64']['baseline_installers'] if r['name']==name]
  assert row['sha256']==item['sha256'] and row['bytes']==item['bytes'] and row.get('source_tag')
  continue
 path=root/name
 assert path.resolve(strict=True)==path and path.stat().st_size==item['bytes']<2**31
 if name.endswith(('-Core.001','-Core.002')):
  assert proof['target']=='windows-x64'
  part=lock['offline_parts'][int(name[-3:])-1]
  assert item['sha256']==part['sha256'] and item['bytes']==part['bytes']
 else:
  assert name.endswith(('dmg','dmgpart','Setup.exe'))
 with path.open('rb') as stream:assert hashlib.file_digest(stream,'sha256').hexdigest()==item['sha256']
 if name not in catalog():
  sp.run(['gh','release','upload',lock['draft_tag'],str(path),'--repo',repo],check=True,timeout=1900)
 row=catalog()[name]
 assert row['state']=='uploaded' and row['digest']=='sha256:'+item['sha256'] and row['size']==item['bytes']
 out.append({'name':name,'sha256':item['sha256'],'size':item['bytes'],'id':row['id']})
assert len(out)==3 if proof['target']=='windows-x64' else len(out) in (4,5,6,7)
Path('native-evidence/media-readback.json').write_text(json.dumps(out,indent=2))
