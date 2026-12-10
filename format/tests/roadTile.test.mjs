import test from 'node:test';
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { gunzipSync, gzipSync, strFromU8, strToU8 } from 'fflate';
import { encodeTile, decodeTile, waysNear, TileFormatError, TileBudgetError, tilesForBox, tileKey,
  encodeTile3, headLength, decodeHead, decodeIndex, chunksMatching, decodeChunks, blockOf, sha256, bytesToHex } from '../roadTile.mjs';

const I35 = { id: '100', ref: 'I 35', name: 'Interstate 35', coords: [30.25, -97.74, 30.26, -97.74, 30.27, -97.735], tags: { highway: 'motorway', oneway: 'yes', maxheight: '4.9' } };
const FRONTAGE = { id: '101', ref: '', name: 'North Interstate 35 Frontage Road', coords: [30.25, -97.7397, 30.27, -97.7392], tags: { highway: 'secondary', oneway: 'yes' } };
const UNNAMED = { id: '102', coords: [30.255, -97.75, 30.255, -97.745], tags: { highway: 'service', service: 'alley' } };
const I35_SB = { id: '103', ref: 'I 35', name: 'Interstate 35', coords: [30.27, -97.7352, 30.25, -97.7402], tags: { highway: 'motorway', oneway: 'yes' } };

test('round trip: groups, refs, names, [lon, lat] order and tags come back as written', () => {
  const t = decodeTile(encodeTile([I35, FRONTAGE, UNNAMED, I35_SB]));
  assert.equal(t.groupCount(), 3); // I 35 (two ways), the frontage road, the unnamed alley
  const [g] = t.groupsMatching('ref', /^I 35$/);
  const grp = t.group(g);
  assert.deepEqual([grp.ref, grp.name], ['I 35', 'Interstate 35']);
  assert.deepEqual(grp.ways.map((w) => w.id), ['100', '103']);
  assert.deepEqual(grp.ways[0].coords[0], [-97.74, 30.25]);
  assert.deepEqual(t.tags('100'), { highway: 'motorway', oneway: 'yes', maxheight: '4.9' });
  assert.deepEqual(t.tags('102'), { highway: 'service', service: 'alley' });
  assert.deepEqual(t.groupsMatching('name', /frontage/i).map((g) => t.group(g).name), ['North Interstate 35 Frontage Road']);
});

test('unnamed roads are kept but never indexed by ref or name', () => {
  const t = decodeTile(encodeTile([UNNAMED]));
  assert.equal(t.groupCount(), 1);
  assert.deepEqual(t.groupsMatching('ref', /.*/), []);
  assert.deepEqual(t.groupsMatching('name', /.*/), []);
});

test('the same way twice (two state extracts) is kept once; output is deterministic', () => {
  const a = encodeTile([I35, FRONTAGE, I35]), b = encodeTile([FRONTAGE, I35]);
  assert.deepEqual(a, b);
  assert.equal(decodeTile(a).group(decodeTile(a).groupsMatching('ref', /I 35/)[0]).ways.length, 1);
});

test('a missing tag is unknown: no maxheight means no key, never a limit of 0', () => {
  assert.equal('maxheight' in decodeTile(encodeTile([FRONTAGE])).tags('101'), false);
  assert.deepEqual(decodeTile(encodeTile([FRONTAGE])).tags('999'), {});
});

test('refuses other formats, other versions, unknown flags and a truncated tile', () => {
  const ok = encodeTile([I35]);
  assert.throws(() => decodeTile(new Uint8Array(ok.length)), TileFormatError);
  const v = ok.slice(); v[4] = 3; assert.throws(() => decodeTile(v), /version 3/);
  const f = ok.slice(); f[6] = 1; assert.throws(() => decodeTile(f), /flags 1/);
  assert.throws(() => decodeTile(ok.subarray(0, ok.length - 1)), /length/);
});

test('the decode budget stops a caller that asks for too much', () => {
  const t = decodeTile(encodeTile([I35, FRONTAGE]), { left: 10 });
  assert.throws(() => t.spatial(), TileBudgetError);
});

test('waysNear returns every road in reach, nearest first, one candidate per way, across tile edges', () => {
  const p = [-97.7398, 30.26];
  const t = decodeTile(encodeTile([I35, FRONTAGE, UNNAMED, I35_SB]));
  const near = waysNear([t, t], p, 200); // the same tile twice: a way seen in two tiles is one candidate
  // The frontage road is a candidate beside the interstate, not dropped for being second.
  assert.deepEqual(near.map((c) => c.wayId), ['100', '101', '103']);
  assert.ok(near[0].distanceMeters < near[1].distanceMeters);
  assert.equal(near[0].tags.highway, 'motorway');
  assert.ok(Math.abs(near[0].coordinate[0] - -97.74) < 1e-4);
  assert.deepEqual(waysNear([t], [-97.6, 30.26], 200), []);
});

test('tile keys and box cover match the v1 grid', () => {
  assert.equal(tileKey(30.26, -97.74), '121_-391');
  assert.deepEqual(tilesForBox(-97.76, 30.24, -97.74, 30.26), ['120_-392', '120_-391', '121_-392', '121_-391']);
});

test('a box across 180° is split there, never empty (review finding 5)', () => {
  assert.deepEqual(tilesForBox(179.9, 51.9, -179.9, 51.99), ['207_719', '207_-720']);
  assert.deepEqual(tilesForBox(-180.1, 51.9, -179.9, 51.99), ['207_719', '207_-720']); // a side past -180
});

// ---- v3: read by byte ranges ----
const KEY = tileKey(30.26, -97.74); // '121_-391'
// What a reader does: the head, then only the chunks it needs, each checked against the SHA-256 the head lists.
const hex = (b) => createHash('sha256').update(b).digest('hex');
function read3(tile, pick) {
  const head = decodeHead(tile.subarray(0, headLength(tile)));
  const chunks = pick(head).map((i) => {
    const c = head.chunks[i], bytes = tile.subarray(c.offset, c.offset + c.length);
    assert.equal(hex(bytes), c.sha256);
    return bytes;
  });
  return decodeChunks(chunks);
}
const box = (p, m) => { const d = m / 111320; return [p[0] - d / Math.cos((p[1] * Math.PI) / 180), p[1] - d, p[0] + d / Math.cos((p[1] * Math.PI) / 180), p[1] + d]; };

test('v3 answers exactly as v2: the ways near a point (with tags) and the ways carrying a ref or a name', () => {
  // Many small chunks (chunkText 60), so the answer has to be assembled from the right ones.
  const ways = [I35, FRONTAGE, UNNAMED, I35_SB];
  const v2 = decodeTile(encodeTile(ways)), v3 = encodeTile3(ways, KEY, { chunkText: 60 });
  assert.ok(decodeHead(v3.subarray(0, headLength(v3))).chunks.length > 2);
  for (const [p, m] of [[[-97.7398, 30.26], 200], [[-97.748, 30.255], 100], [[-97.6, 30.26], 200]]) {
    const near = read3(v3, (h) => h.chunksIn(...box(p, m)));
    assert.deepEqual(waysNear([near], p, m), waysNear([v2], p, m));
  }
  // A road split over chunks comes back as several groups: the same ways, so compare them in id order.
  const ids = (t, field, re) => t.groupsMatching(field, re).flatMap((g) => t.group(g).ways.map((w) => [w.id, t.tags(w.id)])).sort();
  const byRef = read3(v3, (h) => chunksMatching(h.refIndex, /^I 35$/));
  assert.deepEqual(ids(byRef, 'ref', /^I 35$/), ids(v2, 'ref', /^I 35$/));
  const head = decodeHead(v3.subarray(0, headLength(v3)));
  const nameBytes = v3.subarray(head.nameIndex.offset, head.nameIndex.offset + head.nameIndex.length);
  assert.equal(hex(nameBytes), head.nameIndex.sha256);
  const byName = read3(v3, () => chunksMatching(decodeIndex(nameBytes), /frontage/i));
  assert.deepEqual(ids(byName, 'name', /frontage/i), ids(v2, 'name', /frontage/i));
});

test('v3: a ref query never reads chunks of roads without a ref; output is deterministic', () => {
  const v3 = encodeTile3([I35, FRONTAGE, UNNAMED, I35_SB], KEY, { chunkText: 60 });
  const head = decodeHead(v3.subarray(0, headLength(v3)));
  const refChunks = chunksMatching(head.refIndex, /^I 35$/);
  const t = decodeChunks(refChunks.map((i) => v3.subarray(head.chunks[i].offset, head.chunks[i].offset + head.chunks[i].length)));
  assert.deepEqual([...new Set(t.spatial().map((_, g) => t.group(g).ref))], ['I 35']);
  assert.deepEqual(encodeTile3([I35_SB, UNNAMED, I35, FRONTAGE, I35], KEY, { chunkText: 60 }), v3);
});

test('v3 refuses other formats, versions, flags and a head of the wrong length; the decode budget holds', () => {
  const ok = encodeTile3([I35], KEY), n = headLength(ok);
  assert.throws(() => decodeHead(new Uint8Array(n)), TileFormatError);
  const v = ok.slice(); v[4] = 4; assert.throws(() => headLength(v), /version 4/);
  const f = ok.slice(); f[6] = 1; assert.throws(() => headLength(f), /flags 1/);
  assert.throws(() => decodeHead(ok.subarray(0, n - 1)), /length/);
  assert.throws(() => decodeTile(ok), TileFormatError); // a v2 reader never misreads a v3 tile
  const head = decodeHead(ok.subarray(0, n)), c = head.chunks[0];
  assert.throws(() => decodeChunks([ok.subarray(c.offset, c.offset + c.length)], { left: 10 }), TileBudgetError);
  assert.throws(() => encodeTile3([I35], 'nowhere'), TileFormatError);
});

test('block of a tile key, and the bundled SHA-256 matches Node', () => {
  assert.equal(blockOf('121_-391'), '15_-49');
  assert.equal(blockOf('-1_0'), '-1_0');
  for (const n of [0, 1, 55, 56, 64, 1000]) {
    const b = new Uint8Array(n).map((_, i) => (i * 31) & 255);
    assert.equal(bytesToHex(sha256(b)), hex(b));
  }
});

test('ingest: a way under another ref and name is listed in both groups, OSM\'s chunks first, and every reader returns it once', () => {
  // OSM way 12640110 near Ville Platte, LA: OSM's "Whiteville Road" LA 29; LaDOTD and TIGER's Cabot Rd, LA 3247 (roads/ingest.py).
  const coords = [30.72705, -92.22929, 30.7307, -92.2333, 30.74457, -92.24735];
  const osm = { id: '12640110', ref: 'LA 29', name: 'Whiteville Road', coords, tags: { highway: 'tertiary' } };
  const added = { ...osm, ref: 'LA 3247', name: 'Cabot Rd' };
  const key = '122_-369';
  // The same id with the same ref and name again (a border tile fed by two extracts) is still dropped.
  const bytes = encodeTile3([osm, added, osm, added], key);
  assert.deepEqual(bytes, encodeTile3([osm, added], key));
  const head = decodeHead(bytes.subarray(0, headLength(bytes)));
  const chunks = head.chunks.map((c) => decodeChunks([bytes.subarray(c.offset, c.offset + c.length)]));
  const names = decodeIndex(bytes.subarray(head.nameIndex.offset, head.nameIndex.offset + head.nameIndex.length));
  const at = (re, index) => chunksMatching(index, re);
  // OSM's row in an earlier chunk than the added one, so a first-row reader keeps OSM's ref and name.
  assert.ok(at(/^LA 29$/, head.refIndex)[0] < at(/^LA 3247$/, head.refIndex)[0]);
  assert.deepEqual(at(/^Cabot Rd$/, names), at(/^LA 3247$/, head.refIndex));
  for (const c of chunks) assert.deepEqual(c.tags('12640110'), { highway: 'tertiary' });
  const near = waysNear(chunks, [-92.2333, 30.7307], 30);
  assert.equal(near.length, 1);
  assert.deepEqual([near[0].wayId, near[0].name, near[0].ref, near[0].names], ['12640110', 'Whiteville Road', 'LA 29;LA 3247', ['Whiteville Road', 'Cabot Rd']]);
  // v2 the same: both groups, one tag row.
  const t = decodeTile(encodeTile([osm, added, osm]));
  assert.equal(t.groupCount(), 2);
  assert.deepEqual(t.groupsMatching('name', /^Cabot Rd$/).map((g) => t.group(g).ways.map((w) => w.id)), [['12640110']]);
  assert.deepEqual(t.tags('12640110'), { highway: 'tertiary' });
  assert.equal(waysNear([t], [-92.2333, 30.7307], 30).length, 1);
});

test('ingest rows: in every tile a way\'s own OSM group comes before any added group, so an old reader keeping the first keeps OSM\'s whole way', () => {
  // A reader on today's app code keeps the first group it meets per way id (mapData readRoadElements, localRampsIn, waysNear). encodeTile3
  // puts a way's first row (OSM's own: tile.mjs writes it first) in the first two chunk layers and every further row in the last two, so
  // reading chunks in order, as the app does, meets OSM's whole way first, never an added name's clipped part.
  const coords = [30.72705, -92.22929, 30.7307, -92.2333, 30.74457, -92.24735];
  const osm = { id: '12640110', ref: 'LA 29', name: 'Whiteville Road', coords, tags: { highway: 'tertiary' } };
  const part = { ...osm, ref: 'LA 29', name: 'Cabot Rd', coords: coords.slice(2) }; // a name on part of the way only
  const refs = { ...osm, ref: 'LA 3247', name: 'Whiteville Road' };
  for (const order of [[osm, part, refs], [osm, refs, part]]) {
    const bytes = encodeTile3(order, '122_-369');
    const head = decodeHead(bytes.subarray(0, headLength(bytes)));
    const first = new Map();
    head.chunks.forEach((c) => {
      const t = decodeChunks([bytes.subarray(c.offset, c.offset + c.length)]);
      for (let g = 0; g < t.groupCount(); g++) for (const w of t.group(g).ways) if (!first.has(w.id)) first.set(w.id, { ...t.group(g), coords: w.coords });
    });
    const got = first.get('12640110');
    assert.deepEqual([got.ref, got.name, got.coords.length], ['LA 29', 'Whiteville Road', 3]);
  }
});

// ---- decodeChunks ways read lazily (2026-12-10): the same values as parsing everything up front -------------------------------------------
// decodeChunks as it first was: every group's numbers and [lon, lat] pairs made up front with split(',').map(Number), ways plain { id, coords }.
function decodeChunksPlain(list) {
  const groups = [], tags = new Map();
  for (const bytes of list) {
    const s = strFromU8(gunzipSync(bytes)), nul = s.indexOf('\0');
    const sets = s.slice(0, nul).split('\n').map((l) => Object.fromEntries(l ? l.split('\x1f').map((p) => { const eq = p.indexOf('='); return [p.slice(0, eq), p.slice(eq + 1)]; }) : []));
    const body = s.slice(nul + 1);
    if (!body) continue;
    for (const text of body.split('\n\n')) {
      const rows = text.split('\n'), [ref, name] = rows[0].split('\t');
      let w = Infinity, so = Infinity, e = -Infinity, n = -Infinity;
      const ways = rows.slice(1).map((row) => {
        const t1 = row.indexOf('\t'), t2 = row.indexOf('\t', t1 + 1), id = row.slice(0, t1);
        const flat = row.slice(t2 + 1).split(',').map(Number), coords = [];
        for (let i = 0; i < flat.length; i += 2) { coords.push([flat[i + 1], flat[i]]); so = Math.min(so, flat[i]); n = Math.max(n, flat[i]); w = Math.min(w, flat[i + 1]); e = Math.max(e, flat[i + 1]); }
        tags.set(id, sets[Number(row.slice(t1 + 1, t2))] ?? {});
        return { id, coords };
      });
      groups.push({ ref, name, ways, box: { offset: 0, length: 0, west: w, south: so, east: e, north: n } });
    }
  }
  return {
    groupCount: () => groups.length, spatial: () => groups.map((g) => g.box), group: (g) => ({ ref: groups[g].ref, name: groups[g].name, ways: groups[g].ways }),
    groupsMatching: (field, test) => groups.flatMap((g, i) => { const v = field === 'ref' ? g.ref : g.name; test.lastIndex = 0; return v && test.test(v) ? [i] : []; }),
    tags: (id) => tags.get(String(id)) ?? {},
  };
}
// The same cases every run: real-shaped chunks from the encoder (long refs, names, ids and tag values, which V8 cuts as slices), and
// hand-written ones with the stray numbers a decoder must still read as it always did ('-0', '1e-7', '01', an empty field, an odd count).
function lazyCases() {
  let seed = 20261210;
  const rand = () => ((seed = (seed * 1103515245 + 12345) % 2147483648) / 2147483648);
  const cases = [];
  for (let k = 0; k < 6; k++) {
    const ways = Array.from({ length: 120 }, (_, i) => {
      let lat = 30.5 + rand() * 0.2, lon = -97.75 + rand() * 0.2;
      const coords = [];
      for (let p = 0, n = 2 + Math.floor(rand() * 12); p < n; p++) { lat += (rand() - 0.5) * 0.004; lon += (rand() - 0.5) * 0.004; coords.push(+lat.toFixed(5), +lon.toFixed(5)); }
      const named = rand() < 0.6, numbered = rand() < 0.3;
      return { id: String(i % 7 === 0 ? 12345678901234 + i : 900000 + i), ref: numbered ? `US ${Math.floor(rand() * 4)}90;TX ${Math.floor(rand() * 3)} Business Loop` : '',
        name: named ? `North Interstate ${Math.floor(rand() * 5)} Frontage Road` : '', coords,
        tags: { highway: ['motorway', 'residential', 'service', 'motorway_link'][Math.floor(rand() * 4)], ...(rand() < 0.3 ? { routes: 'US:TX|290||forward|east;US:US|290||forward|east' } : {}), ...(rand() < 0.2 ? { oneway: 'yes' } : {}) } };
    });
    const tile = encodeTile3(ways, '122_-391', { chunkText: 4000 }), head = decodeHead(tile.subarray(0, headLength(tile)));
    cases.push(head.chunks.map((c) => tile.subarray(c.offset, c.offset + c.length)));
  }
  for (let k = 0; k < 20; k++) {
    const num = () => (rand() < 0.08 ? ['-0', '1e-7', '01', '', ' '][Math.floor(rand() * 5)] : String(+(30 + rand() * 10).toFixed(Math.floor(rand() * 8))));
    const groups = Array.from({ length: 1 + Math.floor(rand() * 6) }, (_, g) => [`US ${g}1 Business Route\tMain Street Number ${g}a`, ...Array.from({ length: Math.floor(rand() * 5) }, (_, r) =>
      `${g * 100 + r}\t${Math.floor(rand() * 3)}\t${Array.from({ length: 1 + Math.floor(rand() * 11) }, num).join(',')}`)].join('\n'));
    cases.push([gzipSync(strToU8(`highway=primary\nhighway=motorway\x1foneway=yes\x1froutes=US:TX|290||forward|east\0${groups.join('\n\n')}`))]);
  }
  return cases;
}
const plainWays = (ways) => ways.map((w) => ({ id: w.id, coords: w.coords }));

test('decodeChunks, ways read lazily: every group, way, pair, box and tag is what parsing everything up front gave, in any order of asking', () => {
  for (const list of lazyCases()) {
    const plain = decodeChunksPlain(list), n = plain.groupCount();
    for (const order of ['groups', 'spatial', 'backwards']) {
      const t = decodeChunks(list);
      assert.equal(t.groupCount(), n);
      if (order === 'spatial') assert.deepEqual(t.spatial(), plain.spatial());
      for (let k = 0; k < n; k++) {
        const g = order === 'backwards' ? n - 1 - k : k, got = t.group(g), want = plain.group(g);
        assert.deepEqual([got.ref, got.name], [want.ref, want.name]);
        assert.equal(JSON.stringify(got), JSON.stringify(want)); // a way prints as { id, coords }
        assert.deepEqual(plainWays(got.ways), want.ways); // -0 is not 0 here, and a hole is not undefined
        for (const w of want.ways) assert.deepEqual(t.tags(w.id), plain.tags(w.id));
      }
      assert.deepEqual(t.spatial(), plain.spatial());
      for (const [field, re] of [['ref', /1/], ['name', /a/i], ['ref', /^US \d90(;|$)/]]) assert.deepEqual(t.groupsMatching(field, re), plain.groupsMatching(field, re));
    }
  }
});

test('decodeChunks, a lazy way: its numbers until its pairs are read, then the same pairs array every time', () => {
  for (const list of lazyCases()) {
    const plain = decodeChunksPlain(list), t = decodeChunks(list);
    for (let g = 0; g < plain.groupCount(); g++) {
      const ways = t.group(g).ways;
      plain.group(g).ways.forEach((want, i) => {
        const way = ways[i];
        // [lat, lon, ...] as written: the pairs' own numbers, the other way round.
        for (let p = 0; p < want.coords.length; p++) { assert.ok(Object.is(way.flat[2 * p], want.coords[p][1])); assert.ok(Object.is(way.flat[2 * p + 1], want.coords[p][0])); }
        assert.equal(Math.ceil(way.flat.length / 2), want.coords.length);
        const coords = way.coords;
        assert.deepEqual(coords, want.coords);
        assert.equal(way.flat, null);
        assert.equal(way.coords, coords); // one array, shared by every reader
        assert.equal(t.group(g).ways[i], way);
      });
    }
  }
});

test('waysNear from a lazy way\'s numbers: the same candidates as from its pairs, and only the ways in reach are paired', () => {
  let seed = 7;
  const rand = () => ((seed = (seed * 1103515245 + 12345) % 2147483648) / 2147483648);
  let paired = 0, all = 0, found = 0;
  for (const list of lazyCases().slice(0, 6)) {
    const plain = list.map((c) => decodeChunksPlain([c]));
    for (let k = 0; k < 40; k++) {
      const p = [-97.75 + rand() * 0.2, 30.5 + rand() * 0.2], m = [15, 60, 250, 2000][k % 4];
      const lazy = list.map((c) => decodeChunks([c])); // fresh: nothing paired yet
      const got = waysNear(lazy, p, m), want = waysNear(plain, p, m);
      assert.deepEqual(got, want);
      found += got.length;
      // Asked again of the same tiles, some ways now paired: the same answer, over the same arrays.
      const again = waysNear(lazy, p, m);
      assert.deepEqual(again, want);
      again.forEach((c, i) => assert.equal(c.coords, got[i].coords));
      const hit = new Set(got.map((c) => c.wayId));
      for (const t of lazy) for (let g = 0; g < t.groupCount(); g++) { if (!t.spatial()[g]) continue; for (const w of t.group(g).ways) { all++; if (!w.flat) { paired++; assert.ok(hit.has(w.id)); } } }
    }
  }
  assert.ok(found > 100 && paired > 0 && paired < all / 5, `${found} candidates, ${paired} of ${all} ways paired`);
});
