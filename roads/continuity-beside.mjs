// Which candidate fill ways run BESIDE a way that already carries the route (a service road along Queens Blvd, a frontage):
// those get no number. node continuity-beside.mjs <ST> <west,south,east,north> <in.json: [{id, route, coords}]> → prints JSON ids.
import path from 'node:path';
import fs from 'node:fs';
import { liveWays } from './continuity.mjs';

const BESIDE_M = 40;
// HIGHER_ONLY=1 (Google-confirmed holes): only a higher-class way carrying the route makes a candidate 'beside' (its frontage).
const HIGHER_ONLY = process.env.HIGHER_ONLY === '1';
const RANKS = ['motorway', 'trunk', 'primary', 'secondary', 'tertiary', 'unclassified'];
const rank = (hw) => { const i = RANKS.indexOf(String(hw).replace('_link', '')); return i < 0 ? 9 : i; };
const metres = (a, b) => Math.hypot((b[1] - a[1]) * 111_320, (b[0] - a[0]) * 111_320 * Math.cos((a[1] * Math.PI) / 180));
const [st, box, input] = process.argv.slice(2);
const want = JSON.parse(fs.readFileSync(input, 'utf8'));
const ways = await liveWays(st, box.split(',').map(Number), path.join(import.meta.dirname, '.build/continuity-cache'));
// Every SEGMENT of a way that carries a route, by 0.005° cell (a straight main road has vertices hundreds of metres apart).
const grid = new Map();
for (const w of ways) for (const r of w.routes) for (let i = 1; i < w.coords.length; i++) {
  const [a, b] = [w.coords[i - 1], w.coords[i]];
  for (let la = Math.floor(Math.min(a[1], b[1]) * 200) - 1; la <= Math.floor(Math.max(a[1], b[1]) * 200) + 1; la++)
    for (let lo = Math.floor(Math.min(a[0], b[0]) * 200) - 1; lo <= Math.floor(Math.max(a[0], b[0]) * 200) + 1; lo++) {
      const k = `${r}|${la},${lo}`; (grid.get(k) ?? grid.set(k, []).get(k)).push({ a, b, id: String(w.id), hw: w.hw });
    }
}
const segM = (p, a, b) => {
  const kx = 111_320 * Math.cos((p[1] * Math.PI) / 180), ky = 111_320;
  const [px, py, ax, ay, bx, by] = [p[0] * kx, p[1] * ky, a[0] * kx, a[1] * ky, b[0] * kx, b[1] * ky];
  const dx = bx - ax, dy = by - ay, t = Math.max(0, Math.min(1, ((px - ax) * dx + (py - ay) * dy) / (dx * dx + dy * dy || 1)));
  return Math.hypot(px - ax - t * dx, py - ay - t * dy);
};
// Beside = any way carrying the route within BESIDE_M of the candidate's middle: a frontage or service road along the main lanes
// (AL 53, US 380 at the Dallas North Tollway: Fable review 12-02). Same-class neighbours count too: letting them through as
// "the other carriageway" let wrong fills in (RI 15/114 beside I-95, SR 500 on SR 14: Google check 12-02).
const beside = [];
for (const c of want) {
  const mid = c.coords[Math.floor(c.coords.length / 2)];
  const segs = grid.get(`${c.route}|${Math.floor(mid[1] * 200)},${Math.floor(mid[0] * 200)}`) ?? [];
  if (segs.some((s) => s.id !== String(c.id) && (!HIGHER_ONLY || rank(s.hw) < rank(c.hw)) && segM(mid, s.a, s.b) <= BESIDE_M)) beside.push(c.id);
}
console.log(JSON.stringify(beside));
