// Which candidate fill ways run BESIDE a way that already carries the route (a service road along Queens Blvd, a frontage):
// those get no number. node continuity-beside.mjs <ST> <west,south,east,north> <in.json: [{id, route, coords}]> → prints JSON ids.
import path from 'node:path';
import fs from 'node:fs';
import { liveWays } from './continuity.mjs';

const BESIDE_M = 40;
const metres = (a, b) => Math.hypot((b[1] - a[1]) * 111_320, (b[0] - a[0]) * 111_320 * Math.cos((a[1] * Math.PI) / 180));
const [st, box, input] = process.argv.slice(2);
const want = JSON.parse(fs.readFileSync(input, 'utf8'));
const ways = await liveWays(st, box.split(',').map(Number), path.join(import.meta.dirname, '.build/continuity-cache'));
const grid = new Map(); // route|cell → vertices of ways carrying it
for (const w of ways) for (const r of w.routes) for (const p of w.coords) {
  const k = `${r}|${Math.floor(p[1] * 200)},${Math.floor(p[0] * 200)}`;
  (grid.get(k) ?? grid.set(k, []).get(k)).push({ p, id: String(w.id) });
}
const beside = [];
for (const c of want) {
  const mid = c.coords[Math.floor(c.coords.length / 2)];
  const [la, lo] = [Math.floor(mid[1] * 200), Math.floor(mid[0] * 200)];
  let near = false;
  for (let i = -1; i <= 1 && !near; i++) for (let j = -1; j <= 1 && !near; j++)
    near = (grid.get(`${c.route}|${la + i},${lo + j}`) ?? []).some((v) => v.id !== String(c.id) && metres(v.p, mid) <= BESIDE_M);
  if (near) beside.push(c.id);
}
console.log(JSON.stringify(beside));
