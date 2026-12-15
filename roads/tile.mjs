// Cuts road lines into the tiles worker.mjs reads. build.sh runs it in two steps:
//   node tile.mjs add <work> [state]  < roads.geojsonseq   one state at a time; appends to <work>/raw (and the state's ingest, ingest.mjs)
//   node tile.mjs finish <work>                     dedupes, packs into <work>/tiles, writes build.json
// Appending state by state keeps memory and disk flat, and a tile on a state border simply
// collects ways from both states; `finish` drops the copies (Geofabrik extracts overlap).
import fs from 'node:fs';
import path from 'node:path';
import readline from 'node:readline';
import zlib from 'node:zlib';
import crypto from 'node:crypto';
import { MAX_TILE_BYTES, PER_DEGREE } from './query.mjs';
import { encodeTile3, headLength, blockOf, SCHEMA, TAGS } from '../format/roadTile.mjs';
import { withWayExtras } from './waysExtra.mjs';
import { startDiff } from './road-diff.mjs';
import { loadIngest, extraRows, freshFeature, osmCoverage, clip } from './ingest.mjs';

// Ways Overpass would also return but a truck can never drive. The app's name match would
// otherwise happily snap a route onto a footpath that shares a street's name.
export const NOT_FOR_VEHICLES = new Set(['footway', 'path', 'cycleway', 'steps', 'pedestrian', 'bridleway', 'corridor',
  'proposed', 'construction', 'platform', 'elevator']);
// v2 keeps every road a car can drive, named or not (owner, 2026-11-30: "every road, street, alley ... no more misses"): tracks,
// driveways, parking aisles and private roads too, each with its class (`highway`, `service`, `access` tags), so a reader that picks a road
// for a truck still prefers the bigger ones. The app's readers (app services/mapData.ts): readRoadElements and localRoadsMatching read by
// ref or name, so an unnamed way never reaches them; localRampsIn reads ramps only; localRoadsIn reads motorway to residential, so a track,
// driveway or parking aisle (service) never reaches it, while an unnamed residential or unclassified way does, as before. localRoadsNear
// (nearest roads) has no class filter: routing.ts tilequerySnap keeps motorway to tertiary only (selectRoadFeature DRIVABLE_CLASSES),
// permitRoute.ts tilequery matches by name or number (isRoad), the road labels draw names. Left out unnamed: roads no car may use
// (busways, bus guideways, race tracks).
const NOT_FOR_CARS_UNNAMED = new Set(['bus_guideway', 'busway', 'raceway']);
export const keepUnnamed = (p) => !NOT_FOR_CARS_UNNAMED.has(p.highway);
// OSM's own other names and numbers, indexed in v2 as extra groups of the way (as the ingest's): a permit prints the one the sign or the
// DOT uses. Not old_ref: a retired number on the pavement it left is read only where no way carries it today (TAGS, the app's guard).
export const OTHER_NAMES = ['alt_name', 'old_name', 'official_name', 'loc_name', 'short_name', 'name_1', 'name_2'];
export const OTHER_REFS = ['reg_ref', 'nat_ref', 'unsigned_ref'];
const values = (v) => String(v ?? '').split(';').map((x) => x.trim()).filter(Boolean);
function otherRows(p) {
  const own = new Set(values(p.name)), ownRef = new Set(values(p.ref));
  return [...new Set(OTHER_NAMES.flatMap((k) => values(p[k])))].filter((n) => !own.has(n)).map((name) => ({ ref: p.ref ?? '', name }))
    .concat([...new Set(OTHER_REFS.flatMap((k) => values(p[k])))].filter((r) => !ownRef.has(r)).map((ref) => ({ ref, name: p.name ?? '' })));
}
// v2 is read straight from R2 (no Worker), so its cap is only a sanity bound: dense tiles are never pruned to fit
// (spec section 4). Boston's is 3.8 MB; New York's will be larger.
const V2_MAX_TILE_BYTES = 16 * 1024 * 1024;
const clean = (s) => (s ?? '').replace(/[\t\r\n]/g, ' ');
const r5 = (x) => Math.round(x * 1e5) / 1e5; // ~1 m, far finer than a route needs

// One GeoJSON feature from `osmium export` → { v1, v2, keys } (v1 null for an unnamed road), or null to skip it. `ingest`: the state's
// ingest (ingest.mjs loadIngest): a way it lists gets v2 rows under each extra ref and name too (same id, geometry and tags; v1 is OSM's only).
// `extra`: such rows given directly (a new way's further names).
export const ROUTE_NEW_WAYS = false; // see add(): every ingest new way is held back for now
export function toLine(feature, ingest = null, extra = []) {
  // A DOT's name or number for a way OSM leaves without one (ways-extra.json, NC's SR-1544 at I-95 exit 145).
  const p = withWayExtras(feature.properties?.['@id'] ?? '', feature.properties ?? {}, feature.geometry?.coordinates);
  if (NOT_FOR_VEHICLES.has(p.highway) || feature.geometry?.type !== 'LineString') return null;
  const named = Boolean(p.ref || p.name);
  if (!named && !keepUnnamed(p)) return null;
  const pts = feature.geometry.coordinates.map(([lon, lat]) => [r5(lat), r5(lon)]);
  // Every tile any segment's bounding box touches: a superset of the tiles the line crosses,
  // which is what the worker needs, since it reads only the tiles under the asked box.
  const keys = new Set();
  for (let i = 0; i < pts.length; i++) {
    const [a, b] = [pts[i], pts[Math.min(i + 1, pts.length - 1)]];
    for (let r = Math.floor(Math.min(a[0], b[0]) * PER_DEGREE); r <= Math.floor(Math.max(a[0], b[0]) * PER_DEGREE); r++)
      for (let c = Math.floor(Math.min(a[1], b[1]) * PER_DEGREE); c <= Math.floor(Math.max(a[1], b[1]) * PER_DEGREE); c++) keys.add(`${r}_${c}`);
  }
  const flat = pts.flat().join(',');
  const head = `${p['@id']}\t${clean(p.ref)}\t${clean(p.name)}\t${flat}`;
  const tags = JSON.stringify(Object.fromEntries(TAGS.filter((t) => p[t] != null).map((t) => [t, String(p[t])])));
  const entry = ingest?.byWay.get(String(p['@id']));
  const rows = [...otherRows(p), ...(entry ? extraRows(entry, feature.geometry.coordinates, p.ref, p.name) : []), ...extra];
  // A row the ingest gives only part of the way carries that part's geometry (same id): a name lies only where its source ran.
  const flatOf = (r) => (r.span ? clip(feature.geometry.coordinates, r.span).map(([lon, lat]) => `${r5(lat)},${r5(lon)}`).join(',') : flat);
  const v2 = `${head}\t${tags}\n${rows.map((r) => [r, flatOf(r)]).filter(([, f]) => f).map(([r, f]) => `${p['@id']}\t${clean(r.ref)}\t${clean(r.name)}\t${f}\t${tags}\n`).join('')}`;
  return { v1: named ? `${head}\n` : null, v2, keys, extra: rows.length };
}

async function add(work, state) {
  const raw = path.join(work, 'raw'), raw2 = path.join(work, 'raw2');
  fs.mkdirSync(raw, { recursive: true });
  fs.mkdirSync(raw2, { recursive: true });
  const buffered = new Map(), buffered2 = new Map();
  let bytes = 0, ways = 0, named = 0, extra = 0, fresh = 0, mapped = 0, unverified = 0, held = 0;
  // TIGER/Line's and the state DOT's names and numbers for this state's ways, and the roads only they have (ingest.mjs; none: OSM only).
  const ingest = state ? await loadIngest(work, state) : null;
  const flush = () => {
    for (const [key, lines] of buffered) fs.appendFileSync(path.join(raw, key), lines.join(''));
    for (const [key, lines] of buffered2) fs.appendFileSync(path.join(raw2, key), lines.join(''));
    buffered.clear(); buffered2.clear();
    bytes = 0;
  };
  const here = new Map(); // ways of this state in each tile: road-diff.mjs names a tile's state by it
  const push = (map, key, line) => { if (!map.has(key)) map.set(key, []); map.get(key).push(line); bytes += line.length; };
  // This state's road route relations by way (build.sh, routes.mjs), kept as the way's `routes` tag.
  const routesFile = path.join(work, 'routes.tsv'), routes = new Map(), routed = [];
  if (fs.existsSync(routesFile)) for (const line of fs.readFileSync(routesFile, 'utf8').split('\n')) {
    const tab = line.indexOf('\t');
    if (tab > 0) routes.set(line.slice(0, tab), line.slice(tab + 1));
  }
  for await (const text of readline.createInterface({ input: process.stdin, crlfDelay: Infinity })) {
    if (!text.trim()) continue;
    const feature = JSON.parse(text.replace(/^\x1e/, ''));
    const carried = routes.get(String(feature.properties?.['@id']));
    if (carried) feature.properties.routes = carried;
    const out = toLine(feature, ingest);
    if (!out) continue;
    extra += out.extra;
    // crossings.mjs finds where these cross state lines: only ways the tiles keep.
    if (carried && feature.geometry?.type === 'LineString') {
      const p = feature.properties;
      routed.push(`${JSON.stringify({ id: p['@id'], routes: carried, oneway: p.oneway ?? null, highway: p.highway ?? null, junction: p.junction ?? null, coords: feature.geometry.coordinates })}\n`);
      if (routed.length >= 10_000) fs.appendFileSync(path.join(work, 'routed.jsonl'), routed.splice(0).join(''));
    }
    ways++;
    if (out.v1) named++;
    for (const key of out.keys) {
      if (out.v1) push(buffered, key, out.v1);
      push(buffered2, key, out.v2);
      here.set(key, (here.get(key) ?? 0) + 1);
    }
    if (bytes > 256e6) flush();
  }
  // Roads only TIGER or the DOT has: v2 only, through the same rules as OSM's. One OSM has mapped since the ingest ran (today's OSM, just
  // written to raw2, runs along half of it, ingest.py's rules) is OSM's now and dropped, so it is never there twice.
  flush();
  const covered = ingest ? osmCoverage(work) : null;
  for await (const w of ingest?.fresh() ?? []) {
    // Owner, 2026-11-30: no new way reaches the tiles for now, DOT-backed ones included: of five checked on Google, all five were a DOT
    // line drawn 40-100 m off a road OSM already has (LA 3235 along Adam Blvd's shoulder, LA 1267 in a median). Only names and numbers
    // on OSM's own ways are routed. ROUTE_NEW_WAYS comes back once a "same ref within 100 m" duplicate check exists.
    if (!ROUTE_NEW_WAYS) { held++; continue; }
    if (w.unverified) { unverified++; continue; } // TIGER alone, no name, no DOT line: kept in the ingest file, not routed (ingest.py)
    if (covered(w)) { mapped++; continue; }
    const { feature, extra: more } = freshFeature(w);
    const out = toLine(feature, null, more);
    if (!out) continue;
    fresh++;
    for (const key of out.keys) push(buffered2, key, out.v2);
    if (bytes > 256e6) flush();
  }
  flush();
  if (routed.length) fs.appendFileSync(path.join(work, 'routed.jsonl'), routed.join(''));
  fs.appendFileSync(path.join(work, 'tile-states.tsv'), [...here].map(([key, n]) => `${key}\t${state ?? '?'}\t${n}\n`).join(''));
  // A state with no roads means the download or the export went wrong, not an empty state.
  if (!named) throw new Error('no roads in this extract');
  console.log(`  ${named} named ways, ${ways} for v2${ingest ? `; ingest: ${extra} extra name/number rows, ${fresh} new ways (${held} held back, ${mapped} OSM has mapped since, ${unverified} unverified left out)` : ''}`);
}

// Dedupes a tile's lines by way id (border tiles get the same way from two states) and packs
// them in the format query.mjs readTile documents.
export function packTile(lines) {
  const seen = new Set(), groups = new Map();
  for (const line of lines) {
    const t1 = line.indexOf('\t');
    const id = line.slice(0, t1);
    if (!line || seen.has(id)) continue;
    seen.add(id);
    const t3 = line.indexOf('\t', line.indexOf('\t', t1 + 1) + 1);
    const key = line.slice(t1 + 1, t3);
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(`${id}\t${line.slice(t3 + 1)}`);
  }
  const members = [], byRef = new Map(), byName = new Map();
  const add = (index, value, at) => { if (value) { if (!index.has(value)) index.set(value, []); index.get(value).push(at); } };
  let offset = 0;
  for (const [key, ways] of groups) {
    const gz = zlib.gzipSync(`${key}\n${ways.join('\n')}`, { level: 9 });
    const [ref, name] = key.split('\t');
    add(byRef, ref, `${offset}:${gz.length}`);
    add(byName, name, `${offset}:${gz.length}`);
    members.push(gz);
    offset += gz.length;
  }
  const pack = (index) => zlib.gzipSync(`${[...index.keys()].join('\n')}\0${[...index.values()].map((ats) => ats.join(' ')).join('\n')}`, { level: 9 });
  const refs = pack(byRef), names = pack(byName), head = Buffer.alloc(8);
  head.writeUInt32LE(refs.length, 0);
  head.writeUInt32LE(names.length, 4);
  return Buffer.concat([head, refs, names, ...members]);
}

// v2 (schema 3, plan 1.1 and spec section 4). Each tile is encoded as road tile v3 (format/roadTile.mjs: read by byte
// ranges), and the tiles of one 2° block are packed back to back into pack objects of at most PACK_MAX_BYTES, each
// stored once under its SHA-256. A block manifest, also stored under its SHA-256, lists every tile of the block:
// its pack, offset, length and SHA-256, and its head's length and SHA-256 (the first range a reader fetches).
// The build's manifest (manifest2.json) maps each block to its block manifest. A listed tile that is missing is an
// error, never "no roads here".
const PACK_MAX_BYTES = 48 * 1024 * 1024;
const sha256 = (bytes) => crypto.createHash('sha256').update(bytes).digest('hex');
export function packTilesV2(work, diff = null) {
  const raw2 = path.join(work, 'raw2'), out = path.join(work, 'tiles2');
  fs.mkdirSync(path.join(out, 'packs'), { recursive: true });
  fs.mkdirSync(path.join(out, 'blocks'), { recursive: true });
  const byBlock = new Map();
  for (const key of fs.readdirSync(raw2).sort()) {
    const b = blockOf(key);
    if (!byBlock.has(b)) byBlock.set(b, []);
    byBlock.get(b).push(key);
  }
  const blocks = {};
  let bytes = 0, tileCount = 0;
  for (const [block, keys] of [...byBlock].sort(([a], [b]) => (a < b ? -1 : 1))) {
    const tiles = {}, packs = [];
    let pending = [], pendingBytes = 0, pendingKeys = [];
    const flush = () => {
      if (!pending.length) return;
      const pack = Buffer.concat(pending), hash = sha256(pack), packKey = `roads/v2/packs/${hash}.bin`;
      fs.writeFileSync(path.join(out, 'packs', `${hash}.bin`), pack);
      packs.push({ key: packKey, sha256: hash, bytes: pack.length });
      for (const k of pendingKeys) tiles[k].key = packKey;
      pending = []; pendingBytes = 0; pendingKeys = [];
    };
    for (const key of keys) {
      const ways = fs.readFileSync(path.join(raw2, key), 'utf8').split('\n').filter(Boolean).map((line) => {
        const [id, ref, name, flat, tags] = line.split('\t');
        return { id, ref, name, coords: flat.split(',').map(Number), tags: JSON.parse(tags) };
      });
      const tile = encodeTile3(ways, key);
      diff?.tile(key, ways);
      if (tile.length > V2_MAX_TILE_BYTES) throw new Error(`v2 tile ${key} is ${tile.length} bytes, over ${V2_MAX_TILE_BYTES}`);
      if (pendingBytes + tile.length > PACK_MAX_BYTES) flush();
      const head = headLength(tile);
      tiles[key] = { key: null, offset: pendingBytes, bytes: tile.length, sha256: sha256(tile), head, headSha256: sha256(tile.subarray(0, head)) };
      pending.push(tile); pendingKeys.push(key); pendingBytes += tile.length;
      fs.rmSync(path.join(raw2, key));
      bytes += tile.length; tileCount++;
    }
    flush();
    const text = JSON.stringify({ schema: SCHEMA, block, packs, tiles }), hash = sha256(text);
    fs.writeFileSync(path.join(out, 'blocks', `${hash}.json`), text);
    blocks[block] = { key: `roads/v2/blocks/${hash}.json`, sha256: hash, bytes: Buffer.byteLength(text) };
  }
  return { blocks, bytes, tileCount };
}

function finish(work) {
  const raw = path.join(work, 'raw'), tiles = path.join(work, 'tiles');
  fs.mkdirSync(tiles, { recursive: true });
  let tileCount = 0, bytes = 0;
  for (const key of fs.readdirSync(raw)) {
    const tile = packTile(fs.readFileSync(path.join(raw, key), 'utf8').split('\n'));
    // The worker refuses bigger tiles; a build that makes one must not go live.
    if (tile.length > MAX_TILE_BYTES) throw new Error(`tile ${key} is ${tile.length} bytes, over ${MAX_TILE_BYTES}`);
    fs.writeFileSync(path.join(tiles, `${key}.bin`), tile);
    fs.rmSync(path.join(raw, key));
    tileCount++; bytes += tile.length;
  }
  if (!tileCount) throw new Error('no tiles');
  const sourceDates = Object.fromEntries(fs.readFileSync(path.join(work, 'sources.txt'), 'utf8').trim().split('\n').map((l) => l.split(' ')));
  const builtAt = new Date().toISOString().replace(/\.\d+Z$/, 'Z');
  const build = { buildId: builtAt.replace(/[-:]/g, ''), builtAt, tileCount, sourceDates };
  fs.writeFileSync(path.join(work, 'build.json'), JSON.stringify(build, null, 1) + '\n');
  console.log(`${tileCount} tiles, ${(bytes / 1e6).toFixed(1)} MB`);
  // A v2 failure must not cost the v1 build above: without manifest2.json the roads2 publish fails on its own, after
  // v1 is live (roads.yml publishes v1 first).
  let v2;
  // What this build lost against the live one (road-diff.mjs): it reports and never fails the build.
  const diff = startDiff(work);
  try { v2 = packTilesV2(work, diff); } catch (error) { console.error(`::error::v2 tiles not built: ${error.message}`); return; }
  const manifest = {
    schema: SCHEMA, buildId: build.buildId, builtAt, grid: { perDegree: PER_DEGREE, blockDegrees: 2 },
    // Coverage is the states built; a tile key absent from its block manifest (or a block absent here) is empty only
    // inside them.
    coverage: { states: Object.keys(sourceDates).sort(), complete: true },
    sourceDates, tileCount: v2.tileCount, blocks: v2.blocks,
  };
  fs.writeFileSync(path.join(work, 'manifest2.json'), JSON.stringify(manifest) + '\n');
  console.log(`v2: ${v2.tileCount} tiles in ${Object.keys(v2.blocks).length} blocks, ${(v2.bytes / 1e6).toFixed(1)} MB`);
  diff?.finish(build.buildId);
}

const [cmd, work] = process.argv.slice(2);
if (cmd === 'add') await add(work, process.argv[4]);
else if (cmd === 'finish') finish(work);
else if (cmd) throw new Error(`usage: node tile.mjs add|finish <work dir>`);
