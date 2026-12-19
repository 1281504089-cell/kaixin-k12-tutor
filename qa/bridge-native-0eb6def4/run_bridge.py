"""Cold-boot the exact signed fallback archive on its own OS and processor."""
import argparse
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
sys.path.extend([str(HERE.with_name('native-0eb6def4')), str(HERE.with_name('native-17bf2ce')), str(COMPONENTS), str(HERE.with_name('native-47ce923-bridges'))])

from ci_fresh_install import MACHINES, digest, opener, verify_signature
from ci_repackage import read, run, write
from draft_assets import draft, pinned_draft_asset
from native_electron import launcher_files, setup
LOCK = json.loads((HERE.with_name("native-0eb6def4") / "input-lock.json").read_text())
INPUTS = read(HERE/'bridge-inputs.json')
from verify_bridge import run_probe


def prepare(target, directory):
    manifest=read(HERE/f'bridge-runtime-{target}.json')
    expected,=(row for row in read(HERE/'bridges-planned.json') if row['target']==target)
    prior=INPUTS['prior'][target]
    compact=INPUTS['compact']
    assert manifest['commit']==LOCK['source_commit'] and not manifest.get('baseRuntimeId')
    assert (manifest['archive'],manifest['sha256'])==(expected['name'],expected['sha256'])
    assert manifest['corePayloadSha256']==expected['core_sha256']==LOCK['core']['sha256']==compact['original']
    release,assets=draft(LOCK)
    assert release['draft'] and release['id']==LOCK['draft_id']
    core=directory/LOCK['core']['name']
    encoded=directory/compact['name']
    for meta,where in ((LOCK['core'],core),(compact,encoded)):
        pinned_draft_asset(assets,meta,where)
    assert digest(encoded)==expected['stream_core_sha256'] and encoded.stat().st_size==expected['stream_core_bytes']
    archive=directory/expected['name']
    h=sha256()
    offset=0
    step=16*1024**2
    with archive.open('xb') as output:
        while offset < expected['prefix_bytes']:
            last=min(offset+step,expected['prefix_bytes'])-1
            request=Request(prior['url'],headers={'Range':f'bytes={offset}-{last}','Accept-Encoding':'identity',
                'User-Agent':'Scholar native bridge verification'})
            for attempt in range(4):
                try:
                    with opener.open(request,timeout=90) as response:
                        assert response.status==206 and response.headers['Content-Range']==f'bytes {offset}-{last}/{prior["bytes"]}'
                        block=response.read(last-offset+2)
                        assert len(block)==last-offset+1
                    break
                except (OSError,AssertionError):
                    if attempt==3:raise
                    time.sleep(2**attempt)
            output.write(block)
            h.update(block)
            offset=last+1
        assert offset==expected['prefix_bytes'] and h.hexdigest()==expected['prefix_sha256']
        with encoded.open('rb') as addition:
            shutil.copyfileobj(addition,output,1024**2)
    assert (archive.stat().st_size,digest(archive))==(expected['bytes'],expected['sha256'])
    return archive, manifest, LOCK['launcher_manifest'], release, core


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('target', choices=MACHINES)
    p.add_argument('--evidence', type=Path, required=True)
    args = p.parse_args()
    assert os.environ['GITHUB_REF'] == 'refs/heads/codex/desktop-native-qa-0eb6def4'
    evidence = args.evidence.resolve()
    evidence.mkdir(parents=True, exist_ok=False)
    with TemporaryDirectory(prefix='scholar-0eb6def4-bridge-', dir=os.environ['RUNNER_TEMP']) as scratch:
        work = Path(scratch)
        bridge, manifest, launcher, prior, core = prepare(args.target, work)
        item = {'file':bridge.name, 'bytes':bridge.stat().st_size, 'sha256':manifest['sha256']}
        app, resources, executable = setup(work, args.target)
        seed = resources / 'seed'
        seed.mkdir()
        archive = seed / bridge.name
        bridge.rename(archive)
        retained = Path(os.environ['RUNNER_TEMP']) / archive.name
        assert not retained.exists()
        try:
            os.link(archive, retained)
        except OSError:
            shutil.copyfile(archive, retained)

        write(seed / 'runtime.json', manifest)
        shell = resources / 'app'
        launcher_files(core, shell)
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
            # Reproduce the application's signed Mac icon in the stock Electron QA shell.
            import base64, plistlib
            icon = base64.b64decode(launcher['macosIcon'], validate=True)
            assert icon[:4]==b'icns' and int.from_bytes(icon[4:8], 'big')==len(icon)
            name = 'kaixin-scholar-' + sha256(icon).hexdigest()[:16] + '.icns'
            info = resources.parent / 'Info.plist'
            cfg = plistlib.loads(info.read_bytes())
            default = cfg['CFBundleIconFile']
            orig = resources / (default if default.endswith('.icns') else default+'.icns')
            assert digest(orig) != sha256(icon).hexdigest()
            evidence_icon = {'stock_icon':digest(orig),'expected':sha256(icon).hexdigest()}
            with (resources / name).open('xb') as f:
                f.write(icon)
            cfg['CFBundleIconFile']=name
            info.write_bytes(plistlib.dumps(cfg,sort_keys=False))
            evidence_icon['installed']=digest(resources / plistlib.loads(info.read_bytes())['CFBundleIconFile'])
            assert evidence_icon['installed']==evidence_icon['expected']
            write(evidence / 'icon-proof.json', evidence_icon)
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
