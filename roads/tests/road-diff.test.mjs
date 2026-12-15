import test from 'node:test';
import assert from 'node:assert/strict';
import zlib from 'node:zlib';
import { diffTile, markdown, roadDiff, summarize } from '../road-diff.mjs';

// Tile 156_-304 is 39.00-39.25 N, 76.00-75.75 W. Coordinates are [lat, lon, ...], as tile.mjs hands them over.
const KEY = '156_-304';
const way = (id, highway, ref, coords, name = '') => ({ id, ref, name, coords, tags: { highway } });
const line = (lat, from, to, n = 20) => Array.from({ length: n + 1 }, (_, i) => [lat, +(from + ((to - from) * i) / n).toFixed(5)]).flat();
const US13 = way('1', 'primary', 'US 13', line(39.1, -75.99, -75.8)); // 16 km
const STREET = way('3', 'residential', '', line(39.2, -75.95, -75.9), 'Main Street');
const RAMP = way('2', 'motorway_link', '', [39.1, -75.895, 39.102, -75.8925, 39.104, -75.89]); // off a node of US 13, to the next road
const CROSS = way('4', 'secondary', 'DE 1', [39.104, -75.89, 39.12, -75.89]);
const BASE = [US13, STREET, RAMP, CROSS];
const diff = (now, was = BASE) => diffTile(KEY, summarize(KEY, was), summarize(KEY, now));

test('nothing is lost when ways are split, merged, renumbered by id, redrawn a few metres over, or listed twice', () => {
  const half = US13.coords.length / 2; // 21 nodes: the cut is at the middle one
  const split = [way('91', 'primary', 'US 13', US13.coords.slice(0, half + 1)), way('92', 'primary', 'US-13', US13.coords.slice(half - 1))];
  assert.equal(split[0].coords.at(-1), split[1].coords[1]);
  assert.deepEqual(diff([...split, STREET, RAMP, CROSS]), []);
  assert.deepEqual(diff(BASE, [...split, STREET, RAMP, CROSS]), []);
  assert.deepEqual(diff([...BASE, US13, { ...US13, name: 'DuPont Highway' }]), []); // a border tile's copy, and the way's other name
  const twoNodes = { ...US13, coords: [39.1, -75.99, 39.1, -75.8] }; // one straight 16 km segment, then the same with a node added
  assert.deepEqual(diff([way('1', 'primary', 'US 13', [39.1, -75.99, 39.1, -75.87, 39.1, -75.8]), STREET, CROSS], [twoNodes, STREET, CROSS]), []);
  const moved = { ...STREET, coords: STREET.coords.map((x, i) => (i % 2 ? x : x + 0.0001)) };
  assert.deepEqual(diff([US13, moved, RAMP, CROSS]), []);
});

test('a ramp taken away, and a ramp whose end no longer touches a road', () => {
  const gone = diff([US13, STREET, CROSS]);
  assert.deepEqual(gone.map((f) => f.kind), ['ramp_lost']);
  assert.ok(Math.abs(gone[0].at[0] - 39.1) < 0.01 && Math.abs(gone[0].at[1] + 75.89) < 0.01, String(gone[0].at));
  const loose = { ...RAMP, coords: [...RAMP.coords.slice(0, 4), 39.1039, -75.8901] };
  assert.deepEqual(diff([US13, STREET, loose, CROSS]).map((f) => [f.kind, f.m]), [['ramp_unjoined', 1]]);
});

test('a lost number, a changed number, a lost road and a main road left with no number or name', () => {
  const rest = [STREET, RAMP, CROSS];
  assert.deepEqual(diff([{ ...US13, ref: '', name: 'DuPont Highway' }, ...rest]).map((f) => [f.kind, f.what]), [['number_lost', 'US 13']]);
  assert.deepEqual(diff([{ ...US13, ref: 'US 13 ALT' }, ...rest]).map((f) => [f.kind, f.what, f.now]), [['renumbered', 'US 13', 'US 13 ALT']]);
  assert.deepEqual(diff([{ ...US13, ref: '' }, ...rest]).map((f) => f.kind), ['number_lost', 'main_road_unnamed']);
  const lost = diff(rest);
  assert.deepEqual(lost.map((f) => [f.kind, f.what]), [['road_lost', 'US 13'], ['ramp_unjoined', 'ramp']]);
  assert.ok(Math.abs(lost[0].m - 16_400) < 200, String(lost[0].m));
  // A piece in the middle without its number is found and placed.
  const cut = [way('1', 'primary', 'US 13', US13.coords.slice(0, 16)), way('5', 'primary', '', US13.coords.slice(14, 20), 'DuPont Highway'), way('6', 'primary', 'US 13', US13.coords.slice(18))];
  const [hole] = diff([...cut, ...rest]);
  assert.equal(hole.kind, 'number_lost');
  assert.ok(Math.abs(hole.at[1] - (-75.99 + 0.0095 * 8)) < 0.015, String(hole.at));
});

test('a street and a tile\'s service ways', () => {
  assert.deepEqual(diff([US13, RAMP, CROSS]).map((f) => f.kind), ['street_lost']);
  const drive = way('8', 'service', '', line(39.15, -75.95, -75.85));
  assert.deepEqual(diff(BASE, [...BASE, drive]).map((f) => f.kind), ['service_lost']);
});

test('the whole run: the first build only writes its summary, the next is compared with it, per state, a tile it no longer has included', () => {
  const states = new Map([[KEY, 'delaware']]);
  const first = roadDiff(null, states);
  first.tile(KEY, BASE);
  first.tile('156_-303', [way('7', 'trunk', 'US 9', line(39.1, -75.74, -75.5))]);
  const a = first.finish('A');
  assert.equal(a.report, null);
  const same = roadDiff(a.summary, states);
  same.tile(KEY, BASE);
  same.tile('156_-303', [way('7', 'trunk', 'US 9', line(39.1, -75.74, -75.5))]);
  const b = same.finish('B');
  assert.deepEqual([b.report.worst, b.report.warn, zlib.gunzipSync(b.summary).toString().split('\n')[1] === zlib.gunzipSync(a.summary).toString().split('\n')[1]], [{}, [], true]);
  const next = roadDiff(a.summary, states);
  next.tile(KEY, BASE.slice(1));
  const { report } = next.finish('C');
  assert.deepEqual([report.against, report.states.delaware.found.road_lost, report.worst.road_lost.map((f) => f.what).sort()], ['A', 1, ['US 13', 'US 9']]);
  assert.equal(report.warn.length, 1); // '?' lost its only road, 20.7 km; delaware 16 km, under the 20 km
  assert.match(markdown(report), /US 9 \| 2\d\.\d km/);
  assert.throws(() => roadDiff(zlib.gzipSync('{"schema":9}\n')), /not a road summary/);
});
