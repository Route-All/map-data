import { test } from 'node:test';
import assert from 'node:assert/strict';
import { normalizeIdrive, normalizeMdt, normalizeHdot, normalizeNm, wzdxSources, normalizeWzdx, refreshEvents } from '../events.mjs';
import { memoryStore } from '../store.mjs';

const AR_LANES = { id: 'ar-lane-closures', name: 'Arkansas DOT (IDrive Arkansas)' };
const arFeature = (over = {}) => ({
  properties: { gid: 8609, closure_type: 'lane_closure', county_name: 'Nevada', short_route_name: 'AR 19', route_type: 'State', route: '19',
    travel_direction_name: 'All', lanes_closed: 'All', alternating_direction: true, restriction_only: false, max_width_load_string: '18 feet 0 inches',
    effective_dates_name: 'Daily', closure_hours: 'Sunrise - Sunset', description: 'Asphalt Milling and Overlay Improvements. ',
    closure_starts: '2026-03-12 00:00:00', closure_ends: null, updated_date: '2026-03-04 15:54:33', ...over },
  geometry: { type: 'MultiLineString', coordinates: [[[-93.44487, 33.91319], [-93.444, 33.94556]]] },
});

test('IDrive Arkansas: a lane closure keeps its width limit, Central time and alternating flow', () => {
  const r = normalizeIdrive(arFeature(), AR_LANES);
  assert.equal(r.id, 'ar-lane-closures:8609');
  assert.equal(r.road, 'AR 19');
  assert.equal(r.impact, 'alternating-one-way');
  assert.match(r.desc, /Maximum width 18 feet 0 inches/);
  assert.equal(r.from, Date.parse('2026-03-12T05:00:00Z')); // local midnight, CDT (DST began 3-8)
  assert.equal(r.to, null);
  assert.equal(r.place, 'Nevada County');
  assert.equal(normalizeIdrive(arFeature({ closure_type: 'other' }), AR_LANES), null);
  const full = normalizeIdrive(arFeature(), { id: 'ar-full-closures', name: 'x' });
  assert.equal(full.type, 'closure');
  assert.equal(full.impact, 'all-lanes-closed');
  // An end date with no time runs to the end of that day, CDT in summer.
  assert.equal(normalizeIdrive(arFeature({ closure_ends: '2026-07-01' }), AR_LANES).to, Date.parse('2026-07-02T04:59:59.999Z'));
});

test('Montana: a construction point with string coordinates and Mountain-time dates', () => {
  const r = normalizeMdt({ properties: { category: 'cnstr', event_id: '1073251', route: 'MT-83', dir: 'B', headline: 'Road Work',
    report: 'Road construction <br />width limit 16 ft', location_description: 'MT-83 from MP 70.5 to 78.5', last_update: 1795826611,
    enhanced_report: 'Start Date: 3/23/2026 6:00 AM<br>End Date: &nbsp;&nbsp;12/4/2026 6:00 PM<br>' },
    geometry: { type: 'Point', coordinates: ['-113.8', '47.9'] } }, { id: 'mdt-construction', name: 'Montana DOT' });
  assert.equal(r.id, 'mdt-construction:1073251');
  assert.deepEqual([r.lon, r.lat], [-113.8, 47.9]);
  assert.equal(r.from, Date.parse('2026-03-23T12:00:00Z')); // 6:00 AM MDT
  assert.equal(r.to, Date.parse('2026-12-05T01:00:00Z')); // 6:00 PM MST
  assert.equal(r.desc, 'Road construction width limit 16 ft');
  assert.equal(normalizeMdt({ properties: { category: 'incident' }, geometry: { type: 'Point', coordinates: [1, 2] } }, {}), null);
});

test('Hawaii: a full ramp closure, and a record with no real window is dropped', () => {
  const src = { id: 'hidot', name: 'Hawaii DOT' };
  const f = (p) => ({ properties: { globalid: '{G}', Route: 'H1_+', RoadName: ' ', direct: 'E', ClosureSide: 'Full', CloseFact: 'Ramp',
    beginDate: 1, enDate: 2, Island: 'Oahu', DirPRemarks: 'Night work', Remarks: 'Night work', ...p },
    geometry: { type: 'LineString', coordinates: [[-157.9, 21.3], [-157.8, 21.31]] } });
  const r = normalizeHdot(f({}), src);
  assert.equal(r.impact, 'ramp-closed');
  assert.equal(r.type, 'closure');
  assert.equal(r.road, 'H1');
  assert.equal(r.desc, 'Night work');
  assert.equal(r.place, 'Oahu');
  assert.equal(normalizeHdot(f({ beginDate: 2, enDate: 2 }), src), null);
});

test('New Jersey asks for text/plain, and its blanket "all lanes open" label is dropped', () => {
  const [nj] = wzdxSources([{ feedname: 'njdot', issuingorganization: 'NJIT', url: 'https://nj.example/wzdx', active: true, needapikey: false }]);
  assert.deepEqual(nj.headers, { accept: 'text/plain' });
  const feat = { id: 'a', properties: { core_details: { description: 'Right lane closed', road_names: ['I-80'] }, vehicle_impact: 'all-lanes-open' },
    geometry: { type: 'LineString', coordinates: [[-74.5, 40.9], [-74.4, 40.9]] } };
  assert.equal(normalizeWzdx(feat, { id: 'njdot', name: 'NJIT' }).impact, null);
  assert.notEqual(normalizeWzdx(feat, { id: 'other', name: 'x' }).impact, null);
});

test('one source failing (network error, bad JSON, a throwing reader) never stops the others', async () => {
  const store = memoryStore();
  const fc = (n) => JSON.stringify({ type: 'FeatureCollection', features: [{ ...arFeature({ gid: n, description: `Job ${n}` }),
    geometry: { type: 'LineString', coordinates: [[-93.4 - n / 10, 33.9], [-93.4 - n / 10, 33.95]] } }] });
  const fetchImpl = async (url) => {
    const u = String(url);
    if (u.includes('nmroads')) throw new Error('ECONNRESET');
    if (u.includes('mt.cdn')) return new Response('<html>oops', { status: 200 });
    if (u.includes('services.arcgis.com')) return new Response(JSON.stringify({ features: 'not a list' }), { status: 200 });
    if (u.includes('laneclosures')) return new Response(fc(1), { status: 200 });
    if (u.includes('closures.geojson')) return new Response(fc(2), { status: 200 });
    return new Response('[]', { status: 200 });
  };
  const result = await refreshEvents(store, { fetchImpl, keys: {} });
  const cur = await store.getJson('events/v2/current.json');
  const feeds = (await store.getJson(cur.manifest)).feeds;
  assert.equal(feeds['ar-lane-closures'].status, 'fresh');
  assert.equal(feeds['ar-lane-closures'].count, 1);
  assert.equal(feeds['ar-full-closures'].status, 'fresh');
  for (const id of ['nmroads', 'mdt-construction', 'hidot']) assert.notEqual(feeds[id].status, 'fresh', id);
  assert.ok(result.count >= 2);
});

test('New Mexico: its full and seasonal closures are kept as closures, alerts are not, and "northbound, southbound" means both', () => {
  const src = { id: 'nmroads', name: 'New Mexico DOT (NMRoads)' };
  const f = (event_type, direction = 'northbound, southbound') => ({ id: event_type, properties: { core_details: { event_type, direction, road_names: ['NM-539'], description: 'Closed' } },
    geometry: { type: 'LineString', coordinates: [[-107.9, 36.9], [-107.9, 36.95]] } });
  const c = normalizeNm(f('Closure'), src);
  assert.equal(c.type, 'closure');
  assert.equal(c.impact, 'all-lanes-closed');
  assert.equal(c.dir, null);
  assert.equal(normalizeNm(f('Seasonal Closure'), src).type, 'closure');
  assert.equal(normalizeNm(f('Alert'), src), null);
  assert.equal(normalizeNm(f('work-zone', 'eastbound'), src).dir, 'eastbound');
});

test('Arkansas: all lanes closed without alternating flow is a closure; a null feature is skipped, not thrown', () => {
  const r = normalizeIdrive(arFeature({ alternating_direction: false }), AR_LANES);
  assert.equal(r.impact, 'all-lanes-closed');
  assert.equal(r.type, 'closure');
  assert.equal(normalizeIdrive(null, AR_LANES), null);
  assert.equal(normalizeMdt(null, {}), null);
  assert.equal(normalizeHdot(null, { id: 'hidot' }), null);
});
