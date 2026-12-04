import { test } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { execFileSync } from 'node:child_process';

const script = path.join(import.meta.dirname, '..', 'cache-extracts.mjs');

test('cache-extracts stores each whole extract as osm-cache/<ST>-hw.pbf and skips a truncated one', () => {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'cache-extracts-'));
  const inDir = path.join(tmp, 'in'), store = path.join(tmp, 'store');
  const pbf = Buffer.concat([Buffer.from([0, 0, 0, 13]), Buffer.from('\n\x09OSMHeader'), Buffer.alloc(2048, 1)]);
  for (const [st, body] of [['NE', pbf], ['MN', Buffer.alloc(10)]]) {
    fs.mkdirSync(path.join(inDir, `pbf-${st}`), { recursive: true });
    fs.writeFileSync(path.join(inDir, `pbf-${st}`, 'hw.pbf'), body);
  }
  const out = execFileSync(process.execPath, [script, inDir], { env: { ...process.env, STORE_DIR: store }, encoding: 'utf8' });
  assert.match(out, /cached NE/);
  assert.match(out, /MN: not a PBF, not cached/);
  assert.deepEqual(fs.readFileSync(path.join(store, 'osm-cache', 'NE-hw.pbf')), pbf);
  assert.equal(fs.existsSync(path.join(store, 'osm-cache', 'MN-hw.pbf')), false);
});
