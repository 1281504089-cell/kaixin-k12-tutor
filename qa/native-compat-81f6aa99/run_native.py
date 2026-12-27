"""Use the published native installer shell and the pinned private candidate bytes."""

import argparse
from contextlib import closing, contextmanager
from functools import partial
from hashlib import file_digest, sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import platform
import re
import shutil
import signal
import subprocess
import sqlite3
import sys
import tempfile
import threading
import time
from urllib.parse import quote
from urllib.request import Request, urlopen

HERE = Path(__file__).resolve().parent
RECIPE = HERE.parent / 'native-17bf2ce'
sys.path.extend([str(RECIPE), str(HERE.parent / 'native-9719ddda')])

from ci_fresh_install import MACHINES, verify_signature
from ci_repackage import install_native, prepare_candidate, read, replace_included_core, run, write
from draft_assets import draft, historical_installers, pinned_draft_asset
from student_acceptance import verify_student

LOCK = read(HERE / 'input-lock.json')
MEMORY = Path('data/user/memory/L3/profile.md')
MARKER = '4e3e2f96 桌面原生验收的合成学习记录\n'.encode()


def sha(path):
    with path.open('rb') as stream:
        return file_digest(stream, 'sha256').hexdigest()


def stop(process):
    if process.poll() is not None:
        return
    if os.name == 'nt':
        subprocess.run(['taskkill.exe', '/PID', str(process.pid), '/T', '/F'],
                       check=False, capture_output=True)
    else:
        try:
            os.killpg(process.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
    process.wait(timeout=40)


def boot(executable, home, log, **extra):
    env = {**os.environ, 'OPEN_DEEPTUTOR_TEST_HOME': str(home), **extra}
    for credential in ('GH_TOKEN','GITHUB_TOKEN'):
        env.pop(credential,None)
    with log.open('ab') as out:
        return subprocess.Popen([str(executable)], cwd=executable.parent, env=env,
                                stdout=out, stderr=subprocess.STDOUT,
                                start_new_session=os.name != 'nt')


def poll(function, seconds, label):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if result := function():
            return result
        time.sleep(1)
    raise TimeoutError(label)


def wait_ready(process, home, wanted, log_offset=0):
    def verified():
        assert process.poll() is None, 'Native app exited before learning UI was ready'
        runtime_log = home / 'logs/runtime.log'
        if not runtime_log.exists():
            return
        with runtime_log.open('rb') as stream:
            stream.seek(log_offset)
            text = stream.read().decode('utf-8', 'replace')
        if 'Desktop startup failed:' in text:
            raise RuntimeError(text[-1800:])
        urls = re.findall(r'Local:\s+(http://127\.0\.0\.1:\d+)', text)
        if not urls or not (home / 'active.json').exists() or read(home / 'active.json') != wanted:
            return
        try:
            root = urls[-1]
            with urlopen(root + '/api/settings/ui', timeout=4) as response:
                assert response.status == 200 and json.load(response)['language'] == 'zh'
            with urlopen(root + '/chat', timeout=6) as response:
                if response.status == 200:
                    return {'active_commit': wanted['commit'], 'native_pid': process.pid,
                            'chat': True, 'backend_through_ui': True, 'origin':root}
        except OSError:
            return
    return poll(verified, 900, 'Native learning UI never became ready')


class LocalFeed(BaseHTTPRequestHandler):
    def __init__(self, *args, files, **kwargs):
        self.files = files
        super().__init__(*args, **kwargs)
    def do_GET(self):
        file = self.files.get(self.path.removeprefix('/'))
        if file is None:
            self.send_error(404)
            return
        size = file.stat().st_size
        etag = '"' + self.server.asset_hashes[file] + '"'
        start = 0
        requested = self.headers.get('Range')
        if requested:
            bound = re.fullmatch(r'bytes=(\d+)-', requested)
            if not bound or not 0 < int(bound[1]) < size or self.headers.get('If-Match') != etag:
                self.send_error(416)
                return
            start = int(bound[1])
        self.send_response(206 if start else 200)
        self.send_header('Content-Length', str(size-start))
        self.send_header('ETag', etag)
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Content-Type', 'application/json' if file.suffix == '.json' else 'application/gzip')
        if start:
            self.send_header('Content-Range', f'bytes {start}-{size-1}/{size}')
        self.end_headers()
        with file.open('rb') as stream:
            stream.seek(start)
            shutil.copyfileobj(stream, self.wfile, 1024*1024)


@contextmanager
def loopback(files):
    with ThreadingHTTPServer(('127.0.0.1', 0), partial(LocalFeed, files=files)) as feed:
        feed.asset_hashes = {file: sha(file) for file in files.values()}
        worker = threading.Thread(target=feed.serve_forever, daemon=True)
        worker.start()
        try:
            yield f'http://127.0.0.1:{feed.server_port}'
        finally:
            feed.shutdown()
            worker.join()


def reseal_mac(resources):
    if os.name != 'nt':
        app = resources.parent.parent
        run('/usr/bin/codesign', '--force', '--sign', '-', app, timeout=1500)
        run('/usr/bin/codesign', '--verify', '--deep', '--strict', app, timeout=1500)


def probed_update(executable, resources, profile, baseline, selected, default, alias, delta, output, target, expected_build=None):
    app_root = resources / 'app'
    package = app_root / 'package.json'
    original = package.read_bytes()
    probe = app_root / 'native-update-probe.cjs'
    shutil.copyfile(HERE / probe.name, probe)
    shutil.copyfile(HERE/'demos.cjs',app_root/'demos.cjs')
    write(package, {**read(package), 'main':probe.name})
    reseal_mac(resources)
    name, report = alias.name, output / 'incremental-update.json'
    files = {f'runtime-{target}.json': default, name: alias, delta.name: delta}
    with loopback(files) as origin:
        spec = output / 'loopback-spec.json'
        write(spec, {'target':target,'origin':origin,'baseline':baseline,'selected':selected,
          'archive':{'name':delta.name,'bytes':delta.stat().st_size,'sha256':sha(delta)},
          'manifest':{'requested':name,'bytes':alias.stat().st_size,'sha256':sha(alias)},
          'launcherBuild':expected_build or LOCK['launcher_build'],'diskPreflight':{'free_bytes':shutil.disk_usage(profile).free},
          'transferOrigin':'local-only'})
        process = boot(executable, profile, output/'native-update.log', KX_QA_RECEIPT=str(report),
                       KX_QA_UPDATE_SPEC=str(spec))
        try:
            def finished():
                error = report.with_suffix('.json.error.json')
                if error.exists():
                    raise RuntimeError(error.read_text(encoding='utf-8'))
                return read(report) if report.exists() else None
            result = poll(finished, 2250, 'Actual application incremental update and restart')
            assert result['passed'] and result['signed_restart'] and result['check_again_current']
            assert result['source_commit'] == selected['commit']
            assert result['network']['bytes'] == delta.stat().st_size
            # The receipt is written immediately before app.quit() and the app's shutdown may take a moment.
            time.sleep(8)
        finally:
            stop(process)
            runtime_log = profile / 'logs/runtime.log'
            if runtime_log.is_file():
                shutil.copyfile(runtime_log, output / 'update-runtime.log')
            package.write_bytes(original)
            probe.unlink()
            (app_root/'demos.cjs').unlink()
            reseal_mac(resources)
    return result


def recover(executable, home, baseline, output):
    journal = home / 'upgrade.json'
    transaction = read(journal)
    assert transaction['phase'] == 'complete' and transaction['previous'] == baseline
    backup = Path(transaction['backup']).resolve(strict=True)
    assert backup.parent == (home / 'backups').resolve()
    assert (backup / MEMORY).read_bytes() == MARKER
    # Reopen the updated native launcher with a deliberately interrupted local transaction.
    (home / 'workspace' / MEMORY).write_bytes(b'Uncommitted synthetic interruption\n')
    write(journal, {**transaction,'phase':'testing'})
    start = (home/'logs/runtime.log').stat().st_size
    process = boot(executable, home, output/'recovery.log')
    try:
        ready = wait_ready(process, home, baseline, start)
        assert read(journal)['phase'] == 'recovered'
        route = home/'workspace-location.json'
        restored = home/read(route)['name'] if route.exists() else home/'workspace'
        assert (restored/MEMORY).read_bytes() == MARKER
        return {**ready,'phase':'recovered','learning_record_intact':True}
    finally:
        stop(process)


def verify_installed_math(origin, profile, core):
    seed=core/'deeptutor/services/student_learning/math-material-defaults'
    seed_manifest=read(seed/'.kaixin-math-materials.json')
    records=seed_manifest['originals']
    assert len(records)==3
    assert set(path.name for path in (seed/'raw').iterdir())=={value['sha256']+'.pdf' for value in records.values()}
    endpoint=origin+'/api/knowledge-bases'
    setup=origin+'/api/settings/workspace/student-study'
    with urlopen(Request(setup,method='POST'),timeout=65) as response:
        project,=(row for row in json.load(response) if row['subject']=='math')
    scope='?dt_workspace='+quote(project['workspace_id'],safe='')+'&resource_library=true'
    with urlopen(endpoint+'/list'+scope,timeout=50) as response:
        listed,=(row for row in json.load(response) if row.get('name')=='初中数学长期资料')
    assert listed['read_only'] is True and listed['id'], {'id':listed['id'],'read_only':listed['read_only']}
    files_path=endpoint+'/'+quote(listed['id'],safe='')+'/files'
    with urlopen(files_path+scope,timeout=20) as response:
        shown={row['name']:row['size'] for row in json.load(response)['files'] if row['type']=='file'}
    assert shown=={key:entry['bytes'] for key,entry in records.items()}
    for key,entry in records.items():
        page=files_path+'/'+quote(key,safe='')+scope+'&source_hash='+entry['sha256']
        with urlopen(Request(page,headers={'Range':'bytes=0-4'}),timeout=65) as response:
            assert response.status in (200,206) and response.read(5)==b'%PDF-'
    manifest,=(p for p in (profile/'workspace').rglob('.kaixin-math-materials.json') if p.parent.name=='初中数学长期资料')
    assert read(manifest)==seed_manifest
    index=manifest.with_name('page_ocr.sqlite3')
    assert sha(index)==seed_manifest['index_sha256']
    with closing(sqlite3.connect(index.as_uri()+'?mode=ro',uri=True)) as database:
        counts=dict(database.execute('SELECT source_key, COUNT(DISTINCT page) FROM pages GROUP BY source_key'))
        for source_key, row in records.items():
            hits=database.execute("SELECT COUNT(*) FROM pages WHERE source_key=? AND digest=? AND text LIKE ?",
                                  (source_key,row['sha256'],'%二次函数%')).fetchone()[0]
            assert hits>0, source_key
    assert counts=={key:value['indexed_pages'] for key,value in records.items()} and sum(counts.values())==674
    return {'originals_present':len(shown),'original_pages':sum(counts.values()),'original_titles_and_bytes_verified':True,'scoped_math_project_read_only':True,'indexed_body_text_verified':True}


def signed_json(manifest):
    return (json.dumps(manifest, ensure_ascii=False, indent=2)+'\n').encode()

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('target', choices=list(MACHINES))
    parser.add_argument('--evidence', type=Path, required=True)
    parser.add_argument('--downloads-only', action='store_true')
    parser.add_argument('--with-adjacent', action='store_true')
    parser.add_argument('--retain-verified-media', action='store_true')
    args = parser.parse_args()
    if platform.machine() != MACHINES[args.target] or (os.name == 'nt') != (args.target=='windows-x64'):
        raise ValueError('Run on the expected native OS and architecture')
    target = args.target
    row = LOCK['targets'][target]
    output = args.evidence.resolve()
    output.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix='native-scholar-4e3e2f96-',dir=os.environ['RUNNER_TEMP']))
    free = shutil.disk_usage(work).free
    input_bytes = sum(value['bytes'] for value in row['baseline_installers'])
    wait_for_space = LOCK['offline_core']['bytes'] + row['delta']['bytes'] + 128*1024**2
    if not args.downloads_only:
        wait_for_space += input_bytes
    write(output/'disk.json',{'available':free,'download_bytes_required':wait_for_space,
                             'prior_media_bytes':input_bytes,'sequential_cleanup':True})
    if free < wait_for_space:
        raise RuntimeError(f'Scratch needs {wait_for_space} bytes for the verified inputs; this runner has {free}')
    offline = LOCK['offline_core']
    delta_asset = {**row['delta'],'name':row['delta']['archive']}
    parts = LOCK.get('offline_core_parts',[])

    def ready(asset, expected):
        if not asset or asset['state'] != 'uploaded' or not asset['digest']:
            return False
        assert (asset['size'],asset['digest'])==(expected['bytes'],'sha256:'+expected['sha256']),expected['name']
        return True

    def locked_draft():
        release, assets = draft(LOCK)
        assert release['draft'] and release['name']==LOCK['draft_title'] and release['id']==LOCK['draft_id']
        assert os.environ['GITHUB_REF']=='refs/heads/'+LOCK['draft_branch']
        return release,assets

    def ready_delta():
        release,assets=locked_draft()
        if ready(assets.get(delta_asset['name']),delta_asset):
            return release,assets
        time.sleep(15)

    release, assets = poll(ready_delta, 600, 'The signed upgrade delta is unavailable')
    release_id=release['id']
    receipts=[pinned_draft_asset(assets,delta_asset,work/delta_asset['name'])]
    write(output/'draft-delta-readback.json', {'release_id':release_id,'assets':receipts})
    print(f'QA draft {release_id}: the exact signed upgrade delta is verified', flush=True)

    adj=read(HERE/'adjacent.json')
    step=adj['targets'][target]
    from draft_assets import gh
    prior_release=gh(f"repos/1281504089-cell/kaixin-k12-tutor/releases/{adj['draft_id']}")
    assert not prior_release['draft'] and not prior_release['prerelease']
    prior_assets={v['name']:v for v in prior_release['assets']}
    assert len(prior_assets)==len(prior_release['assets'])
    assert prior_release['id']==adj['draft_id'] and prior_release['tag_name']==adj['draft_tag']
    for meta, catalog in [(step['prior']['coreDelta'],prior_assets),(step['next_delta'],assets)]:
        expected={**meta,'name':meta['archive']}
        assert ready(catalog.get(meta['archive']),expected)
        receipts.append(pinned_draft_asset(catalog,expected,work/meta['archive']))
    write(output/'adjacent-delta-readback.json',{'receipts':receipts})

    def receive_offline_archive():
        def ready_to_download():
            release, assets = locked_draft()
            assert release['id']==release_id
            wanted = [offline] if not parts or ready(assets.get(offline['name']),offline) else parts
            ready_count = sum(ready(assets.get(item['name']),item) for item in wanted)
            print(f'QA draft {release_id}: {ready_count} of {len(wanted)} locked offline uploads are ready', flush=True)
            if ready_count != len(wanted):
                time.sleep(29)
                return None
            return assets,wanted

        assets, offline_assets = poll(ready_to_download, 7200, 'Offline installer archive upload did not complete')
        full_archive=work/offline['name']
        if offline_assets == [offline]:
            receipts.append(pinned_draft_asset(assets,offline,full_archive))
        else:
            with full_archive.open('xb') as sink:
                for item in offline_assets:
                    part=work/item['name']
                    receipts.append(pinned_draft_asset(assets,item,part))
                    with part.open('rb') as body:
                        shutil.copyfileobj(body,sink,1024**2)
                    part.unlink()
        assert (full_archive.stat().st_size,sha(full_archive))==(offline['bytes'],offline['sha256'])
        write(output/'draft-readback.json', {'release_id':release_id,'assets':receipts,'verified_offline':offline})

    for name, manifest in row['manifests'].items():
        (work/name).write_bytes(signed_json(manifest))
    if args.downloads_only:
        receive_offline_archive()
        return
    downloads = work/'public-installers'
    evidence = historical_installers(row, downloads)
    write(output/'published-previous-installers.json',evidence)
    # The updater, package and student processes never inherit a repository token.
    draft_credential=os.environ.pop('GH_TOKEN')
    os.environ.pop('GITHUB_TOKEN',None)
    old_install = work/'installed-previous'
    resources, app = install_native(target, downloads, old_install)
    split_rows = []
    seed = read(resources/'seed/runtime.json')
    if target.startswith('macos'):
        shutil.rmtree(downloads)  # The verified DMG parts are no longer needed once the app is copied.
        downloads.mkdir()
    else:
        setup, = downloads.glob('*Setup.exe')
        setup.unlink()
        seed_archive = resources/'seed'/seed['archive']
        split_rows = sorted((item for item in row['baseline_installers'] if '-Runtime.' in item['name']),key=lambda item:item['name'])
        if (seed_archive.stat().st_size == sum(item['bytes'] for item in split_rows)
                and sha(seed_archive) == seed['sha256']):
            for item in split_rows:
                (downloads/item['name']).unlink()
        else:
            split_rows = []  # Keep the original parts if the installed base cannot reconstruct them exactly.
    write(output/'post-baseline-disk.json',{'available':shutil.disk_usage(work).free,
                                           'windows_parts_recreated_after_upgrade':bool(split_rows)})
    old = read(resources/'update/runtime.json')
    assert old == row['baseline_manifest'], 'Installed previous core differs from the signed fixture'
    assert read(resources/'seed/runtime.json')['runtimeId'] == row['seed_base_runtime_id']
    alias = work/row['compatible']['name']
    selected = read(alias)
    descriptor = LOCK['launcher_manifest']
    fresh_manifest = read(work/row['fresh']['name'])
    for manifest in (read(work/row['default']['name']), selected, fresh_manifest):
        verify_signature(resources,manifest,descriptor)
    assert fresh_manifest['commit']==LOCK['source_commit']
    assert fresh_manifest['sha256']==LOCK['offline_core']['sha256']
    verify_signature(resources,old,descriptor)
    assert descriptor['coreCommit']==selected['commit']==LOCK['source_commit']
    assert selected['coreDelta']==row['delta']
    assert selected['sha256']==LOCK['core']['sha256']
    assert selected['baseRuntimeId']==row['seed_base_runtime_id']
    profile = work/'isolated-update-profile'
    memory=profile/'workspace'/MEMORY
    memory.parent.mkdir(parents=True)
    memory.write_bytes(MARKER)
    upgraded=probed_update(app,resources,profile,old,selected,work/row['default']['name'],
                          alias,work/row['delta']['archive'],output,target)
    assert memory.read_bytes()==MARKER
    recovered=recover(app,profile,old,output)
    write(output/'recovery.json',recovered)
    shutil.rmtree(profile)
    print('Native signed update, restart and rollback verified before offline media preparation',flush=True)
    if args.with_adjacent:
        assert upgraded['signed_restart'] and upgraded['check_again_current'] and upgraded['source_commit']==LOCK['source_commit']
        assert recovered['learning_record_intact'] and recovered['phase']=='recovered'
        write(output/'native-update-acceptance.json',{'passed':True,'source_commit':LOCK['source_commit'],
            'target':target,'core':LOCK['core'],'update':upgraded,'recovery':recovered,
            'run_id':os.environ.get('GITHUB_RUN_ID'),'workflow_sha':os.environ.get('GITHUB_SHA')})
        assert 'GH_TOKEN' not in os.environ and 'GITHUB_TOKEN' not in os.environ
        memory.parent.mkdir(parents=True)
        memory.write_bytes(MARKER)
        import runpy
        runpy.run_path(str(HERE/'seed-demos.py'))['seed_demos'](profile/'workspace')
        expected=old
        paired=[]
        for key in ('prior','next'):
            item=step[key]
            assert item['baseRuntimeId']==old['baseRuntimeId']
            delta_step=item['coreDelta'] if key=='prior' else step['next_delta']
            assert delta_step['fromCoreSha256']==expected['corePayloadSha256']
            out=output/('adjacent-'+key)
            out.mkdir()
            default=out/'default.json'
            alias=out/step[key+'_name']
            default.write_bytes(signed_json(step[key+'_root']))
            alias.write_bytes(signed_json(item))
            if key=='next':
                retired=read(HERE/'retired-cleanup-fixtures.json')[target]
                assert retired['baseRuntimeId']==old['baseRuntimeId']
                assert retired['builtAt']<step['prior']['builtAt']<item['builtAt']
                assert retired['runtimeId'] not in (old['runtimeId'],step['prior']['runtimeId'],item['runtimeId'])
                verify_signature(resources,retired,descriptor)
                old_runtime=profile/'runtimes'/retired['runtimeId']
                (old_runtime/'web').mkdir(parents=True)
                write(old_runtime/'installed.json',retired)
                (old_runtime/'BUILD_COMMIT').write_text(retired['commit']+'\n',encoding='utf-8')
                (old_runtime/'web'/'retired-qa.js').write_bytes(b'Obsolete signed managed program fixture')
                old_cache=profile/'cache'/retired['runtimeId']/'web'
                old_cache.mkdir(parents=True,exist_ok=True)
                config=old_cache/'.desktop-config'
                if config.exists():
                    assert Path(read(config)['source']).resolve()==(old_runtime/'web').resolve()
                write(config,{'source':str(old_runtime/'web')})
                (old_cache/'retired-qa.js').write_bytes(b'Old generated program cache')
                saved_practice=memory.parent/'retired-qa.js'
                saved_practice.write_bytes(b'Synthetic student material with the same filename')
            dest=work/delta_step['archive']
            receipt=probed_update(app,resources,profile,expected,item,default,alias,dest,out,target,expected_build=step[key+'_build'])
            assert receipt['from']==expected['runtimeId'] and receipt['to']==item['runtimeId']
            assert receipt['network']['sha256']==delta_step['sha256']
            assert receipt['launcher_build']==step[key+'_build']
            assert receipt['application_ipc_update'] and receipt['transaction_phase']=='complete'
            assert memory.read_bytes()==MARKER and read(profile/'active.json')==item
            expected=item
            paired.append(receipt)
            write(output/('adjacent-'+key+'.json'),receipt)
        assert not old_runtime.exists() and not old_cache.parent.exists()
        assert saved_practice.read_bytes()==b'Synthetic student material with the same filename'
        for preserved in (old['runtimeId'],step['prior']['runtimeId'],step['next']['runtimeId'],old['baseRuntimeId']):
            assert (profile/'runtimes'/preserved).is_dir()
        write(output/'native-cleanup.json',{'passed':True,'target':target,'source_commit':LOCK['source_commit'],
            'removed':retired['runtimeId'],'bundled_preserved':old['runtimeId'],'cache_removed':True,'student_material_unchanged':True,
            'rollback':step['prior']['runtimeId'],'workflow_sha':os.environ.get('GITHUB_SHA')})
        assert paired[1]['source_commit']==LOCK['source_commit'] and paired[0]['source_commit']==adj['source_commit']
        assert paired[0]['learning_memory_sha256']==paired[1]['learning_memory_sha256']
        visual=read(output/'adjacent-next/incremental-update.json.demos.json')
        assert visual['passed'] and visual['commit']==LOCK['source_commit']
        write(output/'native-demos.json',visual)
        restored=recover(app,profile,step['prior'],output/'adjacent-next')
        route=profile/'workspace-location.json'
        home=profile/read(route)['name'] if route.exists() else profile/'workspace'
        with closing(sqlite3.connect((home/'data/user/chat_history.db').resolve().as_uri()+'?mode=ro',uri=True)) as stored:
            saved=stored.execute("SELECT session_id,events_json FROM messages WHERE session_id IN ('qa-history-h023','qa-history-g004') AND role='assistant'").fetchall()
        assert len(saved)==2 and all(any(e.get('metadata',{}).get('interactive_experiment')=='math-model-'+sid[-4:] for e in json.loads(body)) for sid,body in saved)
        restored['restored_chat_sessions']=sorted(sid for sid,body in saved)
        assert restored['learning_record_intact'] and restored['active_commit']==adj['source_commit']
        write(output/'native-adjacent-acceptance.json', dict(passed=True,target=target,source_commit=LOCK['source_commit'],
            previous=paired[0],update=paired[1],recovery=restored,run_id=os.environ['GITHUB_RUN_ID'],workflow_sha=os.environ['GITHUB_SHA']))
        shutil.rmtree(profile)

    try:
        os.environ['GH_TOKEN']=draft_credential
        receive_offline_archive()
    finally:
        os.environ.pop('GH_TOKEN',None)
    if split_rows:
        with seed_archive.open('rb') as stream:
            for item in split_rows:
                digest = sha256()
                remaining = item['bytes']
                with (downloads/item['name']).open('xb') as part:
                    while remaining:
                        block = stream.read(min(remaining,4*1024**2))
                        assert block, 'Installed seed ended before the locked installer boundary'
                        remaining -= len(block)
                        digest.update(block)
                        part.write(block)
                assert digest.hexdigest() == item['sha256'], item['name']
            assert not stream.read(1)
    replace_included_core(resources,work/LOCK['offline_core']['name'],fresh_manifest,descriptor,
                          {value['file']:value for value in descriptor['files']})
    native_media=work/'fresh-installer-media'
    media=prepare_candidate(target,'student-20261219-4e3e2f96',old_install,resources,downloads,
                            {'files':row['baseline_installers']},native_media,RECIPE)
    media_hashes=[{'file':file.name,'bytes':file.stat().st_size,'sha256':sha(file)} for file in media]
    fresh=work/'candidate-native-clean-install'
    resources,app=install_native(target,native_media,fresh)
    if not args.retain_verified_media:
        shutil.rmtree(native_media)
    fresh_profile=work/'fresh-synthetic-profile'
    fresh_profile.mkdir()
    assert sha(resources/'update'/fresh_manifest['archive'])==LOCK['offline_core']['sha256']
    candidate=boot(app,fresh_profile,output/'fresh-install.log')
    try:
        started=wait_ready(candidate,fresh_profile,fresh_manifest)
        runtimes=fresh_profile/'runtimes'
        core=runtimes/fresh_manifest['runtimeId']/'core'
        base=runtimes/fresh_manifest['baseRuntimeId']
        origin=started.pop('origin')
        count=run('node',HERE/'textbook-smoke.mjs',core,base,origin,timeout=420,capture_output=True,text=True)
        started['textbook_originals_verified']=int(count.stdout.strip())
        assert started['textbook_originals_verified']==136
        local_math=core/'deeptutor/services/student_learning/math-material-defaults'
        entries=[file for file in local_math.rglob('*') if file.is_file()]
        assert len(entries)==5 and sum(file.suffix.lower()=='.pdf' for file in entries)==3
        started['math_material_files']=len(entries)
        started['math_materials_opened']=verify_installed_math(origin,fresh_profile,core)
        write(output/'fresh-install-verified.json',started)
        print('Clean install opened the 136 textbook originals and all three indexed math PDFs.',flush=True)
    finally:
        stop(candidate)
    recovered.pop('origin',None)
    features=verify_student(app, fresh_profile, fresh_manifest, output, target)
    proof={'student_features':features,'passed':True,'source_commit':LOCK['source_commit'],'core':LOCK['core'],
      'offline_core':LOCK['offline_core'],'target':target,'runner':platform.machine(),'installer_media':media_hashes,
      'fresh_install':started,'update':upgraded,'recovery':recovered,'cos_used':False,
      'real_learning_data_used':False,'run_id':os.environ.get('GITHUB_RUN_ID'),
      'workflow_sha':os.environ.get('GITHUB_SHA')}
    if args.retain_verified_media:
        for record in media_hashes:
            file = native_media/record['file']
            assert (file.stat().st_size,sha(file)) == (record['bytes'],record['sha256']),file.name
        proof['retained_media_path']=str(native_media)
    write(output/'native-acceptance.json',proof)


if __name__=='__main__':
    main()
