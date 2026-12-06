import { test } from 'node:test';
import assert from 'node:assert/strict';
import { normalizeIdrive, normalizeMdt, normalizeHdot, normalizeNm, normalizeTdot, wzdxSources, normalizeWzdx, refreshEvents } from '../events.mjs';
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

test('Tennessee SmartWay: lanes blocked, full and flagged closures, both directions, and the road from the notice', () => {
  const src = { id: 'tdot-smartway', name: 'Tennessee DOT (SmartWay)' };
  const f = (p) => ({ geometry: { type: 'Point', coordinates: [-84.7219, 36.1309] }, properties: { ID: '1246202', EVENT_TYPE: 'Operations', EVENT_SUBTYPE: 'Bridge Repair',
    CD_DIRECTION: 'Westbound', HAS_CLOSURE: 1, VEHICLE_IMPACT: 'Westbound right lane (of 2 lanes) blocked, right shoulder blocked', OPPOSITE_VEHICLE_IMPACT: null,
    START_DATE: 1775813404000, END_DATE: null, REVISED_DATE: 1780637116000, COUNTY_NAME: 'Morgan',
    DESCRIPTION: 'State Route 62 WB in Morgan County - near LOG MILE 13 Bridge Repair reported at 04/10/2026', ...p } });
  const r = normalizeTdot(f({}), src);
  assert.equal(r.id, 'tdot-smartway:1246202');
  assert.equal(r.impact, 'some-lanes-closed');
  assert.equal(r.road, 'SR-62');
  assert.equal(r.dir, 'westbound');
  assert.equal(r.place, 'Morgan County');
  assert.equal(r.desc, 'State Route 62 WB in Morgan County - near LOG MILE 13 Bridge Repair reported at 04/10/2026');
  const i24 = normalizeTdot(f({ VEHICLE_IMPACT: 'Eastbound closed', OPPOSITE_VEHICLE_IMPACT: 'Westbound closed', DESCRIPTION: 'Interstate 24 EB and WB in Coffee County - Other Construction' }), src);
  assert.equal(i24.type, 'closure');
  assert.equal(i24.road, 'I-24');
  assert.equal(normalizeTdot(f({ VEHICLE_IMPACT: 'Southbound closed', DESCRIPTION: 'State Route 82 SB - Brush Removal with flagging operations' }), src).impact, 'alternating-one-way');
  assert.equal(normalizeTdot(f({ VEHICLE_IMPACT: 'Eastbound no lanes blocked', OPPOSITE_VEHICLE_IMPACT: 'Westbound closed' }), src).impact, 'all-lanes-closed');
  assert.equal(normalizeTdot(f({ VEHICLE_IMPACT: 'Eastbound no lanes blocked', OPPOSITE_VEHICLE_IMPACT: 'Westbound no lanes blocked' }), src).impact, null);
  assert.equal(normalizeTdot(f({ EVENT_TYPE: 'Incident' }), src), null);
  assert.equal(normalizeTdot(f({ ID: null }), src), null);
});

test('511SC: an Iteris construction point with no category and no dates, in Eastern time', () => {
  const src = { id: 'sc511-construction', name: 'South Carolina DOT (511SC)', zone: 'America/New_York', anyCategory: true };
  const r = normalizeMdt({ properties: { category: null, event_id: 'event_1181797', route: 'I-26', dir: 'E', headline: 'construction work',
    location_description: 'I-26E: between Exit 44 and MM 47', last_update: null }, geometry: { type: 'Point', coordinates: [-81.902026, 34.618491] } }, src);
  assert.equal(r.id, 'sc511-construction:event_1181797');
  assert.equal(r.dir, 'eastbound');
  assert.equal(r.road, 'I-26');
  assert.equal(r.from, null);
  assert.equal(r.desc, 'construction work');
  const et = normalizeMdt({ properties: { event_id: 'x', enhanced_report: 'Start Date: 1/5/2027 6:00 AM' }, geometry: { type: 'Point', coordinates: [-81.9, 34.6] } }, src);
  assert.equal(et.from, Date.parse('2027-01-05T11:00:00Z')); // 6:00 AM EST
});

test('Michigan: the RIDE URL asks for its one row, the key goes in api_key, and the one-element list is unwrapped', async () => {
  const reg = [{ feedname: 'mdot_4', issuingorganization: 'Michigan DOT', state: 'michigan', active: true, needapikey: true,
    url: { url: 'https://ride.example//api/v1/organization/x/dataset/work_zone_information/query?limit=200&_format=json' } }];
  const [mi] = wzdxSources(reg, { mdot_4: 'k3' });
  assert.equal(mi.url, 'https://ride.example/api/v1/organization/x/dataset/work_zone_information/query?limit=1&_format=json');
  assert.deepEqual(mi.headers, { api_key: 'k3' });
  const store = memoryStore();
  const fc = { type: 'FeatureCollection', features: [{ id: 'm1', properties: { core_details: { event_type: 'work-zone', road_names: ['I-75'], description: 'x' } },
    geometry: { type: 'LineString', coordinates: [[-83.03, 42.36], [-83.02, 42.37]] } }] };
  const fetchImpl = async (url) => String(url).includes('69qe-yiui') ? new Response(JSON.stringify(reg)) : String(url).includes('ride.example') ? new Response(JSON.stringify([fc])) : new Response('[]');
  await refreshEvents(store, { fetchImpl, keys: { mdot_4: 'k3' } });
  const cur = await store.getJson('events/v2/current.json');
  const f = (await store.getJson(cur.manifest)).feeds.mdot_4;
  assert.equal(f.status, 'fresh');
  assert.equal(f.count, 1);
  // Its publish time is read from the unwrapped collection's feed_info.
  const fc2 = { ...fc, road_event_feed_info: { update_date: '2026-12-04T00:00:00Z' } };
  const store2 = memoryStore();
  await refreshEvents(store2, { fetchImpl: async (url) => String(url).includes('69qe-yiui') ? new Response(JSON.stringify(reg)) : String(url).includes('ride.example') ? new Response(JSON.stringify([fc2])) : new Response('[]'), keys: { mdot_4: 'k3' } });
  const c2 = await store2.getJson('events/v2/current.json');
  assert.equal((await store2.getJson(c2.manifest)).feeds.mdot_4.sourcePublishedAt, '2026-12-04T00:00:00.000Z');
  // No limit in the registry URL: one is added.
  const [m2] = wzdxSources([{ ...reg[0], url: { url: 'https://ride.example/api/v1/q?_format=json' } }], { mdot_4: 'k3' });
  assert.equal(m2.url, 'https://ride.example/api/v1/q?_format=json&limit=1');
});

test('a TxDOT notice is published as plain lines, never with its <br/> tags', () => {
  // Live txdot_v4_2 closure, 2026-12-04 (US0059 northbound).
  const description = '- Alternating lanes closed.<br/>- Daytime closure only.<br/>- Motorists should expect delays.<br/><br/><br/>Mill and Inlay';
  const feat = { id: '38c35477-a568-5c56-a3f2-a54fca7b4b25', properties: { core_details: { description, road_names: ['US0059'], direction: 'northbound' }, vehicle_impact: 'all-lanes-closed' },
    geometry: { type: 'LineString', coordinates: [[-94.3, 31.5], [-94.3, 31.6]] } };
  assert.equal(normalizeWzdx(feat, { id: 'txdot_v4_2', name: 'Texas DOT' }).desc,
    '- Alternating lanes closed.\n- Daytime closure only.\n- Motorists should expect delays.\nMill and Inlay');
});
