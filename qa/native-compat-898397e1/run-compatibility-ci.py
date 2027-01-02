"""Use the actual previous installer, signed candidate and isolated native window."""
import argparse
import json
import os
import platform
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time

from run_native import (HERE, LOCK, MACHINES, MEMORY, MARKER, boot, install_native, loopback,
                        poll, prepare_candidate, read, recover, reseal_mac, run, sha, stop,
                        verify_installed_math, verify_textbook_index, verify_signature, wait_ready, write, RECIPE)
from ci_repackage import replace_included_core, verify_macos_icon
from draft_assets import draft, gh, historical_installers, pinned_draft_asset

def activity(mapping,profile,resources,binary,output,baseline,first,final,required,prior_launcher=None):
    package=resources/'app/package.json'
    original=package.read_bytes()
    probe=resources/'app/compatibility-probe.cjs'
    shutil.copyfile(HERE/probe.name,probe)
    write(package,{**read(package),'main':probe.name})
    reseal_mac(resources)
    output.mkdir()
    report=output/'compatibility.json'
    with loopback(mapping) as origin:
        config=output/'spec.json'
        write(config,dict(initial=baseline,first=first,final=final,origin=origin,
                          assets=[dict(name=name) for name in mapping],required=required,
                          priorLauncher=prior_launcher,launcher={k:LOCK['launcher_manifest'][k] for k in ('buildId','files')},
                          textbook_replacement=LOCK['textbook_replacement'], textbook_ids=LOCK['textbook_ids'],
                          previous_textbook_ids=LOCK['previous_textbook_ids'], bnu_textbooks=LOCK['bnu_textbooks'],
                          humanities=LOCK['humanities']))
        started=boot(binary,profile,output/'window.log',KX_QA_RECEIPT=str(report),KX_QA_UPDATE_SPEC=str(config))
        try:
            def outcome():
                failure=report.with_suffix('.json.error.json')
                if failure.exists():
                    raise RuntimeError(failure.read_text(encoding='utf-8'))
                return read(report) if report.exists() else None
            result=poll(outcome,2400,'Native legacy continuation and signed update')
            events=[json.loads(line) for line in Path(str(report)+'.events.jsonl').read_text(encoding='utf-8').splitlines()]
            assert any(e['kind']=='launcher-verified' and e['pid']==result['receiptPid'] for e in events)
            assert result['passed'] and result['currentAfterRecheck'] and result['preservedLearningRecord']
            assert result['textbooksBefore']==len(LOCK['previous_textbook_ids'])
            assert result['textbooksAfter']==LOCK['textbook_count'] and result['bnuVolumesVerified']==len(LOCK['bnu_textbooks'])
            assert result['humanitiesPagesVerified']==len(LOCK['humanities'])
            if sys.platform=='darwin':
                verify_macos_icon(resources,LOCK['launcher_manifest'])
            # The final process may be the new launcher opened by the original app.
            if os.name=='nt':
                mark('Wait for the upgraded application to finish quitting')
                assert started.wait(timeout=180)==0
                if result['restarted']:
                    # Wait only for the final native process which wrote our verified receipt.
                    import ctypes
                    kernel=ctypes.WinDLL('kernel32',use_last_error=True)
                    kernel.OpenProcess.restype=ctypes.c_void_p
                    pid=result['receiptPid']
                    assert isinstance(pid,int) and pid>0
                    handle=kernel.OpenProcess(0x100000,False,pid)
                    if handle:
                        try: assert kernel.WaitForSingleObject(ctypes.c_void_p(handle),180000)==0
                        finally: kernel.CloseHandle(ctypes.c_void_p(handle))
                    else:
                        assert ctypes.get_last_error()==87
            else:
                assert started.wait(timeout=180)==0
                pid=result['receiptPid']
                assert isinstance(pid,int) and pid>0
                if pid!=started.pid:
                    def closed():
                        try: os.kill(pid,0)
                        except ProcessLookupError:return True
                        stat=subprocess.run(['/bin/ps','-p',str(pid),'-o','stat='],text=True,capture_output=True)
                        return stat.stdout.strip().startswith('Z')
                    poll(closed,180,'Final upgraded window failed to quit')
            return result
        finally:
            stop(started)
            package.write_bytes(original)
            probe.unlink()
            try:
                reseal_mac(resources)
            except Exception:
                mark('Restore verified macOS app after probe')
                raise

def win_extract_check(root,archive):
    # Use the same system tar and stdin path as the installed updater. Only counts are public.
    dest=Path(tempfile.mkdtemp(prefix='.kx-',dir=root))
    try:
        with archive.open('rb') as stream:
            proc=subprocess.run([str(Path(os.environ['SystemRoot'])/'System32/tar.exe'),'-xzf','-'],
                                cwd=dest,stdin=stream,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE,timeout=600)
        inventory=dest/'delta-inventory.json'
        if not inventory.exists():return (proc.returncode,-1,-1,-1)
        indexed={row['file']:row for row in read(inventory)['files']}
        # The inventory also contains unchanged files supplied by the installed core.
        with tarfile.open(archive,mode='r|gz') as bundle:
            expected={member.name:indexed[member.name] for member in bundle
                      if member.isfile() and member.name!='delta-inventory.json'}
        assert all(name.isascii() for name in expected), 'The Windows delta contains a nonportable archive path'
        humanities={f"web/public{page['url']}":page['sha256'] for page in LOCK['humanities']}
        assert all(expected[name]['sha256']==digest for name,digest in humanities.items()), \
            'The Windows delta must contain the four exact humanities pages'
        observed=set()
        unexpected=damaged=0
        for p in dest.rglob('*'):
            if p.is_file() and p!=inventory:
                k=p.relative_to(dest).as_posix()
                if k not in expected:unexpected+=1
                else:
                    observed.add(k)
                    damaged+=sha(p)!=expected[k]['sha256']
        missing=expected.keys()-observed
        return proc.returncode,unexpected,damaged,len(missing)
    finally:
        shutil.rmtree(dest)

def mark(stage):
    (Path(os.environ['RUNNER_TEMP']) / 'native-stage').write_text(stage+' free MiB '+str(shutil.disk_usage(os.environ['RUNNER_TEMP']).free//1048576)+'\n', encoding='ascii')

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('target',choices=list(LOCK['targets']))
    parser.add_argument('--evidence',type=Path,required=True)
    args=parser.parse_args()
    target=args.target
    assert platform.machine()==MACHINES[target] and (os.name=='nt')==(target=='windows-x64')
    assert os.environ['GITHUB_REF']=='refs/heads/'+LOCK['draft_branch']
    row=LOCK['targets'][target]
    evidence=args.evidence.resolve()
    evidence.mkdir(exist_ok=True)
    work=Path(tempfile.mkdtemp(prefix='scholar-native-',dir=os.environ['RUNNER_TEMP']))
    assert shutil.disk_usage(work).free>sum(item['bytes'] for item in row['baseline_installers'])+sum(item['bytes'] for item in row['downloads'])
    mark('Download candidate inputs')
    candidate,assets=draft(LOCK)
    assert candidate['draft'] and candidate['id']==LOCK['draft_id']
    for name,asset_id in LOCK['reused_assets'].items():
        assert name not in assets
        asset=gh(f"repos/{os.environ['GITHUB_REPOSITORY']}/releases/assets/{asset_id}")
        assert asset['id']==asset_id and asset['name']==name
        assets[name]=asset
    files=work/'files'
    files.mkdir()
    # Stage only the files needed in each phase. No extra credentials in app processes.
    media={item['name'] for item in LOCK['offline_parts']}
    full_parts={item['name'] for item in row['required_parts']}
    assert media and full_parts and not media.intersection(full_parts)
    updates={item['name'] for item in row['downloads']}
    assert (media|full_parts)<updates
    receipts=[]
    def acquire(selected):
        for item in row['downloads']:
            if item['name'] in selected:
                receipts.append(pinned_draft_asset(assets,item,files/item['name'],download_auth))
        write(evidence/'candidate-downloads.json',receipts)
    download_auth=os.environ['GH_TOKEN']
    acquire(updates-media-full_parts)
    mark('Download baseline installers')
    downloads=work/'previous-installers'
    write(evidence/'previous-installers.json',historical_installers(row,downloads))
    for credential in ('GH_TOKEN', 'GITHUB_TOKEN'):
        os.environ.pop(credential, None)
    mark('Start baseline')
    old_install=work/'previous'
    resources,binary=install_native(target,downloads,old_install)
    if target!='windows-x64':
        shutil.rmtree(downloads)
        downloads.mkdir()
    else:
        # The baseline core is installed. Only its four runtime volumes are used in repackaging.
        for item in row['baseline_installers']:
            if '-Core.' in item['name'] or item['name'].endswith('Setup.exe'):
                (downloads/item['name']).unlink()
    for name,manifest in row['manifests'].items():
        write(files/name,manifest)
        verify_signature(resources,manifest,LOCK['launcher_manifest'])
    previous=row['baseline_manifest']
    assert read(resources/'update/runtime.json')==previous
    profile=work/'isolated-upgrade'
    (profile/'workspace'/MEMORY).parent.mkdir(parents=True)
    (profile/'workspace'/MEMORY).write_bytes(MARKER)
    old=boot(binary,profile,evidence/'previous-window.log')
    try:
        wait_ready(old,profile,previous)
    finally:
        stop(old)
    if target=='windows-x64':
        mark('Test Windows archive extraction')
        asset=files/row['required_transition'][0]['name']
        checks=[win_extract_check(profile,asset)]
        (Path(os.environ['RUNNER_TEMP'])/'extract-result').write_text(str(checks),encoding='ascii')
        assert checks==[(0,0,0,0)]
    mark('Check signed delta and continuation')
    compatibility={name:files/name for name in row['compatibility_assets']}
    first,final=row['first_manifest'],row['final_manifest']
    seen=activity(compatibility,profile,resources,binary,evidence/'transition',previous,first,final,row['required_transition'])
    assert seen['oneConfirmation'] and seen['textbookReplacementVerified']
    # This updater may switch the runtime in an existing Electron process.
    # Reopen the same signed core in a new process and confirm the learning surface.
    offset=(profile/'logs/runtime.log').stat().st_size
    mark('Reopen upgraded window')
    reopened=boot(binary,profile,evidence/'after-restart.log')
    try:
        try:
            seen['native_reopen']=wait_ready(reopened,profile,final,offset)
        except Exception:
            launch=profile/'launcher-update.json'
            if launch.exists():
                state=read(launch).get('status')
                if state not in {'current','ready','applied','failed','restarting','kept-newer'}: state='other'
            else: state='absent'
            mark('Native reopen exit '+str(reopened.poll())+' launcher '+state+' previous restart '+str(seen['restarted'])+' new log bytes '+str((profile/'logs/runtime.log').stat().st_size-offset))
            raise
        assert (profile/'workspace'/MEMORY).read_bytes()==MARKER
        seen['textbook_index_ready']=verify_textbook_index(profile,LOCK['textbook_ids'])
    finally:
        stop(reopened)
    mark('Recover preserved learning record')
    restored=recover(binary,profile,previous,evidence)
    assert restored['learning_record_intact'] and restored['phase']=='recovered'
    # The same upgraded launcher can also download the complete signed hotfix core.
    mark('Stage full fallback parts')
    acquire(full_parts)
    mark('Check signed full fallback')
    parts=profile/'active.json'
    assert read(parts)==previous
    segment_route={name:files/name for name in row['part_assets']}
    forced=files/'qa-full-fallback.json'
    write(forced,row['full_manifest'])
    verify_signature(resources,row['full_manifest'],LOCK['launcher_manifest'])
    segment_route[row['full_route_name']]=forced
    full=row['full_manifest']
    mark('Open signed full fallback')
    prior=None
    if target.startswith('macos-') and (profile/'workspace-location.json').exists():
        # Validate the launcher after successful recovery, before testing the
        # alternative full-core path with a different signed runtime ID.
        assert read(profile/'upgrade.json')['phase']=='recovered'
        assert full['corePayloadSha256']==final['corePayloadSha256']==LOCK['core']['sha256']
        for x in LOCK['launcher_manifest']['files']:
            assert sha(resources/'app'/x['file'])==x['sha256']
        prior=final
    segmented=activity(segment_route,profile,resources,binary,evidence/'complete-fallback',previous,full,full,row['required_parts'],prior)
    assert segmented['batch']==LOCK['source_commit'] and segmented['textbookReplacementVerified']
    mark('Close fallback profile')
    shutil.rmtree(profile)
    for name in full_parts:
        (files/name).unlink()
    mark('Stage offline installer after recovery')
    acquire(media)
    del download_auth
    assert len(receipts)==len(updates) and {entry['name'] for entry in receipts}==updates
    if LOCK.get('offline_parts'):
        expected=LOCK['offline_core']
        archive=files/expected['name']
        with archive.open('xb') as output:
            for part in LOCK['offline_parts']:
                with (files/part['name']).open('rb') as stream:
                    shutil.copyfileobj(stream,output,4*1024**2)
        assert archive.stat().st_size==expected['bytes'] and sha(archive)==expected['sha256']
        write(evidence/'offline-reassembled.json',expected)
        for part in LOCK['offline_parts']:
            (files/part['name']).unlink()
    mark('Build candidate native media')
    fresh=row['fresh_manifest']
    verify_signature(resources,fresh,LOCK['launcher_manifest'])
    replace_included_core(resources,files/LOCK['offline_core']['name'],fresh,LOCK['launcher_manifest'],
                          {value['file']:value for value in LOCK['launcher_manifest']['files']})
    media=prepare_candidate(target,LOCK['draft_tag'],old_install,resources,downloads,
                            {'files':row['baseline_installers'],'core_parts':LOCK['offline_parts']},
                            work/'fresh-installer-media',RECIPE)
    pinned=[{'file':file.name,'bytes':file.stat().st_size,'sha256':sha(file)} for file in media]
    if target=='windows-x64':
        core_media,=(file for file in media if file.name.endswith('-Core.001'))
        setup,=(file for file in media if file.name.endswith('Setup.exe'))
        reject_media=work/'invalid-installer-media'
        reject_media.mkdir()
        for file in media:
            if file!=core_media:
                os.link(file,reject_media/file.name)
        rejected_install=work/'previous-install-preserved'
        marker=rejected_install/'resources'/'keep-existing-install.txt'
        marker.parent.mkdir(parents=True)
        marker.write_text('Keep the previous installation on input failure.',encoding='ascii')
        rejected=[]
        for name in ('missing','truncated'):
            if name=='truncated':
                (reject_media/core_media.name).write_bytes(b'Incomplete test fixture')
            result=subprocess.run(f'"{reject_media/setup.name}" /S /D={rejected_install}',timeout=120)
            assert not (rejected_install/'resources'/'seed'/'runtime.json').exists()
            assert list(marker.parent.iterdir())==[marker] and marker.read_text(encoding='ascii')=='Keep the previous installation on input failure.'
            rejected.append({'case':name,'exit':result.returncode,'kept_previous_install':True})
        shutil.rmtree(reject_media)
        write(evidence/'windows-install-rejection.json',rejected)
    mark('Verify candidate fresh install and textbooks')
    fresh_resources,executable=install_native(target,media[0].parent,work/'fresh-install')
    if target.startswith('macos-'):
        verify_macos_icon(fresh_resources,LOCK['launcher_manifest'])
    for launcher_file in LOCK['launcher_manifest']['files']:
        assert sha(fresh_resources/'app'/launcher_file['file'])==launcher_file['sha256']
    fresh_profile=work/'fresh-profile'
    fresh_profile.mkdir()
    app=boot(executable,fresh_profile,evidence/'fresh-install.log')
    try:
        opened=wait_ready(app,fresh_profile,fresh)
        origin=opened.pop('origin')
        runtime=fresh_profile/'runtimes'
        core=runtime/fresh['runtimeId']/'core'
        base=runtime/fresh['baseRuntimeId']
        expected=run('node',HERE/'textbook-smoke.mjs',core,base,origin,HERE/'input-lock.json',timeout=420,capture_output=True,text=True)
        opened['textbook_originals_verified']=int(expected.stdout.strip())
        assert opened['textbook_originals_verified']==LOCK['textbook_count']
        opened['textbook_index_ready']=verify_textbook_index(fresh_profile,LOCK['textbook_ids'])
        opened['math_materials']=verify_installed_math(origin,fresh_profile,core)
    finally:
        stop(app)
    mark('Write local compatibility result')
    write(evidence/'native-acceptance.json',dict(passed=True,target=target,source_commit=LOCK['source_commit'],
          core=LOCK['core'],offline_core=LOCK['offline_core'],native_runner=platform.machine(),transition=seen,
          full_fallback=segmented,recovery=restored,fresh_install=opened,installer_media=pinned,
          retained_media_path=str(media[0].parent),run_id=os.environ.get('GITHUB_RUN_ID'),workflow_sha=os.environ.get('GITHUB_SHA')))

def report_failure(exc):
    # Public job output is an allowlist of stages, exception classes and counters only.
    import traceback,re
    info=Path(os.environ['RUNNER_TEMP'])/'native-stage'
    where=[(Path(f.filename).name,f.lineno) for f in traceback.extract_tb(exc.__traceback__) if Path(f.filename).name in ('run-compatibility-ci.py','run_native.py','ci_repackage.py','draft_assets.py')]
    evidence=Path('native-evidence')
    text=str(exc)
    if isinstance(exc,subprocess.CalledProcessError):
        text+=' '+str(exc.stderr)
    events=[]
    for f in evidence.glob('*.log'):
        text+=' '+f.read_text(encoding='utf-8',errors='replace')[-4096:]
    
    for trace in evidence.glob('*/compatibility.json.events.jsonl'):
        for line in trace.read_text(encoding='utf-8',errors='replace').splitlines():
            if json.loads(line).get('kind')=='incremental-rejected':
                text+=' '+str(json.loads(line).get('detail',''))
            kind=json.loads(line)['kind']
            if kind in ('received','confirmed','clicked-native-update','incremental-rejected','blocked-test-route','launcher-current','launcher-ready','launcher-restarting','launcher-failed','launcher-applied','launcher-verified','launcher-carried','used-guarded-restart-control'):events.append(kind)
    tags=[tag for tag,key in [('space','空间不足|ENOSPC|disk space|not enough space'),('locked','EPERM|EBUSY|EACCES|Permission denied|WinError 32'),('path','ENOENT|ENAMETOOLONG|WinError 206'),('timeout','timed out|timeout'),('signature','signature|签名'),('integrity','hash|sha256|摘要|校验'),('backup','backup|备份'),('materials','textbook|archived original'),('offline','network|网络|ECONN'),('window','native learner window'),('exit','Native app exited'),('archive','tar:|解压|archive|压缩包|unpack'),('changed','已更新|无需更新|最新版本'),('partial','partial|分卷|unexpected end'),('address','HTTP [45]|HTTP Error|status 4|status 5'),('app','runtime|运行环境'),('file','文件|Error opening'),('not-ready','未就绪|无法启动|启动失败'),('download','下载|download')] if re.search(key,text,re.I)]
    reasons=['Singleton','in use','already running','Permission denied','FATAL','Uncaught','Cannot find module','is not a function','GPU','ERROR','errSec','code object','resource fork','sealed resource','modified','invalid signature','not signed','bundle format','Runtime extraction failed','Unexpected incremental update entry','Invalid incremental update inventory',
        'Incremental update targets','Invalid incremental update file record','Duplicate incremental update entry',
        'Previous core file changed','Invalid incremental update file:','Incremental update checksum mismatch',
        'The core bundle checksum','Incremental update reconstructed','Previous core signature','not an installed',
        'required base runtime','Invalid update archive','different core','tar.exe','Cannot create','Failed to set',
        'Pathname','UTF-8','extended header','Invalid argument','EPIPE','EINVAL','ERR_','EIO','EBADF','ENOTDIR',
        'copyfile','chmod','checksum','layout','manifest','archive','No such file','not found','0fed5b16','web/.next',
        'too long','truncated','unexpected EOF','reading/','invalid path','textbook-defaults','unrecognized','missing']
    tests=info.with_name('extract-result')
    with info.open('a',encoding='ascii') as out:
        if isinstance(exc,subprocess.CalledProcessError):
            print('tool status',exc.returncode,'verify' if '--verify' in exc.cmd else 'sign' if '--sign' in exc.cmd else 'other',file=out)
        print('diagnosis',[k for k in reasons if k.lower() in text.lower()],tests.read_text() if tests.exists() else '',file=out)
        print('free MiB',shutil.disk_usage(info.parent).free//1048576,'frames',where,'type',type(exc).__name__,'errno',getattr(exc,'errno',None),'probe-lines',re.findall(r'compatibility-probe[.]cjs:([0-9]+)',text)[:7],'events',events[-12:],'classes',tags,file=out)

if __name__=='__main__':
    try:
        main()
    except Exception as exc:
        report_failure(exc)
        raise
