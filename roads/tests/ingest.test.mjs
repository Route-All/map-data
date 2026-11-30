// Ingest everything (ingest.py, ingest.mjs, tile.mjs, names.py) on the case that started it: OSM way 12640110 near Ville Platte, LA is
// "Whiteville Road", ref "LA 29"; LaDOTD's route line and the Census Bureau's TIGER/Line call it Cabot Rd, LA 3247.
// Fixture (tests/ingest-fixture): the OSM ways as OPL (12640110, Chemin Whiteville 12638549, and a made-up cross street 990001 that crosses
// Cabot Rd), the TIGER/Line 2025 Evangeline Parish records for Cabot Rd, Whiteville Rd, Carbon Loop (no OSM way in the fixture) and one
// unnamed private road, and LaDOTD's LA-3247 line as the audit fetched it.
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import zlib from 'node:zlib';
import { execFileSync } from 'node:child_process';
import { packTilesV2 } from '../tile.mjs';
import { extraRows, fetchIngest } from '../ingest.mjs';
import { decodeHead, decodeIndex, decodeChunks, chunksMatching, waysNear } from '../../format/roadTile.mjs';

const DIR = path.join(import.meta.dirname, '..'), FIX = path.join(import.meta.dirname, 'ingest-fixture');
const tmp = (p) => fs.mkdtempSync(path.join(os.tmpdir(), p));

function ingest() {
  const out = tmp('ingest-');
  execFileSync('python3', [path.join(DIR, 'ingest.py'), 'LA', path.join(FIX, 'osm.opl'), out, '--tiger', FIX, '--dot', path.join(FIX, 'dot-LA.json')]);
  return path.join(out, 'LA.json.gz');
}
const unesc = (s) => s.replace(/%([0-9a-fA-F]+)%/g, (_, h) => String.fromCodePoint(parseInt(h, 16)));
// The fixture's OPL as the GeoJSON lines `osmium export` gives tile.mjs.
const geojson = () => fs.readFileSync(path.join(FIX, 'osm.opl'), 'utf8').trim().split('\n').map((line) => {
  const f = Object.fromEntries(line.split(' ').slice(1).map((p) => [p[0], p.slice(1)]));
  const tags = Object.fromEntries(f.T.split(',').map((kv) => kv.split('=').map(unesc)));
  const coords = [...f.N.matchAll(/x(-?[\d.]+)y(-?[\d.]+)/g)].map((m) => [Number(m[1]), Number(m[2])]);
  return JSON.stringify({ type: 'Feature', properties: { '@id': Number(line.slice(1, line.indexOf(' '))), ...tags }, geometry: { type: 'LineString', coordinates: coords } });
}).join('\n');

// Every v2 tile of a build, decoded whole (its head's ref index, its name index, all its chunks), as the app reads them.
function tiles(work) {
  const out = path.join(work, 'tiles2'), all = [];
  for (const f of fs.readdirSync(path.join(out, 'blocks'))) {
    const block = JSON.parse(fs.readFileSync(path.join(out, 'blocks', f), 'utf8'));
    for (const [key, t] of Object.entries(block.tiles)) {
      const tile = fs.readFileSync(path.join(out, 'packs', `${t.key.split('/').pop()}`)).subarray(t.offset, t.offset + t.bytes);
      const head = decodeHead(tile.subarray(0, t.head));
      const names = decodeIndex(tile.subarray(head.nameIndex.offset, head.nameIndex.offset + head.nameIndex.length));
      // One DecodedTile per chunk, as the app's views() hands them to waysNear.
      const chunks = head.chunks.map((c) => decodeChunks([tile.subarray(c.offset, c.offset + c.length)]));
      all.push({ key, head, names, chunks });
    }
  }
  return all;
}
const waysIn = (t, field, re) => t.chunks.flatMap((c) => c.groupsMatching(field, re).map((g) => c.group(g)));

test('ingest: Cabot Rd and LA 3247 on OSM way 12640110, line to line; a TIGER-only road is a new way; OSM values are never listed', () => {
  const body = JSON.parse(zlib.gunzipSync(fs.readFileSync(ingest())));
  const cabot = body.ways.find((e) => e.way === 12640110);
  assert.deepEqual([cabot.names, cabot.refs], [['Cabot Rd'], ['LA 3247']]);
  // The cross street lies on Cabot Rd and LA 3247 for a few metres only, across them: never tied (a point pass tied I-10 to a cross street).
  assert.equal(body.ways.find((e) => e.way === 990001), undefined);
  // Only what OSM's own name and ref lack: 12638549 is Chemin Whiteville, LA 29; TIGER adds Whiteville Rd, never LA 29 again.
  const chemin = body.ways.find((e) => e.way === 12638549);
  assert.deepEqual([chemin.names, chemin.refs], [['Whiteville Rd'], []]);
  const carbon = body.new.filter((w) => w.names[0] === 'Carbon Loop');
  assert.equal(carbon.length, 2);
  for (const w of carbon) {
    assert.ok(w.id < 0 && Number.isSafeInteger(w.id), 'synthetic ids are negative: OSM ids are positive');
    assert.deepEqual([w.class, w.src, w.refs], ['residential', 'tiger', []]);
  }
  assert.ok(body.new.some((w) => w.class === 'service' && !w.names.length), 'an unnamed private road (S1740) is kept');
  // Cabot Rd beyond OSM's way: a new way that starts ON the way's last node, so the road graph joins them.
  const beyond = body.new.find((w) => w.names[0] === 'Cabot Rd');
  assert.deepEqual(beyond.geom[0], [-92.24735, 30.74457]);
  assert.equal(new Set(body.new.map((w) => w.id)).size, body.new.length);
});

test('ingest: the tiles find 12640110 by "CABOT RD" and "LA 3247", keep Whiteville Road / LA 29, and return it once', () => {
  const work = tmp('ingest-tiles-');
  fs.mkdirSync(path.join(work, 'ingest'));
  fs.copyFileSync(ingest(), path.join(work, 'ingest', 'LA.json.gz'));
  execFileSync('node', [path.join(DIR, 'tile.mjs'), 'add', work, 'louisiana'], { input: geojson() });
  packTilesV2(work);
  const all = tiles(work);
  const where = all.filter((t) => t.chunks.some((c) => waysIn({ chunks: [c] }, 'name', /^Whiteville Road$/).length));
  assert.ok(where.length >= 1);
  for (const t of where) {
    // The indexes say which chunks to read: the name index finds Cabot Rd, the head's ref index LA 3247.
    assert.ok(chunksMatching(t.names, /^CABOT RD$/i).length);
    assert.ok(chunksMatching(t.head.refIndex, /^LA 3247$/).length);
    const byName = waysIn(t, 'name', /^cabot rd$/i).flatMap((g) => g.ways.map((w) => w.id));
    const byRef = waysIn(t, 'ref', /(^|;)LA 3247($|;)/).flatMap((g) => g.ways.map((w) => w.id));
    assert.ok(byName.includes('12640110') && byRef.includes('12640110'));
    // OSM's own name and ref are still there, on the same way.
    const own = waysIn(t, 'name', /^Whiteville Road$/);
    assert.deepEqual(own.map((g) => [g.ref, g.ways.map((w) => w.id)]), [['LA 29', ['12640110']]]);
    // Listed twice (its own group and Cabot Rd / LA 3247's), with one geometry...
    const listed = t.chunks.flatMap((c) => Array.from({ length: c.groupCount() }, (_, g) => c.group(g))).flatMap((g) => g.ways.filter((w) => w.id === '12640110'));
    assert.equal(listed.length, 2);
    assert.deepEqual(listed[0].coords, listed[1].coords);
    // ...and returned once: the nearest-road reader gives one candidate, OSM's name first, every ref and name it carries.
    const near = waysNear(t.chunks, [-92.2335, 30.7307], 40).filter((w) => w.wayId === '12640110');
    assert.equal(near.length, 1);
    assert.equal(near[0].name, 'Whiteville Road');
    assert.deepEqual(near[0].ref.split(';'), ['LA 29', 'LA 3247']);
    assert.deepEqual(near[0].names, ['Whiteville Road', 'Cabot Rd']);
    assert.equal(near[0].tags.highway, 'tertiary');
    // The app's ref reader (mapData readRoadElements): ways by id, the first group's tags.
    const read = new Map();
    for (const c of t.chunks) for (const g of c.groupsMatching('ref', /(^|;)LA (29|3247)($|;)/)) for (const w of c.group(g).ways) if (!read.has(w.id)) read.set(w.id, c.group(g).ref);
    assert.equal([...read.keys()].filter((id) => id === '12640110').length, 1);
  }
  // A TIGER-only road is a way of its own, under its TIGER name.
  const carbon = all.flatMap((t) => waysIn(t, 'name', /^Carbon Loop$/)).flatMap((g) => g.ways);
  assert.ok(carbon.length >= 1 && carbon.every((w) => Number(w.id) < 0));
});

test('ingest: names.py ties Cabot Rd to LA 3247 as the tiles do, and keeps OSM\'s ties', () => {
  const work = tmp('ingest-names-');
  fs.mkdirSync(path.join(work, 'ingest'));
  fs.copyFileSync(ingest(), path.join(work, 'ingest', 'LA.json.gz'));
  execFileSync('python3', [path.join(DIR, 'names.py'), 'louisiana', path.join(work, 'names')], { input: fs.readFileSync(path.join(FIX, 'osm.opl')), env: { ...process.env, INGEST_DIR: path.join(work, 'ingest') } });
  const idx = JSON.parse(zlib.gunzipSync(fs.readFileSync(path.join(work, 'names', 'LA.json.gz'))));
  assert.ok(idx.names['CABOT RD']['LA 3247']);
  assert.ok(idx.names['WHITEVILLE ROAD']['LA 29']);
  assert.ok(idx.names['WHITEVILLE ROAD']['LA 3247']);
  // Without the ingest, as before.
  const plain = tmp('ingest-names-');
  execFileSync('python3', [path.join(DIR, 'names.py'), 'louisiana', plain], { input: fs.readFileSync(path.join(FIX, 'osm.opl')), env: { ...process.env, INGEST_DIR: '' } });
  const before = JSON.parse(zlib.gunzipSync(fs.readFileSync(path.join(plain, 'LA.json.gz'))));
  assert.equal(before.names['CABOT RD'], undefined);
  assert.deepEqual(Object.keys(before.names['WHITEVILLE ROAD']), ['LA 29']);
});

test('ingest: an entry is inert once the way leaves its box (an OSM merge onto other pavement)', () => {
  const e = { box: [30.7, -92.3, 30.8, -92.2], names: ['Cabot Rd'], refs: ['LA 3247'] };
  assert.deepEqual(extraRows(e, [[-92.25, 30.75]], 'LA 29', 'Whiteville Road'), [{ ref: 'LA 3247', name: 'Cabot Rd' }]);
  assert.deepEqual(extraRows(e, [[-92.25, 30.75], [-92.1, 30.75]], 'LA 29', 'Whiteville Road'), []);
  assert.deepEqual(extraRows({ ...e, refs: [] }, [[-92.25, 30.75]], 'LA 29', 'Whiteville Road'), [{ ref: 'LA 29', name: 'Cabot Rd' }]);
});

test('ingest: publish (KIND=ingest) puts the file then the pointer, keeps other states; the build fetches and checks it', async () => {
  const work = tmp('ingest-pub-'), store = tmp('ingest-store-');
  fs.mkdirSync(path.join(work, 'ingest-out'));
  fs.copyFileSync(ingest(), path.join(work, 'ingest-out', 'LA.json.gz'));
  fs.mkdirSync(path.join(store, 'ingest'), { recursive: true });
  fs.writeFileSync(path.join(store, 'ingest', 'current.json'), JSON.stringify({ states: { TX: { path: 'ingest/2025/TX.json.gz', year: '2025', bytes: 1, sha256: 'x' } } }));
  execFileSync('node', [path.join(DIR, 'publish.mjs')], { env: { ...process.env, KIND: 'ingest', WORK: work, STORE_DIR: store, R2_ACCESS_KEY_ID: '' } });
  const ptr = JSON.parse(fs.readFileSync(path.join(store, 'ingest', 'current.json'), 'utf8'));
  assert.deepEqual(Object.keys(ptr.states).sort(), ['LA', 'TX']);
  assert.equal(ptr.states.LA.path, 'ingest/2025/LA.json.gz');
  assert.deepEqual(fs.readFileSync(path.join(store, ptr.states.LA.path)), fs.readFileSync(path.join(work, 'ingest-out', 'LA.json.gz')));
  const build = tmp('ingest-build-');
  assert.match(await fetchIngest(build, 'louisiana', { storeDir: store }), /^LA: ingest 2025/);
  assert.ok(fs.existsSync(path.join(build, 'ingest', 'LA.json.gz')));
  assert.match(await fetchIngest(build, 'texas', { storeDir: store }).catch((e) => e.message), /does not match/);
  assert.ok(!fs.existsSync(path.join(build, 'ingest', 'TX.json.gz')));
  assert.match(await fetchIngest(build, 'delaware', { storeDir: store }), /no ingest file/);
});

test('ingest: TIGER route names and DOT printed numbers as the map\'s refs', () => {
  const py = `import sys, json; sys.path.insert(0, ${JSON.stringify(DIR)}); from ingest import tiger_refs, map_ref
print(json.dumps([tiger_refs(st, n, t) for st, n, t in [('LA', 'I- 10', 'I'), ('LA', 'Hwy 65', 'U'), ('LA', 'State Rte 7', 'S'), ('NE', 'State Hwy 2', 'S'),
  ('LA', 'Parish Rd 859', 'C'), ('WI', 'County Rd 12', 'C'), ('WI', 'Co Rd HH', 'C'), ('TX', 'Farm to Market Rd 123', 'S'), ('LA', 'Cabot Rd', 'M')]]
  + [map_ref(st, p) for st, p in [('LA', 'LA-3247'), ('TX', 'IH-35'), ('TX', 'SH-21'), ('TX', 'SL-8'), ('NE', 'NE-2'), ('MI', 'M-96'), ('VA', 'US-58 BUS'), ('WV', 'WV-2SPR')]]))`;
  assert.deepEqual(JSON.parse(execFileSync('python3', ['-c', py], { encoding: 'utf8' })), [['I 10'], ['US 65'], ['LA 7'], ['N 2'], ['PR 859'], ['CR 12'], ['CR HH'], ['FM 123'], [],
    'LA 3247', 'I 35', 'TX 21', 'Loop 8', 'N 2', 'M 96', 'US 58 Business', 'WV 2 Spur']);
});
