// Route-number continuity: where a signed route's number drops off the map for a stretch that traffic still drives.
// A router following a permit's "US 59" needs every way along it to carry US 59; one unnumbered stretch (a construction
// detour, a connector, a ramp the route runs over) fails the whole row. The completeness audit counted numbers added,
// never breaks (a TX trip, 2026-12-02: US 59 north at the Loop 224 / I-69 detour in Nacogdoches, 729 m).
//
//   node continuity.mjs <ST> <west,south,east,north> [out.json] [dot.jsonl]   (dot.jsonl: dot.py's lines, to confirm each gap)
//
// Reads the LIVE road tiles (what the app routes on: OSM refs, route relations, our ingest numbers and ties), keeps the
// classes a route runs on, and per Interstate, US and <ST> route joins the ways carrying it into connected pieces. Two
// pieces whose loose ends lie close, joined by a short drivable path over ways WITHOUT the number, are a gap: the
// report lists that path's ways, the fill candidates. A gap is evidence to check (DOT line, Google), never a fix by itself.
import fs from 'node:fs';
import path from 'node:path';
import { decodeHead, decodeChunks, headLength } from '../format/roadTile.mjs';

const TILES = 'https://tiles.routeall.app';
export const CLASSES = new Set(['motorway', 'motorway_link', 'trunk', 'trunk_link', 'primary', 'primary_link', 'secondary',
  'secondary_link', 'tertiary', 'tertiary_link', 'unclassified']);
const NEAR_M = 3000; // loose ends further apart than this are separate stretches, not a gap
const MIN_GAP_M = 100; // shorter unnumbered paths are junction geometry (a roundabout, a turn across a median)
const BRANCH_M = 40; // vertices walked back from a dead end looking for the fork it branched off (~1-2 km of road)

/** States whose own routes are signed with one letter (M-22, K-10, N-2), as ingest.py NET. */
const LETTER = { MI: 'M', KS: 'K', NE: 'N' };
/** A route's variant written as a word ("US 95 ALT", "US 20 Business", relation modifier "Alternate") is the lettered route the DOTs
 *  print ("US-95A", "US-20B"): one route, not two (ChatGPT review of the audit, 2026-12-02: 53 false holes from worded refs). */
export const VARIANT = { BUSINESS: 'B', BUS: 'B', ALTERNATE: 'A', ALT: 'A', BYPASS: 'Y', BYP: 'Y', TRUCK: 'T', TRK: 'T', SPUR: 'S', LOOP: 'L', CONNECTOR: 'C', CONN: 'C' };
/** Texas's farm, ranch, loop, spur and park roads, as OSM writes them; TxDOT prints FM, RM, SL, SS, PR, and Ranch Roads are now signed RR. */
const TX_MINOR = { FM: 'FM', RM: 'RM', RR: 'RM', LOOP: 'Loop', SL: 'Loop', SPUR: 'Spur', SS: 'Spur', PR: 'PR' };
/** Route networks OSM gives those roads (US:TX:FM and so on). */
const TX_NETWORK = { 'US:TX:FM': 'FM', 'US:TX:RM': 'RM', 'US:TX:Loop': 'Loop', 'US:TX:Spur': 'Spur', 'US:TX:Park': 'PR' };
/** "US-59", "IH 0069", "SH 21", "US 95 ALT" → "US 59", "I 69", "TX 21", "US 95A"; in Texas also "FM-1472", "SL 224" → "FM 1472", "Loop 224";
 *  anything else (business routes, other states' numbers) → null. */
export function routeOf(ref, st) {
  const m = /^(INTERSTATE|IH|I|USH|US|SH|SR|STATE HIGHWAY|LOOP|SPUR|[A-Z]{1,2})[\s-]*0*(\d+)([A-Z]?)(?:[\s-]+(BUSINESS|BUS|ALTERNATE|ALT|BYPASS|BYP|TRUCK|TRK|SPUR|LOOP|CONNECTOR|CONN))?$/
    .exec(String(ref).trim().toUpperCase());
  if (!m) return null;
  const p = { INTERSTATE: 'I', IH: 'I', I: 'I', USH: 'US', US: 'US', SH: st, SR: st, 'STATE HIGHWAY': st }[m[1]]
    ?? (m[1] === st || m[1] === LETTER[st] ? st : null) ?? (st === 'TX' ? TX_MINOR[m[1]] ?? null : null);
  if (m[3] && m[4]) return null; // "US 13A Business": a variant of a variant, rare enough to leave alone
  return p && `${p} ${m[2]}${m[3] || (m[4] ? VARIANT[m[4]] : '')}`;
}
/** Route numbers of one way: its refs plus its route relations (`routes` tag: network|ref|modifier|role|direction;...). */
export function routesOf(refs, routesTag, st) {
  const out = new Set();
  for (const r of refs) for (const piece of String(r).split(';')) { const x = routeOf(piece, st); if (x) out.add(x); }
  for (const rel of String(routesTag ?? '').split(';').filter(Boolean)) {
    const [network, ref, modifier] = rel.split('|');
    const pre = network === 'US:I' ? 'I' : network === 'US:US' ? 'US' : network === `US:${st}` ? st : st === 'TX' ? TX_NETWORK[network] ?? null : null;
    // A modifier (Business, Alternate, ...) is its own lettered route; an unknown one is skipped.
    const word = modifier ? String(modifier).trim().toUpperCase() : '';
    if (word && !VARIANT[word]) continue;
    if (pre && ref) { const x = routeOf(`${pre} ${ref}${word ? ' ' + word : ''}`, st); if (x) out.add(x); }
  }
  return out;
}

const key = ([lon, lat]) => `${Math.round(lat * 1e5)},${Math.round(lon * 1e5)}`;
const metres = (a, b) => Math.hypot((b[1] - a[1]) * 111_320, (b[0] - a[0]) * 111_320 * Math.cos((a[1] * Math.PI) / 180));
const bearing = (a, b) => (Math.atan2((b[0] - a[0]) * Math.cos((a[1] * Math.PI) / 180), b[1] - a[1]) * 180) / Math.PI;
const turn = (x, y) => Math.abs(((x - y + 540) % 360) - 180);
/** May a vehicle drive way w from vertex i to vertex j (adjacent)? dir 1: only forward, -1: only backward, 0: both. */
const may = (w, i, j) => (j > i ? w.dir >= 0 : w.dir <= 0);

/**
 * ways: [{ id, hw, dir, coords: [[lon,lat],...], routes: Set<string> }] (drivable classes only). Per route, a sink is where a
 * vehicle on the route arrives and cannot drive on along it except straight back; a source the reverse. A sink whose
 * shortest drivable path (one-way respected) to a nearby source runs over ways WITHOUT the number for at least
 * MIN_GAP_M is a gap: { route, from, to, straightM, pathM, unnumberedM, ways: [{ id, hw, routes }] }.
 */
export function findGaps(ways, ST = '') {
  const at = new Map();
  ways.forEach((w, wi) => w.coords.forEach((p, i) => { const k = key(p); (at.get(k) ?? at.set(k, []).get(k)).push([wi, i]); }));
  const byRoute = new Map();
  ways.forEach((w, i) => w.routes.forEach((r) => (byRoute.get(r) ?? byRoute.set(r, []).get(r)).push(i)));
  const gaps = [];
  for (const [route, idx] of byRoute) {
    const mine = new Set(idx), sinks = [], sources = [], seen = new Set();
    const outsAt = new Map(), insAt = new Map(); // vertex → neighbour vertices a vehicle on this route can drive to / come from
    const edges = (k) => {
      if (outsAt.has(k)) return;
      const ins = [], outs = [];
      for (const [w, j] of at.get(k)) {
        if (!mine.has(w)) continue;
        const c = ways[w].coords;
        for (const n of [j - 1, j + 1]) if (n >= 0 && n < c.length) {
          if (may(ways[w], n, j)) ins.push({ w, n, to: key(c[n]), deg: bearing(c[n], c[j]) });
          if (may(ways[w], j, n)) outs.push({ w, n, to: key(c[n]), deg: bearing(c[j], c[n]) });
        }
      }
      insAt.set(k, ins); outsAt.set(k, outs);
    };
    // A dead end the route forked off shortly before (a ramp that carries the number, a frontage stub) is a side branch: the
    // route went on along the other fork, if that fork is a main road (a ramp-only fork is how detours run, US 59 at Nacogdoches). Walks back (for a source: forward) up to BRANCH_M looking for that fork.
    const branch = (k0, back) => {
      const stack = [[k0, null, 0]], done = new Set();
      while (stack.length) {
        const [k, from, d] = stack.pop();
        if (done.has(k)) continue;
        done.add(k); edges(k);
        const [fwd, rev] = back ? [outsAt.get(k), insAt.get(k)] : [insAt.get(k), outsAt.get(k)];
        const revTo = new Set(rev.map((e) => e.to));
        if (k !== k0 && fwd.some((e) => e.to !== from && !revTo.has(e.to) && !ways[e.w].hw.endsWith('_link'))) return true; // the route went on along a main road
        // Back along the main road where a ramp merges in (else the walk climbs the ramp onto the other carriageway's forks).
        const prev = rev.filter((e) => e.to !== from), main = prev.filter((e) => !ways[e.w].hw.endsWith('_link'));
        if (d < BRANCH_M) for (const e of main.length ? main : prev) stack.push([e.to, k, d + 1]);
      }
      return false;
    };
    for (const wi of idx) ways[wi].coords.forEach((p) => {
      const k = key(p);
      if (seen.has(k)) return;
      seen.add(k); edges(k);
      const ins = insAt.get(k), outs = outsAt.get(k);
      const back = (a, b) => a.to === b.to; // straight back to where it came from, on whichever piece (spans overlap)
      for (const a of ins) if (!outs.some((b) => !back(a, b)) && !branch(k, true)) { sinks.push({ p, k, deg: a.deg, hw: ways[a.w].hw, refs: ways[a.w].refs }); break; }
      for (const b of outs) if (!ins.some((a) => !back(a, b)) && !branch(k, false)) { sources.push({ p, k, deg: b.deg }); break; }
    });
    for (const s of sinks) {
      let best = null;
      const near = sources.filter((o) => o.k !== s.k && turn(o.deg, s.deg) < 120).map((o) => ({ o, d: metres(s.p, o.p) }))
        .filter((x) => x.d <= NEAR_M).sort((x, y) => x.d - y.d).slice(0, 5);
      for (const { o, d } of near) {
        const steps = shortest(ways, at, s.p, o.p, Math.max(3 * d, d + 500));
        if (!steps) continue;
        const pathM = steps.reduce((t, x) => t + x.m, 0);
        if (!best || pathM < best.pathM) best = { o, d, steps, pathM };
      }
      if (!best) continue;
      // A step is numbered when any piece over that segment carries the route (a span may carry it where the whole way does not).
      const numbered = (x) => (at.get(key(x.p)) ?? []).some(([w, i]) => ways[w].routes.has(route) && [i - 1, i + 1].some((j) => ways[w].coords[j] && key(ways[w].coords[j]) === x.k));
      const off = best.steps.filter((x) => !numbered(x));
      const unnumberedM = off.reduce((t, x) => t + x.m, 0);
      if (unnumberedM < MIN_GAP_M) continue;
      // The number as this state's map writes it (SR 60 or FL 60, M 22): the arriving way's own piece that reads as the route.
      const refAs = (s.refs ?? []).flatMap((r) => String(r).split(';')).map((x) => x.trim()).find((x) => routeOf(x, ST) === route) ?? route;
      gaps.push({ route, refAs, hw: s.hw, from: s.p, to: best.o.p, straightM: Math.round(best.d), pathM: Math.round(best.pathM), unnumberedM: Math.round(unnumberedM),
        path: off.map((x) => x.p), ways: [...new Set(off.map((x) => x.way))].map((w) => ({ id: ways[w].id, hw: ways[w].hw, routes: [...ways[w].routes], refs: ways[w].refs ?? [],
          coords: ways[w].coords.map(([lon, lat]) => [+lon.toFixed(5), +lat.toFixed(5)]) })) });
    }
  }
  return gaps;
}

/** Shortest drivable path (one-way respected) between two vertices, at most `limit` metres; the steps as { way, m }. */
function shortest(ways, at, from, to, limit) {
  const goal = key(to), dist = new Map([[key(from), 0]]), prev = new Map(), done = new Set();
  const open = [[0, key(from), from]];
  while (open.length) {
    open.sort((a, b) => b[0] - a[0]); // ponytail: array PQ, fine for searches bounded to a few km; a heap if it shows in a profile
    const [d, k, p] = open.pop();
    if (done.has(k)) continue;
    done.add(k);
    if (k === goal) break;
    for (const [w, i] of at.get(k) ?? []) {
      const c = ways[w].coords;
      for (const j of [i - 1, i + 1]) {
        if (j < 0 || j >= c.length || !may(ways[w], i, j)) continue;
        const nk = key(c[j]), nd = d + metres(p, c[j]);
        if (nd > limit || nd >= (dist.get(nk) ?? Infinity)) continue;
        dist.set(nk, nd); prev.set(nk, { k, way: w, m: nd - d, p: c[j] }); open.push([nd, nk, c[j]]);
      }
    }
  }
  if (!prev.has(goal)) return null;
  const steps = [];
  for (let k = goal; prev.has(k); k = prev.get(k).k) steps.push(prev.get(k));
  return steps.reverse();
}

/** OSM one-way: 1 forward only, -1 backward only, 0 both (motorways and roundabouts are one-way unless tagged otherwise). */
export function dirOf(t) {
  if (t.oneway === '-1') return -1;
  if (['yes', '1', 'true'].includes(t.oneway)) return 1;
  if (t.oneway === 'no') return 0;
  return t.highway === 'motorway' || t.junction === 'roundabout' || t.junction === 'circular' ? 1 : 0;
}

/** The live build's ways inside a box, drivable classes only, with their route numbers. Packs are cached in `cache`. */
export async function liveWays(st, [west, south, east, north], cache) {
  const ptr = await (await fetch(`${TILES}/roads/v2/current.json?x=${Date.now()}`)).json();
  const man = await (await fetch(`${TILES}/${ptr.manifest}`)).json();
  const get = async (k) => {
    const f = path.join(cache, path.basename(k));
    if (!fs.existsSync(f)) fs.writeFileSync(f, Buffer.from(await (await fetch(`${TILES}/${k}`)).arrayBuffer()));
    return fs.readFileSync(f);
  };
  fs.mkdirSync(cache, { recursive: true });
  const per = man.grid.perDegree, blockTiles = per * man.grid.blockDegrees;
  const byId = new Map();
  for (let r = Math.floor(south * per); r <= Math.floor(north * per); r++) for (let c = Math.floor(west * per); c <= Math.floor(east * per); c++) {
    const block = man.blocks[`${Math.floor(r / blockTiles)}_${Math.floor(c / blockTiles)}`];
    if (!block) continue;
    const t = JSON.parse(await get(block.key)).tiles[`${r}_${c}`];
    if (!t) continue;
    const tile = new Uint8Array((await get(t.key)).subarray(t.offset, t.offset + t.bytes));
    const head = decodeHead(tile.subarray(0, headLength(tile)));
    const dec = decodeChunks(head.chunks.map((ch) => tile.subarray(ch.offset, ch.offset + ch.length)));
    for (let g = 0; g < dec.groupCount(); g++) {
      const grp = dec.group(g);
      for (const w of grp.ways) {
        const tags = dec.tags(w.id);
        if (!CLASSES.has(tags.highway)) continue;
        // Tiles hold whole ways; a same-id row with other geometry is an ingest span (a number on part of the way): its own piece.
        const id = `${w.id}@${key(w.coords[0])}@${key(w.coords.at(-1))}@${w.coords.length}`;
        const e = byId.get(id) ?? byId.set(id, { id: w.id, hw: tags.highway, dir: dirOf(tags), coords: w.coords, refs: new Set(), routesTag: tags.routes }).get(id);
        if (grp.ref) e.refs.add(grp.ref);
      }
    }
  }
  return [...byId.values()].map((w) => ({ id: w.id, hw: w.hw, dir: w.dir, coords: w.coords, refs: [...w.refs], routes: routesOf([...w.refs], w.routesTag, st) }));
}

/**
 * The state DOT's own line for the route along a gap (dot.py output: JSON lines {printed: "US-59", pts: [[lat, lon], ...]}):
 * the share of the gap's unnumbered vertices within DOT_M of a DOT line printed with the same number. ~1 means the DOT says
 * the route runs over those ways (a real hole in our numbers); ~0 means it does not (a loop-back, a toll lane, an artifact).
 */
export function dotShare(gaps, dotLines, st) {
  const cell = (lat, lon) => `${Math.floor(lat * 100)},${Math.floor(lon * 100)}`;
  const grid = new Map();
  for (const l of dotLines) {
    const r = routeOf(l.printed.replace(/-/g, ' '), st);
    if (!r) continue;
    for (let i = 1; i < l.pts.length; i++) {
      const [a, b] = [l.pts[i - 1], l.pts[i]];
      const c = (x) => Math.floor(x * 100), pad = 0.0005; // every 0.01° cell the segment (plus DOT_M) touches
      for (let la = c(Math.min(a[0], b[0]) - pad); la <= c(Math.max(a[0], b[0]) + pad); la++)
        for (let lo = c(Math.min(a[1], b[1]) - pad); lo <= c(Math.max(a[1], b[1]) + pad); lo++) {
          const k = `${r}|${la},${lo}`; (grid.get(k) ?? grid.set(k, new Set()).get(k)).add([a, b]);
        }
    }
  }
  const near = (route, [lon, lat]) => [...(grid.get(`${route}|${cell(lat, lon)}`) ?? [])].some(([a, b]) => {
    const m = pointSegmentM([lon, lat], [a[1], a[0]], [b[1], b[0]]);
    return m <= DOT_M;
  });
  for (const g of gaps) g.dot = g.path.length ? Math.round((100 * g.path.filter((p) => near(g.route, p)).length) / g.path.length) / 100 : 0;
}
const RANK = ['motorway', 'trunk', 'primary', 'secondary', 'tertiary', 'unclassified'];
const rank = (hw) => RANK.indexOf(hw.replace('_link', ''));
/**
 * A real hole: the DOT's line for the route runs along at least 80% of it, and its ways are the kind of road the route was on
 * (a freeway's gap bridged by its frontage road, which runs 20-40 m from the DOT's main-lane line, is the frontage, not a hole).
 */
export const confirmed = (g) => g.dot >= 0.8 && g.ways.filter((w) => rank(w.hw) <= rank(g.hw) + 1).length * 2 >= g.ways.length;
const DOT_M = 35; // DOT lines sit up to a few tens of metres off OSM's
function pointSegmentM(p, a, b) {
  const kx = 111_320 * Math.cos((p[1] * Math.PI) / 180), ky = 111_320;
  const [px, py, ax, ay, bx, by] = [p[0] * kx, p[1] * ky, a[0] * kx, a[1] * ky, b[0] * kx, b[1] * ky];
  const dx = bx - ax, dy = by - ay, t = Math.max(0, Math.min(1, ((px - ax) * dx + (py - ay) * dy) / (dx * dx + dy * dy || 1)));
  return Math.hypot(px - ax - t * dx, py - ay - t * dy);
}

if (process.argv[1]?.endsWith('continuity.mjs')) {
  const [st, box, out, dotFile] = process.argv.slice(2);
  if (!st || !box) throw new Error('usage: node continuity.mjs <ST> <west,south,east,north> [out.json] [dot.jsonl]');
  const ways = await liveWays(st, box.split(',').map(Number), path.join(import.meta.dirname, process.env.TILE_CACHE || '.build/continuity-cache'));
  const gaps = findGaps(ways, st).sort((a, b) => b.unnumberedM - a.unnumberedM);
  const routes = new Set(ways.flatMap((w) => [...w.routes]));
  if (dotFile) {
    dotShare(gaps, fs.readFileSync(dotFile, 'utf8').trim().split('\n').map((l) => JSON.parse(l)), st);
    for (const g of gaps) g.confirmed = confirmed(g);
    const real = gaps.filter((g) => g.confirmed);
    console.log(`${st}: DOT line along the gap (>=80% of it): ${real.length} of ${gaps.length}, ${(real.reduce((t, g) => t + g.unnumberedM, 0) / 1000).toFixed(1)} km`);
  }
  console.log(`${st}: ${ways.length} ways, ${routes.size} routes, ${gaps.length} gaps, ${(gaps.reduce((t, g) => t + g.unnumberedM, 0) / 1000).toFixed(1)} km unnumbered`);
  for (const g of gaps.slice(0, 15)) console.log(`  ${g.route.padEnd(8)} ${String(g.unnumberedM).padStart(5)} m  at ${g.from[1].toFixed(5)},${g.from[0].toFixed(5)}  ways ${g.ways.map((w) => w.id).join(' ')}`);
  if (out) fs.writeFileSync(out, JSON.stringify({ state: st, box, builtFrom: 'live tiles', gaps }, null, 1) + '\n');
}
