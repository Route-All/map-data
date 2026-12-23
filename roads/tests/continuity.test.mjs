import test from 'node:test';
import assert from 'node:assert/strict';
import { findGaps, dotShare, confirmed, routeOf, routesOf, dirOf } from '../continuity.mjs';

// m(x, y): [lon, lat] for metres east and north of a point near Nacogdoches, TX.
const m = (x, y) => [-94.68 + x / (111_320 * Math.cos((31.58 * Math.PI) / 180)), 31.58 + y / 111_320];
const way = (id, hw, routes, pts, dir = 1) => ({ id, hw, dir, routes: new Set(routes), coords: pts.map(([x, y]) => m(x, y)) });

test('continuity: route numbers from refs and relations; other states are not the route, Business is its own route', () => {
  assert.equal(routeOf('IH 0069', 'TX'), 'I 69');
  assert.equal(routeOf('SH 21', 'TX'), 'TX 21');
  assert.equal(routeOf('FM 1960', 'TX'), 'FM 1960');
  assert.equal(routeOf('FM 1960', 'LA'), null);
  assert.equal(routeOf('LA 1', 'TX'), null);
  assert.equal(routeOf('M-22', 'MI'), 'MI 22');
  assert.equal(routeOf('K 10', 'TX'), null);
  assert.deepEqual([...routesOf(['US 59;TX 21'], 'US:US|59|||north;US:US|59|Business||', 'TX')].sort(), ['TX 21', 'US 59', 'US 59B']); // Business is its own lettered route
  assert.equal(dirOf({ highway: 'motorway' }), 1);
  assert.equal(dirOf({ highway: 'trunk', oneway: '-1' }), -1);
  assert.equal(dirOf({ highway: 'trunk' }), 0);
});

// A TX trip (2026-12-02): US 59 north leaves its numbered ways onto a ramp-and-trunk detour with no number and comes
// back 700 m on. The southbound side stays numbered the whole way.
const detour = () => [
  way('nb1', 'trunk', ['US 59'], [[0, 0], [0, 500]]),
  way('nb-ramp', 'trunk_link', ['US 59'], [[0, 500], [-50, 550]]), // the relation's last piece before the hole
  way('d1', 'trunk_link', [], [[-50, 550], [-150, 650]]),
  way('d2', 'trunk', [], [[-150, 650], [-150, 1100]]),
  way('d3', 'trunk_link', [], [[-150, 1100], [0, 1200]]),
  way('nb2', 'trunk', ['US 59'], [[0, 1200], [0, 2000]]),
  way('sb', 'trunk', ['US 59'], [[40, 2000], [40, 0]]),
  // A side ramp off the southbound side that also carries US 59 and ends on a local road: a branch, never a hole.
  way('sb-exit', 'trunk_link', ['US 59'], [[40, 1500], [300, 1400]]),
  way('local', 'secondary', [], [[300, 1400], [300, 900], [40, 600]], 0),
];

test('continuity: a one-way stretch with no number between two numbered pieces is a gap, listing the ways to fill', () => {
  const gaps = findGaps(detour());
  assert.equal(gaps.length, 1);
  const [g] = gaps;
  assert.equal(g.route, 'US 59');
  assert.deepEqual(g.ways.map((w) => w.id), ['d1', 'd2', 'd3']);
  assert.ok(g.unnumberedM > 600 && g.unnumberedM < 800, `unnumbered ${g.unnumberedM} m`);
});

test('continuity: numbered all the way (or bridged by under 100 m of junction) is no gap', () => {
  const ways = detour();
  for (const w of ways) if (/^d\d/.test(w.id)) w.routes.add('US 59');
  assert.deepEqual(findGaps(ways), []);
});

test('continuity: the DOT line along the gap confirms it; a gap on a lesser road (a freeway frontage) does not', () => {
  const gaps = findGaps(detour());
  const line = { printed: 'US-59', pts: [[0, 0], [-50, 550], [-150, 650], [-150, 1100], [0, 1200], [0, 2000]].map(([x, y]) => m(x, y).reverse()) };
  dotShare(gaps, [line], 'TX');
  assert.ok(gaps[0].dot >= 0.8, `dot ${gaps[0].dot}`);
  assert.ok(confirmed(gaps[0]));
  dotShare(gaps, [{ ...line, printed: 'US-69' }], 'TX');
  assert.equal(gaps[0].dot, 0);
  assert.ok(!confirmed({ ...gaps[0], dot: 1, hw: 'motorway', ways: [{ hw: 'secondary' }, { hw: 'secondary' }] }));
});

// Fable review of #62: an ingest span (the way's number on part of it, same way id) must neither hide a mid-way hole nor
// make the hole's ends look like the route goes on.
test('continuity: a way numbered by spans at both ends but not in the middle has a gap in the middle', () => {
  const full = (y0, y1, routes) => way('w', 'trunk', routes, [[0, y0], [0, 700], [0, 1200], [0, y1]].filter(([, y]) => y >= y0 && y <= y1), 0);
  const gaps = findGaps([full(0, 2000, []), full(0, 700, ['US 59']), full(1200, 2000, ['US 59'])]);
  assert.ok(gaps.some((g) => g.route === 'US 59' && g.unnumberedM === 500), JSON.stringify(gaps.map((g) => [g.route, g.unnumberedM])));
});

// ChatGPT review of the audit (2026-12-02): a route variant written as a word is the lettered route, so "US 95 ALT" beside "US 95A"
// is one route, not a hole.
test('continuity: worded variants read as the lettered route; relation modifiers too', () => {
  assert.equal(routeOf('US 95 ALT', 'NV'), 'US 95A');
  assert.equal(routeOf('US 20 Business', 'IL'), 'US 20B');
  assert.equal(routeOf('PA 54 Alternate', 'PA'), 'PA 54A');
  assert.equal(routeOf('US 58 BYP', 'VA'), 'US 58Y');
  assert.equal(routeOf('US 1 TRK', 'NC'), 'US 1T');
  assert.equal(routeOf('Loop 224', 'TX'), 'Loop 224');
  assert.deepEqual([...routesOf([], 'US:US|20|Business||', 'IL')], ['US 20B']);
  assert.deepEqual([...routesOf([], 'US:US|20|Scenic||', 'IL')], []);
});

test('continuity: Texas farm, ranch, loop, spur and park roads, as OSM and TxDOT write them, are one route each', () => {
  for (const [ref, want] of [['FM-1472', 'FM 1472'], ['RM 2222', 'RM 2222'], ['RR 12', 'RM 12'], ['SL 1', 'Loop 1'], ['Loop 1', 'Loop 1'],
    ['SS 69', 'Spur 69'], ['Spur 69', 'Spur 69'], ['PR 1C', 'PR 1C'], ['FM 1825 Spur', 'FM 1825S']]) assert.equal(routeOf(ref, 'TX'), want, ref);
  assert.equal(routeOf('Loop 1 Toll', 'TX'), null);
  assert.equal(routeOf('BI 35J', 'TX'), null);
  assert.deepEqual([...routesOf([], 'US:TX:FM|1472|||;US:TX:Loop|1|||;US:TX:Park|4|||', 'TX')].sort(), ['FM 1472', 'Loop 1', 'PR 4']);
  assert.deepEqual([...routesOf([], 'US:TX:FM|1472|||', 'OK')], []);
});
