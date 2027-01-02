"""Stage a rebuilt new-install candidate and test its actual packaged app."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import time
from urllib.parse import quote, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from ci_repackage import run


REPO = '1281504089-cell/kaixin-k12-tutor'
API = 'https://api.github.com/repos/' + REPO
DOWNLOAD = 'https://github.com/' + REPO + '/releases/download/'
HOSTS = {'github.com', 'release-assets.githubusercontent.com', 'objects.githubusercontent.com', 'api.github.com'}
MACHINES = {'macos-x64': 'x86_64', 'macos-arm64': 'arm64', 'windows-x64': 'AMD64'}


def checked_url(url):
    parsed = urlsplit(url)
    assert parsed.scheme == 'https' and parsed.hostname in HOSTS
    assert parsed.username is None and parsed.password is None
    return url


class TrustedRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return super().redirect_request(req, fp, code, msg, headers, checked_url(newurl))


opener = build_opener(TrustedRedirects())


def digest(file):
    with file.open('rb') as source:
        return hashlib.file_digest(source, 'sha256').hexdigest()


def fetch(url, accept):
    return opener.open(Request(checked_url(url), headers={
        'User-Agent': 'Kaixin-Fresh-Install-Verification', 'Accept': accept,
    }), timeout=75)


def metadata(tag):
    relative = 'releases/tags/' + quote(tag, safe='')
    if os.environ.get('GH_TOKEN'):
        return json.loads(subprocess.check_output(['gh', 'api', f'repos/{REPO}/{relative}']))
    with fetch(API + '/' + relative, 'application/vnd.github+json') as response:
        return json.load(response)


def locate(release, row):
    asset, = (asset for asset in release['assets'] if asset['name'] == row['name'])
    assert asset['state'] == 'uploaded'
    assert asset['id'] == row['id'] and asset['size'] == row['bytes']
    assert asset['digest'] == 'sha256:' + row['sha256']
    assert asset['browser_download_url'] == DOWNLOAD + release['tag_name'] + '/' + quote(row['name'], safe='')
    assert asset['url'] == API + '/releases/assets/' + str(row['id'])
    return asset


def download(release, row, path):
    asset = locate(release, row)
    temp = path.with_suffix(path.suffix + '.partial')
    failures = []
    started = time.monotonic()
    for url in (asset['browser_download_url'], asset['browser_download_url'], asset['url']):
        try:
            total = 0
            digest = hashlib.sha256()
            with fetch(url + '?fresh=' + str(time.time_ns()), 'application/octet-stream') as response, temp.open('xb') as out:
                assert response.status == 200 and checked_url(response.url)
                while chunk := response.read(4 * 1024 * 1024):
                    total += len(chunk)
                    assert total <= row['bytes']
                    digest.update(chunk)
                    out.write(chunk)
            assert total == row['bytes'] and digest.hexdigest() == row['sha256']
            temp.rename(path)
            print(f'Verified public download: {path.name} ({total} bytes, {time.monotonic() - started:.1f} s)', flush=True)
            return {**row, 'anonymous_download': True, 'sha256_verified': True,
                    'seconds': round(time.monotonic() - started, 3)}
        except (OSError, ValueError, AssertionError) as error:
            temp.unlink(missing_ok=True)
            failures.append(type(error).__name__ + ': ' + str(error).split('?')[0])
    raise RuntimeError(f'Public download failed: {row["name"]}: ' + '; '.join(failures))


def verify_signature(resources, manifest, descriptor):
    script = r'''
import assert from 'node:assert/strict';
import { verify } from 'node:crypto';
import { readFileSync } from 'node:fs';
import { pathToFileURL } from 'node:url';
import path from 'node:path';
const [directory] = process.argv.slice(1);
const [manifest, launcher] = JSON.parse(readFileSync(0, 'utf8'));
const { verifyManifest, canonicalManifest } = await import(pathToFileURL(path.join(directory, 'app/src/bundles.mjs')));
const key = readFileSync(path.join(directory, 'app/assets/runtime-public.pem'));
verifyManifest(JSON.parse(readFileSync(path.join(directory, 'seed/runtime.json'))), key);
verifyManifest(manifest, key);
assert(verify(null, Buffer.from(canonicalManifest(launcher)), key, Buffer.from(launcher.signature, 'base64')));
'''
    run('node', '--input-type=module', '-e', script, resources,
        input=json.dumps([manifest, descriptor]).encode(), timeout=60)

