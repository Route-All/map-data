// Live road work and closures for the map, from public DOT feeds. The Road Work workflow runs it
// on a schedule (hourly at :17 from the public data repo); every run, manual or scheduled, goes
// through this one entry and the dataset's lock (store.mjs):
//   node events.mjs <dir>     the same files, into a folder for testing
//   R2_S3_ENDPOINT=… R2_ACCESS_KEY_ID=… R2_SECRET_ACCESS_KEY=… node events.mjs     R2 (production)
//   ROLLBACK=1 …              allows publishing over a newer manifest
//   CLOUDFLARE_API_TOKEN=… CLOUDFLARE_ACCOUNT_ID=… node events.mjs     LEGACY: the old app workflow's
//                             REST path, with no lock and no clean-up, until the public repo takes over
//
// Sources, all free and keyless (docs/operations/ROADS.md lists them and the keyed ones to add):
// - Every active WZDx feed in USDOT's registry that needs no key (about 22 states). WZDx is the
//   national work-zone standard, so one parser reads them all.
// - Caltrans' Lane Closure System for California's 12 districts, in Caltrans' own format.
//
// Each run, per feed: fetch (ETag / Last-Modified, or the same bytes, mean unchanged), and keep the
// feed's FULL normalized snapshot (every event, future ones too) as an immutable object. An
// unchanged feed reloads its snapshot and a failed one keeps its previous snapshot and its old
// validation time; a feed with no snapshot yet is Unavailable, never an empty healthy feed. Then
// the display window (under way, or starting within AHEAD_MS) is applied to every snapshot EVERY
// run, so planned work appears on time even when the feed's bytes never change.
//
// Output (v2): events/v2/objects/<sha256>.json (snapshots and 0.5° tiles; a hash path never
// changes bytes), then events/v2/manifests/<time>-<hash>.json (coverage per feed and tile), and
// events/v2/current.json LAST. Mark-and-sweep clean-up runs in the same lock (collectGarbage).
// v1 (events/current.json + events/t/<row>_<col>.json, read by older app versions) is written from
// the same rows after v2. v1 still overwrites stable paths, so an old index can meet a newer tile.

import { sha256, pool } from './store.mjs';
import { stateAt, decodeJson } from '../format/stateBoundary.mjs';
import { STATE_CODES } from './pois.mjs';

const REGISTRY = 'https://data.transportation.gov/resource/69qe-yiui.json?$limit=500';
const CALTRANS = Array.from({ length: 12 }, (_, i) =>
  `https://cwwp2.dot.ca.gov/data/d${i + 1}/lcs/lcsStatusD${String(i + 1).padStart(2, '0')}.json`);
// Statewide WZDx feeds that work without a key but are missing from USDOT's registry (found
// 2026-10-21 on the states' 511 sites). Arizona's registry entry is only Maricopa County.
const EXTRA_WZDX = [
  { feedname: 'az511', issuingorganization: 'Arizona DOT', url: 'https://az511.com/api/wzdx', state: 'arizona', active: 'true', needapikey: 'false' },
  { feedname: 'nvroads', issuingorganization: 'Nevada DOT', url: 'https://www.nvroads.com/api/wzdx', state: 'nevada', active: 'true', needapikey: 'false' },
];
// States whose 511 site runs on Arcadis' platform. Their keyless /api/wzdx answers an empty feed (the state has not turned
// WZDx export on, 2026-12-03), so these are read from the platform's developer API, one free key per site
// (`/api/v2/get/event`, 10 calls a minute). A site with no key in ROADWORK_KEYS (id → key) is skipped. 511PA issues no keys:
// PennDOT's feed is its RCRS API (penndotSources, below).
export const ARCADIS_511 = [
  { id: 'ga511', name: 'Georgia DOT (511GA)', state: 'georgia', host: 'https://511ga.org' },
  { id: 'ctroads', name: 'Connecticut DOT (CTroads)', state: 'connecticut', host: 'https://ctroads.org' },
  { id: 'udot511', name: 'Utah DOT (UDOT Traffic)', state: 'utah', host: 'https://udottraffic.utah.gov' },
  { id: 'la511', name: 'Louisiana DOTD (511LA)', state: 'louisiana', host: 'https://www.511la.org' },
  { id: 'ak511', name: 'Alaska DOT&PF (511AK)', state: 'alaska', host: 'https://511.alaska.gov' },
];
// Alabama DOT's ALGO Traffic: keyless JSON of its traffic events, roadwork among them (not WZDx).
const ALGO = { id: 'algo', name: 'Alabama DOT (ALGO Traffic)', state: 'alabama', url: 'https://api.algotraffic.com/v4.0/TrafficEvents' };
// MDOT's MiDrive construction list: keyless JSON, the same work zones as RIDE (95 and 95, 2027-01-02) but one point each.
// It stands in for RIDE (mdot_4) only while RIDE is not fresh: RIDE's origin certificate failed (Cloudflare 526) from
// 2027-01-01 22:17 UTC. See STAND_INS.
const MIDRIVE = { id: 'midrive', name: 'Michigan DOT (MiDrive)', state: 'michigan', url: 'https://mdotjboss.state.mi.us/MiDrive/construction/list/loadConstruction' };
const IDRIVE = 'https://layers.idrivearkansas.com';
const HDOT_SECTIONS = 'https://services.arcgis.com/HQ0xoN0EzDPBOEci/arcgis/rest/services/Lane_Closure_WFL1_View_NoEd/FeatureServer/0/query';
const HDOT_PAGE_SIZE = 2000;
const HDOT_QUERY = new URLSearchParams({
  // The public map filters on Active and DIRPInfo. Keep enough future work for the display window to roll if a refresh fails.
  where: "Active = 1 AND DIRPInfo = 'Yes' AND beginDate <> enDate AND enDate >= CURRENT_TIMESTAMP AND beginDate <= CURRENT_TIMESTAMP + INTERVAL '2' DAY",
  outFields: 'OBJECTID,globalid,Route,RoadName,direct,CloseFact,ClosureSide,beginDate,enDate,EditDate,Island,DirPRemarks,Remarks',
  // A stable order, so resultOffset pages neither skip nor repeat a closure (arcgisBody).
  outSR: '4326', resultRecordCount: String(HDOT_PAGE_SIZE), orderByFields: 'OBJECTID', f: 'geojson',
});
const TDOT_EVENTS = 'https://spatial.tdot.tn.gov/arcgis/rest/services/Smartway/Smartway_Events/MapServer/0/query';
const TDOT_QUERY = new URLSearchParams({ where: "EVENT_TYPE = 'Operations'", outFields: '*', outSR: '4326', resultRecordCount: '2000', orderByFields: 'OBJECTID', f: 'geojson' });
const PUBLIC_ROADWORK = [
  { id: 'nmroads', name: 'New Mexico DOT (NMRoads)', state: 'new-mexico', url: 'https://nmroads.com/nmroads.json', normalize: normalizeNm },
  { id: 'ar-full-closures', name: 'Arkansas DOT (IDrive Arkansas)', state: 'arkansas', url: `${IDRIVE}/closures.geojson`, normalize: normalizeIdrive },
  { id: 'ar-lane-closures', name: 'Arkansas DOT (IDrive Arkansas)', state: 'arkansas', url: `${IDRIVE}/laneclosures.geojson`, normalize: normalizeIdrive },
  { id: 'mdt-construction', name: 'Montana DOT', state: 'montana', url: 'https://mt.cdn.iteris-atis.com/geojson/icons/metadata/icons.construction.geojson', normalize: normalizeMdt },
  { id: 'hidot', name: 'Hawaii DOT', state: 'hawaii', url: `${HDOT_SECTIONS}?${HDOT_QUERY}`, normalize: normalizeHdot, arcgis: true },
  // TDOT's public SmartWay layer: road work ('Operations') as points, keyless. Partial until TDOT's OpenData key (`tdot`) comes.
  { id: 'tdot-smartway', name: 'Tennessee DOT (SmartWay)', state: 'tennessee', url: `${TDOT_EVENTS}?${TDOT_QUERY}`, normalize: normalizeTdot, arcgis: true },
  // 511SC publishes construction as Iteris icons, like Montana's, in Eastern time and with no category field.
  { id: 'sc511-construction', name: 'South Carolina DOT (511SC)', state: 'south-carolina', url: 'https://sc.cdn.iteris-atis.com/geojson/icons/metadata/icons.construction.geojson',
    normalize: normalizeMdt, zone: 'America/New_York', anyCategory: true },
];
// RouteAll is US-only (owner, 2026-11-26): nothing outside the US is published. The registry's `state`
// field names a feed's jurisdiction ("texas", "New Hampshire, Vermont, Maine"). A feed it does not place
// ("n/a", "nps") is checked event by event against the Census state lines this repo publishes, before
// its snapshot is stored: events proven outside the US are dropped (and warned about), the feed itself
// stays and is fetched again next hour, so one bad reading never loses a US feed. Only KNOWN_OUTSIDE
// feeds are skipped without a fetch (`skipped` in the manifest). Quebec City ("n/a") was the first:
// its server stopped answering on 2026-11-24 and Freshness failed on it.
const US_NAMES = new Set([...Object.keys(STATE_CODES), 'puerto-rico', 'guam', 'us-virgin-islands', 'american-samoa', 'northern-mariana-islands']);
const TILES = 'https://tiles.routeall.app';
export const OUTSIDE_US = 'outside the US';
// Quebec City as last seen (2026-11-24, before #39 stopped fetching it), so a run with no record of it skips it too.
const KNOWN_OUTSIDE = { quebec: { name: 'Quebec City', state: 'n/a', bbox: [-71.43886, 46.74985, -71.16176, 46.91896], reason: OUTSIDE_US } };
// The Census grid holds the 50 states and DC only (boundaries.mjs). ponytail: territories as boxes
// (PR, USVI, Guam, CNMI, American Samoa), [west, south, east, north]. The USVI box also takes in the
// British Virgin Islands (Tortola), which errs toward keeping; the others hold no foreign land.
const TERRITORIES = [[-67.95, 17.88, -65.22, 18.53], [-65.09, 17.67, -64.56, 18.42], [144.61, 13.23, 144.96, 13.66],
  [144.88, 14.1, 146.08, 20.56], [-171.1, -14.6, -168.1, -11.0]];
export const PER_DEGREE = 2;
const HOUR = 3_600_000;
// Planned work that has not started yet is shown this far ahead, so a driver planning tonight's
// run sees the overnight closure.
const AHEAD_MS = 24 * HOUR;
const MAX_POINTS = 40;

const r5 = (x) => Math.round(x * 1e5) / 1e5;
const ENTITIES = { amp: '&', lt: '<', gt: '>', quot: '"', apos: "'", nbsp: ' ' };
/**
 * A state's notice as plain lines (the app's feedText, services/roadEvents.ts). TxDOT's WZDx text is HTML ("- Alternating
 * lanes closed.<br/>- Daytime closure only."): <br> and block ends become line breaks, other tags go, entities are
 * decoded after the tags are gone (so "&lt;b&gt;" stays the text "<b>"), blank lines and runs of spaces collapse.
 */
export function feedText(raw) {
  if (!raw) return null;
  const text = String(raw)
    .replace(/<br\s*\/?>|<\/(?:p|div|li|tr|h[1-6])\s*>/gi, '\n')
    .replace(/<\/?[a-z][^>]*>|<!--[\s\S]*?-->/gi, '')
    .replace(/&(#x[0-9a-f]+|#\d+|[a-z]+);/gi, (m, e) => {
      const code = e[0] !== '#' ? null : e[1] === 'x' || e[1] === 'X' ? parseInt(e.slice(2), 16) : parseInt(e.slice(1), 10);
      if (code === null) return ENTITIES[e.toLowerCase()] ?? m;
      return code > 0 && code <= 0x10ffff ? String.fromCodePoint(code) : m;
    })
    .split('\n').map((l) => l.replace(/[ \t\u00a0]+/g, ' ').trim()).filter(Boolean).join('\n');
  return text || null;
}
// Plain text first; long descriptions then end on a whole word with an ellipsis, never mid-word.
const clip = (raw, max = 280) => {
  const text = feedText(raw);
  return !text ? null : text.length <= max ? text : `${text.slice(0, max).replace(/\s+\S*$/, '')}…`;
};
const time = (s) => { const t = Date.parse(s ?? ''); return Number.isFinite(t) ? t : null; };

/** Points of any WZDx geometry, thinned to at most MAX_POINTS for the map's line. */
export function linePoints(geometry) {
  const g = geometry ?? {};
  const pts = g.type === 'Point' ? [g.coordinates]
    : g.type === 'LineString' || g.type === 'MultiPoint' ? g.coordinates
    : g.type === 'MultiLineString' ? g.coordinates.flat() : [];
  const ok = pts.filter((p) => Array.isArray(p) && Number.isFinite(p[0]) && Number.isFinite(p[1])
    && Math.abs(p[0]) <= 180 && Math.abs(p[1]) <= 90);
  if (ok.length <= MAX_POINTS) return ok.map(([x, y]) => [r5(x), r5(y)]);
  const step = (ok.length - 1) / (MAX_POINTS - 1);
  return Array.from({ length: MAX_POINTS }, (_, i) => ok[Math.round(i * step)]).map(([x, y]) => [r5(x), r5(y)]);
}

// What the work does to traffic, as WZDx's own vehicle_impact codes (the app words them). Caltrans
// closures are mapped onto the same codes, plus ramp-closed.
const IMPACTS = new Set(['all-lanes-closed', 'some-lanes-closed', 'some-lanes-closed-merge-left', 'some-lanes-closed-merge-right',
  'some-lanes-closed-split', 'alternating-one-way', 'flagging', 'temporary-traffic-signal', 'all-lanes-open']);
const impactCode = (v) => (IMPACTS.has(v) ? (v.startsWith('some-lanes-closed') ? 'some-lanes-closed' : v) : null);

/**
 * Shown now: not over, and under way or starting within AHEAD_MS. A Caltrans closure the crew has
 * set up (`placed`) is shown whatever its planned start. Applied to the stored snapshots every run.
 */
export const inWindow = (r, now) => (r.to === null || r.to >= now) && (r.placed || r.from === null || r.from <= now + AHEAD_MS);

/**
 * One WZDx v4 feature → an event row, whatever its dates (inWindow decides when it shows), or null
 * when it is finished, cancelled or a detour (the road it avoids is already shown). Work with every
 * lane open is kept: shoulder work and narrowed lanes still matter to an oversize load.
 */
export function normalizeWzdx(feature, source) {
  const p = feature?.properties ?? {};
  const core = p.core_details ?? p;
  if (core.event_type && core.event_type !== 'work-zone') return null;
  if (['completed', 'cancelled'].includes(p.event_status)) return null;
  const from = time(p.start_date), to = time(p.end_date);
  const line = linePoints(feature.geometry);
  if (!line.length) return null;
  const road = (core.road_names ?? []).filter(Boolean).join(' / ') || null;
  // NJIT marks even closures described in the notice as all-lanes-open. Show the notice without that label.
  const impact = source.id === 'njdot' && p.vehicle_impact === 'all-lanes-open' ? null : impactCode(p.vehicle_impact);
  return {
    id: `${source.id}:${feature.id ?? p.id ?? `${line[0]}`}`,
    type: p.vehicle_impact === 'all-lanes-closed' ? 'closure' : 'work_zone',
    // A direction listing several ('northbound, southbound', New Mexico) means both: no single direction.
    road, dir: core.direction && core.direction !== 'unknown' && !String(core.direction).includes(',') ? core.direction : null,
    desc: clip(String(core.description ?? '').trim()),
    impact, lanes: null,
    from, to, src: source.name, lon: line[0][0], lat: line[0][1], line: line.length > 1 ? line : null,
    // When the state last changed this event, and where it is in words, for the detail sheet.
    upd: time(core.update_date ?? p.update_date), place: null,
  };
}

/**
 * One Caltrans LCS record → an event row. 1097 means the crew has set the closure up, 1098 that
 * it has been picked up, 1022 that it was cancelled; a closure not yet set up is shown only when
 * it is due within the day (inWindow), and one with no start at all never is.
 */
export function normalizeCaltrans(record) {
  const l = record?.lcs;
  if (!l) return null;
  const c = l.closure ?? {};
  if (c.code1098?.isCode1098 === 'true' || c.code1022?.isCode1022 === 'true') return null;
  const ts = c.closureTimestamp ?? {};
  const from = Number(ts.closureStartEpoch) * 1000 || null;
  const to = ts.isClosureEndIndefinite === 'true' ? null : Number(ts.closureEndEpoch) * 1000 || null;
  const placed = c.code1097?.isCode1097 === 'true';
  if (!placed && from === null) return null;
  const b = l.location?.begin ?? {}, e = l.location?.end ?? {};
  const a = [Number(b.beginLongitude), Number(b.beginLatitude)], z = [Number(e.endLongitude), Number(e.endLatitude)];
  if (!a.every(Number.isFinite) || Math.abs(a[0]) > 180 || !a[0]) return null;
  const line = z.every(Number.isFinite) && z[0] && (z[0] !== a[0] || z[1] !== a[1]) ? [a, z].map(([x, y]) => [r5(x), r5(y)]) : null;
  const full = c.typeOfClosure === 'Full';
  const ramp = c.facility && c.facility !== 'Mainline';
  // "2 of 3": how many lanes are shut. Left out for a full closure, which says it all.
  const lanes = !full && /^\d+$/.test(c.lanesClosed ?? '') && /^\d+$/.test(c.totalExistingLanes ?? '') ? `${c.lanesClosed}/${c.totalExistingLanes}` : null;
  const where = [b.beginLocationName, ramp ? c.facility : null].filter(Boolean).join(' · ');
  return {
    id: `caltrans:${l.index}`, type: full ? 'closure' : 'work_zone',
    road: b.beginRoute || null, dir: l.location?.travelFlowDirection?.toLowerCase() || null,
    desc: [c.typeOfWork, where].filter(Boolean).join(' — ') || null,
    impact: full ? (ramp ? 'ramp-closed' : 'all-lanes-closed') : 'some-lanes-closed', lanes,
    from, to, src: 'Caltrans', lon: r5(a[0]), lat: r5(a[1]), line,
    upd: Number(l.recordTimestamp?.recordEpoch) * 1000 || null,
    place: [b.beginNearbyPlace, b.beginCounty ? `${b.beginCounty} County` : null].filter(Boolean).join(', ') || null,
    // Kept in the snapshot for inWindow, dropped from published rows (publicRow).
    ...(placed && { placed: true }),
  };
}

/** Google's encoded polyline (precision 5) → [lon, lat] points; [] when it does not decode. */
export function decodePolyline(s) {
  if (typeof s !== 'string' || !s) return [];
  const out = [];
  let i = 0, lat = 0, lon = 0;
  const next = () => {
    let shift = 0, result = 0, b;
    do {
      if (i >= s.length) throw new Error('truncated');
      b = s.charCodeAt(i++) - 63; result |= (b & 0x1f) << shift; shift += 5;
    } while (b >= 0x20);
    return result & 1 ? ~(result >> 1) : result >> 1;
  };
  try {
    while (i < s.length) { lat += next(); lon += next(); out.push([lon / 1e5, lat / 1e5]); }
  } catch { return []; }
  return out;
}

const ARCADIS_DIR = { northbound: 'northbound', southbound: 'southbound', eastbound: 'eastbound', westbound: 'westbound' };

/**
 * One Arcadis 511 event (`/api/v2/get/event`) → an event row, or null for anything but roadwork and closures. Its dates
 * are Unix seconds; the line is its EncodedPolyline, else its two points.
 */
export function normalizeArcadis(e, source) {
  if (!e || !['roadwork', 'closures'].includes(String(e.EventType))) return null;
  const a = [Number(e.Longitude), Number(e.Latitude)];
  if (!a.every(Number.isFinite) || !a[0] || !a[1] || Math.abs(a[0]) > 180 || Math.abs(a[1]) > 90 || e.ID == null) return null;
  const z = [Number(e.LongitudeSecondary), Number(e.LatitudeSecondary)];
  const poly = linePoints({ type: 'LineString', coordinates: decodePolyline(e.EncodedPolyline) });
  const line = poly.length > 1 ? poly
    : z.every(Number.isFinite) && z[0] && z[1] && (z[0] !== a[0] || z[1] !== a[1]) ? [a, z].map(([x, y]) => [r5(x), r5(y)]) : null;
  const sec = (v) => (Number.isFinite(Number(v)) && Number(v) > 0 ? Number(v) * 1000 : null);
  const full = typeof e.IsFullClosure === 'boolean' ? e.IsFullClosure : e.EventType === 'closures';
  return {
    id: `${source.id}:${e.ID}`, type: full ? 'closure' : 'work_zone',
    road: String(e.RoadwayName ?? '').trim() || null,
    dir: ARCADIS_DIR[String(e.DirectionOfTravel ?? '').toLowerCase()] ?? null,
    desc: clip(String(e.Description ?? '').trim()),
    impact: full ? 'all-lanes-closed' : null, lanes: null,
    from: sec(e.StartDate), to: sec(e.PlannedEndDate), src: source.name, lon: r5(a[0]), lat: r5(a[1]), line,
    upd: sec(e.LastUpdated), place: null,
  };
}

const ALGO_DIR = { north: 'northbound', south: 'southbound', east: 'eastbound', west: 'westbound' };

/**
 * One ALGO Traffic event → an event row, or null for anything but active Roadwork. A zone whose every listed lane is
 * open is kept as all-lanes-open (shoulder work still matters to a wide load), as WZDx feeds are.
 */
export function normalizeAlgo(e) {
  if (!e || e.type !== 'Roadwork' || e.active === false) return null;
  const s = e.startLocation ?? {}, t = e.endLocation ?? {};
  const a = [Number(s.longitude), Number(s.latitude)], z = [Number(t.longitude), Number(t.latitude)];
  if (!a.every(Number.isFinite) || !a[0] || !a[1] || Math.abs(a[0]) > 180 || Math.abs(a[1]) > 90) return null;
  const line = z.every(Number.isFinite) && z[0] && z[1] && (z[0] !== a[0] || z[1] !== a[1]) ? [a, z].map(([x, y]) => [r5(x), r5(y)]) : null;
  const lanes = (e.laneDirections ?? []).flatMap((d) => d.lanes ?? []);
  const closed = lanes.filter((l) => l.state && l.state !== 'Open').length;
  const impact = lanes.length ? (closed === 0 ? 'all-lanes-open' : closed === lanes.length ? 'all-lanes-closed' : 'some-lanes-closed') : null;
  const dirs = [...new Set((e.laneDirections ?? []).map((d) => ALGO_DIR[String(d.direction ?? '').toLowerCase()]).filter(Boolean))];
  return {
    id: `algo:${e.id}`, type: impact === 'all-lanes-closed' ? 'closure' : 'work_zone',
    road: s.routeDesignator || s.displayRouteDesignator || null,
    dir: dirs.length === 1 ? dirs[0] : null,
    desc: clip([e.subTitle, e.description].map((x) => String(x ?? '').trim()).filter(Boolean).join(' — ')),
    impact, lanes: null, from: time(e.start), to: time(e.end), src: ALGO.name, lon: r5(a[0]), lat: r5(a[1]), line,
    upd: time(e.lastUpdatedAt),
    place: [s.city, s.county ? `${s.county} County` : null].filter(Boolean).join(', ') || null,
  };
}

const DIRECTIONS = {
  n: 'northbound', nb: 'northbound', northbound: 'northbound',
  s: 'southbound', sb: 'southbound', southbound: 'southbound',
  e: 'eastbound', eb: 'eastbound', eastbound: 'eastbound',
  w: 'westbound', wb: 'westbound', westbound: 'westbound',
};
const cardinalDirection = (value) => DIRECTIONS[String(value ?? '').trim().toLowerCase()] ?? null;
const ARKANSAS_TIME = new Intl.DateTimeFormat('en-US', { timeZone: 'America/Chicago', timeZoneName: 'longOffset' });
const MONTANA_TIME = new Intl.DateTimeFormat('en-US', { timeZone: 'America/Denver', timeZoneName: 'longOffset' });
const ZONES = new Map();
const zoneTime = (zone) => (zone ? ZONES.get(zone) ?? ZONES.set(zone, new Intl.DateTimeFormat('en-US', { timeZone: zone, timeZoneName: 'longOffset' })).get(zone) : MONTANA_TIME);

// These sources publish local wall time. Resolve the UTC offset at the event date, including daylight saving.
function localTime(iso, zone) {
  const wall = time(`${iso}Z`);
  if (wall === null) return null;
  const offset = (utc) => zone.formatToParts(utc).find((part) => part.type === 'timeZoneName').value.slice(3);
  const first = time(iso + offset(wall));
  return time(iso + offset(first));
}

function idriveTime(value, endOfDay = false) {
  if (typeof value !== 'string') return null;
  const date = value.replace(' ', 'T');
  const midnight = /^(\d{4}-\d{2}-\d{2})(?:T00:00:00)?$/.exec(date);
  if (midnight) return localTime(midnight[1] + (endOfDay ? 'T23:59:59.999' : 'T00:00:00'), ARKANSAS_TIME);
  return localTime(date, ARKANSAS_TIME);
}

function publicRoadworkEvent(feature, source, { key, road, dir, desc, impact = null, from, to, upd, place }) {
  const line = linePoints(feature?.geometry);
  if (key == null || !line.length) return null;
  const closed = impact === 'all-lanes-closed' || impact === 'ramp-closed';
  return {
    id: `${source.id}:${key}`, type: closed ? 'closure' : 'work_zone',
    road: road || null, dir, desc: clip(desc), impact, lanes: null,
    from, to, src: source.name, lon: line[0][0], lat: line[0][1], line: line.length > 1 ? line : null,
    upd, place: place || null,
  };
}

// NMRoads is WZDx-shaped, but its full road closures carry event_type 'Closure' / 'Seasonal Closure' (not WZDx): read them as
// closed work zones. Its weather and other alerts stay out.
export function normalizeNm(feature, source) {
  const p = feature?.properties ?? {};
  const t = (p.core_details ?? p).event_type;
  if (t !== 'Closure' && t !== 'Seasonal Closure') return normalizeWzdx(feature, source);
  return normalizeWzdx({ ...feature, properties: { ...p, vehicle_impact: 'all-lanes-closed', core_details: { ...(p.core_details ?? {}), event_type: 'work-zone' } } }, source);
}

const AR_ROUTE_PREFIX = { Interstate: 'I', US: 'US', State: 'AR' };
export function normalizeIdrive(feature, source) {
  const p = feature?.properties ?? {};
  const fullClosure = source.id === 'ar-full-closures';
  if (!fullClosure && p.closure_type !== 'lane_closure') return null;
  const road = p.short_route_name || [AR_ROUTE_PREFIX[p.route_type], p.route].filter(Boolean).join(' ');
  const impact = fullClosure ? 'all-lanes-closed'
    : p.restriction_only === true ? 'all-lanes-open'
    : p.alternating_direction === true ? 'alternating-one-way'
    : p.lanes_closed === 'All' ? 'all-lanes-closed'
    : p.lanes_closed && p.lanes_closed !== 'All' && !/^(?:Left |Right )?Shoulder$/i.test(p.lanes_closed) ? 'some-lanes-closed' : null;
  const desc = [
    p.max_width_load_string && `Maximum width ${p.max_width_load_string}`,
    p.vertical_clearance_string && `Vertical clearance ${p.vertical_clearance_string}`,
    p.effective_dates_name && p.closure_hours ? `${p.effective_dates_name}, ${p.closure_hours}` : p.closure_hours,
    String(p.description ?? '').trim(), p.travel_impact, p.detour_info,
  ].filter(Boolean).join(' · ');
  return publicRoadworkEvent(feature, source, {
    key: p.gid ?? p.id, road, dir: cardinalDirection(p.travel_direction_name), desc, impact,
    from: idriveTime(p.closure_starts) ?? (fullClosure ? time(p.date_closed?.replace(' at ', ' ')) : null),
    to: idriveTime(p.closure_ends, true), upd: idriveTime(p.updated_date) ?? time(p.updated_at_time?.replace(' at ', ' ')),
    place: p.county_name && `${p.county_name} County`,
  });
}

function mdtTime(report, label, zone = MONTANA_TIME) {
  const pattern = new RegExp(`${label} Date:\\s*(?:&nbsp;\\s*)*(\\d{1,2})/(\\d{1,2})/(\\d{4})\\s+(\\d{1,2}):(\\d{2})(?::(\\d{2}))?\\s+(AM|PM)`, 'i');
  const value = pattern.exec(report);
  if (!value) return null;
  const [, month, day, year, hour, minute, second = '00', meridiem] = value;
  const hour24 = Number(hour) % 12 + (meridiem.toUpperCase() === 'PM' ? 12 : 0);
  const pad = (part) => String(part).padStart(2, '0');
  return localTime(`${year}-${pad(month)}-${pad(day)}T${pad(hour24)}:${minute}:${second}`, zone);
}

export function normalizeMdt(feature, source) {
  const p = feature?.properties ?? {};
  const coordinates = feature?.geometry?.coordinates;
  if ((!source.anyCategory && p.category !== 'cnstr') || feature?.geometry?.type !== 'Point' || !Array.isArray(coordinates)) return null;
  // MDT publishes the longitude and latitude as strings.
  const geometry = { type: 'Point', coordinates: coordinates.map((value) => String(value ?? '').trim() ? Number(value) : NaN) };
  const report = String(p.enhanced_report ?? '');
  const desc = String(p.report ?? p.headline ?? '').replace(/<[^>]+>|&nbsp;/gi, ' ').replace(/\s+/g, ' ').trim();
  return publicRoadworkEvent({ geometry }, source, {
    key: p.event_id, road: p.route, dir: cardinalDirection(p.dir), desc,
    from: mdtTime(report, 'Start', zoneTime(source.zone)), to: mdtTime(report, 'End', zoneTime(source.zone)),
    upd: Number.isFinite(p.last_update) ? p.last_update * 1000 : null, place: p.location_description,
  });
}

/**
 * One TDOT SmartWay 'Operations' point → an event row. Both directions' lane text decide the impact (HAS_CLOSURE does not:
 * it is set on lane closures too): "all lanes blocked" / "<Dir> closed" is closed, unless the notice says flagging or one lane,
 * which is alternating one-way; "lane (of N lanes) blocked" is some lanes closed; shoulders, ramps or "no lanes blocked" is none.
 * The road is only in DESCRIPTION ("Interstate 24 EB in Coffee County - ..."). Dates are epoch ms.
 */
const TN_ROAD = /^(Interstate|State Route|US Highway|U\.S\. Highway|US)\s+(\d+\w?)/i;
export function normalizeTdot(feature, source) {
  const p = feature?.properties ?? {};
  if (p.EVENT_TYPE !== 'Operations' || p.ID == null) return null;
  const sides = [p.VEHICLE_IMPACT, p.OPPOSITE_VEHICLE_IMPACT].map((v) => String(v ?? ''));
  const text = String(p.DESCRIPTION ?? '').trim();
  const closed = sides.some((v) => /\ball lanes blocked\b|^\w+bound closed\b/i.test(v));
  const lanes = sides.some((v) => /\blanes? \(of \d+ lanes\) blocked/i.test(v));
  const impact = closed ? (/flagg|1 lane|one lane|alternat/i.test(text) ? 'alternating-one-way' : 'all-lanes-closed') : lanes ? 'some-lanes-closed' : null;
  const m = TN_ROAD.exec(text);
  const road = m ? (/^interstate/i.test(m[1]) ? `I-${m[2]}` : /^state/i.test(m[1]) ? `SR-${m[2]}` : `US-${m[2]}`) : null;
  const num = (v) => (Number.isFinite(v) && v > 0 ? v : null);
  return publicRoadworkEvent(feature, source, {
    key: p.ID, road, dir: cardinalDirection(p.CD_DIRECTION),
    desc: p.EVENT_SUBTYPE && !text.includes(p.EVENT_SUBTYPE) ? `${p.EVENT_SUBTYPE} · ${text}` : text, impact,
    from: num(p.START_DATE), to: num(p.END_DATE), upd: num(p.REVISED_DATE), place: p.COUNTY_NAME && `${p.COUNTY_NAME} County`,
  });
}

export function normalizeHdot(feature, source) {
  const p = feature?.properties ?? {};
  if (!Number.isFinite(p.beginDate) || !Number.isFinite(p.enDate) || p.beginDate >= p.enDate) return null;
  const impact = p.ClosureSide === 'Full' ? (p.CloseFact === 'Ramp' ? 'ramp-closed' : 'all-lanes-closed')
    : p.CloseFact === 'Lane' ? 'some-lanes-closed' : null;
  const remarks = [p.DirPRemarks?.trim(), p.Remarks?.trim()].filter(Boolean);
  return publicRoadworkEvent(feature, source, {
    key: p.globalid ?? p.OBJECTID, road: p.RoadName?.trim() || p.Route?.replace(/_[+-]$/, ''),
    dir: cardinalDirection(p.direct), desc: [...new Set(remarks)].join(' · '), impact,
    from: p.beginDate, to: p.enDate, upd: Number.isFinite(p.EditDate) ? p.EditDate : null, place: p.Island,
  });
}

// A feed that answers 200 with something other than a list (an error object) keeps its last snapshot, not an empty one.
const asArray = (j, id) => { if (!Array.isArray(j)) throw new Error(`${id}: not a list`); return j; };
// MDOT RIDE: "the WZDx object is contained within a single element array". Anything else is returned as it came.
const oneWrapped = (j) => (Array.isArray(j) && j.length === 1 && Array.isArray(j[0]?.features) ? j[0] : j);
function geojsonRows(body, source, normalize) {
  const features = asArray(body?.features, source.id);
  // An ArcGIS service flags a truncated page itself. ArcGIS sources arrive whole (arcgisBody); any other feed that says so fails.
  if (body?.properties?.exceededTransferLimit || body?.exceededTransferLimit) throw new Error(`${source.id}: feature service reached its record limit`);
  return features.map((feature) => normalize(feature, source));
}

const MICHIGAN_TIME = zoneTime('America/Detroit');
/**
 * One MiDrive construction row → an event row, or null without its map link. The row's point, MiDrive id and dates are read
 * from its HTML: the "Go to" link carries lat, lon and id; each date cell leads with a hidden yyyymmdd (Michigan days).
 * `type` is WZDx's vehicle_impact vocabulary. MiDrive gives no update time.
 */
export function normalizeMidrive(r, source) {
  const html = String(r?.description ?? '');
  const link = /[?&]lat=(-?\d+(?:\.\d+)?)&lon=(-?\d+(?:\.\d+)?)[^"'\s]*?&id=([^"'&\s]+)/.exec(html);
  if (!link) return null;
  const day = (v, end) => {
    const m = /(\d{4})(\d{2})(\d{2})<\/span>/.exec(String(v ?? ''));
    return m ? localTime(`${m[1]}-${m[2]}-${m[3]}T${end ? '23:59:59.999' : '00:00:00'}`, MICHIGAN_TIME) : null;
  };
  const route = /^(NB|SB|EB|WB)\s+(.+)$/i.exec(String(r.route ?? '').trim());
  const desc = html.replace(/<a\b[\s\S]*?<\/a>/gi, '').replace(/<[^>]+>/g, ' ').replace(/&nbsp;/g, ' ').replace(/\s+/g, ' ').trim();
  return publicRoadworkEvent({ geometry: { type: 'Point', coordinates: [Number(link[2]), Number(link[1])] } }, source, {
    key: link[3], road: route ? route[2] : String(r.route ?? '').trim(), dir: cardinalDirection(route?.[1]), desc,
    impact: impactCode(r.type), from: day(r.startDate), to: day(r.endDate, true), upd: null,
    place: r.county ? `${String(r.county).trim()} County` : null,
  });
}

/** The Arcadis 511 sites that have a key in `keys` (ROADWORK_KEYS), as sources. */
export const arcadisSources = (keys = {}) => ARCADIS_511.filter((s) => keys[s.id]).map((s) => ({
  id: s.id, name: s.name, state: s.state, url: `${s.host}/api/v2/get/event?key=${encodeURIComponent(keys[s.id])}&format=json`,
  parse: (j) => asArray(j, s.id).map((e) => normalizeArcadis(e, s)),
}));

const PA_TIME = new Intl.DateTimeFormat('en-US', { timeZone: 'America/New_York', timeZoneName: 'longOffset' });
const paTime = (v) => (/^\d{4}-\d{2}-\d{2} \d{2}:\d{2}/.test(v ?? '') ? localTime(v.trim().replace(' ', 'T'), PA_TIME) : null);
// Traffic incidents, gone within hours: left out, as in the other feeds, unless they limit permit loads. Everything else is
// kept: PennDOT's debris (slides) and downed trees close roads for days, some for years.
const PA_INCIDENTS = new Set(['crash', 'multi vehicle crash', 'disabled vehicle', 'slow vehicle', 'vehicle fire', 'police department activity',
  'rubbernecking', 'vehicle recovery/follow up', 'incident cleared']);
const PA_IMPACT = { closed: 'all-lanes-closed', 'lane restriction': 'some-lanes-closed', 'ramp closure': 'ramp-closed' };
const paPoint = (v) => {
  const [lat, lon] = String(v ?? '').split(',').map(Number);
  return lat && lon && Math.abs(lat) <= 90 && Math.abs(lon) <= 180 ? [lon, lat] : null;
};
const paName = (v) => String(v ?? '').replace(/\s*\[.*$/, '').trim().toLowerCase()
  .replace(/\b[a-z]/g, (c) => c.toUpperCase()).replace(/\bMc([a-z])/g, (m, c) => `Mc${c.toUpperCase()}`);
const feetInches = (v) => `${Math.floor(v / 12)} ft${v % 12 ? ` ${v % 12} in` : ''}`;

/**
 * One PennDOT RCRS event (liveEvents or plannedEvents) → an event row, or null when it is over or a passing traffic
 * incident that does not limit permit loads. Flags are "T"/"F", sizes inches and pounds (0 = none), times Pennsylvania wall time.
 * What stops an oversize load comes first in the notice, so clipping never removes it. The feed gives the two ends only.
 * The service differs from its documentation (2026-12-16): keys are camelCase, estDateTimeToOpen is on every event, and a
 * repeating event's startDate / endDate swap day and month ("2026-16-12"), so its dates are read from the event itself.
 */
export function normalizePenndot(e, source, now = Date.now()) {
  if (!e || e.eventID == null || paTime(e.actualDateTimeOpened) !== null) return null;
  const type = String(e.eventType ?? '').toLowerCase(), status = String(e.laneStatus ?? '').toLowerCase();
  if (status === 'open' || type === 'incident cleared') return null;
  const max = (label, v, text) => (Number(v) > 0 ? `${label} ${text(Number(v))}` : null);
  const limits = [
    max('width', e.maxWidthRestriction, feetInches), max('height', e.maxHeightRestriction, feetInches),
    max('length', e.maxLengthRestriction, feetInches), max('weight', e.maxWeightRestriction, (v) => `${v.toLocaleString('en-US')} lb`),
  ].filter(Boolean);
  const permit = e.noPermitTravel === 'T' ? 'No permit loads.' : /PERMITTED LOADS/i.test(e.vehicleRestrictText ?? '') ? 'Permit loads restricted.' : null;
  if (PA_INCIDENTS.has(type) && !permit && !limits.length) return null;
  const rep = e.eventRepetitionDetails ?? {};
  const repeats = /^\d{2}:\d{2}/.test(rep.dailyStartTime ?? '');
  const opens = paTime(e.estDateTimeToOpen);
  const ends = [paPoint(e.fromLocLatLong), paPoint(e.toLocLatLong)].filter(Boolean);
  const points = ends.length ? ends : [paPoint(e.incidentLocLatLong)].filter(Boolean);
  const same = points.length === 2 && points[0].join() === points[1].join();
  const route = /^(I|US|PA)\s*-\s*0*(\d+\w*)/.exec(e.facility ?? '');
  return publicRoadworkEvent({ geometry: { type: 'LineString', coordinates: same ? points.slice(1) : points } }, source, {
    key: e.eventID, road: route ? `${route[1]}-${route[2]}` : e.facility?.replace(/^\(\d+\)\s*/, '').trim(), dir: cardinalDirection(e.direction),
    desc: [permit, limits.length ? `Maximum ${limits.join(', ')}.` : null,
      repeats ? `${rep.occurs}, ${rep.dailyStartTime} to ${rep.dailyEndTime}.` : null, e.description].filter(Boolean).join(' '),
    impact: PA_IMPACT[status] ?? null,
    from: paTime(e.dateTimeEventOccurs),
    // A live event past its estimate is still there: no end, so it keeps showing until PennDOT removes it.
    to: source.id === 'penndot-live' && opens <= now ? null : opens,
    upd: paTime(e.lastUpdate),
    place: [paName(e.incidentMuniName), e.countyName ? `${paName(e.countyName)} County` : null].filter(Boolean).join(', '),
  });
}

/**
 * PennDOT's two RCRS methods, when ROADWORK_KEYS holds `penndot` as "user:password" (HTTP Basic). Each answers its whole
 * list in one body ({ values: [...] }); PennDOT documents no paging and no request limit (2026-12-16).
 */
export const penndotSources = (keys = {}) => (keys.penndot ? ['live', 'planned'] : []).map((kind) => {
  const source = { id: `penndot-${kind}`, name: 'PennDOT', state: 'pennsylvania' };
  return { ...source, url: `https://eventsdata.dot.pa.gov/${kind}Events`, headers: { authorization: `Basic ${btoa(keys.penndot)}` },
    parse: (j) => asArray(j?.values, source.id).map((e) => normalizePenndot(e, source)) };
});

const publicRow = ({ placed, ...row }) => row;

export const tileKey = (lat, lon) => `${Math.floor(lat * PER_DEGREE)}_${Math.floor(lon * PER_DEGREE)}`;

/**
 * A feed's body, or `unchanged` on a 304 or the same bytes as `seen.hash` (the SHA-256 of the
 * body as sent). `stamp` holds the validators for next run and the source's Last-Modified.
 */
async function getBody(url, fetchImpl, seen = null, extraHeaders = {}) {
  const headers = { 'user-agent': 'RouteAll road events (admin@routeall.app)', accept: 'application/json', ...extraHeaders };
  if (seen?.etag) headers['if-none-match'] = seen.etag;
  if (seen?.modified) headers['if-modified-since'] = seen.modified;
  const res = await fetchImpl(url, { headers, signal: AbortSignal.timeout(25_000) });
  if (res.status === 304) return { unchanged: true, stamp: seen, paging: pagingOf(res.headers) };
  // Trihydro SDX (Wyoming) answers 400 "…returned no features." when the state has no work zones: that is a fresh, empty
  // feed, not a failure, or old events would be kept and freshness would alert every 3 h.
  if (res.status === 400) {
    const text = await res.text();
    if (/returned no features/i.test(text)) return { json: { type: 'FeatureCollection', features: [] }, stamp: { etag: null, modified: null, hash: sha256(new TextEncoder().encode(text)) } };
    throw new Error('HTTP 400');
  }
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  const paging = pagingOf(res.headers);
  let bytes = new Uint8Array(await res.arrayBuffer());
  const stamp = { etag: res.headers.get('etag'), modified: res.headers.get('last-modified'), hash: sha256(bytes) };
  if (seen?.hash && seen.hash === stamp.hash) return { unchanged: true, stamp, paging };
  // Florida's feed is gzip without a Content-Encoding header.
  if (bytes[0] === 0x1f && bytes[1] === 0x8b) {
    bytes = new Uint8Array(await new Response(new Blob([bytes]).stream().pipeThrough(new DecompressionStream('gzip'))).arrayBuffer());
  }
  return { json: JSON.parse(new TextDecoder().decode(bytes)), stamp, paging };
}

/**
 * What a response's headers say about further pages: an SDX continuation token, a Link rel=next, CDOT's next-offset, and the
 * count some feeds send of their whole list (ALGO's X-Total-Count, CrewCast's X-Features-Count).
 */
function pagingOf(headers) {
  return { token: !!headers.get('x-continuation-token'), link: /rel="?next"?/i.test(headers.get('link') ?? ''),
    pageSize: headers.get('next-offset') ? Number(headers.get('page-size')) || null : null,
    total: Number(headers.get('x-total-count') ?? headers.get('x-features-count')) || null };
}

// An ArcGIS layer is read page by page; past this many pages something is wrong (HDOT and TDOT hold one page today).
const ARCGIS_MAX_PAGES = 50;
/**
 * Every page of an ArcGIS query (hidot, tdot-smartway), as one FeatureCollection: resultOffset moves on by the features read,
 * in OBJECTID order, until a page neither says exceededTransferLimit nor comes back full. Checked live 2027-01-02: pages of
 * 7 gave the same 14 HDOT and 60 TDOT closures as one page. `unchanged` when every page's bytes are as last run.
 */
async function arcgisBody(source, fetchImpl, seen) {
  const size = Number(new URL(source.url).searchParams.get('resultRecordCount')) || null;
  const features = [], hashes = [];
  let first = null;
  for (let page = 0; ; page++) {
    if (page >= ARCGIS_MAX_PAGES) throw new Error(`${source.id}: more than ${ARCGIS_MAX_PAGES} pages`);
    const url = new URL(source.url);
    url.searchParams.set('resultOffset', String(features.length));
    const body = await getBody(url.toString(), fetchImpl, null, source.headers);
    const list = asArray(body.json?.features, source.id);
    first ??= body;
    hashes.push(body.stamp.hash);
    features.push(...list);
    const flagged = !!(body.json?.properties?.exceededTransferLimit || body.json?.exceededTransferLimit);
    if (flagged && !list.length) throw new Error(`${source.id}: an empty page says more features follow`);
    // The flag is ArcGIS's own; a full page without it is read on too, in case a server stops sending it.
    if (!flagged && !(size && list.length >= size)) break;
  }
  const stamp = { etag: null, modified: first.stamp.modified, hash: hashes.length === 1 ? hashes[0] : sha256(hashes.join(',')) };
  if (seen?.hash && seen.hash === stamp.hash) return { unchanged: true, stamp, paging: {} };
  return { json: { type: 'FeatureCollection', features }, stamp, paging: {} };
}

/**
 * Why a feed's body is only part of its list, or null. ArcGIS layers are followed page by page (arcgisBody); the rest are
 * flagged (coverage partial, freshness alerts), because no connected feed has a next page that can be asked for.
 * Audit of all 69 feeds from GitHub's runners, 2027-01-02: none sends a next link or continuation token; ALGO and CrewCast
 * send their whole count and it matched. CDOT sends next-offset and page-size 300 on every answer (29 events too), but the
 * cursor is a Datastore one over its cache record (RTDHCache "rtdh_cache_latest"), and every request tried (the cursor with
 * or without its b'' wrapper as offset, nextOffset, next-offset, next_offset, startOffset, start, or an offset header;
 * page=2; limit, pageSize, page-size, page_size, size 2000) answered the same events. Whether CDOT holds more than 300 is
 * not known: it has never sent more (288-300 on 2027-01-01, three runs at exactly 300), so 300 stays flagged.
 * SDX (Wyoming) answers 400 to every page-size parameter, so its token could not be tested.
 */
export function morePages(body) {
  const json = oneWrapped(body.json), items = Array.isArray(json) ? json.length : json?.features?.length ?? json?.data?.length ?? json?.values?.length ?? 0;
  if (body.paging?.token) return 'X-Continuation-Token';
  if (body.paging?.link || json?.links?.some?.((l) => l?.rel === 'next')) return 'a next link';
  if (body.paging?.pageSize && items >= body.paging.pageSize) return `a full page of ${body.paging.pageSize}`;
  if (json != null && body.paging?.total && items < body.paging.total) return `${items} of the ${body.paging.total} it counts`;
  return null;
}

// Feeds that take their key in a header instead of the URL (from each agency's developer docs).
const KEY_HEADER = {
  ordot: (key) => ({ 'Ocp-Apim-Subscription-Key': key }),
  massdot__cwz: (key) => ({ authorization: `Bearer ${key}` }),
  mdot_4: (key) => ({ api_key: key }),
  // NYSDOT's CARS API: the key is the Basic Authentication string its API console generates (USDOT's key instructions).
  nysdot: (key) => ({ authorization: `Basic ${key}` }),
  // Trihydro's SDX (Wyoming's CWZ feed) takes the key in an `apikey` header; Bearer and x-api-key answer 401 (checked 12-03).
  wydot: (key) => ({ apikey: key }),
};
// Feeds whose registry URL has no placeholder for the key: the query parameter it goes in (NCDOT's DriveNC is an Arcadis
// 511 site, which answers "Invalid Key" without `key=`).
const KEY_QUERY = { ncdot: 'key' };
// The registry writes a keyed feed's URL with a placeholder where the key goes, or ends it with "=".
const KEY_PLACEHOLDER = /INSERT[-_]API[-_]KEY(?:[-_]HERE)?|\[[^\]]*key[^\]]*\]|YOUR-[A-Z-]*API-KEY|%3ckey%3e|<key>/i;

/**
 * The registry's active US WZDx feeds: every keyless one, plus each keyed one whose key is in `keys`
 * (the WZDX_KEYS secret, feed name → key), with the key put where that feed expects it.
 */
export function wzdxSources(registry, keys = {}) {
  return registry.filter((r) => String(r.active) === 'true').flatMap((r) => {
    let url = r.url?.url ?? r.url;
    if (typeof url !== 'string' || !/^https:\/\//.test(url)) return [];
    // NJIT serializes the entire GeoJSON as a JSON string for application/json. It sends the feature collection for text/plain.
    const headers = r.feedname === 'njdot' ? { accept: 'text/plain' } : undefined;
    const base = { id: r.feedname, name: r.issuingorganization, state: r.state ?? null, ...(headers && { headers }) };
    if (String(r.needapikey) !== 'true') return [{ ...base, url }];
    const key = keys[r.feedname];
    if (!key) return [];
    // MDOT RIDE answers HTTP 500 to the registry's `limit=200` and returns the whole WZDx feed as its one row: ask for that row.
    // ponytail: limit=1 has no sort order; RIDE holds one row today. If it ever holds more, ask MDOT for a sort param.
    if (r.feedname === 'mdot_4') {
      url = url.replace(/\/\/api\//, '/api/');
      url = /[?&]limit=\d+/.test(url) ? url.replace(/([?&])limit=\d+/, '$1limit=1') : `${url}${url.includes('?') ? '&' : '?'}limit=1`;
    }
    if (KEY_HEADER[r.feedname]) return [{ ...base, url, headers: { ...base.headers, ...KEY_HEADER[r.feedname](key) } }];
    if (KEY_QUERY[r.feedname]) url += `${url.includes('?') ? '&' : '?'}${KEY_QUERY[r.feedname]}=${encodeURIComponent(key)}`;
    else if (KEY_PLACEHOLDER.test(url)) url = url.replace(KEY_PLACEHOLDER, encodeURIComponent(key));
    else if (/=$/.test(url)) url += encodeURIComponent(key);
    else return [];
    return [{ ...base, url }];
  });
}

/** True when every jurisdiction in a registry `state` ("texas", "New Hampshire, Vermont, Maine") is a US one. */
export const usStateField = (state) => typeof state === 'string' && state.split(',').every((p) => US_NAMES.has(p.trim().toLowerCase().replace(/\s+/g, '-')));

/**
 * The published Census state lines (boundaries/v1, format/stateBoundary.mjs) as `async ([lon, lat]) → true` (in a US
 * state, DC or territory), `false` (proven outside: in no state, more than 30 m from every line), or `null` (cannot
 * tell). Null itself when the lines cannot be read.
 */
export async function usLocator(fetchImpl = fetch, origin = TILES) {
  try {
    const get = async (key) => {
      const res = await fetchImpl(`${origin}/${key}`, { signal: AbortSignal.timeout(25_000) });
      if (!res.ok) throw new Error(`${key}: HTTP ${res.status}`);
      return res;
    };
    const gz = async (key) => decodeJson(new Uint8Array(await (await get(key)).arrayBuffer()));
    const pointer = await (await get(`boundaries/v1/current.json?t=${Date.now()}`)).json();
    const manifest = await (await get(pointer.manifest)).json();
    const index = await gz(manifest.index.key);
    const blocks = new Map();
    const getBlock = (k) => {
      if (!blocks.has(k)) blocks.set(k, manifest.blocks?.[k] ? gz(manifest.blocks[k].key) : Promise.resolve(null));
      return blocks.get(k);
    };
    return async ([lon, lat]) => {
      if (TERRITORIES.some(([w, s, e, n]) => lon >= w && lon <= e && lat >= s && lat <= n)) return true;
      // coastMeters 0: a city across a border river (Windsor, Juárez) is outside, not "near the coast".
      const at = await stateAt(index, getBlock, [lon, lat], { coastMeters: 0 });
      return at.kind === 'unavailable' ? null : at.kind !== 'outside_us';
    };
  } catch (e) {
    console.log(`::warning::US state lines unreadable (${String(e.message ?? e).slice(0, 120)}); feeds the registry does not place keep their last checked events`);
    return null;
  }
}

/**
 * Splits sources into those to fetch (`kept`) and the KNOWN_OUTSIDE ones (`skipped`, id → { name, state, bbox,
 * reason }), which are never fetched. Every other feed is fetched; its events are checked by usRows.
 */
export function usOnly(sources) {
  const kept = [], skipped = {};
  for (const s of sources) {
    if (!usStateField(s.state) && KNOWN_OUTSIDE[s.id]) skipped[s.id] = KNOWN_OUTSIDE[s.id]; else kept.push(s);
  }
  return { kept, skipped };
}

/** A feed's rows without those proven outside the US (`locate` false); a row it cannot place stays. */
export async function usRows(rows, locate) {
  const inUs = await Promise.all(rows.map(async (r) => (await locate([r.lon, r.lat])) !== false));
  const kept = rows.filter((_, i) => inUs[i]);
  return { rows: kept, dropped: rows.length - kept.length };
}

const V2 = 'events/v2';
const OBJECTS = `${V2}/objects/`;
const OBJECT_CACHE = 'public, max-age=31536000, immutable'; // a hash path never changes bytes
const POINTER_CACHE = 'public, max-age=60';
// Retention (spec section 5): every manifest for 35 days, and always the current and previous one.
const RETAIN_MS = 35 * 24 * HOUR;
// Clean-up re-reads every retained manifest (about 840 at hourly runs), so it runs once a day.
const GC_EVERY_MS = 23 * HOUR;
const iso = (ms) => new Date(ms).toISOString();
const byId = (a, b) => (a.id < b.id ? -1 : a.id > b.id ? 1 : 0);

/** [west, south, east, north] around rows, or null. Where a feed reports, for tile coverage. */
function bboxOf(rows) {
  if (!rows.length) return null;
  let w = 180, s = 90, e = -180, n = -90;
  for (const r of rows) for (const [x, y] of [[r.lon, r.lat], ...(r.line ?? [])]) {
    w = Math.min(w, x); s = Math.min(s, y); e = Math.max(e, x); n = Math.max(n, y);
  }
  return [w, s, e, n];
}

/** Writes text as events/v2/objects/<sha256>.json unless it is already there; returns the key. */
async function putObject(store, text, known) {
  const key = `${OBJECTS}${sha256(text)}.json`;
  // A key the previous manifest lists still exists (clean-up keeps it), so it is not sent again.
  if (!known.has(key)) await store.put(key, text, { cache: OBJECT_CACHE, ifNoneMatch: '*' });
  return key;
}

/** When the state last changed any of these events (their `upd`), or null when none says. freshness.mjs alerts when it stops moving. */
export const newestUpdate = (rows) => {
  const t = rows.reduce((m, r) => (Number.isFinite(r.upd) && r.upd > m ? r.upd : m), -Infinity);
  return Number.isFinite(t) ? iso(t) : null;
};

/**
 * One feed this run → { state, rows }. `rows` is its full normalized snapshot: parsed now when
 * the bytes changed, reloaded when they did not, and last run's when the fetch failed (keeping the
 * old validation time). No snapshot at all → Unavailable with no rows.
 */
async function refreshFeed(source, prev, { store, known, now, fetchImpl, secrets = [] }) {
  const attempt = { name: source.name, lastAttemptAt: iso(now) };
  // Last run's snapshot → { rows, fix } (`fix`: state fields to replace). A feed the US filter applies to whose snapshot
  // was stored before it ran (no `usChecked`) is filtered now and stored again; with the state lines unreadable that
  // throws, and the feed is Unavailable rather than serving events never checked.
  const snapshot = async (key) => {
    const rows = key && (await store.getJson(key));
    if (!Array.isArray(rows)) throw new Error(`snapshot ${key ?? '(none)'} is missing`);
    if (!source.usFilter || prev.usChecked) return { rows, fix: {} };
    const us = await source.usFilter(rows);
    return { rows: us, fix: { usChecked: true, total: us.length, bbox: bboxOf(us), normalizedObjectKey: await putObject(store, JSON.stringify(us), known) } };
  };
  try {
    const seen = prev?.normalizedObjectKey ? { ...prev.validators, hash: prev.sourceBodyHash } : null;
    const body = source.arcgis ? await arcgisBody(source, fetchImpl, seen) : await getBody(source.url, fetchImpl, seen, source.headers);
    if (body.unchanged) {
      // A 304 or the same bytes: confirmed again (lastValidatedAt moves), published time does not.
      const { rows, fix } = await snapshot(prev.normalizedObjectKey);
      const { error, morePages: was, ...kept } = prev;
      // Same first page: the headers still say whether more pages exist; a full-page flag needs the body, so it stays.
      const more = morePages({ json: null, paging: body.paging }) ?? (was?.startsWith('a full page') ? was : null);
      if (more) console.log(`::warning::road work ${source.id} (${source.name}): more pages exist (${more}); only the first was read`);
      return { rows, state: { ...kept, ...fix, ...attempt, status: 'fresh', coverage: more ? 'partial' : 'complete', ...(more && { morePages: more }), lastValidatedAt: iso(now), newestUpdate: newestUpdate(rows),
        validators: { etag: body.stamp?.etag ?? prev.validators?.etag ?? null, modified: body.stamp?.modified ?? prev.validators?.modified ?? null } } };
    }
    // A FeatureCollection wrapped in a one-element list (MDOT RIDE) is read as the collection: its rows and its feed_info alike.
    const json = oneWrapped(body.json);
    const parsed = source.parse(json).filter(Boolean).map((r) => ({ ...r, feed: source.id })).sort(byId);
    // The US filter runs before anything is stored, so no event outside the US reaches the snapshot, total or bbox.
    // When it cannot run it throws, and the feed keeps last run's (checked) snapshot as Retained.
    const rows = source.usFilter ? await source.usFilter(parsed) : parsed;
    const info = json.feed_info ?? json.road_event_feed_info;
    const published = time(info?.update_date) ?? time(body.stamp.modified);
    const more = morePages(body);
    if (more) console.log(`::warning::road work ${source.id} (${source.name}): more pages exist (${more}); only the first was read`);
    return { rows, state: { ...attempt, status: 'fresh', coverage: more ? 'partial' : 'complete', ...(more && { morePages: more }), lastValidatedAt: iso(now),
      newestUpdate: newestUpdate(rows), sourcePublishedAt: published === null ? null : iso(published), sourceBodyHash: body.stamp.hash,
      normalizedObjectKey: await putObject(store, JSON.stringify(rows), known), ...(source.usFilter && { usChecked: true }),
      validators: { etag: body.stamp.etag, modified: body.stamp.modified }, total: rows.length, bbox: bboxOf(rows) } };
  } catch (e) {
    // An error can quote a key (a header value fetch rejects); the manifest is public, so every key is masked first.
    const error = secrets.reduce((m, k) => m.split(k).join('***'), String(e.message ?? e)).slice(0, 120);
    try {
      const { rows, fix } = await snapshot(prev?.normalizedObjectKey);
      return { rows, state: { ...prev, ...fix, ...attempt, status: 'retained', coverage: 'partial', error } };
    } catch {
      // The area it last reported in is kept, so its tiles still read as unchecked, not empty.
      return { rows: [], state: { ...attempt, status: 'unavailable', coverage: 'unavailable', error, ...(prev?.morePages && { morePages: prev.morePages }),
        lastValidatedAt: prev?.lastValidatedAt ?? null, bbox: prev?.bbox ?? null } };
    }
  }
}

/** USDOT's feed registry, kept as an object like a feed snapshot; the last good one if it fails. */
async function loadRegistry(prev, { store, known, now, fetchImpl }) {
  const attempt = { lastAttemptAt: iso(now) };
  try {
    const rows = (await getBody(REGISTRY, fetchImpl)).json
      .map(({ feedname, issuingorganization, url, state, active, needapikey }) => ({ feedname, issuingorganization, url, state, active, needapikey }));
    if (!rows.length) throw new Error('registry is empty');
    return { rows, state: { ...attempt, status: 'fresh', coverage: 'complete', lastValidatedAt: iso(now), objectKey: await putObject(store, JSON.stringify(rows), known) } };
  } catch (e) {
    const error = String(e.message ?? e).slice(0, 120);
    const rows = prev?.objectKey ? await store.getJson(prev.objectKey) : null;
    if (Array.isArray(rows)) return { rows, state: { ...prev, ...attempt, status: 'retained', coverage: 'partial', error } };
    return { rows: [], state: { ...attempt, status: 'unavailable', coverage: 'unavailable', error } };
  }
}

/** Every object key a manifest needs: tiles, feed snapshots and the registry. */
export const referencedKeys = (m) => [
  ...Object.values(m.tiles ?? {}).map((t) => `${OBJECTS}${t.sha256}.json`),
  ...Object.values(m.feeds ?? {}).map((f) => f.normalizedObjectKey),
  m.registry?.objectKey,
].filter(Boolean);

/**
 * One event per place when feeds overlap (Arizona's statewide feed repeats Maricopa County's):
 * an event within 50 m of one already kept from a different feed is dropped. `order` ranks the
 * feeds (registry order, then the extras), so the same event is kept every run and tiles do not
 * change for nothing.
 */
export function dedupeAcrossFeeds(rows, order) {
  const rank = (r) => order.get(r.feed) ?? order.size;
  const sorted = [...rows].sort((a, b) => rank(a) - rank(b) || (a.id < b.id ? -1 : a.id > b.id ? 1 : 0));
  const grid = new Map(), kept = [];
  const cell = (lat, lon) => `${Math.floor(lat * 1000)}_${Math.floor(lon * 1000)}`; // ~100 m
  for (const r of sorted) {
    const r0 = Math.floor(r.lat * 1000), c0 = Math.floor(r.lon * 1000);
    let dup = false;
    for (let i = r0 - 1; i <= r0 + 1 && !dup; i++) for (let j = c0 - 1; j <= c0 + 1 && !dup; j++) {
      for (const k of grid.get(`${i}_${j}`) ?? []) {
        if (k.feed === r.feed) continue;
        const d = Math.hypot((k.lat - r.lat) * 111_320, (k.lon - r.lon) * 111_320 * Math.cos((r.lat * Math.PI) / 180));
        if (d < 50) { dup = true; break; }
      }
    }
    if (dup) continue;
    kept.push(r);
    const key = cell(r.lat, r.lon);
    if (!grid.has(key)) grid.set(key, []);
    grid.get(key).push(r);
  }
  return kept;
}

/** Rows → { key: rows } in the 0.5° grid, each tile sorted so identical content hashes identically. */
export function tileRows(rows) {
  const tiles = new Map();
  for (const r of rows) {
    const key = tileKey(r.lat, r.lon);
    if (!tiles.has(key)) tiles.set(key, []);
    tiles.get(key).push(r);
  }
  for (const list of tiles.values()) list.sort((a, b) => (a.id < b.id ? -1 : a.id > b.id ? 1 : 0));
  return tiles;
}

const shortHash = (text) => sha256(text).slice(0, 16); // v1 index hashes, the same as before
const compact = (isoTime) => isoTime.replace(/[-:]/g, '').replace(/\.\d+Z$/, 'Z');
const manifestTime = (key) => Date.parse(key.slice(key.lastIndexOf('/') + 1, key.lastIndexOf('/') + 17)
  .replace(/^(\d{4})(\d\d)(\d\d)T(\d\d)(\d\d)(\d\d)Z$/, '$1-$2-$3T$4:$5:$6Z'));
const tileBox = (key) => { const [r, c] = key.split('_').map(Number); return [c / PER_DEGREE, r / PER_DEGREE, (c + 1) / PER_DEGREE, (r + 1) / PER_DEGREE]; };
const overlaps = (a, b) => a[0] <= b[2] && b[0] <= a[2] && a[1] <= b[3] && b[1] <= a[3];
const v1Areas = (index) => Object.fromEntries(Object.entries(index?.feedTiles ?? {}).map(([id, keys]) => [id, keys.map(tileBox)
  .reduce((a, b) => [Math.min(a[0], b[0]), Math.min(a[1], b[1]), Math.max(a[2], b[2]), Math.max(a[3], b[3])])]));

/**
 * One refresh, inside the dataset's lock (`holding` throws if it was lost). Reads the previous
 * manifest through events/v2/current.json, refreshes every feed, applies the window to every
 * snapshot, then writes objects → manifest → current.json → v1 output, and cleans up when due.
 * Refuses to publish over a newer manifest unless `rollback`.
 */
/** Backup feed → the feed it stands in for (see refreshEvents). */
export const STAND_INS = { midrive: 'mdot_4' };

export async function refreshEvents(store, { fetchImpl = fetch, now = Date.now(), keys = {}, rollback = false, gc, holding = async () => {} } = {}) {
  const pointer = await store.getJson(`${V2}/current.json`);
  const prev = pointer && (await store.getJson(pointer.manifest));
  if (pointer && !prev) console.log(`  ${pointer.manifest} is missing: every feed is fetched afresh`);
  if (prev && now <= Date.parse(prev.builtAt) && !rollback) throw new Error(`refusing to publish ${iso(now)} over the newer ${prev.builtAt}; ROLLBACK=1 to go back`);
  const secrets = Object.values(keys).filter((k) => typeof k === 'string' && k.length > 3)
    .flatMap((k) => [k, encodeURIComponent(k)]);
  const ctx = { store, known: new Set(prev ? referencedKeys(prev) : []), now, fetchImpl, secrets };

  const registry = await loadRegistry(prev?.registry, ctx);
  const locate = await usLocator(fetchImpl);
  // Use HDOT's current lane closure service in place of the registry's older Hawaii endpoint under the same ID.
  const { kept, skipped } = usOnly(wzdxSources([...registry.rows, ...EXTRA_WZDX], keys).filter((source) => source.id !== 'hidot'));
  // A feed the registry does not place: its events outside the US are dropped before its snapshot is stored. With the
  // state lines unreadable it throws, so the feed is Retained on its last checked snapshot (freshness alerts at 24 h).
  const usFilter = (s) => async (rows) => {
    const unknown = `::warning::road work ${s.id} (${s.name}): jurisdiction unknown (registry state "${s.state ?? ''}")`;
    if (!locate) throw new Error('US state lines unreadable; events not checked');
    if (!rows.length) { console.log(`${unknown} and no events to place it by; kept`); return rows; }
    const us = await usRows(rows, locate);
    if (us.dropped) console.log(`::warning::road work ${s.id} (${s.name}): ${us.dropped} of ${rows.length} events outside the US dropped`);
    return us.rows;
  };
  const sources = [
    ...kept.map((s) => ({ ...s, parse: (j) => geojsonRows(j, s, normalizeWzdx), ...(!usStateField(s.state) && { usFilter: usFilter(s) }) })),
    ...CALTRANS.map((url, i) => ({ id: `caltrans-d${i + 1}`, name: 'Caltrans', state: 'california', url, parse: (j) => (j.data ?? []).map((r) => normalizeCaltrans(r)) })),
    ...arcadisSources(keys),
    ...penndotSources(keys),
    { ...ALGO, parse: (j) => asArray(j, ALGO.id).map((e) => normalizeAlgo(e)) },
    { ...MIDRIVE, parse: (j) => asArray(j, MIDRIVE.id).map((r) => normalizeMidrive(r, MIDRIVE)) },
    ...PUBLIC_ROADWORK.map((source) => ({ ...source, parse: (j) => geojsonRows(j, source, source.normalize) })),
  ];
  // First v2 run: each feed's area from the v1 index's feedTiles, so a feed down today still
  // marks where it reports. A feed that has never reported anywhere has no area: it shows only in
  // the manifest's coverage, /health/events and freshness.mjs.
  const seeds = prev ? {} : v1Areas(await store.getJson('events/current.json'));
  const results = await Promise.all(sources.map((s) => refreshFeed(s, prev?.feeds?.[s.id] ?? (seeds[s.id] && { bbox: seeds[s.id] }), ctx)));
  const feeds = Object.fromEntries(sources.map((s, i) => [s.id, results[i].state]));

  const order = new Map(sources.map((s, i) => [s.id, i]));
  // A stand-in's events show only while the feed it backs is not fresh (down, retained or missing its key); then the
  // stand-in's current events replace the backed feed's last copy, which would otherwise show the same work twice.
  const standing = new Set(Object.entries(STAND_INS).filter(([backup, main]) => feeds[backup]?.status === 'fresh' && feeds[main]?.status !== 'fresh').map(([b]) => b));
  for (const [backup, main] of Object.entries(STAND_INS)) if (feeds[backup]) feeds[backup].standsInFor = { feed: main, active: standing.has(backup) };
  const hidden = new Set(Object.entries(STAND_INS).flatMap(([backup, main]) => (standing.has(backup) ? [main] : [backup])));
  const visible = results.flatMap((r, i) => (hidden.has(sources[i].id) ? [] : r.rows.filter((row) => inWindow(row, now))));
  const unique = dedupeAcrossFeeds(visible, order);
  if (visible.length !== unique.length) console.log(`  ${visible.length - unique.length} events repeated by another feed, kept once`);
  for (const [id, f] of Object.entries(feeds)) f.count = unique.filter((r) => r.feed === id).length;
  const tiles = tileRows(unique.map(publicRow));

  // Coverage: a tile is Partial when a feed reporting around it was not confirmed this run. A key
  // absent from `tiles` is empty only where no such feed reports (the phone checks feed bboxes).
  // A feed that has never produced a snapshot has no bbox: it shows in `feeds` and `coverage` only.
  const doubtful = Object.values(feeds).filter((f) => f.coverage !== 'complete' && f.bbox).map((f) => f.bbox);
  const states = [registry.state, ...Object.values(feeds)].map((f) => f.coverage);
  const manifest = {
    schema: 2, builtAt: iso(now), perDegree: PER_DEGREE, aheadHours: AHEAD_MS / HOUR, objectPrefix: OBJECTS,
    coverage: states.every((c) => c === 'complete') ? 'complete' : states.every((c) => c === 'unavailable') ? 'unavailable' : 'partial',
    count: unique.length, registry: registry.state, feeds, skipped, tiles: {},
  };
  const texts = new Map();
  for (const [key, list] of tiles) {
    const text = JSON.stringify(list);
    texts.set(key, text);
    manifest.tiles[key] = { sha256: sha256(text), bytes: Buffer.byteLength(text), ...(doubtful.some((b) => overlaps(b, tileBox(key))) && { coverage: 'partial' }) };
  }
  // Sixteen at a time: a run after a format change writes every tile, not the usual thirty.
  await pool([...texts.values()], 16, (text) => putObject(store, text, ctx.known));
  const manifestText = JSON.stringify(manifest);
  const manifestKey = `${V2}/manifests/${compact(manifest.builtAt)}-${sha256(manifestText).slice(0, 12)}.json`;
  await store.put(manifestKey, manifestText, { cache: OBJECT_CACHE, ifNoneMatch: '*' });

  // The pointer moves last, and only while this run still holds the lock. `previous` is the last
  // usable manifest, which clean-up always keeps.
  const usable = prev && prev.coverage !== 'unavailable';
  const due = gc ?? (!pointer?.gcAt || now - Date.parse(pointer.gcAt) > GC_EVERY_MS);
  const next = { schema: 2, manifest: manifestKey, builtAt: manifest.builtAt, coverage: manifest.coverage,
    previous: usable ? pointer.manifest : pointer?.previous ?? null, gcAt: due ? iso(now) : pointer?.gcAt ?? null };
  await holding();
  await store.put(`${V2}/current.json`, JSON.stringify(next), { cache: POINTER_CACHE });

  const written = await writeV1(store, tiles, texts, feeds, manifest);
  const swept = due ? await collectGarbage(store, next, now, holding) : null;
  return { manifest: manifestKey, coverage: manifest.coverage, count: unique.length, tiles: tiles.size, written, swept, skipped: Object.keys(skipped),
    unavailable: Object.keys(feeds).filter((id) => feeds[id].status === 'unavailable'),
    retained: Object.keys(feeds).filter((id) => feeds[id].status === 'retained') };
}

/** The v1 files older app versions read, the same shape as before. Only changed tiles are rewritten. */
async function writeV1(store, tiles, texts, feeds, manifest) {
  const prev = (await store.getJson('events/current.json')) ?? { tiles: {} };
  const index = { builtAt: manifest.builtAt, perDegree: PER_DEGREE, tiles: {}, feeds: {}, feedTiles: {}, count: manifest.count };
  for (const [id, f] of Object.entries(feeds)) index.feeds[id] = { ok: f.status === 'fresh', count: f.count, ...(f.error && { error: f.error }) };
  const writes = [];
  for (const [key, list] of tiles) {
    const text = texts.get(key), hash = shortHash(text);
    index.tiles[key] = hash;
    for (const r of list) (index.feedTiles[r.feed] ??= new Set()).add(key);
    if (prev.tiles?.[key] !== hash) writes.push(() => store.put(`events/t/${key}.json`, text, { cache: 'public, max-age=86400' }));
  }
  await pool(writes, 16, (w) => w());
  const gone = Object.keys(prev.tiles ?? {}).filter((key) => !tiles.has(key)).map((key) => `events/t/${key}.json`);
  if (gone.length) await store.remove(gone);
  index.feedTiles = Object.fromEntries(Object.entries(index.feedTiles).map(([id, set]) => [id, [...set]]));
  await store.put('events/current.json', JSON.stringify(index), { cache: POINTER_CACHE });
  return writes.length;
}

/**
 * Mark and sweep, in the publisher's lock. Keeps every manifest under 35 days old plus the current
 * and previous; re-reads ALL of them and deletes only objects none lists. A retained manifest that
 * cannot be read stops the sweep before anything is deleted. No bucket age rule may ever touch
 * events/v2/objects: a new manifest can reuse an old hash.
 */
export async function collectGarbage(store, pointer, now, holding = async () => {}) {
  const manifests = (await store.list(`${V2}/manifests/`)).map((o) => o.key);
  const keep = manifests.filter((k) => k === pointer.manifest || k === pointer.previous || !(now - manifestTime(k) >= RETAIN_MS));
  const expired = manifests.filter((k) => !keep.includes(k));
  const live = new Set();
  await pool(keep, 16, async (k) => {
    const m = await store.getJson(k);
    if (!m) throw new Error(`retained manifest ${k} unreadable; nothing deleted`);
    for (const key of referencedKeys(m)) live.add(key);
  });
  const orphans = (await store.list(OBJECTS)).map((o) => o.key).filter((k) => !live.has(k));
  await holding();
  // Manifests first: a sweep cut short never leaves a kept manifest naming a deleted object.
  await store.remove(expired);
  await store.remove(orphans);
  return { manifestsKept: keep.length, manifestsDeleted: expired.length, objectsKept: live.size, objectsDeleted: orphans.length };
}

if (typeof process !== 'undefined' && process.argv?.[1]?.endsWith('events.mjs')) {
  const { openStore, withLock, restStore } = await import('./store.mjs');
  const dir = process.argv[2];
  const legacy = !dir && !process.env.R2_ACCESS_KEY_ID && process.env.CLOUDFLARE_API_TOKEN;
  const store = legacy ? restStore() : await openStore(dir);
  // WZDX_KEYS (registry feeds) and ROADWORK_KEYS (keys added since: more registry feeds, the Arcadis 511 sites), merged.
  // A malformed secret must not stop the publish: it is ignored with a warning, and the other feeds go on.
  const json = (name) => {
    try {
      const v = JSON.parse(process.env[name] || '{}');
      if (v && typeof v === 'object' && !Array.isArray(v)) return v;
    } catch {}
    console.log(`::warning::${name} is not a JSON object of feed id to key; its keyed feeds are skipped`);
    return {};
  };
  const opts = { keys: { ...json('WZDX_KEYS'), ...json('ROADWORK_KEYS') }, rollback: process.env.ROLLBACK === '1' };
  // GitHub masks the whole secret, not the keys inside it: mask each one so no log line can print it.
  for (const k of Object.values(opts.keys)) if (typeof k === 'string' && k) console.log(`::add-mask::${k}`);
  const started = Date.now();
  if (legacy) console.log('LEGACY REST path: no lock and no clean-up. The public data repo publishes through R2_* instead.');
  const result = legacy ? await refreshEvents(store, { ...opts, gc: false })
    : await withLock(store, 'events', 30 * 60_000, (holding) => refreshEvents(store, { ...opts, holding }));
  const manifest = await store.getJson(result.manifest);
  for (const [id, f] of Object.entries(manifest.feeds).sort()) {
    console.log(`  ${id}: ${f.status === 'unavailable' ? `UNAVAILABLE ${f.error}` : `${f.count} shown of ${f.total}${f.status === 'retained' ? `, RETAINED from ${f.lastValidatedAt} (${f.error})` : ''}`}`);
    // A source not refreshed this run is a warning annotation on the run, not a failure: the hourly publish goes on
    // with its last snapshot, and freshness.mjs fails once it is 24 h old.
    if (f.status !== 'fresh') console.log(`::warning::road work ${id} (${f.name}) not refreshed: ${f.status}, last checked ${f.lastValidatedAt ?? 'never'} (${f.error})`);
  }
  for (const [id, s] of Object.entries(manifest.skipped ?? {}).sort()) console.log(`::warning::road work ${id} (${s.name}) skipped, not published: ${s.reason}`);
  console.log(JSON.stringify(result), `${Date.now() - started} ms`);
}
