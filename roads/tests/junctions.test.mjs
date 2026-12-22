import test from 'node:test';
import assert from 'node:assert/strict';
import { meetings, meetingPairs, addPoint, stateCrossings, wayKeys, lineCrossings, addCrossing } from '../junctions.mjs';
import { buildGrid } from '../../format/stateBoundary.mjs';
import { pairKey } from '../../format/junctionKeys.mjs';

const way = (id, coords, { refs = [], names = [], highway = 'primary', routes } = {}) =>
  ({ id: String(id), coords, refs: new Set(refs), names: new Set(names), highway, routes });
const pairsOf = (ways, state = 'KS') => {
  const out = new Map();
  for (const m of meetings(ways)) for (const k of meetingPairs(m, state)) addPoint(out, k, m.at);
  return out;
};

test('two roads sharing a node meet there; one road going on is no junction', () => {
  const ways = [
    way(1, [[-97.0, 38.0], [-96.99, 38.0]], { refs: ['US 50'] }),
    way(2, [[-96.99, 38.0], [-96.98, 38.0]], { refs: ['US 50'] }),
    way(3, [[-96.99, 37.99], [-96.99, 38.0], [-96.99, 38.01]], { refs: ['K 15'] }),
  ];
  assert.deepEqual([...pairsOf(ways)], [[pairKey('KS-15', 'US-50'), [[-96.99, 38.0]]]]);
});

test('an interchange: unnamed ramps joining two freeways that share no node', () => {
  const ways = [
    way(1, [[-95.0, 39.0], [-94.995, 39.0], [-94.98, 39.0]], { refs: ['I 70'], highway: 'motorway' }),
    way(2, [[-94.99, 38.99], [-94.99, 38.997], [-94.99, 39.01]], { refs: ['I 435'], highway: 'motorway' }),
    way(3, [[-94.995, 39.0], [-94.992, 38.999]], { highway: 'motorway_link' }),
    way(4, [[-94.992, 38.999], [-94.99, 38.997]], { highway: 'motorway_link' }),
  ];
  const got = pairsOf(ways);
  assert.deepEqual([...got.keys()], [pairKey('I-435', 'I-70')]);
  assert.deepEqual(got.get(pairKey('I-435', 'I-70')), [[-94.99, 39.0]]); // where the two cross, not out on the ramps
});

test('two roads that merge without crossing meet where they come together; ramps far apart place nothing', () => {
  const ways = [
    way(1, [[-87.4, 41.56], [-87.349, 41.56], [-87.3, 41.56]], { refs: ['I 80;I 94'], highway: 'motorway' }),
    way(2, [[-87.35, 41.5], [-87.3502, 41.55985]], { refs: ['I 65'], highway: 'motorway' }), // ends ~17 m short of I-80
    way(3, [[-87.3502, 41.55985], [-87.349, 41.56]], { highway: 'motorway_link' }),
  ];
  const [[lon, lat]] = pairsOf(ways, 'IN').get(pairKey('I-65', 'I-80'));
  assert.ok(Math.abs(lon + 87.3502) < 2e-5 && Math.abs(lat - 41.55993) < 2e-5, `${lon},${lat}`);
  // The same two roads 1.6 km apart, joined only by a long ramp: no point rather than one off both roads.
  const far = [ways[0], way(2, [[-87.33, 41.5], [-87.331, 41.545]], { refs: ['I 65'], highway: 'motorway' }), way(3, [[-87.331, 41.545], [-87.349, 41.56]], { highway: 'motorway_link' })];
  assert.equal(pairsOf(far, 'IN').size, 0);
});

test('a concurrency split at a bridge is not a junction; where one route leaves it is', () => {
  const both = { refs: ['I 35;US 50'], highway: 'motorway' };
  const ways = [
    way(1, [[-96.0, 38.0], [-95.99, 38.0]], both),
    way(2, [[-95.99, 38.0], [-95.98, 38.0]], both),
    way(3, [[-95.98, 38.0], [-95.97, 38.0]], { refs: ['I 35'], highway: 'motorway' }),
    way(4, [[-95.98, 38.0], [-95.98, 38.01]], { refs: ['US 50'] }),
  ];
  assert.deepEqual([...pairsOf(ways).keys()], [pairKey('I-35', 'US-50')]);
  assert.deepEqual(pairsOf(ways).get(pairKey('I-35', 'US-50')), [[-95.98, 38.0]]);
});

test('two named streets are not indexed; a named street on a numbered road is', () => {
  const ways = [
    way(1, [[-97.3, 37.7], [-97.29, 37.7]], { names: ['West 21st Street'] }),
    way(2, [[-97.29, 37.69], [-97.29, 37.7], [-97.29, 37.71]], { names: ['Broadway'] }),
    way(3, [[-97.29, 37.7], [-97.28, 37.7]], { refs: ['K 96'] }),
  ];
  assert.deepEqual([...pairsOf(ways).keys()].sort(), [pairKey('BROADWAY', 'KS-96'), pairKey('KS-96', 'W 21 ST')].sort());
});

test('points of one pair within ~1 mi are one; a second meeting further on is kept', () => {
  const pairs = new Map();
  addPoint(pairs, 'A|B', [-97.0, 38.0]);
  addPoint(pairs, 'A|B', [-97.0, 38.013]); // ~1.45 km
  addPoint(pairs, 'A|B', [-97.0, 38.02]); // ~2.2 km
  assert.deepEqual(pairs.get('A|B'), [[-97.0, 38.0], [-97.0, 38.02]]);
});

test('keys: refs as the state names them, route relations, never a ramp name', () => {
  assert.deepEqual([...wayKeys(way(1, [], { refs: ['SR 303'] }), 'AZ')], ['AZ-303']);
  assert.deepEqual([...wayKeys(way(1, [], { routes: 'US:I|70||forward|east;US:US|40|Business||' }), 'KS')], ['I-70']);
  assert.deepEqual([...wayKeys(way(1, [], { names: ['Exit 5'], highway: 'motorway_link' }), 'KS')], []);
});

test('state-line crossings are kept for the states on both sides, keyed as each names the road', () => {
  const rows = [
    { from: 'KS', to: 'MO', network: 'US:I', ref: '70', at: [-94.6075, 39.1146] },
    { from: 'MO', to: 'KS', network: 'US:I', ref: '70', at: [-94.60751, 39.11461] }, // the other carriageway, same place
    { from: 'KS', to: 'OK', network: 'US:US', ref: '81', modifier: 'Business', at: [-97.3, 37.0] },
    { from: 'KS', to: 'NE', network: 'US:KS', ref: '15', at: [-97.0, 40.0] },
  ];
  const got = stateCrossings(rows);
  assert.deepEqual(got.KS, [{ road: 'I-70', into: 'MO', at: [-94.6075, 39.1146] }, { road: 'KS-15', into: 'NE', at: [-97, 40] }]);
  assert.deepEqual(got.MO, [{ road: 'I-70', into: 'KS', at: [-94.6075, 39.1146] }]);
  assert.deepEqual(got.NE, [{ road: 'KS-15', into: 'KS', at: [-97, 40] }]);
});

test('the tiles\' own crossings: a way across the line, and a state route that changes number there', async () => {
  const box = (w, s, e, n) => [[[w, s], [e, s], [e, n], [w, n]]];
  const grid = buildGrid([{ code: 'KS', polygons: [box(-96, 38, -95.3, 38.5)] }, { code: 'MO', polygons: [box(-95.3, 38, -94.5, 38.5)] }]);
  const ways = [
    way(1, [[-95.5, 38.1], [-95.1, 38.1]], { refs: ['I 70'], highway: 'motorway' }),
    way(2, [[-95.5, 38.3], [-95.3, 38.3]], { refs: ['K 96'] }),
    way(3, [[-95.3, 38.3], [-95.1, 38.3]], { refs: ['MO 96'] }),
  ];
  const out = {};
  for (const c of await lineCrossings(grid, ways)) for (const k of wayKeys(c.way, c.state)) addCrossing(out, c.state, k, c.into, c.at);
  assert.deepEqual(out.KS, [{ road: 'I-70', into: 'MO', at: [-95.3, 38.1] }, { road: 'KS-96', into: 'MO', at: [-95.3, 38.3] }]);
  assert.deepEqual(out.MO, [{ road: 'I-70', into: 'KS', at: [-95.3, 38.1] }, { road: 'MO-96', into: 'KS', at: [-95.3, 38.3] }]);
});

test('KIND=junctions publishes objects, manifest, then the pointer; a partial build is refused', async () => {
  const fs = await import('node:fs'), os = await import('node:os'), path = await import('node:path'), crypto = await import('node:crypto');
  const { execFileSync } = await import('node:child_process');
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'junctions-')), store = path.join(root, 'store'), work = path.join(root, 'work');
  fs.mkdirSync(path.join(work, 'junctions', 'objects'), { recursive: true });
  const put = (text) => {
    const bytes = Buffer.from(text), sha256 = crypto.createHash('sha256').update(bytes).digest('hex');
    fs.writeFileSync(path.join(work, 'junctions', 'objects', `${sha256}.json.gz`), bytes);
    return { key: `junctions/v1/objects/${sha256}.json.gz`, sha256, bytes: bytes.length };
  };
  const manifest = (extra) => ({ schema: 1, buildId: '20261221T000000Z', ...extra, states: { KS: { crossings: put('c'), buckets: { 7: put('b') } } } });
  const run = () => execFileSync('node', [new URL('../publish.mjs', import.meta.url).pathname], { env: { ...process.env, STORE_DIR: store, WORK: work, KIND: 'junctions' }, stdio: 'pipe' });
  fs.writeFileSync(path.join(work, 'junctions', 'manifest.json'), JSON.stringify(manifest({ partial: true })));
  assert.throws(run, /partial/);
  assert.equal(fs.existsSync(path.join(store, 'junctions/v1/current.json')), false);
  fs.writeFileSync(path.join(work, 'junctions', 'manifest.json'), JSON.stringify(manifest()));
  run();
  const pointer = JSON.parse(fs.readFileSync(path.join(store, 'junctions/v1/current.json'), 'utf8'));
  assert.equal(pointer.manifest, 'junctions/v1/20261221T000000Z/manifest.json');
  const m = JSON.parse(fs.readFileSync(path.join(store, pointer.manifest), 'utf8'));
  for (const o of [m.states.KS.crossings, m.states.KS.buckets[7]]) assert.ok(fs.existsSync(path.join(store, o.key)), o.key);
});
