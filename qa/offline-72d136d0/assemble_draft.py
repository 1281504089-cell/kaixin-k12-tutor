"""Recreate and retain the signed offline archive using pinned data only."""
from pathlib import Path
import json
import os
import shutil
import sys
import tempfile
import time
from urllib.error import HTTPError, URLError
from urllib.parse import unquote, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from offline_recipe import rebuild, verify

HERE=Path(__file__).resolve().parent
sys.path.extend(map(str,[HERE.parent/'native-17bf2ce',HERE.parent/'native-72d136d0']))
from ci_fresh_install import download, metadata
from draft_assets import draft, pinned_draft_asset
from retain_verified_media import upload_one

LOCK=json.loads((HERE.parent/'native-72d136d0/input-lock.json').read_bytes())
LAYER=json.loads((HERE/'layer-lock.json').read_bytes())
BASELINE={'name':'kaixin-core-local-20261127-9719ddda.tar.gz','id':797251663,'bytes':912835844,
          'sha256':'e517982cae314db9a9cf3689b7b3de2dbcda98d69e50eab08d3d27cd375119b0'}
DELTA=LOCK['targets']['macos-x64']['delta']
OFFLINE=LOCK['offline_core']


def ready(entry, expected):
    if not entry or entry['state']!='uploaded' or not entry.get('digest'):
        return False
    assert (entry['size'],entry['digest'])==(expected['bytes'],'sha256:'+expected['sha256']), expected['name']
    return True


def assets(expected_release=None):
    release, observed=draft(LOCK)
    assert release['draft'] and release['id']==465812411
    assert expected_release is None or release['id']==expected_release
    return release,observed


def availability():
    deadline=time.monotonic()+6900
    while time.monotonic()<deadline:
        release,observed=assets()
        if ready(observed.get(OFFLINE['name']),OFFLINE) or all(
                ready(observed.get(row['name']),row) for row in LOCK['offline_core_parts']):
            return None
        count=sum(ready(observed.get(row['name']),row) for row in LAYER['parts'])
        print(f'Private reduced transfer: {count}/{len(LAYER["parts"])} parts verified',flush=True)
        if count==len(LAYER['parts']):
            return release,observed
        time.sleep(35)
    raise TimeoutError('Reduced transfer did not finish')


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, response, code, message, headers, new_url):
        return None


def fetch_cos_increment(address, layer):
    parsed=urlsplit(address)
    expected_host='kaixin-scholar-updates-1492384993.cos.ap-shanghai.myqcloud.com'
    assert parsed.scheme=='https' and parsed.netloc==expected_host and not parsed.fragment
    assert unquote(parsed.path)=='/desktop/'+LAYER['name'] and parsed.query
    request=Request(address,headers={'Accept-Encoding':'identity','User-Agent':'Scholar private QA transfer'})
    size=0
    try:
        with build_opener(NoRedirect()).open(request,timeout=100) as source, layer.open('xb') as output:
            assert source.status==200 and source.getheader('Content-Length')==str(LAYER['bytes'])
            while chunk:=source.read(1024**2):
                size+=len(chunk)
                assert size<=LAYER['bytes']
                output.write(chunk)
    except HTTPError as error:
        raise RuntimeError(f'Private layer transfer HTTP {error.code}') from None
    except (OSError, URLError):
        raise RuntimeError(f'Private layer transfer interrupted after {size} bytes') from None
    verify(layer,LAYER)
    print(f'Private layer transfer completed exactly once: {size} bytes, locked checksum verified',flush=True)


def main():
    assert os.environ['GITHUB_REF']=='refs/heads/'+LOCK['draft_branch']
    private_address=os.environ.pop('KX_SCHOLAR_PRIVATE_LAYER','')
    if private_address:
        release,observed=assets()
        if ready(observed.get(OFFLINE['name']),OFFLINE) or all(
                ready(observed.get(row['name']),row) for row in LOCK['offline_core_parts']):
            print('The active native jobs already have the complete input.',flush=True)
            return
    else:
        available=availability()
        if available is None:
            print('The active native jobs already have the complete input.',flush=True)
            return
        release,observed=available
    with tempfile.TemporaryDirectory(prefix='exact-offline-',dir=os.environ['RUNNER_TEMP']) as folder:
        work=Path(folder)
        layer=work/LAYER['name']
        if private_address:
            fetch_cos_increment(private_address,layer)
        else:
            with layer.open('xb') as sink:
                for expected in LAYER['parts']:
                    file=work/expected['name']
                    pinned_draft_asset(observed,expected,file)
                    with file.open('rb') as body:
                        shutil.copyfileobj(body,sink,1024**2)
                    file.unlink()
            verify(layer,LAYER)
        delta=work/DELTA['archive']
        pinned_draft_asset(observed,{**DELTA,'name':delta.name},delta)
        previous=metadata('student-20261127-unified-9719ddda')
        assert previous['id']==459762964 and not previous['draft']
        download(previous,BASELINE,work/BASELINE['name'])
        result=work/OFFLINE['name']
        rebuild(work/BASELINE['name'],delta,layer,result,LOCK)
        verified, observed=assets(release['id'])
        if ready(observed.get(OFFLINE['name']),OFFLINE):
            return
        assert OFFLINE['name'] not in observed,'Resolve the existing upload placeholder before retaining complete media'
        asset_id=upload_one(verified,{**OFFLINE,'file':OFFLINE['name']},result)
        for _ in range(12):
            _, observed=assets(release['id'])
            entry=observed.get(OFFLINE['name'])
            if ready(entry,OFFLINE):
                assert entry['id']==asset_id
                print('Exact signed offline archive verified in the acceptance draft.',flush=True)
                return
            time.sleep(5)
        raise RuntimeError('GitHub did not return the exact offline checksum')


if __name__=='__main__':
    main()
