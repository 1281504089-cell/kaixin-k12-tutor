"""Preserve replaced history and stage only immutable verified update objects."""
from base64 import b64decode
from io import BytesIO
from concurrent.futures import ThreadPoolExecutor
from zipfile import ZipFile
from transfer import BUILD,HERE,REPO,STABLE,HISTORY,assets,release,gh,read,download,descriptor,ensure,evidence,match
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from time import sleep

assert __debug__ and os.environ['GITHUB_REF']=='refs/heads/codex/desktop-stable-fc9ce228'
lock=read(HERE/'lock.json')
gate=read(HERE/'native-gate.json')
assert gate['passed'] and gate['source_commit']==lock['source_commit']==BUILD and gate['core']==lock['core']
assert set(gate['native'])==set(gate['fallback'])==set(lock['previous'])
assert all(r['passed'] for group in (gate['native'],gate['fallback']) for r in group.values())
result=Path('gh-stage-evidence')
result.mkdir()

def remove_exact(name, row):
    path=f'repos/{REPO}/releases/assets/{row["id"]}'
    fresh=gh(path)
    assert fresh['name']==name and fresh['digest']==row['digest'] and fresh['size']==row['size']
    subprocess.run(['gh','api','--method','DELETE',path],stdout=subprocess.DEVNULL,check=True)
    sleep(.6)

live,draft=release(STABLE),gh(f'repos/{REPO}/releases/488857098')
from json import dumps, loads
try:
    history=release(HISTORY)
except subprocess.CalledProcessError as exc:
    assert b'HTTP 404' in exc.stderr, exc.stderr.decode(errors='replace')[-400:]
    assert draft['draft'] and draft['prerelease'] and live['id']==437538031
    payload={'tag_name':HISTORY,'target_commitish':os.environ['GITHUB_SHA'],
              'name':'桌面版历史更新清单 · fc9ce228','body':'保留已替代的签名更新清单。',
              'draft':False,'prerelease':True,'make_latest':'false'}
    history=loads(subprocess.check_output(['gh','api','--method','POST',f'repos/{REPO}/releases','--input','-'],
              input=dumps(payload).encode(),timeout=90))
assert live['id']==437538031 and history['tag_name']==HISTORY and draft['id']==488857098
assert not live['immutable'] and not history['immutable'] and not live['draft'] and not history['draft']
assert draft['tag_name']=='student-qa-20261219-fc9ce228' and draft['draft'] and draft['prerelease']
current,old,staged=assets(live),assets(history),assets(draft)
assert len(set(current)-set(lock['retire'])|set(lock['aliases'])|set(lock['archives']))<=997
assert len(set(old)|set(lock['retire']))<=1000
for name,row in lock['previous'].items():
    assert match(current[name],row) and current[name]['id']==row['id']
for name,row in lock['archives'].items():
    assert match(staged[name],row),name
    assert name not in current or match(current[name],row)
for name,row in lock['aliases'].items():
    assert name not in current or match(current[name],row)

with TemporaryDirectory(dir=os.environ['RUNNER_TEMP'],prefix='verified-scholar-release-') as temp:
    work=Path(temp)
    feed=work/'feed'; feed.mkdir()
    with ZipFile(BytesIO(b64decode((HERE/'signed-feeds.b64').read_bytes(),validate=True))) as packed:
        wanted=lock['aliases']|lock['defaults']
        assert len(packed.infolist())==len(wanted)
        for name in wanted:
            info=packed.getinfo(name)
            assert len(Path(name).parts)==1 and info.file_size==wanted[name]['bytes']<16385
            (feed/name).write_bytes(packed.read(info))
            assert descriptor(feed/name)=={k:wanted[name][k] for k in ('bytes','sha256')}
    protected=work/'old-defaults'; protected.mkdir()
    for name,row in lock['previous'].items():
        download(current[name],row,protected/name)
        backup=ensure(draft,'previous-github-'+name,protected/name,staged)
        download(backup,row,work/('backed-up-'+name))
        assert (work/('backed-up-'+name)).read_bytes()==(protected/name).read_bytes()
    retired=work/'old-aliases'; retired.mkdir()
    def fetch_old(entry):
        name,row=entry
        assert Path(name).suffix=='.json' and (name in current or name in old)
        if name in current:
            assert current[name]['id']==row['id']
        download(current.get(name) or old[name],row,retired/name)
    with ThreadPoolExecutor(max_workers=6) as pool:
        list(pool.map(fetch_old,lock['retire'].items()))
    subprocess.run(['node',str(HERE/'verify.mjs'),str(feed),str(protected),str(retired)],check=True)
    for name,row in lock['retire'].items():
        backup=ensure(history,name,retired/name,old)
        download(backup,row,work/('preserved-'+name))
        assert (work/('preserved-'+name)).read_bytes()==(retired/name).read_bytes()
        if name in current:
            remove_exact(name,current.pop(name))
    def put_archive(entry):
        name,row=entry
        if name not in current:
            local=work/name
            download(staged[name],row,local)
            ensure(live,name,local,current)
            local.unlink()
    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(put_archive,lock['archives'].items()))
    for name in lock['aliases']:
        ensure(live,name,feed/name,current)
    end=assets(live)
    for name,row in (lock['aliases']|lock['archives']|lock['previous']).items():
        assert match(end[name],row)
    assert all(end[name]['id']==row['id'] for name,row in lock['previous'].items())
    evidence(result/'staged.json',{'passed':True,'source_commit':BUILD,'core':lock['core'],
        'archives':len(lock['archives']),'dated_manifests':len(lock['aliases']),
        'old_aliases_archived':len(lock['retire']),'stable_defaults_unchanged':True,
        'stable_release':437538031,'draft_release':488857098,'workflow_sha':os.environ['GITHUB_SHA']})
