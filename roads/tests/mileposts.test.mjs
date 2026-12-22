import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import zlib from 'node:zlib';
import { execFileSync } from 'node:child_process';

const DIR = path.join(import.meta.dirname, '..');
// Real features of the DOTs' layers, as their query answers them (outSR 4326), unchanged: SD DOT Mileage Reference Markers (US-85 by Belle
// Fourche, US-212 at the Minnesota line, US-14A), MnDOT Reference Posts (MN-65 posts 97-98 both directions, I-35E post 100), KYTC State Road
// Milepoints (KY-90 post 3 in counties 85 and 27), ODOT State Mileposts (a multipoint), MDOT Mile Markers (M-59).
const SAMPLE = path.join(import.meta.dirname, 'mileposts-sample.json');
const py = (code) => JSON.parse(execFileSync('python3', ['-c', `import sys, json; sys.path.insert(0, ${JSON.stringify(DIR)}); import mileposts as M
S = json.load(open(${JSON.stringify(SAMPLE)}))\n${code}`], { encoding: 'utf8', env: { ...process.env, PYTHONDONTWRITEBYTECODE: '1' } }));
const rows = py(`print(json.dumps({st: M.rows(st, f) for st, f in S.items()}))`);

test('mileposts: each DOT layer read as our refs, the posted value, county and direction', () => {
  // an SD trip ends "US-85 AT MP BUTTE 53.29": the markers 53.24 and 53.69 either side, on both carriageways and the undivided centre line.
  assert.deepEqual(rows.SD.filter((r) => r[2] === 'US 85').map((r) => [r[2], r[3], r[4], r[5]]).sort((a, b) => a[1] - b[1] || String(a[3]).localeCompare(String(b[3]))),
    [['US 85', 53.24, 'BUTTE', 'N'], ['US 85', 53.24, 'BUTTE', 'S'], ['US 85', 53.69, 'BUTTE', 'N'], ['US 85', 53.69, 'BUTTE', null], ['US 85', 53.69, 'BUTTE', 'S']]);
  // an SD trip ends "US-212 AT MP DEUEL 412.45": SD DOT's own marker 412.45, at the line; highway "014A" is US-14A.
  assert.deepEqual(rows.SD.find((r) => r[2] === 'US 212'), [44.936051, -96.451921, 'US 212', 412.45, 'DEUEL', null, 'dot']);
  assert.deepEqual(rows.SD.find((r) => r[2] === 'US 14A').slice(2, 5), ['US 14A', 41.95, 'LAWRENCE']);
  // an MN trip ends "MN-65 AT MP 97.28": MnDOT's posts 97 and 98, one per direction (I increasing, D decreasing); I-35E keeps its letter.
  assert.deepEqual(rows.MN.filter((r) => r[2] === 'MN 65').map((r) => [r[3], r[5]]).sort(), [[97, 'D'], [97, 'I'], [98, 'D'], [98, 'I']]);
  assert.deepEqual([...new Set(rows.MN.filter((r) => r[3] === 100).map((r) => r[2]))], ['I 35E']);
  // Kentucky's milepoints restart in each county: the county number is kept with the marker.
  assert.deepEqual(rows.KY.map((r) => [r[2], r[3], r[4]]).sort(), [['KY 90', 3, '027'], ['KY 90', 3, '085']]);
  assert.deepEqual(rows.OH, [[40.178836, -83.248004, 'US 33', 100, 'UNI', null, 'dot']]); // the first point of Ohio's multipoint
  assert.deepEqual(rows.MI.map((r) => r[2]), ['MI 59', 'MI 59']);
});

test('mileposts: route names and OSM milestone values', () => {
  assert.deepEqual(py(`print(json.dumps([M.named(x, 'NV') for x in ['I-84', 'US-93', 'SR443', 'IS 255 N', 'I190 NB', 'SH-55', 'IR80', 'Denali Highway', None]]))`),
    ['I 84', 'US 93', 'NV 443', 'I 255', 'I 190', 'NV 55', 'I 80', null, null]);
  assert.deepEqual(py(`print(json.dumps([M.ref('US', '014A', 'SD'), M.ref('I ', '029 ', 'SD'), M.ref('SD', '1804', 'SD'), M.ref('US', '', 'SD')]))`), ['US 14A', 'I 29', 'SD 1804', null]);
  // Real SD milestones (OSM nodes 9622940798, 12036658249): "72 mi" and "77"; a km marker and a node with no value are no milepost.
  assert.deepEqual(py(`print(json.dumps([M.milestone_value(t) for t in [{'distance': '72 mi'}, {'distance': '77'}, {'distance': '12 km'}, {}, {'pk': '3.5'}]]))`), [72, 77, null, null, 3.5]);
});

test('mileposts: OSM milestones from build.sh, the DOT rows, one row per marker, byte-identical files', () => {
  const work = fs.mkdtempSync(path.join(os.tmpdir(), 'mileposts-'));
  fs.mkdirSync(path.join(work, 'milestones'));
  // osmium export geojsonseq of SD's highway=milestone nodes, as build.sh writes it (two real nodes; one with no value is dropped).
  fs.writeFileSync(path.join(work, 'milestones', 'south-dakota.geojsonseq'),
    '{"type":"Feature","geometry":{"type":"Point","coordinates":[-103.545714,43.8420781]},"properties":{"@id":9622940798,"distance":"72 mi","highway":"milestone"}}\n'
    + '{"type":"Feature","geometry":{"type":"Point","coordinates":[-103.6546395,44.1075684]},"properties":{"@id":12036594608,"highway":"milestone"}}\n');
  const got = py(`M.stamp = lambda u, w: ({'url': u, 'edited': 1, 'count': len(S['SD'])}, {})
M.fetch = lambda u, w, info: S['SD']
files, stamps, notes = M.build(${JSON.stringify(work)}, ['SD', 'NY'], None)
again, _, _ = M.build(${JSON.stringify(work)}, ['SD'], None)
d = json.loads(__import__('gzip').decompress(files['SD']))
print(json.dumps({'states': sorted(files), 'same': files['SD'] == again['SD'], 'fields': d['fields'], 'sources': d['sources'], 'n': len(d['mileposts']),
  'osm': [r for r in d['mileposts'] if r[6] == 'osm'], 'stamps': stamps}))`);
  fs.rmSync(work, { recursive: true });
  assert.deepEqual(got.states, ['SD']); // New York: no DOT source wired, no milestones: no file
  assert.equal(got.same, true);
  assert.deepEqual(got.fields, ['lat', 'lng', 'route', 'mp', 'county', 'dir', 'src']);
  assert.match(got.sources[0], /^South Dakota DOT Mileage Reference Markers; open data/);
  assert.match(got.sources[1], /OpenStreetMap.*ODbL/);
  assert.equal(got.n, 7 - 2 + 1); // 53.69's three rows at one point are one marker; plus one milestone
  assert.deepEqual(got.osm, [[43.842078, -103.545714, null, 72, null, null, 'osm']]);
});

test('mileposts: the daily skip and a failing layer', () => {
  const got = py(`import gzip, hashlib
live = {'path': 'mileposts/v1/X', 'states': {}, 'sources': {'SD': [{'url': 'u', 'edited': 5, 'count': 7}]}}
out = [M.same_layers([{'url': 'u', 'edited': 5, 'count': 7}], live['sources']['SD']),
       M.same_layers([{'url': 'u', 'edited': None, 'count': 7}], [{'url': 'u', 'edited': None, 'count': 7}]),  # a count alone proves nothing
       M.same_layers([{'url': 'u', 'edited': 6, 'count': 7}], live['sources']['SD'])]
f = {'SD': M.body('SD', [[1.0, 2.0, 'US 85', 53.29, 'BUTTE', None, 'dot']], ['x'])}
live['states'] = {'SD': {'sha256': hashlib.sha256(f['SD']).hexdigest(), 'count': 1}}
out += [M.unchanged(f, live), M.unchanged({**f, 'MN': f['SD']}, live), M.unchanged(f, None)]
# An unchanged layer is not downloaded: its live rows are kept.
M.stamp = lambda u, w: ({'url': u, 'edited': 5, 'count': 7}, {})
M.fetch = lambda *a: (_ for _ in ()).throw(AssertionError('fetched'))
M.SOURCES['SD']['layers'] = ['u']
M.live_rows = lambda live, st: [[1.0, 2.0, 'US 85', 53.29, 'BUTTE', None, 'dot']]
files, stamps, notes = M.build('/nonexistent', ['SD'], live)
out += [files['SD'] == f['SD'] or json.loads(gzip.decompress(files['SD']))['mileposts'], notes]
# A layer that fails keeps the live rows; with no live build its state has none, and the run goes on.
M.stamp = lambda u, w: (_ for _ in ()).throw(RuntimeError('503'))
files, stamps, notes = M.build('/nonexistent', ['SD'], live)
out += [len(json.loads(gzip.decompress(files['SD']))['mileposts']), notes]
files, stamps, notes = M.build('/nonexistent', ['SD'], None)
out += [sorted(files), notes]
print(json.dumps(out))`);
  assert.deepEqual(got.slice(0, 6), [true, false, false, true, false, false]);
  assert.deepEqual(got[7], ['SD: unchanged, live rows kept']);
  assert.deepEqual(got.slice(8), [1, ['SD: 503; live rows kept'], [], ['SD: 503; no DOT markers this run']]);
});

test('mileposts: every published source names its licence, or says it has only a disclaimer; unverified ones are not built', () => {
  const lic = py(`print(json.dumps({st: s['licence'] for st, s in M.SOURCES.items()}))`);
  assert.deepEqual(Object.keys(lic).sort(), ['AK', 'AZ', 'CA', 'CO', 'DE', 'FL', 'GA', 'HI', 'IA', 'ID', 'IL', 'IN', 'KS', 'KY', 'LA', 'MA', 'MD', 'ME',
    'MI', 'MN', 'MO', 'MT', 'NC', 'ND', 'NE', 'NH', 'NJ', 'NM', 'NV', 'OH', 'OK', 'OR', 'PA', 'SC', 'SD', 'TN', 'TX', 'UT', 'VA', 'VT', 'WA', 'WI', 'WV',
    'WY']);
  // Colorado's layer is share-alike: its file says the markers are shared under the same licence.
  assert.match(lic.CO, /CC BY-SA 4\.0.*shared under the same licence/);
  assert.deepEqual(Object.keys(lic).filter((st) => lic[st] === 'unverified'), []);
  // TxDOT's terms forbid commercial use and passing the data on without its consent, and the Turnpike's ask users to indemnify it: both files
  // quote those terms and say they are published on the owner's decision.
  assert.match(lic.TX, /may not be used for commercial purposes.*Published on the owner's decision of 2026-12-22, without that consent/);
  assert.match(lic.PA, /informational and planning purposes only.*shall indemnify.*Published on the owner's decision of 2026-12-22/);
  for (const [st, l] of Object.entries(lic)) assert.match(l, /public domain|CC0|CC BY|open data|public information|no restrictions|Distribution Liability|only a disclaimer; published on the owner's decision of 2026-12-18|no terms at all, on a public open service; published on the owner's decision of 2026-12-21|Published on the owner's decision of 2026-12-22/, st);
  // An unverified layer is never fetched, and its state gets no DOT file.
  const got = py(`M.stamp = lambda *a: (_ for _ in ()).throw(AssertionError('fetched'))
M.SOURCES['NC']['licence'] = M.UNVERIFIED
files, stamps, notes = M.build('/nonexistent', ['NC'], None)
print(json.dumps([sorted(files), notes]))`);
  assert.deepEqual(got, [[], ['NC: licence unverified, not published']]);
});

test('mileposts: route variants keep their own ref, never the mainline (review: SD, MN, ID spurs, IA foreign posts, NC, ND, NV, OSM CR)', () => {
  const got = py(`S_ = M.SOURCES
print(json.dumps([
  S_['SD']['row']({'highway': '016 ', 'suffix_hwy_type': 'B', 'highway_category': 'US', 'mrm': '040.54', 'county': 'PENNINGTON', 'direction': ''})[0],
  S_['SD']['row']({'highway': '090', 'suffix_hwy_type': 'L', 'highway_category': 'I', 'mrm': '010.00', 'county': 'LAWRENCE', 'direction': ''})[0],
  S_['SD']['row']({'highway': '014A', 'suffix_hwy_type': '', 'highway_category': 'US', 'mrm': '041.95', 'county': 'LAWRENCE', 'direction': ''})[0],
  S_['MN']['row']({'ROUTE_ID': '5200000000000010-D', 'REFERENCE_POST': '001'}),           # not a trunk highway: no "MN 10"
  S_['MN']['row']({'ROUTE_ID': '0200000000000002BD', 'REFERENCE_POST': '012'})[0],        # US 2 business
  S_['ID']['row']({'RouteName': 'I-15', 'MilePostSigns': '93', 'TravelDirection': '', 'MilePostType': 'Mile Marker', 'LoopSpur': 'Blackfoot', 'RouteType': 'Business Loop'}),
  S_['ID']['row']({'RouteName': 'I-84', 'MilePostSigns': '50', 'TravelDirection': '', 'MilePostType': 'Equation', 'LoopSpur': 'None', 'RouteType': 'Main Route'}),
  S_['ID']['row']({'RouteName': 'I-84', 'MilePostSigns': '50', 'TravelDirection': 'I', 'MilePostType': 'Mile Marker/Equation', 'LoopSpur': 'None', 'RouteType': 'Main Route'})[0],
  S_['ID']['row']({'RouteName': 'US-93', 'MilePostSigns': '0', 'TravelDirection': '', 'MilePostType': 'Mile Marker', 'LoopSpur': 'None', 'RouteType': 'Spur'}),
  S_['IA']['row']({'OFFICIAL_ROUTE_PREFIX': 'I', 'OFFICIAL_ROUTE_NUMBER': 29, 'OFFICIAL_ROUTE_DIRECTION': 'S', 'REFERENCE_POST_VALUE': '12', 'REFERENCE_POST_NAME': '680E-12'}),
  S_['IA']['row']({'OFFICIAL_ROUTE_PREFIX': 'I', 'OFFICIAL_ROUTE_NUMBER': 29, 'OFFICIAL_ROUTE_DIRECTION': 'S', 'REFERENCE_POST_VALUE': '12', 'REFERENCE_POST_NAME': '29S-12'})[0],
  S_['NC']['row']({'RouteName': 'US-70 Bypass', 'SignMP': '5', 'County': 'Johnston', 'RouteDirection': 'E'})[0],
  S_['ND']['row']({'RTE_SIN': 'S', 'HWY': 200, 'RTE_SUFFIX': 'A', 'REF_PT_NUM': 955.0, 'DIRECTION': 'E'})[0],
  M.nv_route('IR580N'), M.nv_route('US095AN'), M.nv_route('SR028'),
  M.named('CR 12', 'SD'), M.named('AU-9005', 'KY'), M.named('M-59', 'MI'), M.named('M-59', 'NC'), M.num('nan'), M.num('inf'),
]))`);
  assert.deepEqual(got, ['US 16B', 'I 90L', 'US 14A', null, 'US 2B', null, null, 'I 84', null, null, 'I 29', 'US 70 Bypass', 'ND 200A',
    ['I 580', 'N'], ['US 95A', 'N'], ['NV 28', null], null, null, 'MI 59', null, null, null]);
});

test('mileposts: KY and NV posts restart per county: a row with no county is dropped and the file says so', () => {
  const got = py(`feats = [{'attributes': {'RTNAME': 'I-75', 'MILEPOINT': 1, 'CO_NUMBER': c}, 'geometry': {'x': -84.5 + i / 10, 'y': 38.0}}
         for i, c in enumerate([8, 34, 118, None])]
r = M.rows('KY', feats)
ky = json.loads(__import__('gzip').decompress(M.body('KY', r, ['x'])))
sd = json.loads(__import__('gzip').decompress(M.body('SD', [[1.0, 2.0, 'US 85', 1, None, None, 'dot']], ['x'])))
print(json.dumps([[x[4] for x in r], ky.get('county_restarts'), len(ky['mileposts']), 'county_restarts' in sd]))`);
  assert.deepEqual(got, [['008', '034', '118'], true, 3, false]);
});

test('mileposts: a short fetch is refused, the parser version is in the stamp, a shrunken state keeps its live file, an unreadable live build stops the run', () => {
  const got = py(`import gzip, urllib.error
out = []
# A layer that returns fewer rows than its service counts is a failed layer: never pinned by an unchanged edit date.
M.stamp = lambda u, w: ({'url': u, 'edited': 5, 'count': len(S['SD']) + 1, 'parser': M.PARSER}, {})
M.fetch = lambda u, w, info: S['SD']
files, stamps, notes = M.build('/nonexistent', ['SD'], None)
out += [sorted(files), notes[0].split(': ', 1)[1]]
# A parser change re-reads a layer whose edit date did not move.
out += [M.same_layers([{'url': 'u', 'edited': 5, 'count': 7, 'parser': M.PARSER}], [{'url': 'u', 'edited': 5, 'count': 7, 'parser': M.PARSER - 1}])]
# Shrink guard: live SD holds 100 markers; this run's layer fails and no live rows come back, so the live file is kept as it is.
live = {'path': 'mileposts/v1/X', 'states': {'SD': {'sha256': 'x', 'count': 100}}, 'sources': {'SD': [{'url': 'u', 'edited': 5, 'count': 7, 'parser': M.PARSER}]}}
M.stamp = lambda u, w: (_ for _ in ()).throw(RuntimeError('503'))
M.live_rows = lambda live, st: None
M.live_gz = lambda live, st: b'LIVE FILE'
files, stamps, notes = M.build('/nonexistent', ['SD'], live)
out += [files['SD'].decode(), stamps['SD'] == live['sources']['SD'], notes]
# 404: no live build yet (None); any other failure raises, so main writes nothing.
def http(code):
    def g(url, timeout=60): raise urllib.error.HTTPError(url, code, 'x', {}, None)
    return g
M.get = http(404); out += [M.live_build()]
M.get = http(500)
try: M.live_build(); out += ['no raise']
except urllib.error.HTTPError as e: out += [e.code]
print(json.dumps(out))`);
  assert.deepEqual(got.slice(0, 2), [[], `https://sdgis.sd.gov/dot/rest/services/TIM/DOT_MileageReferenceMarkers/FeatureServer/0: fetched 7 of the 8 rows it counts; no DOT markers this run`]);
  assert.equal(got[2], false);
  assert.deepEqual(got.slice(3), ['LIVE FILE', true, ['SD: 503; no DOT markers this run', 'SD: 0 markers against 100 live; live file kept'], null, 500]);
});

test('ARNOLD: an AR route id names the state highway and its county by ArDOT\'s alphabetical number (Sebastian 65; St. Francis after Sharp); I and US numbers name none', () => {
  const r = py(`print(json.dumps([M.arnold_route('AR', x, None) for x in ['65x255x3xA', '60x10x1xA', '68x1x2xA', '73x5x1xA', '65x40x1xA', '65xN30THSTx10xA']]))`);
  assert.deepEqual(r, [['AR 255', 'SEBASTIAN'], ['AR 10', 'PULASKI'], ['AR 1', 'ST FRANCIS'], ['AR 5', 'WHITE'], null, null]);
  assert.equal(py(`print(json.dumps(len(M.AR_COUNTIES)))`), 75);
});

test('ARNOLD: an MD route id is named from MDOT\'s centerline; one it does not name gives none', () => {
  const r = py(`print(json.dumps([M.arnold_route('MD', x, {'13000CO00112--1-----': ('WHISKEY BOTTOM RD', 'HOWARD')}) for x in ['13000CO00112--1-----', '13000CO00999--1-----']]))`);
  assert.deepEqual(r, [['WHISKEY BOTTOM RD', 'HOWARD'], null]);
});

test('mileposts: HI, NM, UT and WA rows from the layers\' own sample features (2026-12-18)', () => {
  const got = py(`S_ = M.SOURCES
print(json.dumps([
  S_['HI']['row']({'objectid': 1, 'island': 'Oahu', 'route': '83', 'mp': 1.96613, 'direction': '+MP', 'location': 'Right', 'legend': '2'}),
  S_['HI']['row']({'route': 'H-1', 'legend': '14', 'direction': '+MP'})[0],
  S_['HI']['row']({'route': '36A', 'legend': '3', 'direction': '-MP'})[0],
  S_['HI']['row']({'route': 'HI14P', 'legend': '1'})[0], S_['HI']['row']({'route': '120856', 'legend': '1'})[0],
  S_['NM']['row']({'OBJECTID': 1, 'RouteID': 'BL11P', 'Measure': 0.2112925, 'Milepost': '0'}),
  S_['NM']['row']({'RouteID': 'US550P', 'Milepost': '12'})[0], S_['NM']['row']({'RouteID': 'I25P', 'Milepost': '200'})[0],
  S_['NM']['row']({'RouteID': 'NM14P', 'Milepost': '3'})[0], S_['NM']['row']({'RouteID': 'FR1029P', 'Milepost': '1'})[0],
  S_['UT']['row']({'OBJECTID': 1, 'ROUTE_ID': '0198PM', 'LEGEND_NUM': 15, 'MEASURE': 15.04948043, 'MUTCD': 'D10-2'}),
  S_['UT']['row']({'ROUTE_ID': '0015PM', 'LEGEND_NUM': 300})[0:4:3], S_['UT']['row']({'ROUTE_ID': '089APM', 'LEGEND_NUM': 2})[0],
  S_['UT']['row']({'ROUTE_ID': '0089NM', 'LEGEND_NUM': 2})[0:4:3],
  S_['WA']['row']({'OBJECTID': 1, 'RouteID': '002', 'ARM': 50.08, 'SRMP': 50.0, 'Direction': 'i', 'StateRouteNumber': '002', 'RelRouteType': '', 'AheadBackInd': 'A'}),
  S_['WA']['row']({'StateRouteNumber': '005', 'RelRouteType': '', 'SRMP': 100.0, 'Direction': 'i'})[0],
  S_['WA']['row']({'StateRouteNumber': '020', 'RelRouteType': None, 'SRMP': 10.0, 'Direction': 'i'})[0],
  S_['WA']['row']({'StateRouteNumber': '097', 'RelRouteType': 'AR', 'SRMP': 1.0, 'Direction': 'i'})[0],
  [st for st in ('HI', 'NM', 'UT', 'WA') if not M.hpms_wanted(st)],
]))`);
  assert.deepEqual(got, [['HI 83', 2, null, '+MP'], 'I H1', 'HI 36A', null, null,
    [null, 0, null, null], 'US 550', 'I 25', 'NM 14', null,
    ['UT 198', 15, null, 'P'], ['I 15', 'P'], 'US 89A', ['US 89', 'N'],
    ['US 2', 50, null, 'I'], 'I 5', 'WA 20', null, []]);
});

test('mileposts: the disclaimer-only and joined layers read as our refs (field shapes from each layer\'s own fields, 2026-12-18)', () => {
  const got = py(`S_ = M.SOURCES
mt = {'C000001A': [(0, 10, ['US 2', 'MT 16']), (10, 20, ['US 2'])]}
feats = [{'attributes': {'ROUTE_ID': 'C000001A', 'MEASURE': 5.01, 'REFERENCE_MARKER': 5}, 'geometry': {'x': -110, 'y': 46}},
         {'attributes': {'ROUTE_ID': 'C000009', 'MEASURE': 1, 'REFERENCE_MARKER': 1}, 'geometry': {'x': -110, 'y': 46}}]
print(json.dumps([
  S_['AZ']['row']({'SHSRoute': 'I 008', 'MPNumber': 12}), S_['AZ']['row']({'SHSRoute': 'UA089', 'MPNumber': 5})[0],
  S_['AZ']['row']({'SHSRoute': 'IB010', 'MPNumber': 5})[0], S_['AZ']['row']({'SHSRoute': 'SS087', 'MPNumber': 1}),
  S_['CA']['row']({'Route': 5, 'RteSuffix': '', 'County': 'LA', 'PMPrefix': 'R', 'PM': 12.0}), S_['CA']['row']({'Route': 101, 'County': 'SF', 'PMPrefix': '', 'PM': 3})[0],
  S_['CA']['row']({'Route': 1, 'County': 'MEN', 'PMPrefix': '', 'PM': 3})[0], S_['CA']['row']({'Route': 1, 'County': 'MEN', 'PMPrefix': 'C', 'PM': 3}),
  S_['GA']['row']({'MP_ID': 'SR_1_215_8', 'REFPOSTNUM': 8, 'COUNTY': '215 - Muscogee'}), S_['GA']['row']({'MP_ID': 'I_75_104', 'REFPOSTNUM': 104, 'COUNTY': 'Bibb'})[0],
  S_['IL']['row']({'ROUTE_NUMB': '041_10057_000000', 'SIGN_LEGEN': '57', 'DIRECTION': 'N'}), S_['IL']['row']({'ROUTE_NUMB': '041_20045_000000', 'SIGN_LEGEN': '3'}),
  S_['MD']['row']({'ID_PREFIX': 'IS', 'ID_RTE_NO': 70, 'MP_SUFFIX': '', 'MP_INT_RTE_NAME': 'MILE MARKER 16.0', 'COUNTY_NAME': 'Frederick'}),
  S_['ME']['row']({'ROUTE': '0095X', 'RT_SYSTEM': 'Interstate', 'MILEPOST': 100, 'BOUND': 'NB', 'COUNTY_NAME': 'Penobscot'}),
  S_['TN']['row']({'NBR_RTE': 'I-40', 'MILEPOST': 355}), S_['TN']['row']({'NBR_RTE': 'SR840', 'MILEPOST': 1})[0],
  S_['VA']['row']({'HTRIS_DEF': '    IS00064E', 'NUM_SG_VAL': 10, 'DIR': 'E'}), S_['VA']['row']({'HTRIS_DEF': 'US00013', 'NUM_SG_VAL': 2})[0],
  S_['WV']['row']({'SYS': 'IS', 'ROUTE': '077', 'TEXT_': '77 N 10 0', 'MUTCDNAME': 'D10-5 XX.X', 'CO_DESC': 'Kanawha', 'DIRECTION': 'N'}),
  S_['WV']['row']({'SYS': 'US', 'ROUTE': '019', 'TEXT_': '69', 'MUTCDNAME': 'D10-1', 'CO_DESC': 'X'})[0:2],
  S_['OR']['row']({'MP_DESC': 'MILEPOST 133.00'})[1], [M.named(r, 'OR') for r in 'I-84 US-30 OR-201'.split()],
  [r[2:4] for r in M.rows('MT', feats, mt)], M.signed_refs(mt, 'C000001A', 15), M.named('BR I-15', 'MT'),
]))`);
  assert.deepEqual(got, [['I 8', 12, null, null], 'US 89A', 'I 10 Business', [null, 1, null, null],
    ['I 5', 12, 'LA', null], 'US 101', 'CA 1', null,
    ['GA 1', 8, 'MUSCOGEE', null], 'I 75',
    ['I 57', 57, null, 'N'], null,
    ['I 70', 16, 'FREDERICK', null], ['I 95', 100, 'PENOBSCOT', 'NB'],
    ['I 40', 355, null, null], ['I 840', 'TN 840'], ['I 64', 10, null, 'E'], 'US 13',
    ['I 77', 10, 'KANAWHA', 'N'], ['US 19', 69],
    133, ['I 84', 'US 30', 'OR 201'],
    [['US 2', 5], ['MT 16', 5]], ['US 2'], null]);
});

test('mileposts: AK, CO, FL, KS, LA, NE, NH, NJ, WI, WY and the DE / IL legends, from the layers\' own sample features (2026-12-20)', () => {
  const got = py(`S_ = M.SOURCES
fl = {'12075000': [(0, 34, ['I 75']), (0, 34, ['FL 93'])]}
at = {'geometry': {'x': -82, 'y': 26}}
print(json.dumps([
  S_['AK']['row']({'Route_Name_Unique': 'Seward Highway (Seward Highway)', 'Milepost_Number': 30})[:2], S_['AK']['row']({'Route_Name_Unique': 'Seward Highway (Seward Highway)', 'Milepost_Number': 90})[0],
  S_['AK']['row']({'Route_Name_Unique': 'Egan Drive/Glacier Highway (Juneau)', 'Milepost_Number': 5})[0],
  [r[2:4] for r in M.rows('AK', [{'attributes': {'Route_Name_Unique': 'Parks Highway (Parks Highway)', 'Milepost_Number': 100}, **at}])],
  S_['CO']['row']({'ROUTE': '025A', 'REFPT': 14.0}), S_['CO']['row']({'ROUTE': '287C', 'REFPT': 304.0})[0], S_['CO']['row']({'ROUTE': '025B', 'REFPT': 1.0})[0],
  [r[2:5] for r in M.rows('FL', [{'attributes': {'ROADWAY': '12075000', 'BEGIN_POST': 32.57, 'MILEPOINT': '147.0', 'COUNTY': 'Lee'}, **at}], fl)],
  S_['KS']['row']({'RouteID': '0642000560000000', 'ReferencePost': 348.0, 'ReferenceDirection': '7'}), M.ks_route('0011000350100000'), M.ks_route('001200050A000000'),
  S_['LA']['row']({'RouteID': '999_I-12_1_1_010', 'POINT_M': 11.99999996}), S_['LA']['row']({'RouteID': '999_I-12_2_2_010', 'POINT_M': 12}), S_['LA']['row']({'RouteID': '999_I-12_1_1_A_004', 'POINT_M': 1}),
  S_['NE']['row']({'RouteID': '080', 'RefPost': 305.0})[:2], S_['NE']['row']({'RouteID': '064', 'RefPost': 3})[0], S_['NE']['row']({'RouteID': '006R', 'RefPost': 3})[0], S_['NE']['row']({'RouteID': 'L55X', 'RefPost': 3})[0],
  [M.nh_route(x) for x in ('I0000089_S', 'U0000003__', 'S0000111__', 'S000012A__', 'T0000003__', 'RI089_S01C')],
  S_['NJ']['row']({'SRI': '00000287__', 'MP': 67.5, 'ROUTE_SUBT': 1})[:2], S_['NJ']['row']({'SRI': '00000018__', 'MP': 5, 'ROUTE_SUBT': 3})[0],
  S_['WI']['row']({'SIGN_RTE': 'USH 51', 'MILE_MRKR_DSPL': 61.0, 'SIGN_CNTY': 'Dane', 'SIGN_TRVL_DRCTN': 'Northbound'}), S_['WI']['row']({'SIGN_RTE': 'STH 29', 'MILE_MRKR_DSPL': 1, 'SIGN_CNTY': None, 'SIGN_TRVL_DRCTN': None})[0],
  S_['WY']['row']({'FULL_NAME': 'US 287', 'MILEPOST': 401.0})[:2],
  [M.legend_mile(x) for x in ('77; .0', '8; .5', 'MILE MARKER 16.0')], [M.il_mile(x) for x in ('57', 'mile 74', '123; .5', 'west i 70 mile 19; .8', '49; 67', 'i 80 161; 0', None)],
]))`);
  assert.deepEqual(got, [[['SEWARD HWY', 'AK 9'], 30], ['SEWARD HWY', 'AK 1'], null, [['PARKS HWY', 100], ['AK 3', 100]],
    ['I 25', 14, null, null], 'US 287', null, [['I 75', 147, 'LEE']],
    ['US 56', 348, null, 'W'], 'I 35', null, ['I 12', 12, null, null], null, null,
    ['I 80', 305], 'NE 64', null, null, ['I 89', 'US 3', 'NH 111', 'NH 12A', null, null],
    ['I 287', 67.5], 'NJ 18', ['US 51', 61, 'DANE', 'NORTHBOUND'], 'WI 29', ['US 287', 401],
    [77, 8.5, 16], [57, 74, 123.5, 19.8, null, null, null]]);
});

test('mileposts: Kentucky parkways, Vermont, Oklahoma and South Carolina, from the layers\' own sample features (2026-12-21)', () => {
  const got = py(`S_ = M.SOURCES
ok = {'72-38': [(0, 12.5, ['I 44'])], '55-01': [(0, 8.1, ['US 412'])]}
at = {'geometry': {'x': -97, 'y': 36}}
print(json.dumps([
  S_['KY']['row']({'RTNAME': 'WK-9001', 'MILEPOINT': 39, 'CO_NUMBER': 47}), S_['KY']['row']({'RTNAME': 'BG-9002', 'MILEPOINT': 1, 'CO_NUMBER': 1})[0],
  S_['KY']['row']({'RTNAME': 'CR-1234', 'MILEPOINT': 1, 'CO_NUMBER': 1})[0], S_['KY']['row']({'RTNAME': 'KY-90', 'MILEPOINT': 3, 'CO_NUMBER': 27})[0],
  S_['VT']['row']({'TWN_LR': 'I089-SB', 'TWN_MM': 12}), S_['VT']['row']({'TWN_LR': 'US7-10', 'TWN_MM': 3}),
  [r[2:4] for r in M.rows('OK', [{'attributes': {'ROUTEID': '72-38', 'BEG_MI': 3.2, 'ASSETCOMMENT': '221'}, **at},
                                  {'attributes': {'ROUTEID': '55-01', 'BEG_MI': 1.0, 'ASSETCOMMENT': '12.5'}, **at},
                                  {'attributes': {'ROUTEID': '55-01', 'BEG_MI': 1.0, 'ASSETCOMMENT': 'MM 12 REPLACED'}, **at},
                                  {'attributes': {'ROUTEID': '99-99', 'BEG_MI': 1.0, 'ASSETCOMMENT': '5'}, **at}], ok)],
  [M.ok_route(x) for x in ('I044', 'U412', 'S375', 'S003E', 'T001', None)],
  S_['SC']['row']({'Route': 'AIKEN I-20', 'MilePoint': 5, 'Road_Direc': 'EB'}), S_['SC']['row']({'Route': 'AIKEN US-1', 'MilePoint': 5, 'Road_Direc': 'EB'}),
  [S_[st].get('inventory', False) for st in ('OK', 'SC', 'VT')],
]))`);
  assert.deepEqual(got, [['WK 9001', 39, '047', null], 'BG 9002', null, 'KY 90',
    ['I 89', 12, null, null], null,
    [['I 44', 221], ['US 412', 12.5]],
    ['I 44', 'US 412', 'OK 375', 'OK 3E', null, null],
    ['I 20', 5, 'AIKEN', 'EB'], null,
    [true, true, false]]);
});

test('mileposts: a sign inventory loses the sign that disagrees with its neighbours, keeps the lone one', () => {
  // I 44 signs one mile apart along a meridian (69 mi to a degree), one typed as 24 where 27 stands, and a lone sign on OK 3.
  const got = py(`m = [[35 + i / 69, -97.0, 'I 44', 20 + i, None, None, 'dot'] for i in range(10)]
m[7] = [*m[7][:3], 24, *m[7][4:]]
m.append([36.0, -96.0, 'OK 3', 5, None, None, 'dot'])
print(json.dumps(sorted((r[2], r[3]) for r in M.fitting(m))))`);
  assert.deepEqual(got, [['I 44', 20], ['I 44', 21], ['I 44', 22], ['I 44', 23], ['I 44', 24], ['I 44', 25], ['I 44', 26], ['I 44', 28], ['I 44', 29], ['OK 3', 5]]);
});

test('mileposts: posts of a shared stretch also stand for the other number, only over its run and county, never for a number with posts of its own nor an Interstate', () => {
  const got = py(`t = {'GA': {'GA 520': [['US 82', 'DOUGHERTY', 2, 4], ['I 75', 'DOUGHERTY', 2, 4]], 'GA 3': [['US 19', None, 10, 12], ['GA 300', None, 10, 12]]}}
dot = [[31.5, -84.1, 'GA 520', v, c, None, 'dot'] for v, c in ((1, 'DOUGHERTY'), (2, 'DOUGHERTY'), (4, 'DOUGHERTY'), (5, 'DOUGHERTY'), (3, 'WORTH'))]
dot += [[31.6, -84.2, 'GA 3', 11, 'MITCHELL', None, 'dot'], [31.7, -84.3, 'GA 300', 2, 'DOUGHERTY', None, 'dot'], [31.6, -84.2, 'GA 3', 11, 'MITCHELL', None, 'osm']]
print(json.dumps(sorted((r[2], r[3], r[4]) for r in M.shared_posts('GA', dot, t))))`);
  assert.deepEqual(got, [['US 19', 11, 'MITCHELL'], ['US 82', 2, 'DOUGHERTY'], ['US 82', 4, 'DOUGHERTY']]);
});

test('mileposts: a DOT measure is left out on a route whose own exits disagree with it; a route with too few exits stays', () => {
  // I 78's markers a mile and a half ahead of its exits (as New Jersey's log runs), I 80's where its exits are, NJ 55 with only two exits.
  const got = py(`mk = lambda rt, lng, off: [[40.0, lng + i / 52.0, rt, float(i), None, None, 'dot'] for i in range(40)]
ex = lambda rt, lng, off, n: [[40.0, lng + (i + off) / 52.0, rt, float(i), None, None, 'exit'] for i in range(3, 3 + n)]
m = mk('I 78', -75.0, 0) + mk('I 80', -74.0, 0) + mk('NJ 55', -73.0, 0)
e = ex('I 78', -75.0, 1.5, 8) + ex('I 80', -74.0, 0.4, 8) + ex('NJ 55', -73.0, 3.0, 2)
print(json.dumps(sorted(M.exits_disagree(m, e))))`);
  assert.deepEqual(got, ['I 78']);
});

test('mileposts: Texas reference markers and Pennsylvania\'s PennDOT and Turnpike posts, from the layers\' own sample features (2026-12-22)', () => {
  const got = py(`S_ = M.SOURCES
print(json.dumps([
  S_['TX']['row']({'RTE_PRFX': 'IH', 'RTE_NBR': '10', 'RTE_SFX': None, 'MRKR_NBR': 17}), S_['TX']['row']({'RTE_PRFX': 'IH', 'RTE_NBR': '69', 'RTE_SFX': 'E', 'MRKR_NBR': 4})[0],
  S_['TX']['row']({'RTE_PRFX': 'SH', 'RTE_NBR': '0006', 'RTE_SFX': None, 'MRKR_NBR': 456})[0], S_['TX'].get('exits', False),
  S_['PA']['row']({'CTY_CODE': '14', 'ST_RT_NO': '0080', 'SEG_NO': '1382', 'MILE_MARKER': 138.0}),
  [S_['PA']['row']({'ROUTE_LETTER': k, 'MILEPOST_NO': mp})[0] for k, mp in (('T', 75.2), ('T', 326.0), ('T', 326.5), ('T', 330.1), ('A', 56.3), ('B', 20.0), ('H', 41.0))],
]))`);
  assert.deepEqual(got, [['I 10', 17, null, null], 'I 69E', 'TX 6', false, ['I 80', 138, null, null],
    ['I 76', 'I 76', null, 'I 276', 'I 476', 'I 376', null]]);
});
