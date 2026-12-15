// What a map update lost: this build's roads compared with the live build's, over every class a car can drive. tile.mjs finish runs it on the
// tiles as it packs them, against one small file the last build published beside itself (roads/v2/summary.jsonl.gz, build.sh downloads it),
// so the live tiles are never downloaded. It only reports: a failure here never stops a build, and neither does a finding.
//
// Mappers split, merge and redraw ways all day, so nothing is compared by way id. A tile's summary holds, in metres:
//   c  length of each class in the tile (service ways are compared by this total alone)
//   r  per 0.005 degree cell (~500 m), the length of each road number ("US 281"), of the ramps (RAMP) and of the main roads with neither number
//      nor name (UNNAMED), and the ramp ends that touch no other way (OPEN, a count); and per 0.025 degree the length of all roads, motorway
//      to residential (ROADS)
// Each is judged by its cells: neighbouring cells that changed are added up, so a road redrawn or split cancels out and
// only length that is gone is left. That finds a closed carriageway or a 300 m piece without its number, to the cell.
import fs from 'node:fs';
import zlib from 'node:zlib';
import { PER_DEGREE } from './query.mjs';

const N = 50, CELLS = N * PER_DEGREE; // cells a side of a tile, and a degree
const WIDE = 5; // ROADS is kept per 5 x 5 cells (~2.5 km), named by the first: at ~500 m it was 4/5 of the file
const RAMP = '^ramp', OPEN = '^open', UNNAMED = '^unnamed', ROADS = '^roads';
const MAIN = new Set(['motorway', 'trunk', 'primary']);
const STREET = new Set([...MAIN, 'secondary', 'tertiary', 'unclassified', 'residential', 'living_street', 'road']);
const M_LAT = 111_195, RAD = Math.PI / 180;
/** Net metres (a count for OPEN) a place must lose to be reported. Below these a redrawn junction looks the same as a loss. */
export const LIMITS = { number: 300, ramp: 150, unnamed: 300, street: 500, service: 3000, serviceShare: 0.03 };
/** A state's loss of numbered road that raises a warning: both, so neither a small state's one road nor a big state's daily edits do. */
export const WARN = { share: 0.01, metres: 20_000 };

export const refsOf = (ref) => String(ref ?? '').split(';').map((x) => x.trim().toUpperCase().replace(/[\s-]+/g, ' ')).filter(Boolean);

/** One tile's summary. `ways`: [{ id, ref, name, coords: [lat, lon, ...], tags }], a way once per number and name it carries (tile.mjs). */
export function summarize(key, ways) {
  const [row, col] = key.split('_').map(Number);
  const c = {}, r = new Map();
  const add = (what, cell, m) => { if (!r.has(what)) r.set(what, new Map()); const t = r.get(what); t.set(cell, (t.get(cell) ?? 0) + m); };
  const cellOf = (lat, lon) => { const y = Math.floor(lat * CELLS) - row * N, x = Math.floor(lon * CELLS) - col * N; return y >= 0 && y < N && x >= 0 && x < N ? y * N + x : -1; };
  const called = new Set(ways.filter((w) => w.ref || w.name).map((w) => w.id));
  const seen = new Set(), ends = new Map(); // a ramp end -> the ways on it
  const node = (lat, lon) => Math.round((lat + 90) * 1e5) * 4e7 + Math.round((lon + 180) * 1e5);
  for (const w of ways) if (w.tags.highway?.endsWith('_link')) for (const i of [0, w.coords.length - 2]) {
    if (cellOf(w.coords[i], w.coords[i + 1]) >= 0) ends.set(node(w.coords[i], w.coords[i + 1]), new Set());
  }
  for (const w of ways) {
    const { coords } = w, cls = w.tags.highway ?? '', link = cls.endsWith('_link'), first = !seen.has(w.id);
    const on = refsOf(w.ref).filter((x) => !seen.has(`${w.id} ${x}`));
    if (!first && !on.length) continue;
    seen.add(w.id);
    for (const x of on) seen.add(`${w.id} ${x}`);
    if (first) {
      if (link) on.push(RAMP);
      else if (STREET.has(cls)) on.push(ROADS);
      if (MAIN.has(cls) && !w.tags.junction && !called.has(w.id)) on.push(UNNAMED);
    }
    const k = Math.cos(coords[0] * RAD);
    let here = -1, run = 0; // metres so far in the cell the line is in
    const put = () => { if (here < 0) return; if (first) c[cls] = (c[cls] ?? 0) + run; for (const x of on) add(x, x === ROADS ? wide(here) : here, run); };
    for (let i = 0; i < coords.length; i += 2) {
      if (first && ends.size) ends.get(node(coords[i], coords[i + 1]))?.add(w.id);
      if (i + 3 >= coords.length) break;
      // Measured in pieces of at most half a cell, each in the cell of its middle: a way listed in two tiles is measured once, and a node
      // added to a long straight road moves nothing.
      const dy = coords[i + 2] - coords[i], dx = coords[i + 3] - coords[i + 1], n = Math.max(1, Math.ceil(Math.max(Math.abs(dy), Math.abs(dx)) * CELLS * 2));
      const m = (Math.sqrt(dy * dy + dx * dx * k * k) * M_LAT) / n;
      for (let j = 0; j < n; j++) {
        const cell = cellOf(coords[i] + (dy * (j + 0.5)) / n, coords[i + 1] + (dx * (j + 0.5)) / n);
        if (cell !== here) { put(); here = cell; run = 0; }
        run += m;
      }
    }
    put();
  }
  for (const [at, ids] of ends) if (ids.size < 2) add(OPEN, cellOf(Math.floor(at / 4e7) / 1e5 - 90 + 1e-9, (at % 4e7) / 1e5 - 180 + 1e-9), 1);
  for (const cls in c) c[cls] = Math.round(c[cls]);
  // Cells as [step from the last, metres / 10, ...]: small numbers, which gzip well.
  const pack = ([what, cells]) => { let last = 0; return [what, [...cells].sort((a, b) => a[0] - b[0]).flatMap(([cell, m]) => { const out = [cell - last, what === OPEN ? m : Math.round(m / 10)]; last = cell; return out; })]; };
  return { k: key, c, r: Object.fromEntries([...r].sort(([a], [b]) => (a < b ? -1 : 1)).map(pack)) };
}

const wide = (cell) => { const y = Math.floor(cell / N), x = cell % N; return (y - (y % WIDE)) * N + x - (x % WIDE); };
const cellsOf = (tile, what) => { const out = new Map(), list = tile?.r?.[what] ?? []; let cell = 0; for (let i = 0; i < list.length; i += 2) { cell += list[i]; out.set(cell, list[i + 1] * (what === OPEN ? 1 : 10)); } return out; };
const sum = (cells) => [...cells.values()].reduce((t, m) => t + m, 0);

/** Where `was` has more than `now`, net of the changed cells touching it: [{ m, cells, cell (the worst) }]. */
function losses(was, now, least, step = 1) {
  const diff = new Map();
  for (const cell of new Set([...was.keys(), ...now.keys()])) { const d = (was.get(cell) ?? 0) - (now.get(cell) ?? 0); if (d) diff.set(cell, d); }
  const out = [];
  while (diff.size) {
    const queue = [diff.keys().next().value], cells = [];
    let m = 0, worst = queue[0], most = -Infinity;
    while (queue.length) {
      const cell = queue.pop(), d = diff.get(cell);
      if (d === undefined) continue;
      diff.delete(cell); cells.push(cell); m += d;
      if (d > most) { most = d; worst = cell; }
      for (let y = -step; y <= step; y += step) for (let x = -step; x <= step; x += step) if ((cell % N) + x >= 0 && (cell % N) + x < N) queue.push(cell + y * N + x);
    }
    if (m >= least) out.push({ m, cells, cell: worst });
  }
  return out;
}

/** What one tile lost: [{ kind, what, m, at: [lat, lon], now? }]. Either summary may be missing (a tile only one build has). */
export function diffTile(key, was, now) {
  const [row, col] = key.split('_').map(Number), out = [];
  const at = (cell, step = 1) => [(row * N + Math.floor(cell / N) + step / 2) / CELLS, (col * N + (cell % N) + step / 2) / CELLS].map((x) => +x.toFixed(4));
  const numbers = (t) => Object.keys(t?.r ?? {}).filter((x) => x[0] !== '^');
  const reported = new Set(); // cells of a lost numbered road: not said again as a street
  const gained = (cells, what) => { const a = cellsOf(was, what), b = cellsOf(now, what); return cells.reduce((t, x) => t + (b.get(x) ?? 0) - (a.get(x) ?? 0), 0); };
  for (const what of numbers(was)) for (const l of losses(cellsOf(was, what), cellsOf(now, what), LIMITS.number)) {
    const other = numbers(now).find((x) => x !== what && gained(l.cells, x) >= l.m / 2);
    // As much pavement there as before: the road stands and only its number went.
    const gone = gained([...new Set(l.cells.map(wide))], ROADS) + gained(l.cells, RAMP) <= -l.m / 2, kind = gone ? 'road_lost' : other ? 'renumbered' : 'number_lost';
    if (gone) for (const x of l.cells) reported.add(wide(x));
    out.push({ kind, what, m: l.m, at: at(l.cell), ...(other && !gone && { now: other }) });
  }
  for (const l of losses(cellsOf(was, ROADS), cellsOf(now, ROADS), LIMITS.street, WIDE)) if (!l.cells.some((x) => reported.has(x))) out.push({ kind: 'street_lost', what: 'roads of any class', m: l.m, at: at(l.cell, WIDE) });
  for (const l of losses(cellsOf(was, RAMP), cellsOf(now, RAMP), LIMITS.ramp)) out.push({ kind: 'ramp_lost', what: 'ramp', m: l.m, at: at(l.cell) });
  // More open ends (or more road with no number and no name) than before: the same sum the other way round.
  for (const l of losses(cellsOf(now, OPEN), cellsOf(was, OPEN), 1)) out.push({ kind: 'ramp_unjoined', what: 'ramp', m: l.m, at: at(l.cell) });
  for (const l of losses(cellsOf(now, UNNAMED), cellsOf(was, UNNAMED), LIMITS.unnamed)) out.push({ kind: 'main_road_unnamed', what: 'motorway, trunk or primary', m: l.m, at: at(l.cell) });
  const a = was?.c.service ?? 0, m = a - (now?.c.service ?? 0);
  if (m >= LIMITS.service && m >= a * LIMITS.serviceShare) out.push({ kind: 'service_lost', what: 'service ways', m, at: at(0, N) });
  return out;
}

/** Collects the new summary and, against `live` (the last build's file, gzip; null: none), what was lost. `states`: tile -> its state. */
export function roadDiff(live, states = new Map()) {
  const was = new Map(), lines = [], found = [], per = {};
  let against = null;
  if (live) for (const line of zlib.gunzipSync(live).toString().split('\n')) {
    if (!line) continue;
    if (!against) { against = JSON.parse(line); if (against.schema !== 1 || !against.buildId) throw new Error('not a road summary'); continue; }
    was.set(line.slice(6, line.indexOf('"', 6)), line); // {"k":"<tile>", parsed only when its tile comes
  }
  const compare = (key, old, now) => {
    const st = per[states.get(key) ?? old?.st ?? '?'] ??= { tiles: 0, numbered: 0, numberedLost: 0, classes: {}, found: {} };
    st.tiles++;
    const numbered = (t) => Object.entries(t?.r ?? {}).reduce((s, [what]) => s + (what[0] === '^' ? 0 : sum(cellsOf(t, what))), 0);
    const a = numbered(old), b = numbered(now);
    st.numbered += a; st.numberedLost += a - b;
    for (const [t, i] of [[old, 0], [now, 1]]) for (const [cls, m] of Object.entries(t?.c ?? {})) (st.classes[cls] ??= [0, 0])[i] += m;
    for (const f of diffTile(key, old, now)) { found.push({ state: states.get(key) ?? old?.st ?? '?', ...f }); st.found[f.kind] = (st.found[f.kind] ?? 0) + 1; }
  };
  return {
    tile(key, ways) {
      const now = { ...summarize(key, ways), st: states.get(key) ?? '?' };
      lines.push(JSON.stringify(now));
      if (against) { compare(key, was.has(key) ? JSON.parse(was.get(key)) : null, now); was.delete(key); }
    },
    finish(buildId) {
      for (const [key, line] of was) compare(key, JSON.parse(line), null); // tiles this build no longer has
      const summary = zlib.gzipSync(`${JSON.stringify({ schema: 1, buildId })}\n${lines.join('\n')}\n`, { level: 9 });
      if (!against) return { summary, report: null };
      const worst = (kind) => found.filter((f) => f.kind === kind).sort((a, b) => b.m - a.m).slice(0, 25);
      const kinds = [...new Set(found.map((f) => f.kind))].sort();
      const warn = Object.entries(per).filter(([, s]) => s.numberedLost >= WARN.metres && s.numberedLost >= WARN.share * s.numbered)
        .map(([st, s]) => `${st} lost ${Math.round(s.numberedLost / 1000)} km of numbered road (${((100 * s.numberedLost) / s.numbered).toFixed(1)}%)`);
      return { summary, report: { schema: 1, buildId, against: against.buildId, limits: LIMITS, warn, states: Object.fromEntries(Object.entries(per).sort()), worst: Object.fromEntries(kinds.map((k) => [k, worst(k)])) } };
    },
  };
}

/** The report as Markdown, for the run's summary page. */
export function markdown({ buildId, against, states, worst, warn }) {
  const kinds = Object.keys(worst), km = (m) => (m / 1000).toFixed(1);
  const place = (f) => `| ${f.state} | ${f.what}${f.now ? ` -> ${f.now}` : ''} | ${f.kind === 'ramp_unjoined' ? `${f.m} end${f.m > 1 ? 's' : ''}` : `${km(f.m)} km`} | [${f.at.join(', ')}](https://www.openstreetmap.org/?mlat=${f.at[0]}&mlon=${f.at[1]}#map=16/${f.at.join('/')}) |`;
  return [`## Roads lost since the last build`, `${buildId} against ${against}. ${warn.length ? `**${warn.join('; ')}**` : 'No state lost a large share of its numbered roads.'}`, '',
    `| State | Numbered road, net km | ${kinds.join(' | ')} |`, `|---|---|${kinds.map(() => '---|').join('')}`,
    ...Object.entries(states).filter(([, s]) => Object.keys(s.found).length).map(([st, s]) => `| ${st} | ${km(-s.numberedLost)} | ${kinds.map((k) => s.found[k] ?? 0).join(' | ')} |`), '',
    ...kinds.flatMap((k) => [`### ${k}`, '| State | Road | Lost | Where |', '|---|---|---|---|', ...worst[k].slice(0, 10).map(place), ''])].join('\n');
}

/** tile.mjs finish: a collector that can never fail the build. Null when it cannot start. */
export function startDiff(work) {
  try {
    // <work>/tile-states.tsv, one line per state and tile (tile.mjs add): a tile on a border is the state's with most of its ways.
    const most = new Map(), file = `${work}/tile-states.tsv`, live = `${work}/summary-live.jsonl.gz`;
    for (const line of fs.existsSync(file) ? fs.readFileSync(file, 'utf8').split('\n') : []) { const [key, st, n] = line.split('\t'); if (key && !(most.get(key)?.[1] >= +n)) most.set(key, [st, +n]); }
    const states = new Map([...most].map(([key, [st]]) => [key, st]));
    if (!fs.existsSync(live)) console.log('::warning::road diff: no summary of the live build to compare with; this build writes the first');
    let diff;
    try { diff = roadDiff(fs.existsSync(live) ? fs.readFileSync(live) : null, states); }
    // An unreadable one must not stand in the way of every build after it: this build still writes its own.
    catch (e) { console.log(`::warning::road diff: the live summary could not be read (${e.message}); this build writes a new one`); diff = roadDiff(null, states); }
    const stop = (e) => { diff = null; console.log(`::warning::road diff stopped, the build goes on: ${e.message}`); };
    return {
      tile(key, ways) { try { diff?.tile(key, ways); } catch (e) { stop(e); } },
      finish(buildId) {
        try {
          if (!diff) return;
          const { summary, report } = diff.finish(buildId);
          fs.writeFileSync(`${work}/summary.jsonl.gz`, summary);
          if (!report) return;
          fs.writeFileSync(`${work}/road-diff.json`, JSON.stringify(report));
          console.log(`road diff: ${Object.entries(report.worst).map(([k]) => `${k} ${Object.values(report.states).reduce((t, s) => t + (s.found[k] ?? 0), 0)}`).join(', ') || 'nothing lost'}; summary ${(summary.length / 1e6).toFixed(1)} MB`);
          for (const w of report.warn) console.log(`::warning::road diff: ${w}`);
          if (process.env.GITHUB_STEP_SUMMARY) fs.appendFileSync(process.env.GITHUB_STEP_SUMMARY, `${markdown(report)}\n`);
        } catch (e) { stop(e); }
      },
    };
  } catch (e) { console.log(`::warning::road diff not run, the build goes on: ${e.message}`); return null; }
}
