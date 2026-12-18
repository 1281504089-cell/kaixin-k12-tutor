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
sys.path.extend([str(HERE.with_name('native-7efc5dc2')), str(HERE.with_name('native-17bf2ce')), str(COMPONENTS), str(HERE.with_name('native-47ce923-bridges'))])

from ci_fresh_install import MACHINES, digest, opener, verify_signature
from ci_repackage import read, run, write
from draft_assets import draft, pinned_draft_asset
from native_electron import launcher_files, setup
LOCK = json.loads((HERE.with_name("native-7efc5dc2") / "input-lock.json").read_text())
PREFIX_LOCK = read(HERE/'native-prefix-qa-lock.json')
from verify_bridge import run_probe


def repack(archive,core,expected):
    import lzma,gzip
    from concurrent.futures import ThreadPoolExecutor
    def compress(data):
        return lzma.compress(data,filters=[dict(id=lzma.FILTER_LZMA2,preset=5,dict_size=32<<20)])
    stream=archive.with_suffix('.partial')
    with stream.open('xb') as out,ThreadPoolExecutor(2) as pool:
        for src,key,encoded in [(archive,'expanded_native','prefix_sha256'),(core,'expanded_core','stream_core_sha256')]:
            h=sha256(); compact=sha256()
            pending=[]
            def take():
                buf=pending.pop(0).result()
                compact.update(buf)
                out.write(buf)
            with gzip.open(src,'rb') as raw:
                while data:=raw.read(64<<20):
                    h.update(data)
                    pending.append(pool.submit(compress,data))
                    if len(pending)>=2:take()
                while pending:take()
            assert h.hexdigest()==expected[key]
            assert compact.hexdigest()==expected[encoded],(key,compact.hexdigest(),expected[encoded])
    stream.replace(archive)


def prepare(target, directory):
    manifest=read(HERE/f'bridge-runtime-{target}.json')
    expected,=(row for row in read(HERE/'bridges.json') if row['target']==target)
    donor=read(HERE/'donors.json')[target]
    prefix=donor['prefix']
    assert manifest['commit']==LOCK['source_commit'] and not manifest.get('baseRuntimeId')
    assert manifest['archive']==expected['name'] and manifest['sha256']==expected['sha256']
    assert PREFIX_LOCK['targets'].get(target,prefix)['sha256']==expected['native_original_sha256']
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
        assert planned['sha256']==expected['native_original_sha256'] and planned['bytes']==sum(x['bytes'] for x in planned['parts'])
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
        repack(archive,core,expected)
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
    repack(archive,core,expected)
    assert (archive.stat().st_size,digest(archive))==(expected['bytes'],expected['sha256'])
    return archive, manifest, LOCK['launcher_manifest'], release, core


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('target', choices=MACHINES)
    p.add_argument('--evidence', type=Path, required=True)
    args = p.parse_args()
    assert os.environ['GITHUB_REF'] == 'refs/heads/codex/desktop-native-qa-7efc5dc2'
    evidence = args.evidence.resolve()
    evidence.mkdir(parents=True, exist_ok=False)
    with TemporaryDirectory(prefix='scholar-7efc5dc2-bridge-', dir=os.environ['RUNNER_TEMP']) as scratch:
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
