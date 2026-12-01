// node mkstore.mjs <dir of ST.json.gz (GitHub Ingest artifacts)> <store dir>: a STORE_DIR that ingest.mjs fetch reads as it reads R2:
// <store>/ingest/current.json { states: { ST: { path, year, bytes, sha256 } } } and the files (symlinked) at those paths.
import fs from 'node:fs';
import path from 'node:path';
import zlib from 'node:zlib';
import crypto from 'node:crypto';
const [src, store] = process.argv.slice(2).map((p) => path.resolve(p));
fs.mkdirSync(path.join(store, 'ingest/local'), { recursive: true });
const states = {};
for (const f of fs.readdirSync(src).filter((f) => /^[A-Z]{2}\.json\.gz$/.test(f)).sort()) {
  const bytes = fs.readFileSync(path.join(src, f)), st = f.slice(0, 2);
  const head = JSON.parse(zlib.gunzipSync(bytes.subarray(0, 65536), { finishFlush: zlib.constants.Z_SYNC_FLUSH }).toString('utf8').split('\n')[0]);
  const key = `ingest/local/${f}`;
  fs.rmSync(path.join(store, key), { force: true });
  fs.symlinkSync(path.join(src, f), path.join(store, key));
  states[st] = { path: key, year: head.year, bytes: bytes.length, sha256: crypto.createHash('sha256').update(bytes).digest('hex') };
}
if (!Object.keys(states).length) throw new Error(`no ST.json.gz files in ${src}`);
fs.writeFileSync(path.join(store, 'ingest/current.json'), JSON.stringify({ states }));
console.log(`ingest store ${store}: ${Object.keys(states).join(' ')}`);
