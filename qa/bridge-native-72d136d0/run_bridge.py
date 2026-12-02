"""Cold-boot the exact signed fallback archive on its own OS and processor."""
import argparse
from hashlib import sha256
import time
from urllib.request import Request
import os
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
COMPONENTS = HERE.with_name('native-17bf2ce-bridges')
sys.path.extend([str(HERE.with_name('native-72d136d0')), str(HERE.with_name('native-17bf2ce')), str(COMPONENTS), str(HERE.with_name('native-47ce923-bridges'))])

from ci_fresh_install import MACHINES, digest, opener, verify_signature
from ci_repackage import read, run, write
from draft_assets import draft, pinned_draft_asset
from native_electron import launcher_files, setup
from retain_verified_media import LOCK, upload_one
from verify_bridge import run_probe


def prepare(target, directory):
    manifest=read(HERE/f'bridge-runtime-{target}.json')
    expected,=(row for row in read(HERE/'bridges.json') if row['target']==target)
    donor=read(HERE/'donors.json')[target]
    prefix=donor['prefix']
    assert manifest['commit']==LOCK['source_commit'] and not manifest.get('baseRuntimeId')
    assert manifest['archive']==expected['name'] and manifest['sha256']==expected['sha256']
    assert prefix['sha256']==expected['prefix_sha256']
    assert manifest['corePayloadSha256']==expected['core_sha256']==LOCK['core']['sha256']
    offline=LOCK['offline_core']
    deadline=time.monotonic()+2600
    while time.monotonic()<deadline:
        release,files=draft(LOCK)
        assert release['draft'] and release['id']==465812411
        observed=files.get(offline['name'])
        if observed and observed['state']=='uploaded' and observed.get('digest'):
            break
        time.sleep(30)
    else:
        raise TimeoutError('The verified offline core was not retained in the temporary draft')
    whole=directory/offline['name']
    pinned_draft_asset(files,offline,whole)
    core=directory/LOCK['core']['name']
    run(sys.executable,HERE/'rebuild_thin_core.py',whole,core,
        HERE.with_name('native-72d136d0')/'input-lock.json',timeout=1000)
    whole.unlink()
    archive=directory/expected['name']
    last=prefix['bytes']-1
    request=Request(donor['donor_url'],headers={'Range':f'bytes=0-{last}', 'Accept-Encoding':'identity',
        'User-Agent':'Scholar verified native bridge prefix'})
    prefix_hash=sha256()
    with opener.open(request,timeout=100) as remote, archive.open('xb') as output:
        assert remote.status==206 and remote.headers['Content-Range']==f'bytes 0-{last}/{donor["donor_bytes"]}'
        remaining=prefix['bytes']
        while remaining:
            block=remote.read(min(remaining,1024**2))
            assert block
            prefix_hash.update(block)
            output.write(block)
            remaining-=len(block)
        assert not remote.read(1) and prefix_hash.hexdigest()==prefix['sha256']
        with core.open('rb') as body:
            shutil.copyfileobj(body,output,1024**2)
    assert (archive.stat().st_size,digest(archive))==(expected['bytes'],expected['sha256'])
    return archive, manifest, LOCK['launcher_manifest'], release, core


def retain(release, info, source):
    latest, previous=draft(LOCK)
    assert release['id']==latest['id'] and release['draft'] and latest['draft']
    def matches(row):
        return (row['state'],row['size'],row['digest'])==('uploaded',info['bytes'],'sha256:'+info['sha256'])
    observed=previous.get(info['file'])
    if observed:
        assert matches(observed), 'Existing QA draft asset has a different checksum'
        return observed['id']
    asset_id=upload_one(latest,info,source)
    for _ in range(10):
        current,files=draft(LOCK)
        assert current['id']==release['id'] and current['draft']
        observed=files.get(info['file'])
        if observed and matches(observed):
            assert observed['id']==asset_id
            return asset_id
        time.sleep(4)
    raise RuntimeError('GitHub did not return the expected bridge archive digest')


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('target', choices=MACHINES)
    p.add_argument('--evidence', type=Path, required=True)
    args = p.parse_args()
    assert os.environ['GITHUB_REF'] == 'refs/heads/codex/desktop-native-qa-72d136d0'
    evidence = args.evidence.resolve()
    evidence.mkdir(parents=True, exist_ok=False)
    with TemporaryDirectory(prefix='scholar-72d136d0-bridge-', dir=os.environ['RUNNER_TEMP']) as scratch:
        work = Path(scratch)
        bridge, manifest, launcher, prior, core = prepare(args.target, work)
        item = {'file':bridge.name, 'bytes':bridge.stat().st_size, 'sha256':manifest['sha256']}
        app, resources, executable = setup(work, args.target)
        seed = resources / 'seed'
        seed.mkdir()
        archive = seed / bridge.name
        bridge.rename(archive)
        write(seed / 'runtime.json', manifest)
        shell = resources / 'app'
        launcher_files(archive, shell)
        assert read(shell / 'manifest.json') == launcher
        for row in launcher['files']:
            actual = shell / row['file']
            assert actual.stat().st_size == row['bytes'] and digest(actual) == row['sha256']
        verify_signature(resources, manifest, launcher)
        probe = COMPONENTS / 'native-bridge-probe.cjs'
        shutil.copy2(probe, shell / probe.name)
        write(shell / 'package.json', {'name':'kaixin-super-scholar', 'productName':'开心动力超级学霸',
            'version':'1.7.1', 'main':probe.name, 'type':'module', 'kaixinLauncherBuild':launcher['buildId']})
        if args.target == 'windows-x64':
            shutil.copy2(COMPONENTS / 'icon.ico', shell / 'assets/icon.ico')
        else:
            run('/usr/bin/codesign', '--force', '--deep', '--sign', '-', app, timeout=300)
            run('/usr/bin/codesign', '--verify', '--deep', '--strict', app, timeout=300)
        profile = work / 'empty-learning-profile'
        profile.mkdir()
        draft_credential=os.environ.pop('GH_TOKEN')
        os.environ.pop('GITHUB_TOKEN',None)
        run_probe(executable, profile, evidence)
        boot = read(evidence / 'bridge-window.json')
        assert boot['native_window'] and boot['boot_commit'] == LOCK['source_commit']
        assert (boot['arch'], boot['core_sha256'], boot['bridge_sha256']) == (
            manifest['arch'], LOCK['core']['sha256'], item['sha256'])
        try:
            os.environ['GH_TOKEN']=draft_credential
            asset_id=retain(prior,item,archive)
            if args.target=='macos-arm64':
                retain(prior,{**LOCK['core'],'file':core.name},core)
        finally:
            os.environ.pop('GH_TOKEN',None)
        print(f'{args.target}: cold boot and signed archive retention passed',flush=True)
        write(evidence / 'bridge-acceptance.json', {'passed': True, 'commit':LOCK['source_commit'],
            'target':args.target,'archive':item,'native':boot,'draft_id':prior['id'],'asset_id':asset_id,
            'whole_package_cos_downloads':0,'run_id':os.environ['GITHUB_RUN_ID'],'workflow_sha':os.environ['GITHUB_SHA']})



if __name__ == '__main__':
    main()
