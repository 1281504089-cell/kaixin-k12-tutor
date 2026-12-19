import assert from 'node:assert/strict';
import { readFile, readdir } from 'node:fs/promises';
import path from 'node:path';
import { createHash } from 'node:crypto';
import { createReadStream } from 'node:fs';

async function sha256(file) {
  const hash = createHash('sha256');
  for await (const block of createReadStream(file)) hash.update(block);
  return hash.digest('hex');
}

const bookIds = catalog => catalog.books.map(book => book.id).sort();

export async function verifyBundledTextbooks({ sourcePath, basePath }, url) {
  const coreCatalog = path.join(sourcePath, 'deeptutor/services/student_learning/textbook-defaults/catalog.json');
  const nativeSeed = path.join(basePath, 'student-seed');
  const nativeCatalog = path.join(nativeSeed, 'student-textbooks/catalog.json');
  const [core, native] = await Promise.all([coreCatalog, nativeCatalog].map(async file => JSON.parse(await readFile(file, 'utf8'))));
  const expected = bookIds(core);
  assert.ok(expected.length && new Set(expected).size === expected.length
    && expected.every(id => typeof id === 'string' && /^[a-f0-9]{64}$/.test(id)), 'The signed core must declare the default textbooks');
  assert.deepEqual(bookIds(native), expected, 'The native textbook seed must match the signed core catalogue');
  const response = await fetch(`${url}/api/student/textbooks`);
  assert.equal(response.status, 200, 'The default textbook catalogue must open in a fresh profile');
  assert.deepEqual(bookIds(await response.json()), expected, 'Every default textbook must be available in a fresh profile');

  for (const id of expected) {
    // Verify the entire bundled original here, keeping first launch free of multi-gigabyte hashing.
    const folder = path.join(nativeSeed, 'reading', id, 'raw');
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

const [sourcePath, basePath, url] = process.argv.slice(2);
console.log(await verifyBundledTextbooks({ sourcePath, basePath }, url));
