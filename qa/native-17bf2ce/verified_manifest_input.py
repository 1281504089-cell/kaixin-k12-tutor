import json
import subprocess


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
    # Keep the full manifests out of the Windows command line.
    subprocess.run(['node', '--input-type=module', '-e', script, resources],
                   input=json.dumps([manifest, descriptor]).encode(), check=True, timeout=60)


