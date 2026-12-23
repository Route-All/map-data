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
import { extraRows, fetchIngest, clip } from '../ingest.mjs';
import { decodeHead, decodeIndex, decodeChunks, chunksMatching, waysNear } from '../../format/roadTile.mjs';

const DIR = path.join(import.meta.dirname, '..'), FIX = path.join(import.meta.dirname, 'ingest-fixture');
const tmp = (p) => fs.mkdtempSync(path.join(os.tmpdir(), p));
// An ingest file: its header, OSM way entries and new ways (gzip JSON lines).
const readIngest = (file) => {
  const [head, ...rest] = zlib.gunzipSync(fs.readFileSync(file)).toString().trim().split('\n').map((l) => JSON.parse(l));
  return { ...head, ways: rest.filter((e) => e.way != null), new: rest.filter((e) => e.id != null) };
};
// ingest.conflate on made-up lines: \`body\` (Python) sets osm = [(id, tags, coords)], src = [...] and may set barriers = [coords] and nad =
// [NAD addresses] (addr(street, (x, y), ...): one per point; none by default, so no TIGER name passes), with m(x, y) giving [lon, lat] for
// metres east and north of (lon0, lat0).
function conflate(st, [lon0, lat0], body) {
  const py = `import sys, json, math, tempfile; sys.path.insert(0, ${JSON.stringify(DIR)}); import ingest
m = lambda x, y: (${lon0} + x / (111320 * math.cos(math.radians(${lat0}))), ${lat0} + y / 110574)
line = lambda *pts: [m(*p) for p in pts]
barriers, nad = [], []
addr = lambda street, *pts: [(m(*q)[1], m(*q)[0], ingest.addr_key(ingest.name_key(street))) for q in pts]
${body}
lines = [ingest.opl_way(*w) for w in osm] + [ingest.opl_way(900000 + i, {'waterway': 'canal'}, c) for i, c in enumerate(barriers)]
out = []
ingest.conflate('${st}', lines, src, tempfile.mkdtemp(), out.append, None, nad)
print(json.dumps({'ways': [e for e in out if 'way' in e], 'new': [e for e in out if 'id' in e]}))`;
  return JSON.parse(execFileSync('python3', ['-c', py], { encoding: 'utf8' }));
}

// The fixture as the real data has it: the NAD (r24) has no address in this part of Evangeline Parish, so no TIGER name passes
// (NAD_OPTIONAL=LA). ingestSynthetic(): the same with tests/ingest-fixture/nad-synthetic/LA.csv.gz, two INVENTED addresses on Cabot Rd beside
// 12640110, only to test how a name reaches the tiles and the names index.
function ingest(env = { NAD_OPTIONAL: 'LA', NAD_DIR: tmp('no-nad-') }) {
  const out = tmp('ingest-');
  execFileSync('python3', [path.join(DIR, 'ingest.py'), 'LA', path.join(FIX, 'osm.opl'), out, '--tiger', FIX, '--dot', path.join(FIX, 'dot-LA.json')],
    { env: { ...process.env, ...env }, stdio: 'pipe' });
  return path.join(out, 'LA.json.gz');
}
const ingestSynthetic = () => ingest({ NAD_DIR: path.join(FIX, 'nad-synthetic') });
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

test('DOT inventory labels are emitted only on the whole signed way they follow', () => {
  const body = conflate('PA', [-76.77, 40.2], `
import dot
recipe = dot.recipe('PA')
osm = [
  (201, {'highway': 'motorway', 'ref': 'I 283'}, line((0, 0), (1000, 0))),
  (202, {'highway': 'primary', 'ref': 'PA 283'}, line((0, 18), (1000, 18))),
  (203, {'highway': 'motorway', 'ref': 'I 283'}, line((1000, 0), (2000, 0))),
  (204, {'highway': 'motorway_link', 'ref': 'I 283'}, line((0, -12), (1000, -12))),
]
attrs = {'ST_RT_NO': '0283', 'TRAF_RT_NO_PREFIX': 'I', 'TRAF_RT_NO': '283'}
dot.query = lambda *_: {'features': [{
  'attributes': attrs,
  'geometry': {'paths': [line((0, 0), (1150, 0))]},
}]}
src = list(ingest.dot_sources('PA', dot.fetch_all(recipe)))`);
  const matched = body.ways.filter((way) => way.inventory?.length);
  assert.deepEqual(matched.map((way) => [way.way, way.inventory, way.refs]), [[201, [['SR 283', 'I 283']], []]]);

  const dir = tmp('inventory-names-');
  try {
    const receipt = matched[0];
    fs.writeFileSync(path.join(dir, 'PA.json.gz'), zlib.gzipSync('{}\n' + JSON.stringify(receipt) + '\n'));
    const opl = 'w201 Thighway=motorway,ref=I%20%283 Nn1x-76.77y40.2,n2x-76.75823y40.2\n';
    execFileSync('python3', [path.join(DIR, 'names.py'), 'PA', dir], { input: opl, env: { ...process.env, INGEST_DIR: dir } });
    const index = JSON.parse(zlib.gunzipSync(fs.readFileSync(path.join(dir, 'PA.json.gz'))));
    assert.deepEqual(index.inventory, { 'SR 283': { 'I 283': [[201, ...receipt.box]] } });
  } finally {
    fs.rmSync(dir, { recursive: true, force: true });
  }
});

test('KY JC 9003: the I-69 rows of the former Purchase Parkway up to MP 21.285 carry inventory JC 9003; I-69 past Mayfield does not', () => {
  // KYTC orders 113821-113823 (2024-10-31) made JC 9003 MP 0.000-21.285 I 69; KYTC's layer has no JC rows now (dot-recipes/KY.json part 2).
  const body = conflate('KY', [-88.72, 36.70], `
import dot
recipe = dot.recipe('KY')
assert len(recipe['parts']) == 2 and 'inventory' not in recipe['parts'][0] and 'NOT (' in recipe['parts'][0]['where']
osm = [
  (301, {'highway': 'motorway', 'ref': 'I 69', 'oneway': 'yes'}, line((0, 0), (0, 1000))),        # MP 20, redesignated
  (302, {'highway': 'motorway', 'ref': 'I 69', 'oneway': 'yes'}, line((0, 1000), (0, 2000))),     # MP 22, I-69 since 2018
  (303, {'highway': 'motorway', 'ref': 'I 69', 'oneway': 'yes'}, line((0, 600), (0, 1400))),      # across the cut
]
def query(url, p):
    south = 'NOT (' not in p['where']  # part 2: the redesignated stretch
    path = line((0, -100), (0, 1000)) if south else line((0, 1000), (0, 2100))
    return {'features': [{'attributes': {'OBJECTID': 1 if south else 2, 'ROUTE_LBL': 'I-69', 'RT_PREFIX': 'I'}, 'geometry': {'paths': [path]}}]}
dot.query = query
src = list(ingest.dot_sources('KY', dot.fetch_all(recipe)))`);
  const inv = Object.fromEntries(body.ways.map((w) => [w.way, w.inventory ?? []]));
  assert.deepEqual(inv[301], [['JC 9003', 'I 69']]);
  assert.deepEqual(inv[302] ?? [], []);
  assert.deepEqual(inv[303] ?? [], []);
});

test('ingest-refuse.json: TIGER\'s WI 26 is refused on US 151 way 112407000 past the Waupun gore, and only there', () => {
  const run = (id, [lon0, lat0]) => conflate('WI', [lon0, lat0], `
osm = [(${id}, {'highway': 'motorway', 'ref': 'US 151', 'oneway': 'yes'}, line((0, 0), (300, 170), (700, 400)))]
src = [{'src': 'tiger', 'srcId': '55039:1104486135636', 'mtfcc': 'S1200', 'names': [], 'refs': ['WI 26'], 'coords': line((-50, -28), (300, 170), (750, 428))},
       {'src': 'tiger', 'srcId': '55039:1104474837895', 'mtfcc': 'S1200', 'names': [], 'refs': ['US 151'], 'coords': line((-50, -28), (300, 170), (750, 428))}]`);
  const refs = (body, id) => body.ways.find((w) => w.way === id)?.refs ?? [];
  const at = [-88.6947, 43.6534];
  assert.deepEqual(refs(run(112407000, at), 112407000), []);                     // the way itself: refused
  assert.deepEqual(refs(run(112407001, at), 112407001), ['WI 26']);              // any other way keeps the rules' answer
  assert.deepEqual(refs(run(112407000, [-88.60, 43.70]), 112407000), ['WI 26']);  // the id moved off its box: judged by the rules again
});

test('TX 249 at the Tomball Tollway: both carriageways of the tolled main lanes take TX 249 alike (none), as the frontage roads carry it', () => {
  // The live 12-01 ingest (built before the 12-01 rules) numbered 3 of 4 tollway ways (TxDOT's one-direction centreline matched only the
  // southbound ones), so the northbound way 953408865 ended TX 249 in a stub and a 0.62 mi gap at the Grand Parkway (app replay
  // chk-12081939). OSM's own TX 249 is on the Tomball Parkway frontage roads; another way within 300 m carrying it refuses it on every
  // main-lane way, so the next ingest numbers none of them, as the map was when that trip passed.
  const body = conflate('TX', [-95.6068, 30.0403], `
toll = {'highway': 'motorway', 'ref': 'TBT', 'name': 'Tomball Tollway', 'oneway': 'yes', 'toll': 'yes'}
front = {'highway': 'secondary', 'ref': 'TX 249', 'name': 'Tomball Parkway', 'oneway': 'yes'}
osm = [
  (226941017, toll, line((0, -500), (0, 0))), (953408865, toll, line((0, 0), (0, 500))),            # northbound
  (909525556, toll, line((30, 500), (30, 0))), (1029311460, toll, line((30, 0), (30, -500))),       # southbound
  (423433966, front, line((-45, -500), (-45, 500))), (423433965, front, line((75, 500), (75, -500))),
]
src = [{'src': 'tiger', 'srcId': '48201:1', 'mtfcc': 'S1100', 'names': [], 'refs': ['TX 249'], 'coords': line((0, -520), (0, 520))},
       {'src': 'tiger', 'srcId': '48201:2', 'mtfcc': 'S1100', 'names': [], 'refs': ['TX 249'], 'coords': line((30, 520), (30, -520))},
       {'src': 'dot', 'srcId': '535651', 'names': [], 'refs': ['TX 249'], 'coords': line((16, 520), (16, -520))}]`);
  const refs = (id) => body.ways.find((w) => w.way === id)?.refs ?? [];
  assert.deepEqual([226941017, 953408865, 909525556, 1029311460].map(refs), [[], [], [], []]);
});

test('ingest: Cabot Rd and LA 3247 on OSM way 12640110, line to line; a TIGER-only road is a new way; OSM values are never listed', () => {
  const body = readIngest(ingest());
  // LaDOTD's LA 3247 along all of it; TIGER's Cabot Rd needs two NAD addresses on it, and the NAD has none here (round 2).
  const cabot = body.ways.find((e) => e.way === 12640110);
  assert.deepEqual([cabot.names, cabot.refs], [[], ['LA 3247']]);
  // No NAD file and the state not NAD_OPTIONAL: the ingest refuses to run (a publish would ship no TIGER names).
  assert.throws(() => ingest({ NAD_DIR: tmp('no-nad-'), NAD_OPTIONAL: '' }), /no NAD file/);
  // The cross street lies on Cabot Rd and LA 3247 for a few metres only, across them: never tied (a point pass tied I-10 to a cross street).
  assert.equal(body.ways.find((e) => e.way === 990001), undefined);
  // TIGER calls Chemin Whiteville (12638549, LA 29) Whiteville Rd, but OSM's Whiteville Road (12640110) lies within 300 m: never added.
  assert.equal(body.ways.find((e) => e.way === 12638549), undefined);
  // Carbon Loop (TIGER only): two new ways, its name held back like any TIGER name without NAD addresses.
  const carbon = body.new.filter((w) => /^22039:(110164600693|1105598216868)/.test(w.srcId));
  assert.equal(carbon.length, 2);
  for (const w of carbon) {
    assert.ok(w.id < 0 && Number.isSafeInteger(w.id), 'synthetic ids are negative: OSM ids are positive');
    assert.deepEqual([w.class, w.src, w.names, w.refs, w.unverified], ['residential', 'tiger', [], [], 'TIGER only, unnamed']); // no DOT line: not routed
  }
  assert.ok(body.new.some((w) => w.class === 'service' && !w.names.length), 'an unnamed private road (S1740) is kept');
  // Cabot Rd beyond OSM's way: a new way that starts ON the way's last node, so the road graph joins them.
  const beyond = body.new.find((w) => w.srcId.startsWith('22039:110164599835'));
  assert.deepEqual(beyond.geom[0], [-92.24735, 30.74457]);
  assert.equal(new Set(body.new.map((w) => w.id)).size, body.new.length);
});

test('ingest: the tiles find 12640110 by "CABOT RD" and "LA 3247", keep Whiteville Road / LA 29, and return it once', () => {
  const work = tmp('ingest-tiles-');
  fs.mkdirSync(path.join(work, 'ingest'));
  fs.copyFileSync(ingestSynthetic(), path.join(work, 'ingest', 'LA.json.gz')); // invented NAD addresses: Cabot Rd passes, to test the tiles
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
    assert.deepEqual(own.map((g) => [g.ref, g.ways.map((w) => w.id)]).sort(), [['LA 29', ['12640110']], ['LA 3247', ['12640110']]]);
    // Listed four times (its own group, its OSM name_1 "State Route 29", Cabot Rd with its own ref, LA 3247 with its own name), with one
    // geometry...
    const listed = t.chunks.flatMap((c) => Array.from({ length: c.groupCount() }, (_, g) => c.group(g))).flatMap((g) => g.ways.filter((w) => w.id === '12640110'));
    assert.equal(listed.length, 4);
    for (const l of listed) assert.deepEqual(l.coords, listed[0].coords);
    // A reader keeping the first group per way id, reading chunks in order (today's app), meets OSM's own whole way first.
    const first = t.chunks.flatMap((c) => Array.from({ length: c.groupCount() }, (_, g) => c.group(g))).find((g) => g.ways.some((w) => w.id === '12640110'));
    assert.deepEqual([first.ref, first.name], ['LA 29', 'Whiteville Road']);
    // ...and returned once: the nearest-road reader gives one candidate, OSM's name first, every ref and name it carries.
    const near = waysNear(t.chunks, [-92.2335, 30.7307], 40).filter((w) => w.wayId === '12640110');
    assert.equal(near.length, 1);
    assert.equal(near[0].name, 'Whiteville Road');
    assert.deepEqual(near[0].ref.split(';'), ['LA 29', 'LA 3247']);
    assert.equal(near[0].names[0], 'Whiteville Road');
    assert.deepEqual([...near[0].names].sort(), ['Cabot Rd', 'State Route 29', 'Whiteville Road']);
    assert.equal(near[0].tags.highway, 'tertiary');
    // The app's ref reader (mapData readRoadElements): ways by id, the first group's tags.
    const read = new Map();
    for (const c of t.chunks) for (const g of c.groupsMatching('ref', /(^|;)LA (29|3247)($|;)/)) for (const w of c.group(g).ways) if (!read.has(w.id)) read.set(w.id, c.group(g).ref);
    assert.equal([...read.keys()].filter((id) => id === '12640110').length, 1);
  }
  // A TIGER-only road is stored, unverified, and left out of the tiles.
  assert.deepEqual(all.flatMap((t) => waysIn(t, 'name', /^Carbon Loop$/)), []);
});

test('ingest: names.py ties Cabot Rd to LA 3247 as the tiles do, and keeps OSM\'s ties', () => {
  const work = tmp('ingest-names-');
  fs.mkdirSync(path.join(work, 'ingest'));
  fs.copyFileSync(ingestSynthetic(), path.join(work, 'ingest', 'LA.json.gz'));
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
  // One row per added name (with the way's own ref), one for the added refs (with the way's own name).
  assert.deepEqual(extraRows(e, [[-92.25, 30.75]], 'LA 29', 'Whiteville Road'), [{ ref: 'LA 29', name: 'Cabot Rd' }, { ref: 'LA 3247', name: 'Whiteville Road' }]);
  assert.deepEqual(extraRows(e, [[-92.25, 30.75], [-92.1, 30.75]], 'LA 29', 'Whiteville Road'), []);
  assert.deepEqual(extraRows({ ...e, refs: [] }, [[-92.25, 30.75]], 'LA 29', 'Whiteville Road'), [{ ref: 'LA 29', name: 'Cabot Rd' }]);
  // A name along part of the way only: its row spans that part, clipped from the way's own line.
  const line = [[-92.25, 30.75], [-92.25, 30.751], [-92.25, 30.752]]; // ~222 m north
  const at = { 'Cabot Rd': [[111, 222]] }, first = line[0];
  const [row, refs] = extraRows({ ...e, len: 222.4, first, at }, line, 'LA 29', 'Whiteville Road');
  assert.deepEqual([row.span, refs.span], [[111, 222], undefined]); // a name on part of the way, a whole-way number on all of it
  assert.deepEqual(clip(line, row.span), line.slice(1)); // the way's own nodes, never a point OSM lacks
  // A name along two parts: one row per part, never their hull. A partial ref: its own row; the whole-way ref does not widen it.
  const two = extraRows({ ...e, refs: ['LA 3247', 'LA 29 Bus'], len: 222.4, first, at: { 'Cabot Rd': [[0, 60], [160, 222]], 'LA 29 Bus': [[0, 111]] } }, line, 'LA 29', 'Whiteville Road');
  assert.deepEqual(two.map((r) => [r.ref, r.name, r.span]), [['LA 29', 'Cabot Rd', [0, 60]], ['LA 29', 'Cabot Rd', [160, 222]],
    ['LA 3247', 'Whiteville Road', undefined], ['LA 29 Bus', 'Whiteville Road', [0, 111]]]);
  // OSM redrew the way since (now 333 m), or reversed it (another first node): the parts are dropped, the whole-way number stays.
  const longer = [...line, [-92.25, 30.753]];
  assert.deepEqual(extraRows({ ...e, len: 222.4, first, at }, longer, 'LA 29', 'Whiteville Road'), [{ ref: 'LA 3247', name: 'Whiteville Road' }]);
  assert.deepEqual(extraRows({ ...e, len: 222.4, first, at }, [...line].reverse(), 'LA 29', 'Whiteville Road'), [{ ref: 'LA 3247', name: 'Whiteville Road' }]);
  assert.deepEqual(clip(line, [500, 600]), []);
  // A segment counts only when the part covers at least half of it.
  assert.deepEqual(clip(line, [50, 222]), line); // 50-111 m is 61 of the first segment's 111 m: in
  assert.deepEqual(clip(line, [70, 222]), line.slice(1)); // 41 of 111 m: out; the second segment alone
});

test('ingest: publish names files by content, then the pointer; refuses a shrunk state; the build fetches, checks it and fails loudly', async () => {
  const work = tmp('ingest-pub-'), store = tmp('ingest-store-');
  fs.mkdirSync(path.join(work, 'ingest-out'));
  fs.copyFileSync(ingest(), path.join(work, 'ingest-out', 'LA.json.gz'));
  fs.mkdirSync(path.join(store, 'ingest'), { recursive: true });
  const pointer = (states) => fs.writeFileSync(path.join(store, 'ingest', 'current.json'), JSON.stringify({ states }));
  const publish = (env = {}) => execFileSync('node', [path.join(DIR, 'publish.mjs')], { env: { ...process.env, KIND: 'ingest', WORK: work, STORE_DIR: store, R2_ACCESS_KEY_ID: '', ...env }, stdio: 'pipe' });
  // A live LA ten times bigger: this one would be a fall of 90%.
  pointer({ LA: { path: 'ingest/2025/LA-old.json.gz', year: '2025', bytes: 1, sha256: 'x', ways: 20, new: 50 }, TX: { path: 'ingest/2025/TX-0.json.gz', year: '2025', bytes: 1, sha256: 'x', ways: 1, new: 1 } });
  assert.throws(() => publish({ MIN_INGEST_WAYS: '1' }), /more than a fifth fewer[\s\S]*not published \(shrank or empty\): LA/); // that state keeps its live file
  // A file with (almost) no named ways never goes live, first publish included.
  assert.throws(() => publish({ INGEST_SHRINK_OK: '1' }), /under 50: not published/);
  assert.match(fs.readFileSync(path.join(store, 'ingest', 'current.json'), 'utf8'), /LA-old/);
  publish({ INGEST_SHRINK_OK: '1', MIN_INGEST_WAYS: '1' });
  const ptr = JSON.parse(fs.readFileSync(path.join(store, 'ingest', 'current.json'), 'utf8'));
  assert.deepEqual(Object.keys(ptr.states).sort(), ['LA', 'TX']);
  const la = ptr.states.LA;
  assert.equal(la.path, `ingest/2025/LA-${la.sha256.slice(0, 16)}.json.gz`); // by content: never overwritten
  assert.deepEqual([la.ways, la.new], [readIngest(ingest()).ways.length, readIngest(ingest()).new.length]);
  assert.deepEqual(fs.readFileSync(path.join(store, la.path)), fs.readFileSync(path.join(work, 'ingest-out', 'LA.json.gz')));
  const build = tmp('ingest-build-');
  assert.match(await fetchIngest(build, 'louisiana', { storeDir: store }), /^LA: ingest 2025/);
  assert.ok(fs.existsSync(path.join(build, 'ingest', 'LA.json.gz')));
  await assert.rejects(fetchIngest(build, 'texas', { storeDir: store }), /does not match/);
  assert.match(await fetchIngest(build, 'delaware', { storeDir: store }), /lists no file for DE: DE from OSM alone/); // one state never stops all
  await assert.rejects(fetchIngest(tmp('ingest-build-'), 'louisiana', { storeDir: tmp('empty-') }), /current.json is missing/);
  // The CLI fails the build (exit 1) on a missing pointer unless INGEST=off; an unlisted state only warns.
  const cli = (env, dir = store) => execFileSync('node', [path.join(DIR, 'ingest.mjs'), 'fetch', tmp('ingest-cli-'), 'delaware'], { env: { ...process.env, STORE_DIR: dir, ...env }, stdio: 'pipe' }).toString();
  assert.throws(() => cli({}, tmp('empty-')));
  assert.match(cli({ INGEST: 'off' }, tmp('empty-')), /from OSM alone/);
  assert.match(cli({}), /::warning::.*DE from OSM alone/);
});

test('ingest: TIGER route names and DOT printed numbers as the map\'s refs', () => {
  const py = `import sys, json; sys.path.insert(0, ${JSON.stringify(DIR)}); from ingest import tiger_refs, map_ref
print(json.dumps([tiger_refs(st, n, t) for st, n, t in [('LA', 'I- 10', 'I'), ('LA', 'Hwy 65', 'U'), ('LA', 'State Rte 7', 'S'), ('NE', 'State Hwy 2', 'S'),
  ('LA', 'Parish Rd 859', 'C'), ('WI', 'County Rd 12', 'C'), ('WI', 'Co Rd HH', 'C'), ('TX', 'Farm to Market Rd 123', 'S'), ('LA', 'Cabot Rd', 'M'), ('LA', 'Parish Rd 2-25', 'C')]]
  + [map_ref(st, p) for st, p in [('LA', 'LA-3247'), ('TX', 'IH-35'), ('TX', 'SH-21'), ('TX', 'SL-8'), ('NE', 'NE-2'), ('MI', 'M-96'), ('VA', 'US-58 BUS'), ('WV', 'WV-2SPR')]]))`;
  assert.deepEqual(JSON.parse(execFileSync('python3', ['-c', py], { encoding: 'utf8' })), [['I 10'], ['US 65'], ['LA 7'], ['N 2'], ['PR 859'], ['CR 12'], ['CR HH'], ['FM 123'], [], [],
    'LA 3247', 'I 35', 'TX 21', 'Loop 8', 'N 2', 'M 96', 'US 58 Business', 'WV 2 Spur']);
});

test('ingest: an offset copy names its OSM way (not across two names); a subdivision OSM lacks comes in whole and joined; an alley beside a street stays', () => {
  // Made-up lines on an empty stretch, metres from the origin (30 N, 92 W).
  const r = conflate('LA', [-92, 30], `osm = [(1, {'highway': 'residential'}, line((0, 0), (1000, 0))),                        # TIGER runs 45 m off it
       (2, {'highway': 'residential'}, line((0, -2000), (1000, -2000))),                      # TIGER runs 100 m off it
       (5, {'highway': 'residential', 'name': 'Oak Tree Road'}, line((0, -4000), (1000, -4000))),  # another named road 43 m off
       (3, {'highway': 'residential', 'name': 'Main St'}, line((0, 4000), (1000, 4000)))]    # TIGER runs on it; an alley 40 m behind
t = lambda i, name, mtfcc, pts: {'src': 'tiger', 'srcId': i, 'mtfcc': mtfcc, 'names': [name] if name else [], 'refs': [], 'coords': pts}
src = [t('a', 'Offset Rd', 'S1400', line((0, 45), (1000, 45))),
       t('b', 'Far Copy Rd', 'S1400', line((0, -1900), (1000, -1900))),
       t('c', 'Main St', 'S1400', line((0, 4000), (1000, 4000))),
       t('d', '', 'S1730', line((0, 4040), (1000, 4040))),
       t('e', 'Michelle Ln', 'S1400', line((3000, 3000), (3000, 2300))),
       t('f', 'Cross Ln', 'S1400', line((2700, 2300), (3000, 2300), (3300, 2300))),
       t('g', 'Olivier Ave', 'S1400', line((0, -3957), (1000, -3957)))]
nad = addr('Offset Rd', (300, 10), (600, 10)) + addr('Far Copy Rd', (300, -1990), (600, -1990))
`);
  const named = Object.fromEntries(r.ways.map((e) => [e.way, e.names]));
  assert.deepEqual(named[1], ['Offset Rd']); // 45 m off, any name: a copy, its name on OSM's way
  assert.deepEqual(named[2], ['Far Copy Rd']); // 100 m off, beside a way no TIGER line runs along, as long: a copy
  assert.equal(named[3], undefined); // Main St already
  const fresh = Object.fromEntries(r.new.map((w) => [w.srcId, w]));
  assert.deepEqual(Object.keys(fresh).sort(), ['d', 'e', 'f', 'g']); // g: two names, two roads, however close
  assert.equal(named[5], undefined);
  assert.equal(fresh.d.service, 'alley'); // beside a street TIGER also has: its own road
  // Michelle Ln ends on Cross Ln's middle vertex: the two new ways share that node, with no OSM way anywhere near.
  const key = (p) => p.join(',');
  assert.ok(fresh.f.geom.map(key).includes(key(fresh.e.geom.at(-1))));
});

test('ingest: a limited-access route never numbers a local street beside it (KYTC HR 9006 by Car Wash Road)', () => {
const r = conflate('KY', [-82.84, 37.48], `osm = [(1, {'highway': 'motorway'}, line((0, 0), (3000, 0))),                               # the parkway's own lanes, unnumbered on OSM
       (2, {'highway': 'residential', 'name': 'Car Wash Road'}, line((800, 20), (1200, 20))),  # 20 m beside it for 400 m
       (3, {'highway': 'residential', 'name': 'Long Road'}, line((0, -900), (3000, -900))),   # the parkway mapped as a 3 km residential way
       (4, {'highway': 'residential', 'name': 'Abington Road'}, line((0, 500), (2000, 500)))]  # one way, two TIGER names
src = [{'src': 'dot', 'srcId': 'hr', 'names': [], 'refs': ['HR 9006'], 'coords': line((0, 0), (3000, 0))},
       {'src': 'dot', 'srcId': 'hr2', 'names': [], 'refs': ['HR 9006'], 'coords': line((0, -890), (3000, -890))},
       {'src': 'tiger', 'srcId': 't1', 'mtfcc': 'S1400', 'names': ['Abington Rd'], 'refs': [], 'coords': line((0, 500), (1500, 500))},
       {'src': 'tiger', 'srcId': 't2', 'mtfcc': 'S1400', 'names': ['Parish Rd 1108'], 'refs': ['PR 1108'], 'coords': line((1500, 500), (2000, 500))}]
`);
  const by = Object.fromEntries(r.ways.map((e) => [e.way, e]));
  assert.deepEqual(by[1].refs, ['HR 9006']);
  assert.equal(by[2], undefined); // a short local street beside the parkway: never HR 9006
  assert.deepEqual(by[3].refs, ['HR 9006']); // the only way there, long and beside it all the way: the guard lets it through
  // Abington Road, named by OSM, never takes TIGER's other name Parish Rd 1108 without a DOT number agreeing (2026-12-01); the number along a
  // quarter of it is not the way's.
  assert.equal(by[4], undefined);
});

test('ingest: a 6 km two-vertex DOT segment over a motorway numbers it and adds nothing (segments longer than a chunk are cut)', () => {
  const r = conflate('LA', [-92, 31], `osm = [(1, {'highway': 'motorway'}, line(*[(x, 0) for x in range(0, 6001, 200)]))]
src = [{'src': 'dot', 'srcId': 'i49', 'names': [], 'refs': ['I 49'], 'coords': line((0, 3), (6000, 3))}]`);
  assert.deepEqual(r.new, []);
  assert.deepEqual(r.ways.map((e) => [e.way, e.refs]), [[1, ['I 49']]]);
});

test('ingest: each source sample goes to its nearest way only; a parking aisle never takes US 90; a street drawn a block off names nothing', () => {
  const r = conflate('LA', [-92, 31], `osm = [(1, {'highway': 'primary', 'name': 'Old Spanish Trail'}, line((0, 0), (1000, 0))),
       (2, {'highway': 'service', 'service': 'parking_aisle'}, line((300, 15), (700, 15))),             # 15 m beside US 90
       (3, {'highway': 'residential', 'name': 'Oak Street'}, line((0, 300), (600, 300))),
       (4, {'highway': 'residential', 'name': 'Whiteville Road'}, line((0, 600), (600, 600))),          # TIGER calls it Cabot Rd
       (5, {'highway': 'residential', 'name': 'Young Road'}, line((0, 900), (600, 900)))]
t = lambda i, name, pts, refs=[]: {'src': 'tiger', 'srcId': i, 'mtfcc': 'S1400', 'names': [name], 'refs': refs, 'coords': pts}
src = [{'src': 'dot', 'srcId': 'us90', 'names': [], 'refs': ['US 90'], 'coords': line((0, 2), (1000, 2))},
       t('oak', 'Oak St', line((0, 302), (600, 302))),     # TIGER's own Oak St on it
       t('elm', 'Elm St', line((0, 318), (600, 318))),     # Elm St drawn a block off, 18 m beside Oak Street
       t('cabot', 'Cabot Rd', line((0, 603), (600, 603))),
       t('young', 'Young Rd', line((0, 902), (600, 902))),          # TIGER's two names for one road, on the same vertices
       t('pr174', 'Parish Rd 174', line((0, 902), (600, 902)), ['PR 174'])]`);
  const by = Object.fromEntries(r.ways.map((e) => [e.way, e]));
  assert.deepEqual(by[1].refs, ['US 90']);
  assert.equal(by[2], undefined); // the aisle is nearer to nothing: the US 90 samples went to US 90's own way
  assert.equal(by[3], undefined); // TIGER confirms Oak Street there: Elm St is another street drawn off
  // 2026-12-01: OSM names both roads, and no DOT number agrees with TIGER's other name (Cabot Rd, Parish Rd 174); a parish number from TIGER
  // alone (nothing in OSM says 174) needs a second source (round 2).
  assert.equal(by[4], undefined);
  assert.equal(by[5], undefined);
});

test('ingest: a DOT number OSM marks retired on the way (old_ref) never comes back; a way without that old_ref still takes it', () => {
  // TxDOT's Roadways layer still lists US 90 on Beaumont's Park Street (OSM way 21019427, old_ref US 90): TxDOT removed it from the state
  // system and gave it to the city (US0090 designation minute). Put back as a ref, the permit row "IH-10|US-90" left I-10 for downtown streets.
  const r = conflate('TX', [-94.1, 30.08], `osm = [(1, {'highway': 'primary', 'name': 'Park Street', 'old_ref': 'US 90'}, line((0, 0), (1000, 0))),
       (2, {'highway': 'primary', 'name': 'College Street'}, line((0, 600), (1000, 600)))]
src = [{'src': 'dot', 'srcId': 'a', 'names': [], 'refs': ['US 90'], 'coords': line((0, 2), (1000, 2))},
       {'src': 'dot', 'srcId': 'b', 'names': [], 'refs': ['US 90'], 'coords': line((0, 602), (1000, 602))}]`);
  const by = Object.fromEntries(r.ways.map((e) => [e.way, e]));
  assert.equal(by[1], undefined);
  assert.deepEqual(by[2].refs, ['US 90']);
});

test('ingest: a retired number stays out when only an old name says it, and old_ref matches in any spelling (Fable review of #85)', () => {
  // "Old Highway 90" and old_name are the retired route, not the road today; "US Highway 90" and TX's "SH 87" are the same old_ref spelled
  // otherwise. Each way has its own DOT line; none may take the number back.
  const w = (i, tags, y) => `(${i}, ${JSON.stringify(tags).replace(/"/g, "'")}, line((0, ${y}), (1000, ${y})))`;
  const d = (i, ref, y) => `{'src': 'dot', 'srcId': '${i}', 'names': [], 'refs': ['${ref}'], 'coords': line((0, ${y + 2}), (1000, ${y + 2}))}`;
  const r = conflate('TX', [-94.1, 30.08], `osm = [${w(1, { highway: 'primary', name: 'Old Highway 90', old_ref: 'US 90' }, 0)},
       ${w(2, { highway: 'primary', name: 'Old US 90', old_ref: 'US 90' }, 600)},
       ${w(3, { highway: 'primary', name: 'Park Street', old_name: 'US Highway 90', old_ref: 'US 90' }, 1200)},
       ${w(4, { highway: 'primary', name: 'Pearl Street', old_ref: 'US Highway 90' }, 1800)},
       ${w(5, { highway: 'primary', name: 'Wall Street', old_ref: 'SH 87' }, 2400)},
       ${w(6, { highway: 'primary', name: 'Avenue 90', old_ref: 'US 90' }, 3000)},
       ${w(7, { highway: 'primary', name: 'Main Street', old_ref: 'State Highway 88' }, 3600)},
       ${w(8, { highway: 'primary', name: 'Road 89', old_ref: 'SH 89' }, 4200)},
       ${w(9, { highway: 'primary', name: 'Elm Street', old_ref: 'Farm to Market Road 365' }, 4800)},
       ${w(10, { highway: 'primary', name: 'Oak Street', old_ref: 'Ranch Road 12' }, 5400)}]
src = [${d('a', 'US 90', 0)}, ${d('b', 'US 90', 600)}, ${d('c', 'US 90', 1200)}, ${d('d', 'US 90', 1800)}, ${d('e', 'TX 87', 2400)},
       ${d('f', 'US 90', 3000)}, ${d('g', 'TX 88', 3600)}, ${d('h', 'TX 89', 4200)}, ${d('i', 'FM 365', 4800)}, ${d('j', 'RM 12', 5400)}]`);
  const by = Object.fromEntries(r.ways.map((e) => [e.way, e]));
  for (const way of [1, 2, 3, 4, 5, 6, 7, 8, 9, 10]) assert.ok(!(by[way]?.refs ?? []).length, `way ${way}: ${by[way]?.refs}`);
});

test('ingest: managed lanes never take the free road\'s number from a DOT line beside it (US 290 HOV at Cypress, I-35E Express as US 77, I 95 EXPR as FL 9)', () => {
  // TxDOT's US 290 and US 77 lines run within metres of the managed lanes; joined onto them, a permit printing US 290 could be drawn in
  // the HOV lane. Free lanes still take the number; a source that is itself the managed lanes may still name them.
  const r = conflate('TX', [-95.636, 29.926], `osm = [(1, {'highway': 'motorway', 'oneway': 'yes'}, line((0, 0), (2000, 0))),
       (2, {'highway': 'motorway', 'ref': 'US 290 HOV', 'toll': 'yes'}, line((0, 8), (2000, 8))),
       (3, {'highway': 'motorway', 'ref': 'I 35E Express', 'name': 'I 35E Express'}, line((0, 400), (2000, 400))),
       (4, {'highway': 'motorway', 'name': 'TX 183 TEXpress'}, line((0, 800), (2000, 800))),
       (5, {'highway': 'motorway', 'name': 'North Central Expressway'}, line((0, 1200), (2000, 1200))),
       (6, {'highway': 'motorway', 'ref': 'I 95 EXPR'}, line((0, 1600), (2000, 1600)))]
src = [{'src': 'dot', 'srcId': 'us290', 'names': [], 'refs': ['US 290'], 'coords': line((0, 4), (2000, 4))},
       {'src': 'dot', 'srcId': 'us77', 'names': [], 'refs': ['US 77'], 'coords': line((0, 402), (2000, 402))},
       {'src': 'dot', 'srcId': 'tx183', 'names': [], 'refs': ['TX 183'], 'coords': line((0, 802), (2000, 802))},
       {'src': 'dot', 'srcId': 'us75', 'names': [], 'refs': ['US 75'], 'coords': line((0, 1202), (2000, 1202))},
       {'src': 'dot', 'srcId': 'fl9', 'names': [], 'refs': ['FL 9'], 'coords': line((0, 1602), (2000, 1602))}]`);
  const refs = (id) => r.ways.find((w) => w.way === id)?.refs ?? [];
  assert.deepEqual(refs(1), ['US 290']);
  assert.deepEqual([2, 3, 4].map(refs), [[], [], []]);
  assert.deepEqual(refs(6), [], 'I 95 EXPR (Fort Lauderdale): OSM\'s short form is managed lanes too');
  assert.deepEqual(refs(5), ['US 75'], 'an Expressway is a free road, not managed lanes');
});

test('ingest: a ramp along a numbered DOT line never takes the number (MoPac to US 183 South, way 148902256)', () => {
  const r = conflate('TX', [-97.73, 30.38], `osm = [(1, {'highway': 'motorway'}, line((0, 0), (2000, 0))),
       (2, {'highway': 'motorway_link'}, line((200, 400), (1200, 400))),  # the ramp's own line, which TxDOT also draws as US 183
       (3, {'highway': 'motorway_link', 'name': 'Exit 183'}, line((200, 800), (1200, 800)))]  # a name with the number is not the route
src = [{'src': 'dot', 'srcId': 'us183', 'names': [], 'refs': ['US 183'], 'coords': line((0, 2), (2000, 2))},
       {'src': 'dot', 'srcId': 'us183r', 'names': [], 'refs': ['US 183'], 'coords': line((200, 402), (1200, 402))},
       {'src': 'dot', 'srcId': 'us183x', 'names': [], 'refs': ['US 183'], 'coords': line((200, 802), (1200, 802))}]`);
  const by = Object.fromEntries(r.ways.map((e) => [e.way, e]));
  assert.deepEqual(by[1].refs, ['US 183']);
  assert.equal(by[2], undefined);
  assert.ok(!(by[3]?.refs ?? []).length, `exit ramp: ${by[3]?.refs}`);
});

test('ingest: an Interstate line drawn off for half a frontage road never numbers it (tertiary: guarded, needs 80%)', () => {
  const r = conflate('TX', [-97.7, 30.3], `osm = [(1, {'highway': 'motorway'}, line((0, 0), (2000, 0))),
       (2, {'highway': 'tertiary', 'name': 'North Frontage Road'}, line((0, 40), (2000, 40)))]
src = [{'src': 'dot', 'srcId': 'ih35', 'names': [], 'refs': ['I 35'], 'coords': line((0, 30), (1000, 30), (1050, 0), (2000, 0))}]  # 30 m off for half`);
  const by = Object.fromEntries(r.ways.map((e) => [e.way, e]));
  assert.equal(by[2], undefined);
});

test('ingest: a new way joins OSM within 25 m, never across a canal, onto a bridge or onto a freeway', () => {
  const r = conflate('LA', [-92, 31], `osm = [(1, {'highway': 'residential', 'name': 'Bank Street'}, line((0, 0), (0, 1000))),
       (2, {'highway': 'residential', 'name': 'Levee Road'}, line((2000, 0), (2000, 1000))),
       (3, {'highway': 'residential', 'name': 'High Bridge', 'bridge': 'yes', 'layer': '1'}, line((4000, 0), (4000, 1000))),
       (4, {'highway': 'motorway'}, line((6000, 0), (6000, 1000)))]
barriers = [line((10, -100), (10, 1100))]   # a canal between Bank Street and the end of Canal Ln
t = lambda i, name, pts: {'src': 'tiger', 'srcId': i, 'mtfcc': 'S1400', 'names': [name], 'refs': [], 'coords': pts}
src = [t('canal', 'Canal Ln', line((20, 500), (800, 500))),        # ends 20 m from Bank Street, across the canal
       t('levee', 'Levee Ln', line((2020, 500), (2800, 500))),     # ends 20 m from Levee Road
       t('bridge', 'Under Ln', line((4020, 500), (4800, 500))),    # ends 20 m from a bridge
       t('fwy', 'Fwy Ln', line((6020, 500), (6800, 500)))]         # ends 20 m from a motorway`);
  const ends = Object.fromEntries(r.new.map((w) => [w.srcId, w.geom.length]));
  const levee = r.new.find((w) => w.srcId === 'levee');
  assert.ok(Math.abs(levee.geom[0][0] - -92 - 2000 / (111320 * Math.cos(31 * Math.PI / 180))) < 1e-5, 'joined onto Levee Road');
  for (const id of ['canal', 'bridge', 'fwy']) assert.equal(ends[id], 2, `${id}: left unjoined`);
});

test('ingest: the build drops a new way OSM has mapped since the ingest ran', async () => {
  const work = tmp('ingest-recheck-');
  fs.mkdirSync(path.join(work, 'ingest'));
  const coords = [[-92.2, 30.5], [-92.19, 30.5]];
  const head = JSON.stringify({ state: 'LA', year: '2025', format: 'ingest-jsonl-1', sources: {} });
  const fresh = (id, c) => JSON.stringify({ id, geom: c, names: ['New St'], refs: [], class: 'residential', src: 'tiger', srcId: String(id) });
  fs.writeFileSync(path.join(work, 'ingest', 'LA.json.gz'), zlib.gzipSync([head, fresh(-1, coords), fresh(-2, [[-92.2, 30.6], [-92.19, 30.6]])].join('\n') + '\n'));
  const osm = JSON.stringify({ type: 'Feature', properties: { '@id': 77, highway: 'residential', name: 'New Street' }, geometry: { type: 'LineString', coordinates: [[-92.2, 30.50005], [-92.19, 30.50005]] } });
  const out = execFileSync('node', [path.join(DIR, 'tile.mjs'), 'add', work, 'louisiana'], { input: osm }).toString();
  // New ways are held back for now (tile.mjs ROUTE_NEW_WAYS): neither reaches the tiles.
  assert.match(out, /0 new ways \(2 held back, 0 OSM has mapped since, 0 unverified left out\)/);
});

test('ingest: the 22 name additions checked on Google (rounds 4-5): spills at junctions and onto parallel ways drop, the rest stay', () => {
  // tests/ingest-fixture/la-reviewed: today's OSM, TIGER/Line 2025 and LaDOTD lines within ~400 m of each way, trimmed from the full sets.
  const F = path.join(FIX, 'la-reviewed'), out = tmp('ingest-reviewed-');
  execFileSync('python3', [path.join(DIR, 'ingest.py'), 'LA', path.join(F, 'osm.opl'), out, '--tiger', F, '--dot', path.join(F, 'dot-LA.json')],
    { stdio: 'pipe', env: { ...process.env, NAD_DIR: path.join(F, 'nad') } }); // la-reviewed/nad: the real NAD (r24) around these ways
  const by = Object.fromEntries(readIngest(path.join(out, 'LA.json.gz')).ways.map((e) => [e.way, e]));
  const has = (way, name) => (by[way]?.names ?? []).includes(name);
  // OSM's own name spelled another way (Saint Patrick Bridge, South Chatham Spur) needs two NAD addresses on it nearest the way too
  // (2026-12-01, round 2): a bridge and a rural spur have none.
  for (const [way, name] of [[12665214, 'St Patrick Brg'], [350988863, 'S Chatham Spr']]) assert.ok(!has(way, name), `${way}: no ${name}`);
  // 2026-12-01: another name than OSM's own (Rustic Greenery Circle, Lake Road) needs a DOT number along the way to agree; none does here.
  assert.ok(!has(13517129, 'Rustic Cir') && !has(12618868, 'Lakeroad Dr'));
  // Round 5: a designation is no street name ("State Rte 733", "US Hwy 171", "Parish Rd 576"): its number is a ref when OSM lacks it.
  for (const [way, name] of [[1084142748, 'State Rte 733'], [772494195, 'US Hwy 171'], [12697380, 'Parish Rd 576'], [12672306, 'State Rte 93']])
    assert.ok(!has(way, name), `${way} gets no name ${name}`);
  assert.deepEqual(by[12672306].refs, ['LA 93']); // Ridge Road: TIGER's State Rte 93, a number OSM lacked
  assert.deepEqual(by[350988863].refs, ['PR 112']); // South Chatham Spur: TIGER's Parish Rd 112 on the same vertices, OSM's name_1 Parish Road 112
  // TIGER's J Robertson Rd runs on up a 58 m driveway that leaves OSM's J Robertson Road: a spill past the junction.
  assert.ok(!has(1563960116, 'J Robertson Rd'));
  // Triple M Dr and W 60th St both drawn 25-60 m off one unnamed way in a field: two copies, two names, neither.
  assert.ok(!has(12664609, 'Triple M Dr') && !has(12664609, 'W 60th St'));
  // Gitz Drive already carries Gitz Road in name_1, which the tiles index: nothing to add.
  assert.ok(!has(13503945, 'Gitz Rd'));
  // OSM's Brady Road, 69 m off, already carries Parish Road 111 (name_1): not Janet Lynn Court's (round 5).
  assert.ok(!has(13499456, 'Parish Rd 111'));
  // Laroux Rd runs within 25 m of only 24 m of this 75 m way, within 40 m of 41 m of it (a copy, round 5): 2026-12-01, a name on an unnamed
  // way needs its line along 80% of it.
  assert.ok(!has(13432153, 'Laroux Rd'));
  // OSM's own Orange Grove Road meets Autumn Ridge Drive at its bend, mid-way, not end to end: never added to Autumn Ridge (round 5).
  assert.ok(!has(12667590, 'Orange Grove Rd'));
  // Google puts Turn Row on the road ~200 m east and Easy St elsewhere. Turn Row's line runs along 400 m of this 1.65 km way: under 80%,
  // dropped (2026-12-01). Easy St's lies on its way (4 m) for all of it, but no NAD address on Easy St is nearest it: dropped (round 2).
  assert.ok(!has(13491024, 'Turn Row') && !has(320612441, 'Easy St'));

});

test('ingest: every new way is stored in the ingest file and held out of the tiles for now, a DOT-backed one too', async () => {
  const work = tmp('ingest-unverified-');
  fs.mkdirSync(path.join(work, 'ingest'));
  const head = JSON.stringify({ state: 'LA', year: '2025', format: 'ingest-jsonl-1', sources: {} });
  const way = (id, names, refs, src, extra = {}) => JSON.stringify({ id, geom: [[-92.2, 30.5 + id / 1000], [-92.19, 30.5 + id / 1000]], names, refs, class: 'residential', src, srcId: String(id), ...extra });
  fs.writeFileSync(path.join(work, 'ingest', 'LA.json.gz'), zlib.gzipSync([head, way(-1, [], [], 'tiger', { unverified: true, srcs: ['tiger'] }),
    way(-2, ['Named Ln'], [], 'tiger'), way(-3, [], ['LA 99'], 'dot')].join('\n') + '\n'));
  const osm = JSON.stringify({ type: 'Feature', properties: { '@id': 77, highway: 'residential', name: 'Far Away Rd' }, geometry: { type: 'LineString', coordinates: [[-91, 31], [-90.99, 31]] } });
  const out = execFileSync('node', [path.join(DIR, 'tile.mjs'), 'add', work, 'louisiana'], { input: osm }).toString();
  // Owner, 2026-11-30: no new way reaches the tiles for now, the DOT-backed one (-3) included; the OSM way does.
  assert.match(out, /0 new ways \(3 held back, 0 OSM has mapped since, 0 unverified left out\)/);
  const rows = fs.readdirSync(path.join(work, 'raw2')).flatMap((k) => fs.readFileSync(path.join(work, 'raw2', k), 'utf8').split('\n')).filter(Boolean);
  const ids = new Set(rows.map((l) => l.split('\t')[0]));
  assert.ok(!ids.has('-1') && !ids.has('-2') && !ids.has('-3') && ids.has('77'));
  // ingest.py marks every TIGER-only new way, with its reason; one with a DOT line along it is routed.
  const fresh = readIngest(ingest()).new;
  assert.ok(fresh.some((w) => w.unverified === 'TIGER only, unnamed' && !w.names.length));
  assert.ok(fresh.filter((w) => w.src === 'tiger').every((w) => w.unverified));
});

test('ingest (Fable final): no new way reaches the names index, as none reaches the tiles', () => {
  const work = tmp('ingest-names-new-');
  fs.mkdirSync(path.join(work, 'ingest'));
  const head = JSON.stringify({ state: 'LA', year: '2025', format: 'ingest-jsonl-2', sources: {} });
  const fresh = JSON.stringify({ id: -5, geom: [[-92.2, 30.5], [-92.19, 30.5]], names: ['Phantom Rd'], refs: ['LA 999'], class: 'secondary', src: 'dot', srcId: '1', srcs: ['dot'] });
  fs.writeFileSync(path.join(work, 'ingest', 'LA.json.gz'), zlib.gzipSync(`${head}\n${fresh}\n`));
  execFileSync('python3', [path.join(DIR, 'names.py'), 'louisiana', path.join(work, 'names')], { input: fs.readFileSync(path.join(FIX, 'osm.opl')), env: { ...process.env, INGEST_DIR: path.join(work, 'ingest') } });
  const idx = JSON.parse(zlib.gunzipSync(fs.readFileSync(path.join(work, 'names', 'LA.json.gz'))));
  assert.equal(idx.names['PHANTOM RD'], undefined);
  assert.equal(idx.aliases['LA 999'], undefined);
});

test('ingest (Fable final): another way carrying the name 290 m east counts at any latitude; a number is never its "other carriageway"\'s', () => {
  // At 60 N a CARRIER_DEG cell is 150 m wide east-west: the 3x3 cells reached only 150-300 m.
  const far = conflate('AK', [-150, 60], `osm = [(1, {'highway': 'residential'}, line((0, 0), (0, 600))),
       (2, {'highway': 'residential', 'name': 'Moose Rd'}, line((290, 0), (290, 600)))]
src = [{'src': 'tiger', 'srcId': 'a', 'mtfcc': 'S1400', 'names': ['Moose Rd'], 'refs': [], 'coords': line((0, 0), (0, 600))}]`);
  assert.equal(far.ways.find((e) => e.way === 1), undefined);
  // A frontage road 40 m beside US 90's main lanes: US 90's line along it numbers nothing (the main lanes carry US 90).
  const front = conflate('LA', [-92, 30], `osm = [(1, {'highway': 'primary', 'ref': 'US 90'}, line((0, 0), (2000, 0))),
       (2, {'highway': 'tertiary', 'name': 'Frontage Rd'}, line((0, 40), (2000, 40)))]
src = [{'src': 'dot', 'srcId': 'us90', 'names': [], 'refs': ['US 90'], 'coords': line((0, 38), (2000, 38))}]`);
  assert.equal(front.ways.find((e) => e.way === 2), undefined);
  // A dual carriageway, both one-way, same class: the unnamed one takes the name its twin carries (a name, not a number).
  const dual = conflate('LA', [-92, 30], `osm = [(1, {'highway': 'primary', 'oneway': 'yes', 'name': 'Main St'}, line((0, 0), (2000, 0))),
       (2, {'highway': 'primary', 'oneway': 'yes'}, line((2000, 30), (0, 30)))]
src = [{'src': 'tiger', 'srcId': 'm', 'mtfcc': 'S1200', 'names': ['Main St'], 'refs': [], 'coords': line((0, 30), (2000, 30))}]
nad = addr('Main St', (500, 40), (1500, 40))`);
  assert.deepEqual(dual.ways.find((e) => e.way === 2)?.names, ['Main St']);
});

test('ingest (Fable final): a driveway leaving a road\'s end at an acute angle does not continue it; a name along two parts gets two spans', () => {
  // Elm Road ends where a driveway turns back from it at 160 degrees (20 degrees off the line, undirected): TIGER's Elm Rd along the driveway is Elm Road spilling over.
  const back = conflate('LA', [-92, 30], `osm = [(1, {'highway': 'residential', 'name': 'Elm Road'}, line((0, 0), (500, 0))),
       (2, {'highway': 'service'}, line((500, 0), (500 - 470, 171)))]
src = [{'src': 'tiger', 'srcId': 'e', 'mtfcc': 'S1400', 'names': ['Elm Rd'], 'refs': [], 'coords': line((500, 0), (500 - 470, 171))}]`);
  assert.equal(back.ways.find((e) => e.way === 2), undefined);
  // N Oak Ln (OSM's own Oak Lane, spelled another way) along 0-400 m and 1200-1600 m of a 2 km way: two spans, not one 0-1600 m hull.
  const two = conflate('LA', [-92, 30], `osm = [(1, {'highway': 'residential', 'name': 'Oak Lane'}, line((0, 0), (2000, 0)))]
src = [{'src': 'tiger', 'srcId': 'a', 'mtfcc': 'S1400', 'names': ['N Oak Ln'], 'refs': [], 'coords': line((0, 2), (400, 2))},
       {'src': 'tiger', 'srcId': 'b', 'mtfcc': 'S1400', 'names': ['N Oak Ln'], 'refs': [], 'coords': line((1200, 2), (1600, 2))}]
nad = addr('Oak Ln', (200, 10), (1400, 10))`);
  const spans = two.ways.find((e) => e.way === 1).at['N Oak Ln'];
  assert.equal(spans.length, 2);
  assert.ok(spans[0][1] < 500 && spans[1][0] > 1100);
});

test('ingest (Fable final): from_run publishes only a finished, successful run of this commit with a file for every state', async () => {
  const { unpublishable } = await import('../runcheck.mjs');
  const run = { id: 7, head_sha: 'abc', status: 'completed', conclusion: 'success' };
  assert.equal(unpublishable(run, ['ingest-LA', 'ingest-TX', 'pbf-LA'], 'abc', ['LA', 'TX']), '');
  assert.match(unpublishable(run, ['ingest-LA'], 'abd', ['LA']), /built from abc/);
  assert.match(unpublishable({ ...run, conclusion: 'cancelled' }, ['ingest-LA'], 'abc', ['LA']), /not completed\/success/);
  assert.match(unpublishable(run, ['ingest-LA', 'pbf-TX'], 'abc', ['LA', 'TX']), /no ingest file for TX/);
});

// tests/ingest-fixture/verdicts: the 76 additions checked on Google (2026-12-01; 19 wrong, 16 unclear), with the OSM ways around each (OSM API
// map calls, 450 m around the way), the TIGER/Line 2025 records, DOT lines and NAD (r24) addresses within that box. Per state: { osm: [OPL],
// tiger: [records], dot, nad: [[lat, lon, street]] }. FL and GA's NAD has no address near their cases: no TIGER name there.
function verdictRun(F = path.join(FIX, 'verdicts')) {
  const py = `import sys, json, gzip, tempfile; sys.path.insert(0, ${JSON.stringify(DIR)}); import ingest
cases = json.load(open(${JSON.stringify(path.join(F, 'verdicts.json'))}))
got, why = {}, {}
for st in sorted({c['state'] for c in cases}):
    d = json.load(gzip.open(${JSON.stringify(F)} + f'/{st}.json.gz', 'rt'))
    by = {}
    for r in d['tiger']:
        by.setdefault(r['county'], []).append(r)
    src = [s for county, rs in by.items() for s in ingest.tiger_lines(st, county, rs)] + list(ingest.dot_sources(st, d['dot']))
    out, reasons = [], {}
    ingest.conflate(st, d['osm'], src, tempfile.mkdtemp(), out.append, None, d['nad'], reasons)
    for e in out:
        if 'way' in e:
            got[f"{st} {e['way']}"] = e['names'] + e['refs']
    for (way, v), r in reasons.items():
        why.setdefault(f"{st} {way}", {})[v] = r
print(json.dumps({'cases': cases, 'got': got, 'why': why}))`;
  return JSON.parse(execFileSync('python3', ['-c', py], { encoding: 'utf8', stdio: ['ignore', 'pipe', 'ignore'], maxBuffer: 1 << 26 }));
}

test('ingest (2026-12-01): the 76 additions checked on Google: the wrong ones go, the correct ones stay unless a precision rule names them', () => {
  const { cases, got, why } = verdictRun();
  const adds = (c) => got[`${c.state} ${c.way}`] ?? [];
  // Every correct addition, kept or dropped, with the rule (precision first: a dropped correct one is the price of the wrong ones).
  // Dropped ones: the rule number (ingest.py new_why) that refused the value, and why.
  const correct = {
    'AK 178824682': 'keep', 'CT 17228842': 'keep', 'AL 7346161': 'keep', 'AL 7587989': 'keep', 'AL 159379610': 'keep', 'AL 1369118563': 'keep',
    'DC 130889731': 'keep', 'DC 1176510909': 'keep', 'AR 12776120': 'keep', 'AR 12854471': 'keep', 'AR 12926563': 'keep', 'AR 12810291': 'keep',
    'AR 621369803': 'keep', 'AR 12906279': 'keep', 'DE 189086976': 'keep', 'DE 17210868': 'keep', 'DE 742464975': 'keep', 'CO 702314059': 'keep',
    'FL 533895261': 'keep',
    'AK 213656824': ['7', 'no NAD address near'], 'AK 8987038': ['7', 'one NAD address on S Bluebell Ln'], 'AK 1339431253': ['7', 'none on Hazy Ln'],
    'AK 303901781': ['3', '1 letter off OSM\'s Hilcrest Drive'], 'AK 298449717': ['4', 'not OSM\'s North Lucus Road, no DOT number'],
    'CT 17179637': ['7', 'one NAD address on Riverwalk Dr'], 'CT 917128671': ['3', '1 letter off OSM\'s Mayfaire Lane'],
    'CT 1585258218': ['7', 'an airport connector has no address'], 'AL 6265649': ['6', 'CR 561 from TIGER alone'],
    'AL 8853666': ['5c', 'Spring Creek runs along under 80% of the way'], 'AL 7732440': ['7', 'the NAD says Whitetail Dr, not Rd'],
    'DC 1489997933': ['7', 'a parkway'], 'DC 1580187418': ['7', 'none on 39th St NE'],
    'DC 130889693': ['4', 'not OSM\'s Martin Luther King Junior Avenue by spelling, no DOT number'], 'DC 589905413': ['7', 'a roundabout'],
    'AR 12892671': ['5a', 'a service driveway'], 'DE 1342099243': ['7', 'a freeway'], 'CO 16965619': ['7', 'none on 45th Ave'],
    'CO 17143170': ['7', 'none on 41 L Rd'], 'CO 132364785': ['7', 'a ramp'], 'FL 47281723': ['7', 'FL\'s NAD has none here'],
    'FL 11004652': ['3', '1 letter off OSM\'s Northwest Canyon Road'],
  };
  assert.equal(cases.filter((c) => c.verdict === 'CORRECT').length, Object.keys(correct).length);
  // AL 4 on 36th St S and the 24th St N viaduct: Google called them wrong, but they are KEPT on purpose. OSM itself tags both ways ref=US 78
  // (AL 4 is ALDOT's number for US 78), and ALDOT's AL-4 line runs along all of each (36th St S is eastbound US 78 between the 4th Ave S /
  // 3rd Ave S one-way pair): the DOT and OSM support them, no spill.
  const evidence = new Set(['AL 48689134', 'AL 7767923']);
  for (const c of cases) {
    const id = `${c.state} ${c.way}`;
    if (c.verdict === 'WRONG' && !evidence.has(id)) for (const v of c.adds) assert.ok(!adds(c).includes(v), `${id}: ${v} (${c.google}) is dropped`);
    if (c.verdict !== 'CORRECT') continue;
    if (correct[id] === 'keep') for (const v of c.adds) assert.ok(adds(c).includes(v), `${id}: ${v} (${c.google}) stays`);
    else {
      const [rule, because] = correct[id], lost = c.adds.filter((v) => !adds(c).includes(v));
      assert.ok(lost.length, `${id}: dropped (${because})`);
      for (const v of lost) assert.ok(String(why[id]?.[v]).startsWith(`${rule} `), `${id}: ${v} dropped by rule ${rule} (${because}), got: ${why[id]?.[v]}`);
    }
  }
  assert.deepEqual(adds({ state: 'AL', way: 48689134 }), ['AL 4']);
  assert.deepEqual(adds({ state: 'AL', way: 7767923 }), ['AL 4']);
});

test('ingest (2026-12-01, round 2): county numbers Google put on the neighbouring road go; CDOT\'s own CO 7 on Canyon Blvd stays', () => {
  // tests/ingest-fixture/recheck: the round-1 re-check's two wrong additions and CO 7, with OSM, TIGER, DOT and NAD around them.
  const { cases, got } = verdictRun(path.join(FIX, 'recheck'));
  const adds = (st, way) => got[`${st} ${way}`] ?? [];
  // TIGER's "Parish Rd 217 C" was read as PR 217 (the road beside it); OSM's own name says 217 C.
  assert.ok(!adds('LA', 12604906).includes('PR 217'));
  // OSM and TIGER both say County Road 896, but TIGER's Lee Road 897 runs 5 m off it and Google labels the road 897: one off, ambiguous.
  assert.ok(!adds('AL', 7788960).includes('CR 896'));
  // Google shows only CO 119 on Canyon Blvd, but CDOT's own route layer runs SH 7 (route 007B, "CANYON BLVD") and TIGER's State Hwy 7 along it.
  assert.deepEqual(adds('CO', 327087734), ['CO 7']);
  assert.equal(cases.length, 3);
});

test('ingest (2026-12-01): no number from a fraction; a number never contradicts OSM\'s own; TIGER\'s variants of an OSM name', () => {
  const py = `import sys, json; sys.path.insert(0, ${JSON.stringify(DIR)}); from ingest import tiger_refs, ref_conflict, ref_key, near_miss, same_name, name_key
k = lambda r: [ref_key(x) for x in r]
print(json.dumps([
  [tiger_refs('CO', n, 'C') for n in ['County Road 43 1/10', 'Co Rd 43.12', 'Co Rd 6 1/2', 'Co Rd 43', 'Parish Rd 217 C', 'Co Rd 12 N']],
  [ref_conflict(ref_key(a), k(own)) for a, own in [('US 62', ['US 62B']), ('US 412', ['US 62B']), ('CR 12', ['CR 43 1/10']), ('US 62B', ['US 62']),
    ('US 71 Business', ['US 71B']), ('DE 1', ['DE 1 Toll']), ('AL 4', ['US 78']), ('LA 3247', ['LA 29']), ('US 412', ['US 62']), ('FL 816', ['SR 816']), ('US 412', ['US 71', 'US 71B'])]],
  [near_miss(name_key(a), name_key(b)) for a, b in [('Oak St', 'Oak Drive Southeast'), ('Gold Eagle Rd', 'Gold Eagle Drive'), ('Concord Dr', 'Concord Road Southeast'),
    ('Welness St', 'Wellness Street'), ('Clare St', 'Clark Street'), ('39th St NE', '38th Street Northeast'), ('Elm St', 'Oak Street'), ('Bragaw St', 'South Bragaw Street')]],
  [same_name(name_key(a), name_key(b)) for a, b in [('Bragaw St', 'South Bragaw Street'), ('White Tail Rd', 'Whitetail Road'), ('Third St', '3rd Street'),
    ('Meridian Bl', 'Meridian Boulevard'), ('Woodsedge', 'Woodsedge Road'), ('Riverwalk Dr', 'River Walk Drive'), ('Polk Road 418', 'Polk County Road 418'),
    ('Oak St', 'Oak Drive'), ('Good Hope Rd SE', 'Marion Barry Avenue Southeast')]]]))`;
  const [refs, conflicts, misses, same] = JSON.parse(execFileSync('python3', ['-c', py], { encoding: 'utf8' }));
  assert.deepEqual(refs, [[], [], [], ['CR 43'], [], []]); // a lone letter after the number, E/N/S/W too, is its own (217 E is not 217)
  assert.deepEqual(conflicts, [true, true, true, true, false, false, false, false, false, false, false]); // the last: OSM has plain US 71 too
  assert.deepEqual(misses, [true, true, true, true, true, false, false, false]);
  assert.deepEqual(same, [true, true, true, true, true, true, true, false, false]);
});

test('ingest (2026-12-01): a name on an unnamed way needs a road line along 80% of it, a street name, a class of residential or above', () => {
  const r = conflate('LA', [-92, 30], `osm = [(1, {'highway': 'residential'}, line((0, 0), (500, 0))),
       (2, {'highway': 'service'}, line((0, 300), (500, 300))),
       (3, {'highway': 'residential'}, line((0, 600), (500, 600))),
       (4, {'highway': 'track'}, line((0, 900), (500, 900))),
       (5, {'highway': 'residential'}, line((0, 1200), (1000, 1200))),
       (6, {'highway': 'residential'}, line((0, 1500), (500, 1500))),
       (10, {'highway': 'primary', 'oneway': 'yes', 'name': 'Dual Hwy'}, line((0, 2000), (2000, 2000))),
       (11, {'highway': 'primary', 'oneway': 'yes', 'name': 'Dual Hwy'}, line((2000, 2030), (0, 2030))),
       (12, {'highway': 'tertiary'}, line((1000, 2000), (1000, 2030)))]   # a 30 m median crossing
t = lambda i, name, mtfcc, pts: {'src': 'tiger', 'srcId': i, 'mtfcc': mtfcc, 'names': [name], 'refs': [], 'coords': pts}
src = [t('a', 'Hazy Ln', 'S1400', line((0, 1), (500, 1))),
       t('b', 'Banton St', 'S1400', line((0, 301), (500, 301))),
       t('c', 'Dtc', 'S1400', line((0, 601), (500, 601))),
       t('d', 'Arnold Gulch Rd', 'S1400', line((0, 901), (500, 901))),
       t('e', 'Half Way Rd', 'S1400', line((0, 1201), (600, 1201))),
       t('f', 'Lot Rd', 'S1780', line((0, 1501), (500, 1501))),
       t('g', 'Lazy Lagoon Rd', 'S1400', line((1000, 1980), (1000, 2050)))]
nad = (addr('Hazy Ln', (100, 10), (300, 10)) + addr('Banton St', (100, 310), (300, 310)) + addr('Dtc', (100, 610), (300, 610))
       + addr('Arnold Gulch Rd', (100, 910), (300, 910)) + addr('Half Way Rd', (100, 1210), (300, 1210)) + addr('Lot Rd', (100, 1510), (300, 1510))
       + addr('Lazy Lagoon Rd', (1005, 2015), (995, 2015)))`);
  const by = Object.fromEntries(r.ways.map((e) => [e.way, e.names]));
  assert.deepEqual(by[1], ['Hazy Ln']);
  for (const w of [2, 3, 4, 5, 6, 12]) assert.equal(by[w], undefined, `way ${w}`); // service, no street word, track, 60% along, parking-lot line, median crossing
});

test('ingest (round 2): a TIGER name needs two distinct NAD addresses on that very street nearest the way; Cabot Rd as a synthetic case', () => {
  // Made-up lines and made-up addresses. Five unnamed residential streets, each with TIGER's name along all of it.
  const r = conflate('LA', [-92, 30], `osm = [(1, {'highway': 'residential'}, line((0, 0), (500, 0))),
       (2, {'highway': 'residential'}, line((0, 400), (500, 400))),
       (3, {'highway': 'residential'}, line((0, 800), (500, 800))),
       (4, {'highway': 'residential'}, line((0, 1200), (500, 1200))),
       (5, {'highway': 'tertiary', 'name': 'Whiteville Road', 'ref': 'LA 29'}, line((0, 1600), (1500, 1600))),
       (6, {'highway': 'residential'}, line((0, 2400), (500, 2400)))]
t = lambda i, name, pts: {'src': 'tiger', 'srcId': i, 'mtfcc': 'S1400', 'names': [name], 'refs': [], 'coords': pts}
src = [t('a', 'Oak St', line((0, 1), (500, 1))), t('b', 'Elm St', line((0, 401), (500, 401))), t('c', 'S Pine St', line((0, 801), (500, 801))),
       t('d', 'Ash St', line((0, 1201), (500, 1201))), t('e', 'Cabot Rd', line((0, 1601), (1500, 1601))), t('g', 'Fir St', line((0, 2401), (500, 2401))),
       {'src': 'dot', 'srcId': 'la3247', 'names': [], 'refs': ['LA 3247'], 'coords': line((0, 1602), (1500, 1602))},
       t('f', 'Carbon Loop', line((3000, 0), (3000, 600)))]                    # a road no OSM way covers: a new way
nad = (addr('Oak Street', (100, 15), (300, 15))                                # two buildings on Oak Street
       + addr('Elm St', (200, 415)) * 6                                        # one building's six units
       + addr('N Pine St', (100, 815), (300, 815))                             # the other Pine Street
       + addr('Ash Dr', (100, 1215), (300, 1215))                              # Ash Drive, not Ash Street
       + addr('Cabot Rd', (300, 1615), (900, 1615)) + addr('Carbon Loop', (3015, 100), (3015, 400))
       + addr('Fir St', (200, 2415)) + addr('N Fir St', (200, 2415)))                # one point under two spellings: one address`);
  const by = Object.fromEntries(r.ways.map((e) => [e.way, e]));
  assert.deepEqual(by[1].names, ['Oak St']);
  for (const w of [2, 3, 4, 6]) assert.equal(by[w], undefined, `way ${w}`);
  // OSM's Whiteville Road / LA 29 takes LaDOTD's LA 3247 and, with two addresses on it, TIGER's other name Cabot Rd (Daniel's case).
  assert.deepEqual([by[5].names, by[5].refs], [['Cabot Rd'], ['LA 3247']]);
  assert.deepEqual(r.new.find((w) => w.srcId === 'f').names, ['Carbon Loop']);
  // The same without addresses: the number stays, no name; the new way stays unnamed.
  const bare = conflate('LA', [-92, 30], `osm = [(5, {'highway': 'tertiary', 'name': 'Whiteville Road', 'ref': 'LA 29'}, line((0, 1600), (1500, 1600)))]
src = [{'src': 'tiger', 'srcId': 'e', 'mtfcc': 'S1400', 'names': ['Cabot Rd'], 'refs': [], 'coords': line((0, 1601), (1500, 1601))},
       {'src': 'dot', 'srcId': 'la3247', 'names': [], 'refs': ['LA 3247'], 'coords': line((0, 1602), (1500, 1602))},
       {'src': 'tiger', 'srcId': 'f', 'mtfcc': 'S1400', 'names': ['Carbon Loop'], 'refs': [], 'coords': line((3000, 0), (3000, 600))}]`);
  assert.deepEqual([bare.ways[0].names, bare.ways[0].refs], [[], ['LA 3247']]);
  assert.deepEqual(bare.new.find((w) => w.srcId === 'f').names, []);
});

test('ingest (round 2): a county number from TIGER alone, or one off a number beside it, never; with the DOT along it, it stays', () => {
  const r = conflate('AL', [-85.4, 32.6], `osm = [(1, {'highway': 'residential'}, line((0, 0), (800, 0))),
       (2, {'highway': 'residential', 'name': 'County Road 896'}, line((0, 400), (800, 400))),
       (3, {'highway': 'residential', 'name': 'Lee Road 897'}, line((800, 400), (800, 900))),
       (4, {'highway': 'residential', 'name': 'County Road 18'}, line((0, 1400), (800, 1400)))]
t = lambda i, ref, pts: {'src': 'tiger', 'srcId': i, 'mtfcc': 'S1400', 'names': [], 'refs': [ref], 'coords': pts}
src = [t('a', 'CR 561', line((0, 1), (800, 1))), t('b', 'CR 896', line((0, 401), (800, 401))), t('c', 'CR 897', line((800, 400), (800, 900))),
       t('d', 'CR 18', line((0, 1401), (800, 1401))),
       {'src': 'dot', 'srcId': 'x', 'names': [], 'refs': ['CR 561'], 'coords': line((0, 2), (800, 2))}]`);
  const by = Object.fromEntries(r.ways.map((e) => [e.way, e.refs]));
  assert.deepEqual(by[1], ['CR 561']); // TIGER and a DOT line agree
  assert.equal(by[2], undefined); // OSM's name agrees, but Lee Road 897 meets it: one off, ambiguous
  assert.deepEqual(by[4], ['CR 18']); // OSM's own name says it, nothing one off near
  const solo = conflate('AL', [-85.4, 32.6], `osm = [(1, {'highway': 'residential'}, line((0, 0), (800, 0)))]
src = [{'src': 'tiger', 'srcId': 'a', 'mtfcc': 'S1400', 'names': [], 'refs': ['CR 561'], 'coords': line((0, 1), (800, 1))}]`);
  assert.deepEqual(solo.ways, []); // TIGER alone
});

test('ingest (round 3): each source of a county number passes alone; every county spelling and a copy\'s neighbours count as one off', () => {
  const r = conflate('AL', [-85.4, 32.6], `osm = [(1, {'highway': 'tertiary'}, line((0, 0), (800, 0))),
       (2, {'highway': 'residential'}, line((0, 600), (800, 600))),
       (3, {'highway': 'residential', 'ref': 'CSAH 19'}, line((800, 600), (800, 1100))),
       (4, {'highway': 'residential'}, line((0, 1600), (800, 1600))),
       (5, {'highway': 'residential', 'name': 'Par Rd 897'}, line((800, 1640), (800, 2100)))]
t = lambda i, src, ref, pts: {'src': src, 'srcId': i, 'mtfcc': 'S1400' if src == 'tiger' else '', 'names': [], 'refs': [ref], 'coords': pts}
src = [t('a', 'tiger', 'CR 561', line((0, 1), (800, 1))), t('b', 'dot', 'CR 561', line((0, 2), (100, 2))),   # the DOT along 100 m of 800
       t('c', 'tiger', 'CR 18', line((0, 601), (800, 601))), t('d', 'dot', 'CR 18', line((0, 602), (800, 602))),  # CSAH 19 meets it
       t('e', 'tiger', 'CR 896', line((0, 1640), (800, 1640))), t('f', 'dot', 'CR 896', line((0, 1642), (800, 1642)))]  # 40 m off way 4`);
  const by = Object.fromEntries(r.ways.map((e) => [e.way, e.refs]));
  assert.equal(by[1], undefined); // TIGER along all of it, the DOT along an eighth: one source
  assert.equal(by[2], undefined); // two sources, but CSAH 19 (a county route by another spelling) meets it: one off
  assert.equal(by[4], undefined); // a copy 40 m off, Par Rd 897 beside it: one off
  // Without the neighbours, the last two stand.
  const ok = conflate('AL', [-85.4, 32.6], `osm = [(2, {'highway': 'residential'}, line((0, 600), (800, 600))), (4, {'highway': 'residential'}, line((0, 1600), (800, 1600)))]
t = lambda i, src, ref, pts: {'src': src, 'srcId': i, 'mtfcc': 'S1400' if src == 'tiger' else '', 'names': [], 'refs': [ref], 'coords': pts}
src = [t('c', 'tiger', 'CR 18', line((0, 601), (800, 601))), t('d', 'dot', 'CR 18', line((0, 602), (800, 602))),
       t('e', 'tiger', 'CR 896', line((0, 1640), (800, 1640))), t('f', 'dot', 'CR 896', line((0, 1642), (800, 1642)))]`);
  assert.deepEqual(Object.fromEntries(ok.ways.map((e) => [e.way, e.refs])), { 2: ['CR 18'], 4: ['CR 896'] });
});
