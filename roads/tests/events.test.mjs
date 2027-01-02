import { test } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { execFileSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { buildGrid, encodeJson } from '../../format/stateBoundary.mjs';
import { usOnly, usRows, usLocator, wzdxSources, refreshEvents, OUTSIDE_US, morePages, normalizeMidrive, newestUpdate } from '../events.mjs';
import { memoryStore } from '../store.mjs';

const TILES = 'https://tiles.routeall.app';
// Rows as USDOT's registry has them (2026-11-26).
const reg = (feedname, state, url = `https://${feedname}.example/wzdx`) => ({ feedname, issuingorganization: feedname, state, url, active: true, needapikey: false });
const registry = [
  reg('wsdot', 'washington'), reg('necdot', 'New Hampshire, Vermont, Maine'),
  reg('quebec', 'n/a', 'https://quebec.gewi.com/wzdx/pull'), reg('pbs', 'n/a'), reg('CivicLink_CrewCast', 'n/a'),
];
const ids = (list) => list.map((s) => s.id);
// Stand-in for the state lines: the US is south of 45° N here (Quebec City 46.8° N, Ames 42° N).
const locate = async ([, lat]) => (Number.isFinite(lat) ? lat < 45 : null);
const QUEBEC = [-71.43886, 46.74985, -71.16176, 46.91896];
const row = (lon, lat) => ({ id: `${lon},${lat}`, lon, lat });

test('only a KNOWN_OUTSIDE feed is skipped: every other feed is fetched, with or without a previous manifest', () => {
  const { kept, skipped } = usOnly(wzdxSources(registry));
  assert.deepEqual(ids(kept), ['wsdot', 'necdot', 'pbs', 'CivicLink_CrewCast']);
  assert.deepEqual(skipped, { quebec: { name: 'Quebec City', state: 'n/a', bbox: QUEBEC, reason: OUTSIDE_US } });
});

test('a feed the registry places in US states is never skipped, even under a known non-US id', () => {
  const { kept, skipped } = usOnly(wzdxSources([reg('quebec', 'vermont')]));
  assert.deepEqual(ids(kept), ['quebec']);
  assert.deepEqual(skipped, {});
});

test('usRows drops events outside the US and keeps those it cannot place', async () => {
  assert.deepEqual(await usRows([row(-93.6, 42), row(-71.3, 46.8), row(NaN, NaN)], locate), { rows: [row(-93.6, 42), row(NaN, NaN)], dropped: 1 });
  assert.deepEqual(await usRows([], locate), { rows: [], dropped: 0 });
});

// A one-state US whose lines do not sit on the 0.25° grid, so a point beside them is read from the rings.
const US = [-100.1, 30.1, -90.1, 45.1];
function boundaryFiles() {
  const [w, s, e, n] = US;
  // A kink on the east line at 40.1° N, so its cell holds a real line (a straight cut would read as a whole cell).
  const { index, blocks } = buildGrid([{ code: 'XX', polygons: [[[[w, s], [e, s], [-90.12, 40.1], [e, n], [w, n]]]] }]);
  const files = new Map();
  const put = (v) => { const bytes = encodeJson(v), key = `boundaries/v1/objects/${files.size}.json.gz`; files.set(key, bytes); return { key }; };
  const manifest = { schema: 1, index: put(index), blocks: Object.fromEntries(Object.entries(blocks).map(([k, b]) => [k, put(b)])) };
  files.set('boundaries/v1/m.json', JSON.stringify(manifest));
  files.set('boundaries/v1/current.json', JSON.stringify({ manifest: 'boundaries/v1/m.json' }));
  return files;
}
const fakeFetch = (files, log = []) => async (url) => {
  const key = String(url).replace(`${TILES}/`, '').replace(/\?t=\d+$/, '');
  log.push(String(url));
  const body = files.get(key) ?? files.get(String(url));
  return body === undefined ? new Response('not found', { status: 404 }) : new Response(body);
};

test('usLocator reads the published state lines: inside, outside, across a border river, territories', async () => {
  const at = await usLocator(fakeFetch(boundaryFiles()));
  assert.equal(await at([-95, 40]), true); // a whole cell
  assert.equal(await at([-90.15, 40.1]), true); // inside, in a cell the line crosses
  assert.equal(await at([-90.09, 40.1]), false); // 2.5 km across the line (Windsor across the Detroit River)
  assert.equal(await at([-75, 50]), false); // no US cell at all
  assert.equal(await at([-66.1, 18.45]), true); // San Juan, Puerto Rico
  assert.equal(await usLocator(async () => new Response('', { status: 503 })), null);
});

const feed = (...points) => JSON.stringify({ features: points.map((coordinates, i) => ({ id: `e${i}`, type: 'Feature', geometry: { type: 'Point', coordinates },
  properties: { core_details: { event_type: 'work-zone', road_names: ['X'] } } })) });

const REGISTRY_URL = 'https://data.transportation.gov/resource/69qe-yiui.json?$limit=500';
const run = async (store, files, now, log = []) => store.getJson((await refreshEvents(store, { fetchImpl: fakeFetch(files, log), now })).manifest);
const NOW = Date.parse('2026-11-26T18:17:00Z'), HOUR = 3_600_000;

test('refreshEvents drops events outside the US before storing them; only Quebec is skipped, never fetched', async () => {
  const files = boundaryFiles();
  files.set(REGISTRY_URL, JSON.stringify([reg('usfeed', 'n/a'), reg('cafeed', 'n/a'), reg('mixfeed', 'n/a'),
    reg('quebec', 'n/a', 'https://quebec.gewi.com/wzdx/pull'), reg('empty', 'n/a')]));
  files.set('https://usfeed.example/wzdx', feed([-95, 40]));
  files.set('https://cafeed.example/wzdx', feed([-75, 50], [-75.1, 50.1]));
  files.set('https://mixfeed.example/wzdx', feed([-96, 41], [-76, 51]));
  files.set('https://empty.example/wzdx', JSON.stringify({ features: [] }));
  const store = memoryStore(), log = [];
  const m = await run(store, files, NOW, log);
  assert.deepEqual(Object.keys(m.skipped), ['quebec']);
  assert.ok(!log.some((u) => u.includes('quebec')), 'Quebec is never fetched');
  assert.equal(m.count, 2); // usfeed's event and mixfeed's US one
  // No Canadian event, total or bbox is stored: the snapshot, total and bbox are of the US events only.
  assert.deepEqual(await store.getJson(m.feeds.cafeed.normalizedObjectKey), []);
  assert.equal(m.feeds.cafeed.total, 0);
  assert.equal(m.feeds.cafeed.bbox, null);
  assert.deepEqual((await store.getJson(m.feeds.mixfeed.normalizedObjectKey)).map((r) => [r.lon, r.lat]), [[-96, 41]]);
  assert.deepEqual(m.feeds.mixfeed.bbox, [-96, 41, -96, 41]);
  // Next hour every feed but Quebec is fetched again, cafeed included.
  log.length = 0;
  const m2 = await run(store, files, NOW + HOUR, log);
  assert.ok(log.some((u) => u.includes('cafeed')) && !log.some((u) => u.includes('quebec')));
  assert.deepEqual(Object.keys(m2.skipped), ['quebec']);
  assert.ok(m2.feeds.cafeed && m2.feeds.empty);
});

test('a US feed whose only event is one bad [0,0] reading is kept and comes back the next hour', async () => {
  const files = boundaryFiles();
  files.set(REGISTRY_URL, JSON.stringify([reg('pbs', 'n/a')]));
  files.set('https://pbs.example/wzdx', feed([0, 0]));
  const store = memoryStore();
  const m1 = await run(store, files, NOW);
  assert.ok(m1.feeds.pbs, 'still a feed');
  assert.equal(m1.feeds.pbs.count, 0);
  assert.equal(m1.skipped.pbs, undefined);
  files.set('https://pbs.example/wzdx', feed([-93.6, 42.0]));
  const m2 = await run(store, files, NOW + HOUR);
  assert.equal(m2.feeds.pbs.count, 1);
});

test('with the state lines unreadable, a changed "n/a" feed keeps its last checked snapshot (Retained)', async () => {
  const files = boundaryFiles();
  files.set(REGISTRY_URL, JSON.stringify([reg('mixfeed', 'n/a')]));
  files.set('https://mixfeed.example/wzdx', feed([-96, 41]));
  const store = memoryStore();
  await run(store, files, NOW);
  for (const k of [...files.keys()]) if (k.startsWith('boundaries/')) files.delete(k);
  files.set('https://mixfeed.example/wzdx', feed([-96, 41], [-76, 51]));
  const m = await run(store, files, NOW + HOUR);
  assert.equal(m.feeds.mixfeed.status, 'retained');
  assert.deepEqual((await store.getJson(m.feeds.mixfeed.normalizedObjectKey)).map((r) => [r.lon, r.lat]), [[-96, 41]]);
});

// A manifest from before the US filter (#40): mixfeed's snapshot holds a Canadian event and has no `usChecked`.
async function legacyStore(files) {
  files.set(REGISTRY_URL, JSON.stringify([reg('mixfeed', 'n/a')]));
  files.set('https://mixfeed.example/wzdx', feed([-96, 41], [-76, 51]));
  const store = memoryStore();
  await run(store, files, NOW);
  const pointer = await store.getJson('events/v2/current.json'), m = await store.getJson(pointer.manifest);
  const [us] = await store.getJson(m.feeds.mixfeed.normalizedObjectKey);
  store.objects.set('events/v2/objects/legacy.json', Buffer.from(JSON.stringify([us, { ...us, id: 'ca', lon: -76, lat: 51 }])));
  const { usChecked, ...old } = m.feeds.mixfeed;
  assert.equal(usChecked, true);
  m.feeds.mixfeed = { ...old, normalizedObjectKey: 'events/v2/objects/legacy.json', total: 2 };
  store.objects.set(pointer.manifest, Buffer.from(JSON.stringify(m)));
  return store;
}

test('a snapshot stored before the US filter is filtered when reloaded: unchanged, retained, or Unavailable with the lines unreadable', async () => {
  // The same bytes again (unchanged): reloaded, filtered, stored again with its total and bbox.
  let files = boundaryFiles(), store = await legacyStore(files);
  const m1 = await run(store, files, NOW + HOUR);
  assert.equal(m1.feeds.mixfeed.status, 'fresh');
  assert.deepEqual((await store.getJson(m1.feeds.mixfeed.normalizedObjectKey)).map((r) => [r.lon, r.lat]), [[-96, 41]]);
  assert.deepEqual([m1.feeds.mixfeed.total, m1.feeds.mixfeed.bbox, m1.feeds.mixfeed.usChecked, m1.count], [1, [-96, 41, -96, 41], true, 1]);
  // The feed down (retained): last run's snapshot, filtered.
  files = boundaryFiles(); store = await legacyStore(files);
  files.delete('https://mixfeed.example/wzdx');
  const m2 = await run(store, files, NOW + HOUR);
  assert.equal(m2.feeds.mixfeed.status, 'retained');
  assert.deepEqual((await store.getJson(m2.feeds.mixfeed.normalizedObjectKey)).map((r) => [r.lon, r.lat]), [[-96, 41]]);
  assert.equal(m2.count, 1);
  // The state lines unreadable: never checked, so not served.
  files = boundaryFiles(); store = await legacyStore(files);
  for (const k of [...files.keys()]) if (k.startsWith('boundaries/')) files.delete(k);
  const m3 = await run(store, files, NOW + HOUR);
  assert.equal(m3.feeds.mixfeed.status, 'unavailable');
  assert.equal(m3.count, 0);
});

test('freshness warns when the manifest has no registry copy, rather than checking nothing in silence', () => {
  const at = new Date().toISOString();
  const out = freshness({
    'events/v2/manifests/b.json': { builtAt: at, registry: { status: 'unavailable', error: 'HTTP 503' }, feeds: { kept: { lastValidatedAt: at, total: 1 } }, skipped: {} },
    'events/v2/current.json': { manifest: 'events/v2/manifests/b.json' },
  });
  assert.match(out, /WARN events: the manifest has no registry copy \(HTTP 503\); lost feeds not checked/);
  assert.doesNotMatch(out, /ALERT events/); // a warning, not an alert
});

function freshness(files) {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'freshness-'));
  for (const [k, v] of Object.entries(files)) { fs.mkdirSync(path.dirname(path.join(dir, k)), { recursive: true }); fs.writeFileSync(path.join(dir, k), JSON.stringify(v)); }
  let out = '';
  try { out = execFileSync(process.execPath, [fileURLToPath(new URL('../freshness.mjs', import.meta.url)), dir]).toString(); } catch (e) { out = e.stdout.toString(); }
  fs.rmSync(dir, { recursive: true, force: true });
  return out;
}

test('freshness alerts on an active registry feed that is neither fetched nor skipped, and on an odd skip', () => {
  const at = new Date().toISOString();
  const out = freshness({
    'events/v2/objects/reg.json': [reg('kept', 'texas'), reg('lost', 'texas'), reg('quebec', 'n/a'),
      { ...reg('retired', 'ohio'), active: false }, { ...reg('keyed', 'ohio'), needapikey: true }],
    'events/v2/manifests/b.json': { builtAt: at, registry: { objectKey: 'events/v2/objects/reg.json' },
      feeds: { kept: { lastValidatedAt: at, total: 1 } }, skipped: { quebec: { reason: OUTSIDE_US }, odd: { reason: 'something else' } } },
    'events/v2/current.json': { manifest: 'events/v2/manifests/b.json' },
  });
  assert.match(out, /ALERT events\/lost: active in the registry, neither fetched nor skipped/);
  assert.match(out, /ALERT events\/odd: skipped \(something else\)/);
  assert.doesNotMatch(out, /events\/(quebec|retired|keyed|kept)/);
});

test('morePages: a first page is flagged, a whole feed is not (feed audit, 2026-12-12)', () => {
  const fc = (n) => ({ type: 'FeatureCollection', features: Array.from({ length: n }, () => ({})) });
  // CDOT sends next-offset on every answer: under its page size the feed is whole.
  assert.equal(morePages({ json: fc(298), paging: { pageSize: 300 } }), null);
  assert.equal(morePages({ json: fc(300), paging: { pageSize: 300 } }), 'a full page of 300');
  assert.equal(morePages({ json: fc(18), paging: { token: true } }), 'X-Continuation-Token');
  assert.equal(morePages({ json: { ...fc(5), links: [{ rel: 'next', href: 'x' }] }, paging: {} }), 'a next link');
  assert.equal(morePages({ json: fc(4982), paging: {} }), null);
  // MDOT RIDE's collection wrapped in a one-element list is counted by its features.
  assert.equal(morePages({ json: [fc(300)], paging: { pageSize: 300 } }), 'a full page of 300');
  // An unchanged first page (no body) is still flagged by its headers.
  assert.equal(morePages({ json: null, paging: { token: true } }), 'X-Continuation-Token');
  assert.equal(morePages({ json: null, paging: {} }), null);
});

test('an ArcGIS layer is read page by page: TDOT 2,500 closures in pages of 2,000, with or without the flag (2027-01-02)', async () => {
  const TDOT = 'https://spatial.tdot.tn.gov/arcgis/rest/services/Smartway/Smartway_Events/MapServer/0/query';
  const closure = (n) => ({ type: 'Feature', geometry: { type: 'Point', coordinates: [-95, 40] },
    properties: { OBJECTID: n, ID: n, EVENT_TYPE: 'Operations', DESCRIPTION: `Closure ${n}` } });
  const all = Array.from({ length: 2500 }, (_, i) => closure(i + 1));
  for (const flag of [true, false]) {
    const files = boundaryFiles(), log = [];
    files.set(REGISTRY_URL, JSON.stringify([]));
    const base = fakeFetch(files, log);
    const fetchImpl = async (url) => {
      if (!String(url).startsWith(TDOT)) return base(url);
      log.push(String(url));
      const q = new URL(url).searchParams, at = Number(q.get('resultOffset')), size = Number(q.get('resultRecordCount'));
      assert.equal(q.get('orderByFields'), 'OBJECTID', 'pages are asked for in a stable order');
      const page = all.slice(at, at + size);
      return new Response(JSON.stringify({ type: 'FeatureCollection', features: page,
        ...(flag && at + size < all.length && { properties: { exceededTransferLimit: true } }) }));
    };
    const store = memoryStore();
    const m = await store.getJson((await refreshEvents(store, { fetchImpl, now: NOW })).manifest);
    const tn = m.feeds['tdot-smartway'];
    assert.equal(tn.status, 'fresh', `flag ${flag}: ${tn.error}`);
    assert.equal(tn.total, 2500, `flag ${flag}: every page is read`);
    assert.equal(tn.coverage, 'complete');
    assert.deepEqual(log.filter((u) => u.startsWith(TDOT)).map((u) => new URL(u).searchParams.get('resultOffset')), ['0', '2000'],
      'a short last page ends the read');
  }
});

test('morePages: a feed that counts more than it sent is flagged; the count it matches is not', () => {
  const fc = (n) => ({ features: Array.from({ length: n }, (_, i) => ({ id: String(i) })) });
  assert.equal(morePages({ json: fc(154), paging: { total: 154 } }), null);
  assert.equal(morePages({ json: fc(100), paging: { total: 154 } }), '100 of the 154 it counts');
  assert.equal(morePages({ json: null, paging: { total: 154 } }), null, 'an unchanged body is not recounted');
});

// A MiDrive construction row as MDOT serves it (2027-01-02).
const MIDRIVE_URL = 'https://mdotjboss.state.mi.us/MiDrive/construction/list/loadConstruction';
const midriveRow = (id, lat, lon) => ({ route: 'WB I-96', county: 'Wayne', type: 'some-lanes-closed',
  description: `WB I-96 from Fullerton St to Greenfield Rd shoulder closure <a href="/MiDrive/map?constZone=true&lat=${lat}&lon=${lon}&zoom=15&id=${id}"target="_blank">Go to</a>`,
  startDate: "<span class='data-table-hidden-date'>20261116</span>11/16/2026", endDate: "<span class='data-table-hidden-date'>20270115</span>01/15/2027" });

test('normalizeMidrive: the point, id, road, direction and Michigan days from a MiDrive row (2027-01-02)', () => {
  const r = normalizeMidrive(midriveRow('ETX-23193', 42.379367, -83.192139), { id: 'midrive', name: 'Michigan DOT (MiDrive)' });
  assert.equal(r.id, 'midrive:ETX-23193');
  assert.deepEqual([r.lon, r.lat, r.line], [-83.19214, 42.37937, null]);
  assert.deepEqual([r.road, r.dir, r.impact, r.place], ['I-96', 'westbound', 'some-lanes-closed', 'Wayne County']);
  assert.equal(r.desc, 'WB I-96 from Fullerton St to Greenfield Rd shoulder closure');
  assert.equal(new Date(r.from).toISOString(), '2026-11-16T05:00:00.000Z'); // midnight in Detroit (EST)
  assert.equal(new Date(r.to).toISOString(), '2027-01-16T04:59:59.999Z'); // end of 01-15 in Detroit
  assert.equal(normalizeMidrive({ ...midriveRow('x', 1, 2), description: 'no link' }, { id: 'midrive' }), null);
});

test('MiDrive stands in for RIDE only while RIDE is not fresh, never both on the map (Cloudflare 526, 2027-01-01)', async () => {
  const files = boundaryFiles();
  files.set(REGISTRY_URL, JSON.stringify([reg('mdot_4', 'michigan')]));
  files.set('https://mdot_4.example/wzdx', feed([-95, 40]));
  files.set(MIDRIVE_URL, JSON.stringify([midriveRow('ETX-1', 40.001, -95.001)]));
  const store = memoryStore();
  const m1 = await run(store, files, Date.parse('2026-12-20T12:00:00Z'));
  assert.equal(m1.feeds.mdot_4.status, 'fresh');
  assert.deepEqual([m1.feeds.mdot_4.count, m1.feeds.midrive.count], [1, 0], 'RIDE up: MiDrive hidden');
  assert.deepEqual(m1.feeds.midrive.standsInFor, { feed: 'mdot_4', active: false });
  files.delete('https://mdot_4.example/wzdx'); // RIDE answers 404 now
  const m2 = await run(store, files, Date.parse('2026-12-20T13:00:00Z'));
  assert.equal(m2.feeds.mdot_4.status, 'retained');
  assert.deepEqual([m2.feeds.mdot_4.count, m2.feeds.midrive.count], [0, 1], 'RIDE down: MiDrive replaces its last copy');
  assert.deepEqual(m2.feeds.midrive.standsInFor, { feed: 'mdot_4', active: true });
});

test('newestUpdate is the latest upd of a feed, or null when none says', () => {
  assert.equal(newestUpdate([{ upd: Date.parse('2026-12-16T17:55:54Z') }, { upd: Date.parse('2026-12-01T00:00:00Z') }, { upd: null }]), '2026-12-16T17:55:54.000Z');
  assert.equal(newestUpdate([{ upd: null }, {}]), null);
  assert.equal(newestUpdate([]), null);
});

test('freshness alerts on a feed that answers but has not changed in 7 days (DriveTexas, 2026-12-16), warns under 20 events', () => {
  const at = new Date().toISOString(), days = (n) => new Date(Date.now() - n * 86_400_000).toISOString();
  const out = freshness({
    'events/v2/manifests/b.json': { builtAt: at, registry: { objectKey: 'events/v2/objects/reg.json' }, skipped: {}, feeds: {
      txdot_v4_2: { status: 'fresh', lastValidatedAt: at, total: 2107, newestUpdate: days(16.6) },
      ak511: { status: 'fresh', lastValidatedAt: at, total: 6, newestUpdate: days(15.4) },
      odot: { status: 'fresh', lastValidatedAt: at, total: 76, newestUpdate: days(3.8) },
      austin: { status: 'fresh', lastValidatedAt: at, total: 2980, newestUpdate: null },
      mdot_4: { status: 'retained', lastValidatedAt: days(1.5), total: 95, error: 'HTTP 526', newestUpdate: days(1.5) },
      midrive: { status: 'fresh', lastValidatedAt: at, total: 95, newestUpdate: null, standsInFor: { feed: 'mdot_4', active: true } },
    } },
    'events/v2/objects/reg.json': [],
    'events/v2/current.json': { manifest: 'events/v2/manifests/b.json' },
  });
  assert.match(out, /ALERT events\/txdot_v4_2: answers, but none of its 2107 events has changed since .* \(16\.6 days\)/);
  assert.match(out, /WARN events\/ak511: answers, but none of its 6 events/);
  assert.match(out, /WARN events\/mdot_4: last checked 36\.0 h ago \(HTTP 526\); midrive stands in/);
  assert.doesNotMatch(out, /ALERT events\/(ak511|odot|austin|mdot_4|midrive)/);
});
