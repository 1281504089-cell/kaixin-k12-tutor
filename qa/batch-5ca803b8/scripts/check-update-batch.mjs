import { readFile, stat } from 'node:fs/promises';
import path from 'node:path';
import { pathToFileURL } from 'node:url';
import { parseArgs } from 'node:util';
import { compatibleCoreDelta, coreDeltaDescriptors, sha256, verifyManifest } from '../src/bundles.mjs';

export const UPDATE_TARGETS = {
  'macos-arm64': ['arm64', 'darwin'],
  'macos-x64': ['x64', 'darwin'],
  'windows-x64': ['x64', 'win32'],
};

/** No single-platform signed feed may be presented as a synchronized release. */
export async function checkUpdateBatch(directory, publicKey, deltaFrom = []) {
  const rows = [];
  const archives = new Map();
  const feeds = new Map();
  async function checkArchive(asset, target) {
    if (!archives.has(asset.archive)) {
      const file = path.join(directory, asset.archive);
      const { size } = await stat(file);
      if (size > 2 * 1024 ** 3) throw new Error(`Invalid update archive: ${target}`);
      archives.set(asset.archive, { size, sha256: await sha256(file) });
    }
    const checked = archives.get(asset.archive);
    if (checked.sha256 !== asset.sha256 || (asset.bytes !== undefined && checked.size !== asset.bytes)) {
      throw new Error(`Invalid update archive: ${target}`);
    }
    return checked.size;
  }

  async function checkManifestAssets(manifest, target) {
    const fullBytes = await checkArchive({ archive: manifest.archive, sha256: manifest.sha256 }, target);
    const deltas = coreDeltaDescriptors(manifest);
    if (!deltas) throw new Error(`Invalid incremental update descriptor: ${target}`);
    for (const delta of deltas) {
      if (delta.bytes >= fullBytes) throw new Error(`Invalid incremental update descriptor: ${target}`);
      await checkArchive(delta, target);
    }
  }

  for (const [target, [arch, platform]] of Object.entries(UPDATE_TARGETS)) {
    const file = path.join(directory, `runtime-${target}.json`);
    if ((await stat(file)).size > 16 * 1024) throw new Error(`Oversized update manifest: ${target}`);
    const manifest = verifyManifest(JSON.parse(await readFile(file, 'utf8')), publicKey, arch, platform);
    feeds.set(path.basename(file), manifest);
    if (!/^[a-f0-9]{40}$/.test(manifest.commit) || !manifest.builtAt || !manifest.coreVersion) {
      throw new Error(`Missing release identity: ${target}`);
    }
    await checkManifestAssets(manifest, target);
    for (const compatible of manifest.compatibleBaseManifests ?? []) {
      if (!/^[a-zA-Z0-9._-]+\.json$/.test(compatible?.file)) throw new Error(`Invalid compatible manifest name: ${target}`);
      const aliasFile = path.join(directory, compatible.file);
      if ((await stat(aliasFile)).size > 16 * 1024) throw new Error(`Oversized compatible manifest: ${target}`);
      const alias = verifyManifest(JSON.parse(await readFile(aliasFile, 'utf8')), publicKey, arch, platform);
      feeds.set(compatible.file, alias);
      if (alias.baseRuntimeId !== compatible.baseRuntimeId || !/^[a-f0-9]{64}$/.test(manifest.corePayloadSha256 ?? '')
        || ['commit', 'builtAt', 'coreVersion', 'corePayloadSha256'].some(key => alias[key] !== manifest[key])) {
        throw new Error(`Compatible manifest is from a different batch: ${target}`);
      }
      await checkManifestAssets(alias, target);
    }
    if (rows.some(row => row.commit !== manifest.commit || row.builtAt !== manifest.builtAt
      || row.coreVersion !== manifest.coreVersion)) throw new Error('The three update targets must share one source, version and batch');
    rows.push({ ...manifest, target });
  }
  for (const file of deltaFrom) {
    const current = JSON.parse(await readFile(file, 'utf8'));
    const target = rows.find(row => row.arch === current.arch && row.platform === current.platform);
    if (!target) throw new Error(`Unsupported signed delta baseline: ${file}`);
    verifyManifest(current, publicKey, target.arch, target.platform);
    const base = current.baseRuntimeId || current.runtimeId;
    const alias = target.compatibleBaseManifests?.find(row => row.baseRuntimeId === base);
    const selected = target.baseRuntimeId !== base && alias ? feeds.get(alias.file) : target;
    const delta = selected.builtAt > (current.builtAt ?? 0)
      && selected.runtimeId !== current.runtimeId && compatibleCoreDelta(selected, current);
    if (!delta) throw new Error(`No signed incremental update for ${target.target} from ${file}`);
  }
  return rows;
}

if (process.argv[1] && import.meta.url === pathToFileURL(path.resolve(process.argv[1])).href) {
  const { values, positionals } = parseArgs({ allowPositionals: true,
    options: { 'delta-from': { type: 'string', multiple: true, default: [] } } });
  const [directory, key] = positionals;
  if (!directory || positionals.length > 2) {
    throw new Error('Usage: node scripts/check-update-batch.mjs DIRECTORY [PUBLIC_KEY] [--delta-from SIGNED_ACTIVE_MANIFEST ...]');
  }
  const publicKey = await readFile(key || new URL('../assets/runtime-public.pem', import.meta.url));
  const rows = await checkUpdateBatch(path.resolve(directory), publicKey, values['delta-from']);
  console.log(JSON.stringify({ passed: true, commit: rows[0].commit, targets: rows.map(row => row.target), deltaBaselines: values['delta-from'].length }));
}
