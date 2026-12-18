"""Promote exact frozen GitHub feed bytes after a separate approved native gate."""

from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor
from hashlib import file_digest, sha256
import http.client
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import time
from tempfile import TemporaryDirectory
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener, urlopen
from zipfile import ZipFile

REPO = '1281504089-cell/kaixin-k12-tutor'
API = 'https://api.github.com/repos/' + REPO
HERE = Path(__file__).resolve().parent
BUILD = '4e3e2f9618bf2377ff9df201ba16fd0c6164c120'
TARGETS = ('macos-x64','macos-arm64','windows-x64')
STABLE = 'core-updates'
HISTORY = 'core-updates-history-20261121-resource-5'
STUDENT_TAG = 'student-20261219-unified-4e3e2f96'
HOSTS = {'api.github.com','github.com','release-assets.githubusercontent.com','objects.githubusercontent.com'}


class ReleaseRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        url=urlsplit(newurl)
        assert url.scheme=='https' and url.hostname in HOSTS and not (url.username or url.password)
        return super().redirect_request(req,fp,code,msg,headers,newurl)


net=build_opener(ReleaseRedirects())


def gh(*args):
    return json.loads(subprocess.check_output(['gh','api',*args],stderr=subprocess.PIPE))


def release(tag):
    return gh(f'repos/{REPO}/releases/tags/{tag}')


def assets(row):
    pages=gh('--paginate','--slurp',f'repos/{REPO}/releases/{row["id"]}/assets?per_page=100')
    flattened=[item for page in pages for item in page]
    values={item['name']:item for item in flattened}
    assert len(values)==len(flattened)
    return values


def read(path):
    return json.loads(path.read_bytes())


def evidence(path, item):
    path.write_text(json.dumps(item,indent=2,ensure_ascii=False)+'\n',encoding='utf-8')


def descriptor(file):
    with file.open('rb') as stream:
        return {'bytes':file.stat().st_size,'sha256':file_digest(stream,'sha256').hexdigest()}


def match(asset, expected):
    return asset.get('state')=='uploaded' and asset.get('size')==expected['bytes'] and (
        asset.get('digest')=='sha256:'+expected['sha256'])


def download(asset, expected, target):
    assert match(asset,expected),asset['name']
    exact_url=API+f'/releases/assets/{asset["id"]}'
    assert asset['url']==exact_url
    request=Request(exact_url,headers={'Accept':'application/octet-stream','Accept-Encoding':'identity',
        'User-Agent':'Scholar-Stable-Promotion','Range':f'bytes=0-{expected["bytes"]-1}'})
    request.add_unredirected_header('Authorization','Bearer '+os.environ['GH_TOKEN'])
    digest=sha256()
    size=0
    try:
        with net.open(request,timeout=120) as response,target.open('xb') as output:
            assert response.status in (200,206)
            if response.status==206:
                assert response.headers['Content-Range']==f'bytes 0-{expected["bytes"]-1}/{expected["bytes"]}'
            while block:=response.read(1024**2):
                size+=len(block)
                assert size<=expected['bytes']
                digest.update(block)
                output.write(block)
        assert (size,digest.hexdigest())==(expected['bytes'],expected['sha256']),asset['name']
    except BaseException:
        target.unlink(missing_ok=True)
        raise


def upload(row, name, file):
    expected=descriptor(file)
    upload_url=urlsplit(row['upload_url'].removesuffix('{?name,label}'))
    endpoint=f'/repos/{REPO}/releases/{row["id"]}/assets'
    assert upload_url.scheme=='https' and upload_url.netloc=='uploads.github.com' and upload_url.path==endpoint
    assert expected['bytes']<2*1024**3
    connection=http.client.HTTPSConnection('uploads.github.com',timeout=900,blocksize=1024**2)
    try:
        with file.open('rb') as body:
            connection.request('POST',endpoint+'?'+urlencode({'name':name}),body=body,headers={
              'Authorization':'Bearer '+os.environ['GH_TOKEN'],'Content-Type':'application/octet-stream',
              'Content-Length':str(expected['bytes']),'Accept':'application/vnd.github+json',
              'User-Agent':'Scholar-Stable-Promotion'})
            response=connection.getresponse()
            code=response.status
            data=response.read(65536)
    finally:
        connection.close()
    if code!=201:
        raise RuntimeError(f'Upload failed ({code}) for {name}; no unexpected asset is automatically replaced')
    saved=json.loads(data)
    assert saved['name']==name and saved['size']==expected['bytes']
    if match(saved,expected):return saved
    for _ in range(5):
        time.sleep(1)
        checked=gh(f'repos/{REPO}/releases/assets/{saved["id"]}')
        if match(checked,expected):
            return checked
    raise RuntimeError('Uploaded asset SHA-256 was not readable: '+name)


def ensure(row, name, file, inventory):
    expected=descriptor(file)
    prior=inventory.get(name)
    if prior:
        assert match(prior,expected), name+' exists with different content'
        return prior
    added=upload(row,name,file)
    inventory[name]=added
    return added

