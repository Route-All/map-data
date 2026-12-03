import { test } from 'node:test';
import assert from 'node:assert/strict';
import { decodePolyline, normalizeArcadis, normalizeAlgo, arcadisSources, wzdxSources } from '../events.mjs';

test('decodePolyline reads Google\'s reference polyline and returns [] for garbage', () => {
  assert.deepEqual(decodePolyline('_p~iF~ps|U_ulLnnqC_mqNvxq`@'), [[-120.2, 38.5], [-120.95, 40.7], [-126.453, 43.252]]);
  assert.deepEqual(decodePolyline('_p~iF~'), []);
  assert.deepEqual(decodePolyline(null), []);
});

const CT = { id: 'ctroads', name: 'Connecticut DOT (CTroads)' };
const arcadis = (over = {}) => ({
  ID: 'E1', EventType: 'roadwork', Longitude: -72.68, Latitude: 41.76, LongitudeSecondary: -72.6, LatitudeSecondary: 41.8,
  RoadwayName: 'I-84', DirectionOfTravel: 'Eastbound', Description: 'Bridge work', StartDate: 1764763200,
  PlannedEndDate: 1764849600, LastUpdated: 1764760000, IsFullClosure: false, ...over,
});

test('normalizeArcadis keeps roadwork and closures only, with seconds turned into ms', () => {
  const r = normalizeArcadis(arcadis(), CT);
  assert.equal(r.id, 'ctroads:E1');
  assert.equal(r.type, 'work_zone');
  assert.equal(r.dir, 'eastbound');
  assert.equal(r.from, 1764763200000);
  assert.equal(r.to, 1764849600000);
  assert.deepEqual(r.line, [[-72.68, 41.76], [-72.6, 41.8]]);
  assert.equal(normalizeArcadis(arcadis({ EventType: 'accidentsAndIncidents' }), CT), null);
  assert.equal(normalizeArcadis(arcadis({ Longitude: 0 }), CT), null);
  const c = normalizeArcadis(arcadis({ EventType: 'closures', LongitudeSecondary: -72.68, LatitudeSecondary: 41.76 }), CT);
  assert.equal(c.type, 'closure');
  assert.equal(c.impact, 'all-lanes-closed');
  assert.equal(c.line, null);
});

test('normalizeArcadis prefers the encoded polyline over the two end points', () => {
  const r = normalizeArcadis(arcadis({ EncodedPolyline: '_p~iF~ps|U_ulLnnqC_mqNvxq`@' }), CT);
  assert.equal(r.line.length, 3);
  assert.deepEqual(r.line[0], [-120.2, 38.5]);
});

const algo = (lanes, over = {}) => ({
  id: 7, type: 'Roadwork', active: true, title: 'x', subTitle: 'I-65 NB', description: 'Resurfacing',
  startLocation: { longitude: -86.8, latitude: 33.5, routeDesignator: 'I-65', city: 'Birmingham', county: 'Jefferson' },
  endLocation: { longitude: -86.79, latitude: 33.52 },
  laneDirections: [{ direction: 'North', lanes }], start: '2026-12-03T10:00:00Z', end: '2026-12-04T10:00:00Z', ...over,
});

test('normalizeAlgo sets impact from the lanes and drops anything but active Roadwork', () => {
  assert.equal(normalizeAlgo(algo([{ state: 'Open' }, { state: 'Open' }])).impact, 'all-lanes-open');
  assert.equal(normalizeAlgo(algo([{ state: 'Closed' }, { state: 'Open' }])).impact, 'some-lanes-closed');
  const shut = normalizeAlgo(algo([{ state: 'Closed' }]));
  assert.equal(shut.impact, 'all-lanes-closed');
  assert.equal(shut.type, 'closure');
  assert.equal(shut.dir, 'northbound');
  assert.equal(shut.place, 'Birmingham, Jefferson County');
  assert.equal(shut.from, Date.parse('2026-12-03T10:00:00Z'));
  assert.equal(normalizeAlgo(algo([], { type: 'Crash' })), null);
  assert.equal(normalizeAlgo(algo([], { active: false })), null);
});

test('arcadisSources lists only sites with a key, and URL-encodes it', () => {
  const s = arcadisSources({ ctroads: 'a b/c' });
  assert.deepEqual(s.map((x) => x.id), ['ctroads']);
  assert.match(s[0].url, /\/api\/v2\/get\/event\?key=a%20b%2Fc&format=json$/);
  assert.deepEqual(arcadisSources({}), []);
});

test('wzdxSources puts each keyed feed\'s key where that feed expects it', () => {
  const keyed = (feedname, url) => ({ feedname, issuingorganization: feedname, url, active: true, needapikey: true });
  const reg = [
    keyed('vdot', 'https://va.example/workZone.json?token=INSERT-API-KEY-HERE'),
    keyed('ncdot', 'https://nc.example/wzdx'),
    keyed('nysdot', 'https://ny.example/wzdx'),
    keyed('wydot', 'https://wy.example/wzdx'),
  ];
  const out = Object.fromEntries(wzdxSources(reg, { vdot: '$2b$10$a/b.c', ncdot: 'k1', nysdot: 'b64' }).map((s) => [s.id, s]));
  assert.equal(out.vdot.url, 'https://va.example/workZone.json?token=%242b%2410%24a%2Fb.c');
  assert.equal(out.ncdot.url, 'https://nc.example/wzdx?key=k1');
  assert.deepEqual(out.nysdot.headers, { authorization: 'Basic b64' });
  assert.equal(out.wydot, undefined);
});
