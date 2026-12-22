// Uploads a finished build (build.sh output) to R2 and makes it live. The one publish entry for
// roads, places (KIND=pois), traffic signals (KIND=signals), road names (KIND=names), ingest files (KIND=ingest), freeway exits (KIND=exits), frontage roads (KIND=frontage), bridges (KIND=bridges), the junction index (KIND=junctions), mileposts (KIND=mileposts), railroad crossings (KIND=rail) and fuel (KIND=fuel), for scheduled and manual runs alike:
//   R2_S3_ENDPOINT=… R2_ACCESS_KEY_ID=… R2_SECRET_ACCESS_KEY=… node publish.mjs   R2's S3 API
//   ROLLBACK=1 …   allows a build from older sources than the live one
//   STORE_DIR=<folder> node publish.mjs                                           the same, into a folder
// WORK (default .build) is the build to upload; R2_BUCKET defaults to routeall-roads.
// LEGACY, until the public data repo's writer takes over (the old schedule is disabled first):
//   CLOUDFLARE_API_TOKEN=… CLOUDFLARE_ACCOUNT_ID=… node publish.mjs   Cloudflare's REST API, paced
//   WRANGLER=1 node publish.mjs                                         the same through wrangler's login
//
// The bucket is PUBLIC (tiles.routeall.app): upload nothing but tiles and build metadata.
//
// Through the S3 API, inside the dataset's lock (store.mjs, one writer at a time):
// - Only changed tiles are uploaded. A tile whose MD5 matches the live build's copy is copied
//   inside R2 instead; one already uploaded by an interrupted run of this build is skipped. Each
//   upload carries its Content-MD5, so R2 rejects corrupted bytes.
// - Order matters. Every tile first; any tile that still fails after retries stops the run. Then
//   <kind>/<buildId>/build.json, and <kind>/current.json LAST, while still holding the lock. Until
//   the pointer moves, phones keep reading the previous build.
// - Then clean-up: builds other than the new and the previous live one are deleted once the
//   build that replaced them has been live for a day. v1 builds are full copies under their own
//   prefix (old app versions read those paths), so 35 days of daily builds would be ~50 GB; the
//   35-day retention applies to the content-addressed v2 data instead.
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { execFileSync } from 'node:child_process';

const WORK = process.env.WORK ?? new URL('.build', import.meta.url).pathname;
const BUCKET = process.env.R2_BUCKET ?? 'routeall-roads';
const TILE_CACHE = 'public, max-age=31536000, immutable'; // a build's tiles never change
const POINTER_CACHE = 'public, max-age=300'; // edge 300 s (Cloudflare .json cache rule) + browser 300 s: up to ~10 minutes, unless purgeEdge runs
// tiles.routeall.app's zone. A pointer's edge copy is dropped right after it moves (purgeEdge).
const PUBLIC_HOST = 'tiles.routeall.app', ZONE_ID = process.env.CLOUDFLARE_ZONE_ID ?? '48cb7d46a5211b37e32d3ac745a8c5a6';
const PARALLEL = 24;
const DAY = 86_400_000;
const ROLLBACK = process.env.ROLLBACK === '1';
const KIND = process.env.KIND ?? 'roads';

/*
  Content-addressed data (road tiles v2, state boundaries, the junction index; plan 1.5, spec section 5): each object is named by its
  SHA-256 and never changes, a build is a manifest listing the objects it uses (for roads v2, through its block
  manifests), and <prefix>/current.json points at the live manifest. A new build uploads only objects not already there, then its manifest, then the pointer LAST.
  Clean-up is mark-and-sweep in the same lock: keep every manifest built in the last RETAIN_DAYS plus the current and
  previous ones, re-read them all, and delete only objects none of them lists. There is no bucket age rule on these
  objects, because a new manifest can reuse an old one.
*/
const RETAIN_DAYS = 35;
// Road tiles v2 manifests: schema 2 listed every tile object; schema 3 (format/roadTile.mjs) lists one block manifest
// per 2° block, and each block manifest lists its pack objects. `read` gets a listed JSON object (the build's folder
// while uploading, the store while sweeping). Both schemas stay readable here: a retained schema-2 build keeps its
// objects until it ages out.
const ROADS_V2 = {
  prefix: 'roads/v2', manifest: () => path.join(WORK, 'manifest2.json'), dir: () => path.join(WORK, 'tiles2'),
  folders: ['objects/', 'blocks/', 'packs/'],
  async objects(m, read) {
    if (m.schema === 2) return Object.values(m.tiles);
    const blocks = Object.values(m.blocks);
    const packs = await pool(blocks, 16, async (b) => {
      const block = await read(b);
      if (!block?.packs) throw new Error(`block manifest ${b.key} could not be read`);
      return block.packs;
    });
    return [...blocks, ...packs.flat()];
  },
  // A schema-2 build folder holds its tiles flat; a schema-3 one has blocks/ and packs/.
  local: (o) => (o.key.startsWith('roads/v2/objects/') ? o.key.split('/').pop() : o.key.slice('roads/v2/'.length)),
};
const BOUNDARIES = {
  prefix: 'boundaries/v1', manifest: () => path.join(WORK, 'boundaries', 'manifest.json'), dir: () => path.join(WORK, 'boundaries', 'objects'),
  folders: ['objects/'],
  // `crossings` (crossings.mjs): where numbered routes cross state lines, published with the grid it was built against.
  objects: async (m) => [m.index, ...Object.values(m.blocks), ...(m.crossings ? [m.crossings] : [])], local: (o) => o.key.split('/').pop(),
};
// The junction index (junctions.mjs): per state, a crossings object and up to 64 buckets of road pairs.
const JUNCTIONS = {
  prefix: 'junctions/v1', manifest: () => path.join(WORK, 'junctions', 'manifest.json'), dir: () => path.join(WORK, 'junctions', 'objects'),
  folders: ['objects/'],
  objects: async (m) => {
    // A build of a few states (STATES=…) would take every other state out of the live index.
    if (m.partial) throw new Error(`junctions build ${m.buildId} is partial (${Object.keys(m.states).join(' ')}); not publishing`);
    return Object.values(m.states).flatMap((s) => [s.crossings, ...Object.values(s.buckets)]);
  },
  local: (o) => o.key.split('/').pop(),
};
/** Runs fn over items, at most n at a time; results in order. */
async function pool(items, n, fn) {
  const { pool: run } = await import('./store.mjs');
  const out = new Array(items.length);
  await run(items, n, async (x, i) => { out[i] = await fn(x, i); });
  return out;
}
export const stampOf = (id) => Date.parse(id.replace(/^(\d{4})(\d\d)(\d\d)T(\d\d)(\d\d)(\d\d)Z$/, '$1-$2-$3T$4:$5:$6Z'));
/** The publishing clock; PUBLISH_NOW_MS lets the tests publish "40 days ago". */
const nowMs = () => Number(process.env.PUBLISH_NOW_MS) || Date.now();
/**
 * Manifests to keep: current, previous, or replaced less than RETAIN_DAYS ago. A phone can hold a manifest it read
 * while it was current, so the clock starts when the next build actually REPLACED it, read from the publication
 * ledger (<prefix>/published.json, written under the lock right after the pointer moves). Folder timestamps were not
 * enough: a manifest whose publish failed before the pointer moved never replaced anything, yet counted as the
 * replacement and cut the live build's 35 days short (Codex review 2026-10-31, #10). A build the ledger does not know
 * (published before it existed, or never published) is kept until the ledger is RETAIN_DAYS old.
 */
export function retainedBuilds(ids, current, previous, now = Date.now(), history = []) {
  const at = new Map(history.map((h, i) => [h.buildId, i]));
  const started = history.map((h) => h.at).filter(Boolean).map(Date.parse).sort((a, b) => a - b)[0];
  const recent = (iso) => iso == null || now - Date.parse(iso) <= RETAIN_DAYS * DAY;
  return ids.filter((id) => {
    if (id === current || id === previous) return true;
    if (!at.has(id)) return started == null || now - started <= RETAIN_DAYS * DAY;
    const next = history[at.get(id) + 1];
    return !next || recent(next.at);
  });
}


// STORE_DIR=<folder> runs the same path into a folder, for checking it by hand.
if (process.env.R2_ACCESS_KEY_ID || process.env.STORE_DIR) {
  const { openStore, withLock } = await import('./store.mjs');
  const store = await openStore(process.env.STORE_DIR);
  const run = KIND === 'fuel' ? publishFuel : KIND === 'roads2' ? (st, h) => publishAddressed(st, h, ROADS_V2)
    : KIND === 'boundaries' ? (st, h) => publishAddressed(st, h, BOUNDARIES) : KIND === 'junctions' ? (st, h) => publishAddressed(st, h, JUNCTIONS) : KIND === 'signals' ? publishSignals
    : KIND === 'names' || KIND === 'exits' || KIND === 'frontage' || KIND === 'bridges' || KIND === 'mileposts' || KIND === 'rail' ? (st, h) => publishNames(st, h, KIND)
    : KIND === 'ingest' ? publishIngest : publishBuild;
  await withLock(store, KIND, (KIND === 'fuel' ? 1 : 6) * 3_600_000, (holding) => run(store, holding));
  process.exit(0);
}

async function publishAddressed(store, holding, kind) {
  const crypto = await import('node:crypto');
  const manifestText = fs.readFileSync(kind.manifest(), 'utf8'), manifest = JSON.parse(manifestText);
  const objects = await kind.objects(manifest, async (o) => JSON.parse(fs.readFileSync(path.join(kind.dir(), kind.local(o)), 'utf8')));
  const live = await store.getJson(`${kind.prefix}/current.json`);
  // A build id is immutable: its manifest is edge-cached for a year, so a different text under the same id would fail
  // the pointer's sha256 check for readers. Re-running the same build is fine.
  const published = (await store.get(`${kind.prefix}/${manifest.buildId}/manifest.json`))?.text;
  if (published != null && published !== manifestText) throw new Error(`${kind.prefix} build ${manifest.buildId} is already published with a different manifest; build a new id`);
  if (live && live.buildId > manifest.buildId && !ROLLBACK) throw new Error(`live ${kind.prefix} build ${live.buildId} is newer than ${manifest.buildId}; ROLLBACK=1 to go back`);
  const listAll = async () => (await Promise.all(kind.folders.map((f) => store.list(`${kind.prefix}/${f}`)))).flat();
  const have = new Set((await listAll()).map((o) => o.key));
  const missing = objects.filter((o) => !have.has(o.key));
  console.log(`${kind.prefix} ${manifest.buildId}: ${objects.length} objects, ${missing.length} to upload; live ${live?.buildId ?? 'none'}`);
  const t0 = Date.now();
  await pool(missing, PARALLEL, async (o) => {
    const bytes = fs.readFileSync(path.join(kind.dir(), kind.local(o)));
    // The name is the promise: an object whose bytes do not hash to it never goes up.
    if (bytes.length !== o.bytes || crypto.createHash('sha256').update(bytes).digest('hex') !== o.sha256) throw new Error(`${o.key} does not match its manifest entry`);
    await store.put(o.key, bytes, { type: o.key.endsWith('.json') ? 'application/json' : 'application/octet-stream', cache: TILE_CACHE });
  });
  console.log(`objects in place in ${Math.round((Date.now() - t0) / 1000)} s`);
  // Objects first, then the manifest, then the pointer LAST.
  const manifestKey = `${kind.prefix}/${manifest.buildId}/manifest.json`;
  await store.put(manifestKey, manifestText, { type: 'application/json', cache: TILE_CACHE });
  const previous = live?.buildId === manifest.buildId ? live.previous : live?.buildId;
  await holding();
  // The pointer names the manifest's schema, SHA-256 and size, so a reader can check it and keep it on disk.
  await store.put(`${kind.prefix}/current.json`, JSON.stringify({ buildId: manifest.buildId, manifest: manifestKey, schema: manifest.schema,
    sha256: crypto.createHash('sha256').update(manifestText).digest('hex'), bytes: Buffer.byteLength(manifestText), ...(previous && { previous }) }),
  { type: 'application/json', cache: POINTER_CACHE });
  console.log(`live: ${kind.prefix} ${manifest.buildId}`);
  await purgeEdge(`${kind.prefix}/current.json`);
  // What the next build compares itself with, and what this one lost (road-diff.mjs): one object each, written over, so they never pile up.
  // After the pointer, so the summary is always the live build's. Best effort: the tiles are live either way.
  if (kind === ROADS_V2) for (const [file, type] of [['summary.jsonl.gz', 'application/gzip'], ['road-diff.json', 'application/json']]) {
    const local = path.join(WORK, file);
    if (fs.existsSync(local)) await store.put(`${kind.prefix}/${file}`, fs.readFileSync(local), { type, cache: POINTER_CACHE }).catch((e) => console.log(`::warning::${file} not published: ${e.message}`));
  }
  // The publication ledger: when each build became current, so retention counts from its actual replacement.
  const ledgerKey = `${kind.prefix}/published.json`;
  const ledger = (await store.getJson(ledgerKey))?.builds ?? (live && live.buildId !== manifest.buildId ? [{ buildId: live.buildId, at: null }] : []);
  const stamp = new Date(nowMs()).toISOString();
  // The build being replaced went live, but its own ledger write can have failed after the pointer moved. Record it
  // now, as current until this moment: unknown, it would age from the ledger's start and go before its 35 days.
  if (live && live.buildId !== manifest.buildId && !ledger.some((b) => b.buildId === live.buildId)) ledger.push({ buildId: live.buildId, at: stamp });
  if (ledger.at(-1)?.buildId !== manifest.buildId) ledger.push({ buildId: manifest.buildId, at: stamp });
  await store.put(ledgerKey, JSON.stringify({ schema: 1, builds: ledger }), { type: 'application/json', cache: POINTER_CACHE });

  // Mark and sweep, still holding the lock: block manifests and packs (schema 3) are marked like tiles (schema 2).
  const manifestKeys = (await store.list(`${kind.prefix}/`)).map((o) => o.key).filter((k) => /\/\d{8}T\d{6}Z\/manifest\.json$/.test(k));
  const ids = manifestKeys.map((k) => k.split('/').at(-2)).sort();
  const keep = new Set(retainedBuilds(ids, manifest.buildId, previous, nowMs(), ledger));
  const marked = new Set();
  const blockCache = new Map(); // a block manifest shared by several retained builds is read once
  const fromStore = (o) => { if (!blockCache.has(o.key)) blockCache.set(o.key, store.getJson(o.key)); return blockCache.get(o.key); };
  for (const id of keep) {
    const m = await store.getJson(`${kind.prefix}/${id}/manifest.json`);
    if (!m) throw new Error(`retained manifest ${id} could not be read; nothing deleted`);
    for (const o of await kind.objects(m, fromStore)) marked.add(o.key);
  }
  const sweep = (await listAll()).map((o) => o.key).filter((k) => !marked.has(k));
  const oldManifests = ids.filter((id) => !keep.has(id)).map((id) => `${kind.prefix}/${id}/manifest.json`);
  if (sweep.length || oldManifests.length) {
    await holding();
    await store.remove([...oldManifests, ...sweep]);
  }
  console.log(`clean-up: kept ${keep.size} manifests, deleted ${oldManifests.length} manifests and ${sweep.length} objects`);
}

/**
 * Drops the edge copies of a pointer just moved, so readers get the new build now instead of within ~10 minutes.
 * Prefix purge: the .json cache rule keeps one entry per Origin. Best effort: a failure warns, the publish stands.
 * Every pointer (roads v1/v2, pois, boundaries, signals, names, exits, fuel) is purged; one run moves one pointer, so one
 * request per run (Free plan: 5 purge requests a minute). Needs CLOUDFLARE_PURGE_TOKEN (Zone → Cache Purge); a folder
 * store (STORE_DIR) never purges.
 */
async function purgeEdge(key) {
  if (process.env.STORE_DIR) return;
  const token = process.env.CLOUDFLARE_PURGE_TOKEN;
  if (!token) { console.warn(`edge copy of ${key} not purged (no CLOUDFLARE_PURGE_TOKEN): readers see it within ~10 minutes`); return; }
  try {
    const res = await fetch(`https://api.cloudflare.com/client/v4/zones/${ZONE_ID}/purge_cache`, { method: 'POST', signal: AbortSignal.timeout(15_000),
      headers: { authorization: `Bearer ${token}`, 'content-type': 'application/json' }, body: JSON.stringify({ prefixes: [`${PUBLIC_HOST}/${key}`] }) });
    const body = await res.json().catch(() => null);
    if (res.ok && body?.success) console.log(`edge copy of ${key} purged`);
    else console.warn(`edge purge of ${key} failed (${res.status}): ${JSON.stringify(body?.errors ?? null)}`);
  } catch (e) { console.warn(`edge purge of ${key} failed: ${e.message}`); }
}

async function publishFuel(store, holding) {
  const text = fs.readFileSync(path.join(WORK, 'fuel.json'), 'utf8');
  const live = await store.getJson('fuel/current.json');
  if (live?.weekOf > JSON.parse(text).weekOf && !ROLLBACK) throw new Error(`live fuel is for ${live.weekOf}, newer than ${JSON.parse(text).weekOf}; ROLLBACK=1 to go back`);
  await holding();
  await store.put('fuel/current.json', text, { cache: POINTER_CACHE });
  await purgeEdge('fuel/current.json');
  console.log('live: fuel/current.json');
}

/**
 * Road names (names.py, names.mjs, format/names.md): one gzip file per state under names/v1/<id>/<ST>.json.gz, and the
 * pointer names/current.json = { version, path, states: { ST: { bytes, sha256 } } }, the contract the app reads: it
 * downloads only the states a route needs and refuses a file whose size or hash differs. Files go up first (unchanged
 * ones copied from the live build), then build.json, then the pointer LAST; builds other than current and previous are
 * deleted once their successor has been live a day.
 * Freeway exits (exits.py, exits.mjs; kind 'exits') publish the same way under exits/v1/<id>/ and exits/current.json, and bridges
 * (bridges.py; kind 'bridges') under bridges/v1/<id>/ and bridges/current.json, and mile markers (mileposts.py; kind 'mileposts') under
 * mileposts/v1/<id>/ and mileposts/current.json, and railroad crossings (rail.py; kind 'rail') under rail/v1/<id>/ and rail/current.json.
 */
/**
 * Ingest files (ingest.py, the Ingest workflow): <WORK>/ingest-out/<ST>.json.gz to ingest/<year>/<ST>-<sha256 first 16>.json.gz (named by
 * content, so an object never changes and a publish that fails midway leaves the pointer naming only complete files), then
 * ingest/current.json LAST: { states: { LA: { path, year, bytes, sha256, ways, new, builtAt } } }, the states not in this run kept as they
 * were. A state whose named ways or new ways fall more than a fifth below the live file's is refused (a TIGER outage, an empty county
 * list, an OSM extract cut short), unless INGEST_SHRINK_OK=1.
 */
async function publishIngest(store, holding) {
  const MIN_INGEST_WAYS = Number(process.env.MIN_INGEST_WAYS ?? 50); // read here: this runs before the module's later consts exist
  const { sha256 } = await import('./store.mjs');
  const { ingestLines } = await import('./ingest.mjs');
  const dir = path.join(WORK, 'ingest-out');
  const files = fs.existsSync(dir) ? fs.readdirSync(dir).filter((f) => /^[A-Z]{2}\.json\.gz$/.test(f)).sort() : [];
  if (!files.length) throw new Error(`no ingest files in ${dir}`);
  const live = (await store.getJson('ingest/current.json')) ?? { states: {} };
  const states = {}, shrunk = [], builtAt = new Date(nowMs()).toISOString().replace(/\.\d+Z$/, 'Z');
  for (const f of files) {
    const st = f.slice(0, 2), file = path.join(dir, f);
    let head = null, ways = 0, fresh = 0;
    for await (const e of ingestLines(file)) {
      if (!head) { head = e; continue; }
      if (e.way != null) ways++; else if (e.id != null) fresh++;
    }
    if (head?.state !== st || !/^\d{4}$/.test(String(head.year))) throw new Error(`${f} is not an ingest file for ${st}`);
    const was = live.states[st];
    // Never a file with (almost) nothing in it, first publish included: a header-only file would go live as "no names for this state".
    if (ways < MIN_INGEST_WAYS) {
      console.error(`::error::${st}: ${ways} named ways, under ${MIN_INGEST_WAYS}: not published`);
      shrunk.push(st);
      continue;
    }
    // Named ways only: new ways are held out of the tiles (tile.mjs ROUTE_NEW_WAYS) and may change freely.
    if (was?.ways != null && process.env.INGEST_SHRINK_OK !== '1' && ways < 0.8 * was.ways) {
      // One state's shrink keeps that state's live file; the others still publish.
      console.error(`::error::${st}: ${ways} named ways, live has ${was.ways}: more than a fifth fewer; kept the live file (INGEST_SHRINK_OK=1 to publish anyway)`);
      shrunk.push(st);
      continue;
    }
    const bytes = fs.readFileSync(file), sum = sha256(bytes), key = `ingest/${head.year}/${st}-${sum.slice(0, 16)}.json.gz`;
    await store.put(key, bytes, { type: 'application/gzip', cache: TILE_CACHE });
    states[st] = { path: key, year: String(head.year), bytes: bytes.length, sha256: sum, ways, new: fresh, builtAt };
    console.log(`${key}: ${ways} ways named, ${fresh} new ways, ${(bytes.length / 1e6).toFixed(1)} MB`);
  }
  await holding();
  await store.put('ingest/current.json', JSON.stringify({ states: { ...live.states, ...states } }), { cache: POINTER_CACHE });
  await purgeEdge('ingest/current.json');
  console.log(`live: ingest for ${Object.keys(states).join(' ')}`);
  if (shrunk.length) throw new Error(`not published (shrank or empty): ${shrunk.join(' ')}`);
}

async function publishNames(store, holding, kind = 'names') {
  const { md5, pool } = await import('./store.mjs');
  const build = JSON.parse(fs.readFileSync(path.join(WORK, `${kind}.json`), 'utf8'));
  // A local build of a few states (rail.py RAIL_STATES) would drop every other state's file from the live set.
  if (build.partial) throw new Error(`${kind}.json is a partial build (${Object.keys(build.states).join(', ')}); not publishing`);
  const dir = path.join(WORK, kind), prefix = (id) => `${kind}/v1/${id}/`;
  const files = Object.keys(build.states).map((st) => `${st}.json.gz`);
  for (const f of files) {
    const st = build.states[f.slice(0, 2)], bytes = fs.readFileSync(path.join(dir, f));
    if (bytes.length !== st.bytes) throw new Error(`${f} is ${bytes.length} bytes, ${kind}.json says ${st.bytes}`);
  }
  const live = await store.getJson(`${kind}/current.json`);
  if (live && live.version > build.buildId && !ROLLBACK) throw new Error(`live ${kind} build ${live.version} is newer than ${build.buildId}; ROLLBACK=1 to go back`);
  console.log(`uploading ${kind} ${build.buildId} (${files.length} states); live is ${live?.version ?? 'none'}`);
  const etags = async (id) => new Map((await store.list(prefix(id))).map((o) => [o.key.slice(prefix(id).length), o.etag]));
  const already = await etags(build.buildId);
  const before = live && live.version !== build.buildId ? await etags(live.version) : new Map();
  const counts = { uploaded: 0, copied: 0, skipped: 0 };
  const opts = { type: 'application/octet-stream', cache: TILE_CACHE };
  await pool(files, 16, async (f) => {
    const bytes = fs.readFileSync(path.join(dir, f)), sum = md5(bytes);
    if (already.get(f) === sum) counts.skipped++;
    else if (before.get(f) === sum) { await store.copy(`${prefix(live.version)}${f}`, `${prefix(build.buildId)}${f}`, opts); counts.copied++; }
    else { await store.put(`${prefix(build.buildId)}${f}`, bytes, opts); counts.uploaded++; }
  });
  console.log(`${kind} files in place: ${JSON.stringify(counts)}`);
  const previous = live?.version === build.buildId ? (await store.getJson(`${prefix(build.buildId)}build.json`))?.previous : live?.version;
  await store.put(`${prefix(build.buildId)}build.json`, JSON.stringify({ ...build, ...(previous && { previous }) }), { cache: TILE_CACHE });
  await holding();
  await store.put(`${kind}/current.json`, JSON.stringify({ version: build.buildId, path: `${kind}/v1/${build.buildId}`, states: build.states }), { cache: POINTER_CACHE });
  await purgeEdge(`${kind}/current.json`);
  console.log(`live: ${kind} ${build.buildId}`);
  const ids = [...new Set((await store.list(`${kind}/v1/`)).map((o) => o.key.match(new RegExp(`^${kind}/v1/(\\d{8}T\\d{6}Z)/`))?.[1]).filter(Boolean))].sort();
  const retire = ids.filter((id, i) => id !== build.buildId && id !== previous && ids[i + 1] && Date.now() - stampOf(ids[i + 1]) > DAY);
  for (const id of retire) {
    const keys = (await store.list(prefix(id))).map((o) => o.key);
    await holding();
    await store.remove(keys);
    console.log(`${kind} ${id} deleted (${keys.length} objects)`);
  }
}

/**
 * Traffic signals (signals.mjs, format/signals.md): an additive dataset beside the places, with its own pointer
 * signals/current.json = { version, deg, path } and nothing else, the contract the app reads. Tiles go up like the
 * place tiles (gzip, unchanged ones copied), then signals/v1/<id>/build.json, then the pointer LAST. The build that
 * this one replaced is remembered in build.json rather than the pointer; builds other than current and previous are
 * deleted once their successor has been live a day.
 */
async function publishSignals(store, holding) {
  const { md5, pool } = await import('./store.mjs');
  const build = JSON.parse(fs.readFileSync(path.join(WORK, 'signals.json'), 'utf8'));
  const dir = path.join(WORK, 'signals'), prefix = (id) => `signals/v1/${id}/`;
  const files = fs.readdirSync(dir).filter((f) => /^-?\d+_-?\d+\.json$/.test(f));
  if (files.length !== build.tileCount) throw new Error(`${files.length} signal tiles on disk, signals.json says ${build.tileCount}`);
  const live = await store.getJson('signals/current.json');
  // A build id is its build time, so an older id is an older build.
  if (live && live.version > build.buildId && !ROLLBACK) throw new Error(`live signals build ${live.version} is newer than ${build.buildId}; ROLLBACK=1 to go back`);
  console.log(`uploading signals ${build.buildId} (${files.length} tiles); live is ${live?.version ?? 'none'}`);
  const etags = async (id) => new Map((await store.list(prefix(id))).map((o) => [o.key.slice(prefix(id).length), o.etag]));
  const already = await etags(build.buildId);
  const before = live && live.version !== build.buildId ? await etags(live.version) : new Map();
  const counts = { uploaded: 0, copied: 0, skipped: 0 };
  const opts = { type: 'application/octet-stream', cache: TILE_CACHE };
  await pool(files, 32, async (f) => {
    const bytes = fs.readFileSync(path.join(dir, f)), sum = md5(bytes);
    if (already.get(f) === sum) counts.skipped++;
    else if (before.get(f) === sum) { await store.copy(`${prefix(live.version)}${f}`, `${prefix(build.buildId)}${f}`, opts); counts.copied++; }
    else { await store.put(`${prefix(build.buildId)}${f}`, bytes, opts); counts.uploaded++; }
  });
  console.log(`signal tiles in place: ${JSON.stringify(counts)}`);
  const previous = live?.version === build.buildId ? (await store.getJson(`${prefix(build.buildId)}build.json`))?.previous : live?.version;
  await store.put(`${prefix(build.buildId)}build.json`, JSON.stringify({ ...build, ...(previous && { previous }) }), { cache: TILE_CACHE });
  await holding();
  await store.put('signals/current.json', JSON.stringify({ version: build.buildId, deg: build.deg, path: `signals/v1/${build.buildId}` }), { cache: POINTER_CACHE });
  await purgeEdge('signals/current.json');
  console.log(`live: signals ${build.buildId}`);
  const ids = [...new Set((await store.list('signals/v1/')).map((o) => o.key.match(/^signals\/v1\/(\d{8}T\d{6}Z)\//)?.[1]).filter(Boolean))].sort();
  const retire = ids.filter((id, i) => id !== build.buildId && id !== previous && ids[i + 1] && Date.now() - stampOf(ids[i + 1]) > DAY);
  for (const id of retire) {
    const keys = (await store.list(prefix(id))).map((o) => o.key);
    await holding();
    await store.remove(keys);
    console.log(`signals ${id} deleted (${keys.length} objects)`);
  }
}

/** Newest source date of a build: Geofabrik's replication time for roads, the build time for places. */
function sourceAge(b) { return (b.sourceDates ? Object.values(b.sourceDates).sort().at(-1) : b.builtAt) ?? ''; }

async function publishBuild(store, holding) {
  const { md5, pool } = await import('./store.mjs');
  const places = KIND === 'pois';
  const metaFile = path.join(WORK, places ? 'pois.json' : 'build.json');
  const build = JSON.parse(fs.readFileSync(metaFile, 'utf8'));
  const tilesDir = path.join(WORK, places ? 'pois' : 'tiles');
  const prefix = (id) => (places ? `pois/${id}/` : `roads/${id}/tiles/`);
  const files = fs.readdirSync(tilesDir).filter((f) => f.endsWith('.bin'));
  if (files.length !== build.tileCount) throw new Error(`${files.length} tiles on disk, ${path.basename(metaFile)} says ${build.tileCount}`);
  const live = await store.getJson(`${KIND}/current.json`);
  if (live && sourceAge(build) < sourceAge(live) && !ROLLBACK) throw new Error(`build ${build.buildId} is from older sources (${sourceAge(build)}) than live ${live.buildId} (${sourceAge(live)}); ROLLBACK=1 to go back`);
  console.log(`uploading build ${build.buildId} (${files.length} tiles); live build is ${live?.buildId ?? 'none'}`);

  const etags = async (id) => new Map((await store.list(prefix(id))).map((o) => [o.key.slice(prefix(id).length), o.etag]));
  const already = await etags(build.buildId);
  const before = live && live.buildId !== build.buildId ? await etags(live.buildId) : new Map();
  const counts = { uploaded: 0, copied: 0, skipped: 0 };
  const t0 = Date.now();
  await pool(files, 32, async (f) => {
    const bytes = fs.readFileSync(path.join(tilesDir, f)), sum = md5(bytes);
    const opts = { type: 'application/octet-stream', cache: TILE_CACHE };
    if (already.get(f) === sum) counts.skipped++;
    else if (before.get(f) === sum) { await store.copy(`${prefix(live.buildId)}${f}`, `${prefix(build.buildId)}${f}`, opts); counts.copied++; }
    else { await store.put(`${prefix(build.buildId)}${f}`, bytes, opts); counts.uploaded++; }
    const done = counts.uploaded + counts.copied + counts.skipped;
    if (done % 2000 === 0) console.log(`  ${done}/${files.length} tiles, ${Math.round((Date.now() - t0) / 1000)} s`);
  });
  console.log(`tiles in place in ${Math.round((Date.now() - t0) / 1000)} s: ${JSON.stringify(counts)}`);

  const previous = live?.buildId === build.buildId ? live.previous : live?.buildId;
  await store.put(`${KIND}/${build.buildId}/build.json`, fs.readFileSync(metaFile), { cache: TILE_CACHE });
  await holding();
  await store.put(`${KIND}/current.json`, JSON.stringify({ ...build, ...(previous && { previous }) }), { cache: POINTER_CACHE });
  await purgeEdge(`${KIND}/current.json`);
  console.log(`live: ${build.buildId}`);

  // Clean-up, in the same lock. A build id is its build time, so the build after X in id order
  // is the one that replaced it; X goes once that one is a day old and X is not current/previous.
  const ids = [...new Set((await store.list(`${KIND}/`)).map((o) => o.key.match(new RegExp(`^${KIND}/(\\d{8}T\\d{6}Z)/`))?.[1]).filter(Boolean))].sort();
  const stamp = (id) => Date.parse(id.replace(/^(\d{4})(\d\d)(\d\d)T(\d\d)(\d\d)(\d\d)Z$/, '$1-$2-$3T$4:$5:$6Z'));
  const retire = ids.filter((id, i) => id !== build.buildId && id !== previous && ids[i + 1] && Date.now() - stamp(ids[i + 1]) > DAY);
  for (const id of retire) {
    const keys = (await store.list(`${KIND}/${id}/`)).map((o) => o.key);
    await holding();
    await store.remove(keys);
    console.log(`build ${id} deleted (${keys.length} objects)`);
  }
}

// Cloudflare's API allows 1,200 requests per 5 minutes per user; stay under it rather than
// spend the run on 429s. A full US build (14,764 tiles) therefore takes about 70 minutes to upload.
const WINDOW_MS = 300_000, WINDOW_MAX = 1_100;
const starts = [];
async function paced() {
  while (true) {
    while (starts.length && Date.now() - starts[0] > WINDOW_MS) starts.shift();
    if (starts.length < WINDOW_MAX) { starts.push(Date.now()); return; }
    await sleep(starts[0] + WINDOW_MS - Date.now() + 50);
  }
}
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

function rest() {
  const { CLOUDFLARE_API_TOKEN: token, CLOUDFLARE_ACCOUNT_ID: account } = process.env;
  if (!token || !account) throw new Error('set CLOUDFLARE_API_TOKEN and CLOUDFLARE_ACCOUNT_ID, or WRANGLER=1');
  const api = `${process.env.CLOUDFLARE_API_BASE ?? 'https://api.cloudflare.com/client/v4'}/accounts/${account}/r2/buckets/${BUCKET}`;
  // Retries what is worth retrying (rate limit, 5xx, network) with backoff; anything else throws.
  async function call(method, url, init = {}) {
    for (let attempt = 1; ; attempt++) {
      await paced();
      let res, why;
      try {
        res = await fetch(url, { method, ...init, headers: { authorization: `Bearer ${token}`, ...init.headers } });
        if (res.ok || res.status === 404) return res;
        why = `${res.status} ${(await res.text()).slice(0, 200)}`;
        if (res.status !== 429 && res.status < 500) throw new Error(`${method} ${url.replace(api, '')}: ${why}`);
      } catch (error) {
        if (res && res.status !== 429 && res.status < 500) throw error;
        why ??= error.message;
      }
      if (attempt === 8) throw new Error(`${method} ${url.replace(api, '')}: ${why} (gave up after ${attempt} tries)`);
      await sleep(Number(res?.headers.get('retry-after')) * 1000 || 2 ** attempt * 1000);
    }
  }
  return {
    async put(key, file, contentType, cacheControl) {
      await call('PUT', `${api}/objects/${key}`, { body: fs.readFileSync(file), headers: { 'content-type': contentType, 'cache-control': cacheControl } });
    },
    async get(key) {
      const res = await call('GET', `${api}/objects/${key}`);
      return res.status === 404 ? null : res.text();
    },
    async expire(prefix, name) {
      const rules = (await (await call('GET', `${api}/lifecycle`)).json()).result?.rules ?? [];
      rules.push({ id: name, enabled: true, conditions: { prefix }, deleteObjectsTransition: { condition: { type: 'Age', maxAge: 86_400 } } });
      await call('PUT', `${api}/lifecycle`, { body: JSON.stringify({ rules }), headers: { 'content-type': 'application/json' } });
    },
  };
}

function wrangler() {
  const run = (...args) => execFileSync('npx', ['wrangler', ...args], { cwd: new URL('.', import.meta.url).pathname, stdio: ['ignore', 'pipe', 'inherit'], maxBuffer: 1 << 26 }).toString();
  return {
    async put(key, file, contentType, cacheControl) {
      run('r2', 'object', 'put', `${BUCKET}/${key}`, '--file', file, '--content-type', contentType, '--cache-control', cacheControl, '--remote', '--force');
    },
    async get(key) {
      try { return run('r2', 'object', 'get', `${BUCKET}/${key}`, '--pipe', '--remote'); } catch { return null; }
    },
    async expire(prefix, name) {
      run('r2', 'bucket', 'lifecycle', 'add', BUCKET, name, prefix, '--expire-days', '1', '--force');
    },
    async putAll(entries) { // one wrangler process, its own pacing under the API limit
      const list = path.join(fs.mkdtempSync(path.join(os.tmpdir(), 'roads-')), 'entries.json');
      fs.writeFileSync(list, JSON.stringify(entries));
      run('r2', 'bulk', 'put', BUCKET, '--filename', list, '--content-type', 'application/octet-stream', '--cache-control', TILE_CACHE, '--remote', '--force', '--concurrency', String(PARALLEL));
    },
  };
}

// LEGACY path from here on (no lock, retirement by lifecycle rule).
if (KIND === 'signals' || KIND === 'names' || KIND === 'exits' || KIND === 'frontage' || KIND === 'bridges' || KIND === 'mileposts' || KIND === 'rail' || KIND === 'ingest' || KIND === 'junctions') throw new Error(`KIND=${KIND} publishes only through R2_* or STORE_DIR`);
console.log('LEGACY REST/wrangler path: no lock. The public data repo publishes through R2_* instead.');
const r2 = process.env.WRANGLER ? wrangler() : rest();
// KIND=fuel serves the week's fuel averages (fuel.mjs): one small file, no build or tiles.
if (process.env.KIND === 'fuel') {
  await r2.put('fuel/current.json', path.join(WORK, 'fuel.json'), 'application/json', POINTER_CACHE);
  console.log('live: fuel/current.json');
  await purgeEdge('fuel/current.json');
  process.exit(0);
}
// KIND=pois publishes the place tiles (pois.mjs) under their own pointer, so a places build can
// never replace the road build the route builder reads.
const PLACES = KIND === 'pois';
const build = JSON.parse(fs.readFileSync(path.join(WORK, PLACES ? 'pois.json' : 'build.json'), 'utf8'));
const TILES = path.join(WORK, PLACES ? 'pois' : 'tiles');
const tileKey = (f) => (PLACES ? `pois/${build.buildId}/${f}` : `roads/${build.buildId}/tiles/${f}`);
const files = fs.readdirSync(TILES).filter((f) => f.endsWith('.bin'));
if (files.length !== build.tileCount) throw new Error(`${files.length} tiles on disk, build.json says ${build.tileCount}`);
const raw = await r2.get(`${KIND}/current.json`);
const live = raw ? JSON.parse(raw) : null;
console.log(`uploading build ${build.buildId} (${files.length} tiles); live build is ${live?.buildId ?? 'none'}`);

const entries = files.map((f) => ({ key: tileKey(f), file: path.join(TILES, f) }));
const t0 = Date.now();
if (r2.putAll) await r2.putAll(entries);
else {
  let next = 0, done = 0;
  await Promise.all(Array.from({ length: PARALLEL }, async () => {
    while (next < entries.length) {
      const { key, file } = entries[next++];
      await r2.put(key, file, 'application/octet-stream', TILE_CACHE);
      if (++done % 1000 === 0) console.log(`  ${done}/${entries.length} tiles, ${Math.round((Date.now() - t0) / 1000)} s`);
    }
  }));
}
console.log(`tiles up in ${Math.round((Date.now() - t0) / 1000)} s`);

// The pointer remembers the build it replaced, so the next run knows which one to retire.
const previous = live?.buildId === build.buildId ? live.previous : live?.buildId;
const pointer = path.join(fs.mkdtempSync(path.join(os.tmpdir(), 'roads-')), 'current.json');
fs.writeFileSync(pointer, JSON.stringify({ ...build, ...(previous && { previous }) }));
await r2.put(`${KIND}/${build.buildId}/build.json`, path.join(WORK, PLACES ? 'pois.json' : 'build.json'), 'application/json', TILE_CACHE);
await r2.put(`${KIND}/current.json`, pointer, 'application/json', POINTER_CACHE);
console.log(`live: ${build.buildId}`);
await purgeEdge(`${KIND}/current.json`);

const retire = live?.buildId === build.buildId ? null : live?.previous;
if (retire && retire !== build.buildId && retire !== previous) {
  await r2.expire(`${KIND}/${retire}/`, `${KIND}-retire-${retire}`);
  console.log(`build ${retire} will be deleted by R2 within a day`);
}
