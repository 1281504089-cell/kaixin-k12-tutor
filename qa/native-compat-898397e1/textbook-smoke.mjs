import assert from 'node:assert/strict';
import { readFile, readdir } from 'node:fs/promises';
import path from 'node:path';
import {createReadStream} from 'node:fs';
import {createHash} from 'node:crypto';
async function sha256(file) {
  const hash=createHash('sha256');
  for await (const chunk of createReadStream(file)) hash.update(chunk);
  return hash.digest('hex');
}

export const TEXTBOOK_SMOKE_VERSION = 1;
const bookIds = catalog => catalog.books.map(book => book.id).sort();

export async function requireBundledTextbookSmoke(target, base, core) {
  const result = await readFile(path.join(target.local, 'smoke-result.json'), 'utf8').then(JSON.parse).catch(error => {
    if (error.code === 'ENOENT') return null;
    throw error;
  });
  if (result?.textbookSmokeVersion !== TEXTBOOK_SMOKE_VERSION
      || result.target !== target.id || result.baseSha256 !== base.sha256 || result.coreSha256 !== core.sha256
      || !Number.isInteger(result.textbookCount) || result.textbookCount < 1 || result.shutdown !== 'passed') {
    throw new Error(`Run npm run smoke -- --target ${target.id} on these signed archives before packaging`);
  }
}

export async function verifyBundledTextbooks({ sourcePath, basePath }, url, lock) {
  const coreDefaults = path.join(sourcePath, 'deeptutor/services/student_learning/textbook-defaults');
  const coreCatalog = path.join(coreDefaults, 'catalog.json');
  const nativeSeed = path.join(basePath, 'student-seed');
  const nativeCatalog = path.join(nativeSeed, 'student-textbooks/catalog.json');
  const [core, native] = await Promise.all([coreCatalog, nativeCatalog].map(async file => JSON.parse(await readFile(file, 'utf8'))));
  const expected = bookIds(core);
  assert.ok(expected.length && new Set(expected).size === expected.length
    && expected.every(id => typeof id === 'string' && /^[a-f0-9]{64}$/.test(id)), 'The signed core must declare the default textbooks');
  const nativeIds = new Set(bookIds(native));
  const replacements = new Map(core.books.filter(book => book.replaces).map(book => [book.replaces, book.id]));
  const covered = bookIds(native).map(id => replacements.get(id) ?? id);
  const coveredIds = new Set(covered);
  const coreOnly = expected.filter(id => !coveredIds.has(id));
  assert.equal(expected.length, lock.textbook_count, 'The catalogue must match the frozen release');
  assert.deepEqual(expected, lock.textbook_ids, 'The catalogue must have the frozen set of textbook identities');
  assert.deepEqual(coreOnly, [...lock.core_only_textbooks].sort(), 'Only the frozen core-only additions may be absent from the native seed');
  assert.deepEqual([...covered, ...coreOnly].sort(), expected,
    'The native seed and the signed core must cover all active textbooks');
  const response = await fetch(`${url}/api/student/textbooks`);
  assert.equal(response.status, 200, 'The default textbook catalogue must open in a fresh profile');
  assert.deepEqual(bookIds(await response.json()), expected, 'Every default textbook must be available in a fresh profile');

  for (const id of new Set([...expected, ...replacements.keys()])) {
    // Verify the entire bundled original here, keeping first launch free of multi-gigabyte hashing.
    const seed = nativeIds.has(id) || replacements.has(id) ? nativeSeed : coreDefaults;
    const folder = path.join(seed, 'reading', id, 'raw');
    const originals = (await readdir(folder, { withFileTypes: true })).filter(entry => !entry.name.startsWith('.'));
    assert.ok(originals.length === 1 && originals[0].isFile(), `Expected one original PDF in the native textbook seed: ${id}`);
    assert.equal(await sha256(path.join(folder, originals[0].name)), id, `The bundled PDF differs from the approved original: ${id}`);
    const raw = await fetch(`${url}/api/reading/materials/${id}/raw`, { headers: { Range: 'bytes=0-4' } });
    if (raw.status !== 206) await raw.body?.cancel();
    assert.equal(raw.status, 206, `The original PDF must open in a fresh profile: ${id}`);
    assert.equal(await raw.text(), '%PDF-', `The original must be a PDF: ${id}`);
  }
  return expected.length;
}

const [sourcePath,basePath,url,lockPath]=process.argv.slice(2);
const lock=JSON.parse(await readFile(lockPath,'utf8'));
const count=await verifyBundledTextbooks({sourcePath,basePath},url,lock);
const defaults=path.join(sourcePath,'deeptutor/services/student_learning/textbook-defaults');
const listing=JSON.parse(await readFile(path.join(defaults,'catalog.json'),'utf8'));
const [edition]=listing.books.filter(book=>book.subject==='math'&&book.grade===9&&book.volume==='下册');
assert.equal(edition.page_count,133);
assert.equal(edition.approvalYear,2024);
const material=path.join(defaults,'reading',edition.id);
assert.deepEqual(await readdir(path.join(material,'raw')),['original.pdf']);
const originalManifest=JSON.parse(await readFile(path.join(material,'manifest.json'),'utf8'));
const original=await fetch(url+'/api/reading/materials/'+edition.id+'/raw',{headers:{Range:'bytes=0-4'}});
assert.equal(original.status,206);
const downloadedName=original.headers.get('content-disposition')?.split("filename*=utf-8''")[1];
assert.equal(decodeURIComponent(downloadedName??''),originalManifest.filename);
assert.equal(await original.text(),'%PDF-');
for (let page=1;page<=edition.page_count;page++) {
  const expected=await readFile(path.join(material,'units',String(page).padStart(4,'0')+'.txt'),'utf8');
  const unit=await fetch(url+'/api/reading/materials/'+edition.id+'/units/'+page);
  assert.equal(unit.status,200);
  const value=await unit.json();
  assert.equal(value.locator,page);
  assert.equal(value.unit,'page');
  assert.equal(value.text.trim(),expected.trim());
}
for (const page of [70,103,133]) {
  const image=await fetch(url+'/api/reading/materials/'+edition.id+'/pdf-page?revision=1&page='+page);
  assert.equal(image.status,200);
  assert.match(image.headers.get('content-type')??'',/^image\/(png|jpeg)/);
  assert.ok((await image.arrayBuffer()).byteLength>1000);
}
for (const {id, volume, page_count, page: lesson, text} of lock.bnu_textbooks) {
  const book = listing.books.find(book => book.id === id);
  assert.equal(book.primaryMathEdition, 'bnu');
  assert.equal(book.volume, volume);
  assert.equal(book.page_count, page_count);
  const folder = path.join(defaults, 'reading', id);
  const source = JSON.parse(await readFile(path.join(folder, 'manifest.json'), 'utf8'));
  assert.deepEqual(await readdir(path.join(folder, 'raw')), ['source.pdf']);
  const open = await fetch(url+'/api/student/textbooks/'+id+'/open', {method:'POST'});
  assert.equal(open.status, 200);
  assert.match((await open.json()).url, /\/learning\/reading\//);
  const opened = await fetch(url+'/api/reading/materials/'+id+'/raw', {headers:{Range:'bytes=0-4'}});
  assert.equal(opened.status,206);
  assert.equal(decodeURIComponent(opened.headers.get('content-disposition')?.split("filename*=utf-8''")[1]??''),source.filename);
  assert.equal(await opened.text(),'%PDF-');
  const unit = await fetch(url+'/api/reading/materials/'+id+'/units/'+lesson);
  assert.equal(unit.status, 200);
  const value = await unit.json();
  assert.equal(value.locator, lesson);
  assert.ok(value.text.includes(text));
  for(const page of [lesson, 30]) {
    const image = await fetch(url+'/api/reading/materials/'+id+'/pdf-page?revision=1&page='+page);
    assert.equal(image.status,200);
    assert.match(image.headers.get('content-type')??'',/^image\/(png|jpeg)/);
    assert.ok((await image.arrayBuffer()).byteLength>1000);
  }
}
for (const page of lock.humanities) {
  const response = await fetch(new URL(page.url, url));
  assert.equal(response.status, 200);
  assert.match(response.headers.get('content-type') ?? '', /^text\/html/);
  assert.equal(createHash('sha256').update(Buffer.from(await response.arrayBuffer())).digest('hex'), page.sha256,
    'The fresh installer must serve the exact frozen humanities page');
}
console.log(count);
