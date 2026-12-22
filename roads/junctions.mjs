// The junction index (junctions/v1): where two roads meet and where numbered roads cross state lines, per state, so the permit
// reader places a route's waypoints on the printed roads' own junctions without a model (app process-permit/junctionIndex.ts).
//   node junctions.mjs <work>     → <work>/junctions/objects/<sha256>.json.gz and <work>/junctions/manifest.json
//   SOURCE=<url or folder>        the published road tiles v2 and boundaries it reads (default https://tiles.routeall.app; a folder
//                                 in the bucket's layout, as STORE_DIR=<folder> node publish.mjs leaves it, works the same)
//   STATES="KS OH"                only these states' objects (a partial build; publish.mjs refuses it)
// KIND=junctions node publish.mjs uploads it: objects, then the manifest, then junctions/v1/current.json LAST.
//
// Per state (format/junctionKeys.mjs names the keys and buckets):
//   crossings  { crossings: [{ road, into, at }] }    each numbered road's state-line crossings (the boundaries' crossings table, and
//                                                     the tiles' own ways for a road that changes number at the line), `into` the
//                                                     state across the line
//   bucket b   { pairs: { "A|B": [[lon, lat], ...] } } every point the two keyed roads meet inside the state, at least one numbered:
//                                                     a shared node, or an interchange (unnamed *_link ramps touching both: two
//                                                     freeways never share a node; placed where the two cross, else where
//                                                     they merge, else between ramp ends 200 m apart at most); points of one
//                                                     pair within MERGE_M are one.
import fs from 'node:fs';
import path from 'node:path';
import crypto from 'node:crypto';
import { decodeHead, decodeChunks } from '../format/roadTile.mjs';
import { decodeJson, encodeJson } from '../format/stateBoundary.mjs';
import { SCHEMA, BUCKETS, roadKey, refKeys, isNumbered, pairKey, bucketOf } from '../format/junctionKeys.mjs';
import { stateOf } from './crossings.mjs';
import { pool } from './store.mjs';

const MERGE_M = 1600; // ~1 mi: the ramps of one interchange, the two carriageways of one crossing
const INTERCHANGE_M = 2000; // an interchange's ramps lie within this of where its roads cross
const MERGE_GAP_M = 30; // two roads this close have merged (a freeway ending on another)
const TOUCH_M = 200; // the furthest apart two ramp ends may be and still place an interchange between them
const r5 = (x) => Math.round(x * 1e5) / 1e5;
export const metres = (p, q) => { const k = Math.PI / 180, x = (q[0] - p[0]) * k * Math.cos(((p[1] + q[1]) / 2) * k), y = (q[1] - p[1]) * k; return 6371e3 * Math.hypot(x, y); };

/** A route relation's network and ref → the road's key: US:I → I-n, US:US → US-n, US:KS → KS-n, US:TX:FM → FM-n; others null. */
export function networkKey(network, ref, state) {
  const prefix = network === 'US:I' ? 'I' : network === 'US:US' ? 'US' : /^US:([A-Z]{2})$/.exec(network)?.[1] ?? /^US:[A-Z]{2}:(FM|RM)$/.exec(network)?.[1];
  return prefix ? roadKey(`${prefix} ${ref}`, state) : null;
}

/** A way's keys in `state`: its refs (OSM's and the ingest's), its route relations' numbers, and its names (not a ramp's). */
export function wayKeys(w, state) {
  const keys = new Set();
  for (const ref of w.refs) for (const k of refKeys(ref, state)) keys.add(k);
  for (const entry of String(w.routes ?? '').split(';').filter(Boolean)) {
    const [network, ref = '', modifier] = entry.split('|');
    if (!modifier) for (const r of ref.split('/')) { const k = networkKey(network, r, state); if (k) keys.add(k); }
  }
  if (!/_link$/.test(w.highway ?? '')) for (const name of w.names) { const k = roadKey(name, state); if (k) keys.add(k); }
  return keys;
}
const connector = (w) => /_link$/.test(w.highway ?? '') && !w.refs.size && !w.names.size;
const keyed = (w) => w.refs.size > 0 || w.names.size > 0 || !!w.routes;

/**
 * Where keyed ways meet, in one tile's ways ({ id, refs: Set, names: Set, highway, routes, coords: [[lon, lat], ...] }): a node two
 * keyed ways share, and for each group of connected unnamed ramps, one point for each two keyed ways it joins (placeInterchange).
 * → [{ x, y, at }], x and y the ways.
 */
export function meetings(ways) {
  const out = [], byNode = new Map(), linkAt = new Map();
  const node = (p) => `${p[0]},${p[1]}`;
  ways.forEach((w, i) => {
    const map = keyed(w) ? byNode : connector(w) ? linkAt : null;
    if (!map) return;
    for (const p of w.coords) { const k = node(p); const l = map.get(k); if (!l) map.set(k, [i]); else if (l.at(-1) !== i) l.push(i); }
  });
  for (const [k, list] of byNode) {
    if (list.length < 2) continue;
    const at = k.split(',').map(Number);
    for (let a = 0; a < list.length; a++) for (let b = a + 1; b < list.length; b++) out.push({ x: ways[list[a]], y: ways[list[b]], at });
  }
  // Ramps joined by shared nodes into one interchange (union-find over link ways).
  const parent = new Map();
  const find = (i) => { while (parent.get(i) !== i) { parent.set(i, parent.get(parent.get(i))); i = parent.get(i); } return i; };
  for (const list of linkAt.values()) for (const i of list) if (!parent.has(i)) parent.set(i, i);
  for (const list of linkAt.values()) for (const i of list.slice(1)) parent.set(find(i), find(list[0]));
  const touches = new Map(); // component → Map(way index → points)
  for (const [k, links] of linkAt) {
    const roads = byNode.get(k);
    if (!roads) continue;
    const c = find(links[0]);
    if (!touches.has(c)) touches.set(c, new Map());
    for (const r of roads) { const t = touches.get(c); if (!t.has(r)) t.set(r, []); t.get(r).push(k.split(',').map(Number)); }
  }
  // Each interchange is placed where its two roads cross, else (two roads that merge, I-65 ending on I-80/I-94) where they come closest,
  // over every piece of either road near it (a bridge is a way of its own), else between the ramps' closest touch points.
  let grid = null;
  for (const t of touches.values()) {
    const rs = [...t.keys()], placed = new Map(); // one place per two roads at this interchange, whichever pieces of them the ramps touch
    for (let a = 0; a < rs.length; a++) for (let b = a + 1; b < rs.length; b++) {
      const x = ways[rs[a]], y = ways[rs[b]], key = `${tokens(x).join('\x1f')}\0${tokens(y).join('\x1f')}`;
      if (!placed.has(key)) {
        grid ??= segmentGrid(ways);
        const near = rs.filter((i) => tokens(ways[i]).join('\x1f') === tokens(x).join('\x1f') || tokens(ways[i]).join('\x1f') === tokens(y).join('\x1f')).flatMap((i) => t.get(i));
        placed.set(key, placeInterchange(ways, grid, x, y, near) ?? closest(t.get(rs[a]), t.get(rs[b])));
      }
      if (placed.get(key)) out.push({ x, y, at: placed.get(key) });
    }
  }
  return out;
}

const CELL = 0.01; // ~1 km
const cellKey = (p) => `${Math.floor(p[1] / CELL)}_${Math.floor(p[0] / CELL)}`;
/** Every keyed way's segments by ~1 km cell: [way index, segment end index]. */
function segmentGrid(ways) {
  const grid = new Map();
  ways.forEach((w, i) => {
    if (!keyed(w)) return;
    for (let j = 1; j < w.coords.length; j++) for (const k of new Set([cellKey(w.coords[j - 1]), cellKey(w.coords[j])])) {
      if (!grid.has(k)) grid.set(k, []);
      grid.get(k).push([i, j]);
    }
  });
  return grid;
}
// A way's refs, names and route relations as one list, made once per way: two ways sharing any are pieces of one road.
const tokens = (w) => (w.tokens ??= [...[...w.refs].map((r) => `r${r}`), ...[...w.names].map((n) => `n${n}`), ...(w.routes ? [`o${w.routes}`] : [])]);

/** Where roads x and y cross near the ramps' touch points `near`, or where they come within MERGE_GAP_M; null when neither. */
export function placeInterchange(ways, grid, x, y, near) {
  const c = [near.reduce((t, p) => t + p[0], 0) / near.length, near.reduce((t, p) => t + p[1], 0) / near.length];
  const [r, col] = cellKey(c).split('_').map(Number), xs = [], ys = [], seen = new Set(), xt = new Set(tokens(x)), yt = new Set(tokens(y));
  for (let dr = -1; dr <= 1; dr++) for (let dc = -1; dc <= 1; dc++) for (const s of grid.get(`${r + dr}_${col + dc}`) ?? []) {
    const id = `${s[0]}:${s[1]}`;
    if (seen.has(id)) continue;
    seen.add(id);
    const w = ways[s[0]], seg = [w.coords[s[1] - 1], w.coords[s[1]]];
    if (tokens(w).some((t) => xt.has(t))) xs.push(seg);
    else if (tokens(w).some((t) => yt.has(t))) ys.push(seg);
  }
  let cross = null, gap = null;
  const G = 0.001; // ~100 m: segments further apart than this neither cross nor merge
  // y's segments by ~100 m cell, so each of x's is tried only against those beside it.
  const fine = new Map(), fk = (a, b) => `${a}_${b}`;
  for (const q of ys) {
    for (let i = Math.floor(Math.min(q[0][0], q[1][0]) / G) - 1; i <= Math.floor(Math.max(q[0][0], q[1][0]) / G) + 1; i++)
      for (let j = Math.floor(Math.min(q[0][1], q[1][1]) / G) - 1; j <= Math.floor(Math.max(q[0][1], q[1][1]) / G) + 1; j++) {
        if (!fine.has(fk(i, j))) fine.set(fk(i, j), []);
        fine.get(fk(i, j)).push(q);
      }
  }
  for (const [p, p2] of xs) {
    const tried = new Set();
    for (let i = Math.floor(Math.min(p[0], p2[0]) / G); i <= Math.floor(Math.max(p[0], p2[0]) / G); i++)
      for (let j = Math.floor(Math.min(p[1], p2[1]) / G); j <= Math.floor(Math.max(p[1], p2[1]) / G); j++) for (const qq of fine.get(fk(i, j)) ?? []) {
        if (tried.has(qq)) continue;
        tried.add(qq);
        const [q, q2] = qq;
        const rx = p2[0] - p[0], ry = p2[1] - p[1], sx = q2[0] - q[0], sy = q2[1] - q[1], den = rx * sy - ry * sx;
        if (den) {
          const t = ((q[0] - p[0]) * sy - (q[1] - p[1]) * sx) / den, u = ((q[0] - p[0]) * ry - (q[1] - p[1]) * rx) / den;
          if (t >= 0 && t <= 1 && u >= 0 && u <= 1) {
            const at = [r5(p[0] + t * rx), r5(p[1] + t * ry)], d = metres(at, c);
            if (d < INTERCHANGE_M && (!cross || d < cross.d)) cross = { d, at };
          }
        }
        for (const [v, a, b] of [[p, q, q2], [p2, q, q2], [q, p, p2], [q2, p, p2]]) {
          const on = foot(v, a, b), d = metres(v, on);
          if (d < MERGE_GAP_M && (!gap || d < gap.d)) gap = { d, at: [r5((v[0] + on[0]) / 2), r5((v[1] + on[1]) / 2)] };
        }
      }
  }
  return cross?.at ?? gap?.at ?? null;
}
/** The point of segment a-b nearest v (flat, fine over a few hundred metres). */
function foot(v, a, b) {
  const k = Math.cos((v[1] * Math.PI) / 180), dx = (b[0] - a[0]) * k, dy = b[1] - a[1], L = dx * dx + dy * dy;
  const t = L ? Math.max(0, Math.min(1, (((v[0] - a[0]) * k) * dx + (v[1] - a[1]) * dy) / L)) : 0;
  return [a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1])];
}
/**
 * The last resort: between the ramps' closest touch points on the two roads, when those are within TOUCH_M. Further apart (a chain of
 * ramps and collector lanes running on to the next interchange) the midpoint could lie off both roads, and no point is better than that.
 */
const closest = (ps, qs) => {
  let best = null;
  for (const p of ps) for (const q of qs) { const d = metres(p, q); if (!best || d < best.d) best = { d, at: [r5((p[0] + q[0]) / 2), r5((p[1] + q[1]) / 2)] }; }
  return best.d <= TOUCH_M ? best.at : null;
};

/**
 * The key pairs a meeting stands for in `state`: each key of one way with each of the other's, at least one numbered. A pair both
 * ways carry (two pieces of one concurrency, I-35/US-50 split at a bridge) is the same road going on, not a junction.
 */
export function meetingPairs(m, state) {
  const kx = wayKeys(m.x, state), ky = wayKeys(m.y, state), out = new Set();
  for (const a of kx) for (const b of ky) {
    if (a === b || (ky.has(a) && kx.has(b)) || (!isNumbered(a) && !isNumbered(b))) continue;
    out.add(pairKey(a, b));
  }
  return out;
}

/** Adds `at` to the pair's points unless one already lies within MERGE_M. */
export function addPoint(pairs, key, at) {
  const list = pairs.get(key);
  if (!list) { pairs.set(key, [at]); return; }
  if (!list.some((p) => metres(p, at) < MERGE_M)) list.push(at);
}

/** One road tile v3 (a pack's slice) → its ways, merged by id: every ref and name the tile files a way under. */
export function tileWays(bytes, head) {
  const h = decodeHead(bytes.subarray(0, head));
  const t = decodeChunks(h.chunks.map((c) => bytes.subarray(c.offset, c.offset + c.length)));
  const byId = new Map();
  for (let g = 0; g < t.groupCount(); g++) {
    const { ref, name, ways } = t.group(g);
    for (const w of ways) {
      let e = byId.get(w.id);
      if (!e) {
        const tags = t.tags(w.id);
        byId.set(w.id, e = { id: w.id, refs: new Set(), names: new Set(), highway: tags.highway, routes: tags.routes, coords: w.coords });
      }
      if (ref) e.refs.add(ref);
      if (name) e.names.add(name);
    }
  }
  return [...byId.values()];
}

/** Adds a crossing of `road` from `state` into `into` unless that road already crosses that line within 1 km. */
export function addCrossing(out, state, road, into, at) {
  const list = (out[state] ??= []);
  if (!list.some((x) => x.road === road && x.into === into && metres(x.at, at) < 1000)) list.push({ road, into, at: [r5(at[0]), r5(at[1])] });
}

/** State-line crossings for each state from the boundaries' crossings table (crossings.mjs, numbered route relations), keyed: { ST: [{ road, into, at }] }. */
export function stateCrossings(rows, out = {}) {
  for (const c of rows) {
    if (c.modifier) continue; // a business or alternate route keys as its mainline (the reader refuses those)
    for (const [st, into] of [[c.from, c.to], [c.to, c.from]]) {
      for (const ref of String(c.ref).split(';')) { const road = networkKey(c.network, ref, st); if (road) addCrossing(out, st, road, into, c.at); }
    }
  }
  return out;
}

/**
 * Where this tile's keyed ways cross a state line, for the roads the relations table misses (a state route that changes its number at the
 * line: KS-96 meets CO-96, relations KS 96 and CO 96): inside a way, halved to the line; and where a way ending at the line meets one in the
 * other state. → [{ state, into, way, at }], one row for each side.
 */
export async function lineCrossings(grid, ways) {
  const cellOf = (p) => grid.index.cells[`${Math.floor(p[1] * 4)}_${Math.floor(p[0] * 4)}`];
  const out = [], ends = new Map();
  for (const w of ways) {
    if (!(w.refs.size || w.routes) || !w.coords.some((p) => cellOf(p) === 0)) continue; // numbered roads only: a named street keys no crossing the reader looks up
    // A vertex's state is free off the line cells; on them it is looked up only at the ends and between two known states that differ.
    const st = w.coords.map((p) => { const c = cellOf(p); return typeof c === 'string' ? c : null; });
    const n = st.length - 1;
    for (const k of [0, n]) if (cellOf(w.coords[k]) === 0) st[k] = await stateOf(grid, w.coords[k]);
    for (let a = st.findIndex(Boolean), b; a >= 0 && a < n; a = b) {
      for (b = a + 1; b <= n && !st[b]; b++);
      if (b > n) break;
      if (st[b] !== st[a]) for (let k = a + 1; k < b; k++) if (cellOf(w.coords[k]) === 0) st[k] = await stateOf(grid, w.coords[k]);
    }
    let i = st.findIndex(Boolean);
    if (i < 0) continue;
    for (let j = i + 1; j < st.length; j++) {
      if (!st[j]) continue;
      if (st[j] !== st[i]) {
        let lo = w.coords[i], hi = w.coords[j];
        for (let k = 0; k < 24; k++) {
          const mid = [(lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2], s = await stateOf(grid, mid, 0);
          if (s === st[i]) lo = mid; else if (s === st[j]) hi = mid; else break;
        }
        const at = [(lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2];
        out.push({ state: st[i], into: st[j], way: w, at }, { state: st[j], into: st[i], way: w, at });
      }
      i = j;
    }
    // An end on the line itself (no state within 30 m of it): the state behind it is the first one met from that end.
    for (const [k, behind] of [[0, st.find(Boolean)], [st.length - 1, st.findLast(Boolean)]]) {
      if (st[k] || cellOf(w.coords[k]) !== 0) continue;
      const node = `${w.coords[k][0]},${w.coords[k][1]}`;
      if (!ends.has(node)) ends.set(node, []);
      ends.get(node).push({ state: behind, way: w });
    }
  }
  for (const [node, list] of ends) {
    const at = node.split(',').map(Number);
    for (const a of list) for (const b of list) if (a.state !== b.state) out.push({ state: a.state, into: b.state, way: a.way, at });
  }
  return out;
}

async function main(work) {
  const SOURCE = process.env.SOURCE ?? 'https://tiles.routeall.app';
  const only = process.env.STATES ? new Set(process.env.STATES.split(/[\s,]+/).filter(Boolean)) : null;
  const read = async (key) => {
    if (!/^https?:/.test(SOURCE)) return new Uint8Array(fs.readFileSync(path.join(SOURCE, key)));
    for (let t = 1; ; t++) {
      try {
        const res = await fetch(`${SOURCE}/${key}`, { signal: AbortSignal.timeout(120_000) });
        if (!res.ok) throw new Error(`${key}: HTTP ${res.status}`);
        return new Uint8Array(await res.arrayBuffer());
      } catch (e) { if (t >= 5) throw e; await new Promise((r) => setTimeout(r, 2000 * t)); } // tiles.routeall.app drops a connection now and then
    }
  };
  const json = async (key) => JSON.parse(new TextDecoder().decode(await read(key)));
  const checked = async (o) => {
    const bytes = await read(o.key);
    if (crypto.createHash('sha256').update(bytes).digest('hex') !== o.sha256) throw new Error(`${o.key}: SHA-256 mismatch`);
    return bytes;
  };
  const roadsPointer = await json('roads/v2/current.json'), roads = await json(roadsPointer.manifest);
  const bPointer = await json('boundaries/v1/current.json'), bounds = await json(bPointer.manifest);
  if (roads.schema !== 3) throw new Error(`road tiles schema ${roads.schema}, this reads 3`);
  const grid = { index: decodeJson(await checked(bounds.index)), blocks: {} };
  await pool(Object.entries(bounds.blocks), 16, async ([k, o]) => { grid.blocks[k] = decodeJson(await checked(o)); });
  const crossings = stateCrossings(decodeJson(await checked(bounds.crossings)).crossings);

  const pairs = new Map(); // state → Map(pairKey → points)
  const started = Date.now();
  let tiles = 0, meets = 0;
  // A partial build reads only the 2° blocks holding a cell of its states (a line cell: when one of its pieces is).
  const pieces = (cell) => Object.keys(grid.blocks[cell.split('_').map((n) => Math.floor(Number(n) / 4)).join('_')]?.[cell] ?? {});
  const wanted = !only ? null : new Set(Object.entries(grid.index.cells).filter(([cell, v]) => (v === 0 ? pieces(cell).some((s) => only.has(s)) : only.has(v)))
    .map(([cell]) => cell.split('_').map((n) => Math.floor(Number(n) / 8)).join('_')));
  const blocks = Object.entries(roads.blocks).filter(([k]) => !wanted || wanted.has(k)).map(([, b]) => b);
  await pool(blocks, 4, async (b, n) => {
    const block = await json(b.key);
    for (const pack of block.packs) {
      const bytes = await checked(pack);
      for (const tile of Object.values(block.tiles).filter((t) => t.key === pack.key)) {
        const slice = bytes.subarray(tile.offset, tile.offset + tile.bytes);
        const ways = tileWays(slice, tile.head);
        for (const c of await lineCrossings(grid, ways)) {
          if (only && !only.has(c.state)) continue;
          for (const k of wayKeys(c.way, c.state)) if (isNumbered(k)) addCrossing(crossings, c.state, k, c.into, c.at);
        }
        for (const m of meetings(ways)) {
          const cell = grid.index.cells[`${Math.floor(m.at[1] * 4)}_${Math.floor(m.at[0] * 4)}`];
          const st = typeof cell === 'string' ? cell : cell === 0 ? await stateOf(grid, m.at) : null;
          if (!st || (only && !only.has(st))) continue;
          if (!pairs.has(st)) pairs.set(st, new Map());
          for (const k of meetingPairs(m, st)) { addPoint(pairs.get(st), k, m.at); meets++; }
        }
        tiles++;
      }
    }
    if (n % 20 === 0) console.log(`  ${n + 1}/${blocks.length} blocks, ${tiles} tiles, ${meets} pair meetings, ${Math.round((Date.now() - started) / 1000)} s`);
  });

  const dir = path.join(work, 'junctions'), objects = path.join(dir, 'objects');
  fs.rmSync(dir, { recursive: true, force: true });
  fs.mkdirSync(objects, { recursive: true });
  const put = (value) => {
    const bytes = encodeJson(value), sha256 = crypto.createHash('sha256').update(bytes).digest('hex');
    fs.writeFileSync(path.join(objects, `${sha256}.json.gz`), bytes);
    return { key: `junctions/v1/objects/${sha256}.json.gz`, sha256, bytes: bytes.length };
  };
  const states = {}, counts = {};
  for (const st of [...new Set([...pairs.keys(), ...Object.keys(crossings)])].filter((s) => !only || only.has(s)).sort()) {
    const byBucket = Array.from({ length: BUCKETS }, () => ({}));
    let points = 0;
    for (const [k, list] of [...(pairs.get(st) ?? new Map())].sort(([a], [b]) => (a < b ? -1 : 1))) {
      byBucket[bucketOf(k)][k] = list.sort((a, b) => a[0] - b[0] || a[1] - b[1]);
      points += list.length;
    }
    const lines = (crossings[st] ?? []).sort((a, b) => (a.road + a.into).localeCompare(b.road + b.into) || a.at[0] - b.at[0] || a.at[1] - b.at[1]);
    states[st] = { crossings: put({ crossings: lines }),
      buckets: Object.fromEntries(byBucket.map((p, b) => [b, p]).filter(([, p]) => Object.keys(p).length).map(([b, p]) => [String(b), put({ pairs: p })])) };
    counts[st] = { pairs: pairs.get(st)?.size ?? 0, points, crossings: crossings[st]?.length ?? 0 };
  }
  const builtAt = new Date().toISOString().replace(/\.\d+Z$/, 'Z');
  const manifest = { schema: SCHEMA, buildId: builtAt.replace(/[-:]/g, ''), builtAt, ...(only && { partial: true }),
    source: { roads: roads.buildId, boundaries: bounds.buildId }, counts, states };
  fs.writeFileSync(path.join(dir, 'manifest.json'), JSON.stringify(manifest) + '\n');
  const total = Object.values(states).flatMap((s) => [s.crossings, ...Object.values(s.buckets)]).reduce((t, o) => t + o.bytes, 0);
  const sum = (f) => Object.values(counts).reduce((t, c) => t + c[f], 0);
  console.log(`junctions: ${Object.keys(states).length} states, ${sum('points')} junction points in ${sum('pairs')} road pairs, ${sum('crossings')} crossings, ${(total / 1e6).toFixed(1)} MB, ${Math.round((Date.now() - started) / 1000)} s`);
}

if (import.meta.url === `file://${process.argv[1]}`) {
  const [work] = process.argv.slice(2);
  if (!work) throw new Error('usage: node junctions.mjs <work dir>');
  await main(work);
}
