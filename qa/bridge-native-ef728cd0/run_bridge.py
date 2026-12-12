"""Cold-boot the exact signed fallback archive on its own OS and processor."""
import argparse
import base64
import json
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
sys.path.extend([str(HERE.with_name('native-ef728cd0')), str(HERE.with_name('native-17bf2ce')), str(COMPONENTS), str(HERE.with_name('native-47ce923-bridges'))])

from ci_fresh_install import MACHINES, digest, opener
from ci_repackage import read, run, write
from draft_assets import draft, pinned_draft_asset
from native_electron import launcher_files, setup
LOCK = json.loads((HERE.with_name("native-ef728cd0") / "input-lock.json").read_text())
PREFIX_LOCK = read(HERE/'native-prefix-qa-lock.json')
from verify_bridge import run_probe
from verified_manifest_input import verify_signature


def prepare(target, directory):
    manifest=read(HERE/f'bridge-runtime-{target}.json')
    expected,=(row for row in read(HERE/'bridges.json') if row['target']==target)
    donor=read(HERE/'donors.json')[target]
    prefix=donor['prefix']
    assert manifest['commit']==LOCK['source_commit'] and not manifest.get('baseRuntimeId')
    assert manifest['archive']==expected['name'] and manifest['sha256']==expected['sha256']
    if target not in PREFIX_LOCK['targets']:
        assert prefix['sha256']==expected['prefix_sha256']
    assert manifest['corePayloadSha256']==expected['core_sha256']==LOCK['core']['sha256']
    core=directory/LOCK['core']['name']
    deadline=time.monotonic()+2700
    while time.monotonic()<deadline:
        release,files=draft(LOCK)
        assert release['draft'] and release['id']==LOCK['draft_id']
        candidate=files.get(core.name)
        if candidate and candidate['state']=='uploaded':
            break
        time.sleep(15)
    else:
        raise TimeoutError('The exact candidate did not finish uploading to the private QA draft')
    pinned_draft_asset(files,LOCK['core'],core)
    archive=directory/expected['name']
    if target in PREFIX_LOCK['targets']:
        planned=PREFIX_LOCK['targets'][target]
        assert planned['sha256']==expected['prefix_sha256'] and planned['bytes']==expected['prefix_bytes']
        assert PREFIX_LOCK['draft_id']==478867666
        until=time.monotonic()+4200
        while time.monotonic()<until:
            checked, parts=draft({**LOCK,'draft_id':PREFIX_LOCK['draft_id'],'draft_tag':PREFIX_LOCK['draft_tag'],'draft_title':PREFIX_LOCK['draft_title']})
            assert checked['draft'] and checked['id']==PREFIX_LOCK['draft_id']
            if all(parts.get(part['name'],{}).get('state')=='uploaded' for part in planned['parts']):
                break
            time.sleep(15)
        else:
            raise TimeoutError('Verified native fallback parts did not arrive')
        native_sha=sha256()
        with archive.open('xb') as output:
            for part in planned['parts']:
                member=directory/part['name']
                pinned_draft_asset(parts,part,member)
                with member.open('rb') as body:
                    while block:=body.read(1024**2):
                        output.write(block)
                        native_sha.update(block)
                member.unlink()
            assert output.tell()==planned['bytes'] and native_sha.hexdigest()==planned['sha256']
            with core.open('rb') as body:
                shutil.copyfileobj(body,output,1024**2)
        assert (archive.stat().st_size,digest(archive))==(expected['bytes'],expected['sha256'])
        return archive, manifest, LOCK['launcher_manifest'], release, core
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


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('target', choices=MACHINES)
    p.add_argument('--evidence', type=Path, required=True)
    args = p.parse_args()
    assert os.environ['GITHUB_REF'] == 'refs/heads/codex/desktop-native-qa-ef728cd0'
    evidence = args.evidence.resolve()
    evidence.mkdir(parents=True, exist_ok=False)
    with TemporaryDirectory(prefix='scholar-ef728cd0-bridge-', dir=os.environ['RUNNER_TEMP']) as scratch:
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
            # The clean Electron fixture starts with Electron's icon. Install the
            # verified desktop icon as part of the rest of the signed launcher.
            image = base64.b64decode(launcher['macosIcon'], validate=True)
            assert image[:4] == b'icns' and int.from_bytes(image[4:8], 'big') == len(image)
            icon = resources / ('kaixin-scholar-' + sha256(image).hexdigest()[:16] + '.icns')
            icon.write_bytes(image)
            assert icon.read_bytes() == image
            run('/usr/bin/plutil', '-replace', 'CFBundleIconFile', '-string', icon.name, app / 'Contents/Info.plist', timeout=30)
            run('/usr/bin/codesign', '--force', '--deep', '--sign', '-', app, timeout=300)
            run('/usr/bin/codesign', '--verify', '--deep', '--strict', app, timeout=300)
        profile = work / 'empty-learning-profile'
        profile.mkdir()
        os.environ.pop('GH_TOKEN')
        os.environ.pop('GITHUB_TOKEN',None)
        run_probe(executable, profile, evidence)
        boot = read(evidence / 'bridge-window.json')
        assert boot['native_window'] and boot['boot_commit'] == LOCK['source_commit']
        assert (boot['arch'], boot['core_sha256'], boot['bridge_sha256']) == (
            manifest['arch'], LOCK['core']['sha256'], item['sha256'])
        write(evidence / 'bridge-acceptance.json', {'passed': True, 'commit':LOCK['source_commit'],
            'target':args.target,'archive':item,'native':boot,'draft_id':prior['id'],
            'whole_package_cos_downloads':0,'run_id':os.environ['GITHUB_RUN_ID'],'workflow_sha':os.environ['GITHUB_SHA']})



if __name__ == '__main__':
    main()
