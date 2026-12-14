// The state each point lies in, by the live state-line grid (format/stateBoundary.mjs, as events.mjs reads it), for rail.py's OSM-only
// crossings in a 0.25 degree cell a state line crosses (the cell alone cannot say which side they are on).
//   node rail-states.mjs < points.json   [[lon, lat], ...] -> ["MD", "OUT", null, ...] on stdout: OUT outside the US (a Canadian node
//   a border extract carries), null on a state line. Exits non-zero when the grid cannot answer, so rail.py stops.
// The boundary file from this run's work folder is not read: rail.yml has no roads build, so the live grid is the one.
import { decodeJson, stateAt } from '../format/stateBoundary.mjs';

const TILES = process.env.TILES_ORIGIN ?? 'https://tiles.routeall.app';
const get = async (key) => {
  const res = await fetch(`${TILES}/${key}`, { signal: AbortSignal.timeout(60_000) });
  if (!res.ok) throw new Error(`${key}: HTTP ${res.status}`);
  return res;
};
const gz = async (key) => decodeJson(new Uint8Array(await (await get(key)).arrayBuffer()));

const chunks = [];
for await (const c of process.stdin) chunks.push(c);
const points = JSON.parse(Buffer.concat(chunks).toString('utf8'));
const pointer = await (await get(`boundaries/v1/current.json?t=${Date.now()}`)).json();
const manifest = await (await get(pointer.manifest)).json();
const index = await gz(manifest.index.key);
const blocks = new Map();
const getBlock = (k) => {
  if (!blocks.has(k)) blocks.set(k, manifest.blocks?.[k] ? gz(manifest.blocks[k].key) : Promise.resolve(null));
  return blocks.get(k);
};
const out = [];
// boundaryMeters 0: a crossing a few metres from a state line still lies on one side of it.
for (const p of points) {
  const at = await stateAt(index, getBlock, p, { boundaryMeters: 0, coastMeters: 0 });
  if (at.kind === 'unavailable') throw new Error(`state lines unavailable at ${p}: ${at.reason ?? ''}`);
  out.push(at.kind === 'inside' ? at.state : at.kind === 'outside_us' ? 'OUT' : null);
}
process.stdout.write(JSON.stringify(out));
