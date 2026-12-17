"""rail.py: FRA rows decoded, OSM crossings clustered, the two joined (python3 -m unittest discover -s tests -p 'test_*.py')."""
import os, re, sys, json, gzip, tempfile, unittest, collections
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
import rail as R

# Two real rows of FRA's inventory (data.transportation.gov m2f8-22s6, 2026-12-14), as the API returns them: a gated CSX crossing, and a
# humped Conrail crossing on US 13 (Low Ground Clearance signs, signs only, no trains recorded). The API leaves out empty fields (storage).
CENTERVILLE = {"crossingid": "140714A", "statecode": "10", "street": "CENTERVILLE ROAD", "highwayname": "RD 272", "railroadname": "CSX Transportation",
  "latitude": "39.7304724", "longitude": "-75.6185451", "countroadwaygatearms": "2", "countmastmountedflashinglight": "2", "countflashinglightpair": "9",
  "signsorsignals": "Yes", "lowgroundclearancesigns": "No", "totaldaylightthrutrains": "4", "totalnighttimethrutrains": "3", "totalswitchingtrains": "1",
  "maximumtimetablespeed": "50", "numberofmaintracks": "1", "emergencytelephonenumber": "8002320144"}
HONEYWELL = {"crossingid": "970428K", "statecode": "10", "street": "PHILADELPHIA PIKE - HONEYWELL", "highwayname": "RT 13",
  "railroadname": "Consolidated Rail Corporation", "latitude": "39.811870", "longitude": "-75.433383", "countroadwaygatearms": "0",
  "countmastmountedflashinglight": "0", "countflashinglightpair": "0", "signsorsignals": "Yes", "lowgroundclearancesigns": "Yes",
  "totaldaylightthrutrains": "0", "totalnighttimethrutrains": "0", "totalswitchingtrains": "0", "maximumtimetablespeed": "10",
  "numberofmaintracks": "1", "emergencytelephonenumber": "8007990994"}

def node(lng, lat, **tags):
    return json.dumps({'type': 'Feature', 'geometry': {'type': 'Point', 'coordinates': [lng, lat]}, 'properties': {'railway': 'level_crossing', **tags}})

class Fra(unittest.TestCase):
    def test_real_rows(self):
        self.assertEqual(R.fra_row(CENTERVILLE), ('DE', [39.730472, -75.618545, '140714A', 'CENTERVILLE ROAD', 'CSX Transportation', 'gates', False,
                                                         8, 50, 1, '8002320144', None]))
        self.assertEqual(R.fra_row(HONEYWELL)[1][5:10], ['signs', True, 0, 10, 1])  # 0 trains is FRA's answer, kept; humped: low True

    def test_lights_without_gates_storage_and_blanks(self):
        r = dict(CENTERVILLE, countroadwaygatearms='0', storagedistance='85', lowgroundclearancesigns=None, maximumtimetablespeed='0',
                 totaldaylightthrutrains=None, totalnighttimethrutrains=None, totalswitchingtrains=None, street='  ')
        row = R.fra_row(r)[1]
        self.assertEqual(row[5], 'lights')
        self.assertEqual((row[3], row[6], row[7], row[8], row[11]), ('RD 272', None, None, None, 85))  # no street: the highway name

    def test_no_point_or_state(self):
        self.assertIsNone(R.fra_row(dict(CENTERVILLE, latitude=None)))
        self.assertIsNone(R.fra_row(dict(CENTERVILLE, latitude='0', longitude='0')))
        self.assertIsNone(R.fra_row(dict(CENTERVILLE, statecode='72')))  # Puerto Rico: not a state the roads cover

    def test_phone_is_dialable_or_nothing(self):
        # every bad one is real (live build, 2026-12-16): filler and cut-off numbers the Call button would have dialled
        for bad in ('__________', '5555555555', '0000000000', '9999999999', '8888888888', '8005555555', '9110000000', '1866527349', '886-527-34', '', None):
            self.assertIsNone(R.phone_of(bad), bad)
        for good in ('8002320144', '(800) 232-0144', '1-800-232-0144'): self.assertEqual(R.phone_of(good), '8002320144')
        self.assertEqual(R.phone_of('8005552580'), '8005552580')  # Adrian & Blissfield's line, in Michigan's 2025 emergency brochure
        self.assertIsNone(R.fra_row(dict(CENTERVILLE, railroadname='No Line Railroad', emergencytelephonenumber='__________'))[1][10])

    def test_railroad_line_fills_only_a_missing_phone(self):
        ELS = 'Escanaba & Lake Superior Railroad Company'
        self.assertEqual(R.fra_row(dict(CENTERVILLE, railroadname=ELS, emergencytelephonenumber=None))[1][10], '8776564892')
        self.assertEqual(R.fra_row(dict(CENTERVILLE, railroadname=ELS, emergencytelephonenumber='9065423214'))[1][10], '9065423214')  # FRA's own wins
        self.assertEqual(R.fra_row(dict(CENTERVILLE, railroadname=ELS.upper(), emergencytelephonenumber='5555555555'))[1][10], '8776564892')
        self.assertIsNone(R.fra_row(dict(CENTERVILLE, railroadname='Tulare Valley Railroad Company', emergencytelephonenumber=None))[1][10])

    def test_every_railroad_line_has_a_source(self):
        with open(os.path.join(os.path.dirname(__file__), '..', 'rail-phones.json')) as f: rows = json.load(f)['railroads']
        self.assertEqual(len({e['railroad'] for e in rows}), len(rows))
        for e in rows:
            self.assertEqual((R.phone_of(e['phone']), R.railroad_key(e['railroad'])), (e['phone'], e['railroad']))
            self.assertTrue(e['url'].startswith('https://') and e['quote'] and e['checked'], e['railroad'])
            if 'data.transportation.gov' not in e['url']:
                digits = re.sub(r'\D', '', re.sub(r'RAIL \(7245\)', '7245', e['quote']))
                self.assertIn(e['phone'], digits, e['railroad'])  # the quoted words give this very number

class Osm(unittest.TestCase):
    def test_a_crossing_per_cluster(self):
        # Two tracks 8 m apart (one crossing, gated on one node), a private driveway crossing, and a separate crossing 200 m on.
        lines = [node(-75.44330, 38.91512, **{'crossing:barrier': 'full'}), node(-75.44322, 38.91509), node(-75.4500, 38.9200, access='private'),
                 node(-75.44100, 38.91512, **{'crossing:light': 'yes'}), '']
        got = R.osm_crossings(lines)
        self.assertEqual(len(got), 2)
        self.assertEqual([g[2] for g in got], ['gates', 'lights'])
        self.assertAlmostEqual(got[0][1], -75.44326, places=5)
        self.assertEqual([g[3] for g in got], [4, 0])  # r: the two track nodes lie ~4 m from their mean; a lone node, 0

    def test_unknown_warning_is_none(self):
        self.assertEqual(R.osm_crossings([node(-75.62, 39.26, **{'crossing:barrier': 'no'})])[0][2], None)

    def test_pool_keeps_a_border_crossing_once(self):
        de = [[38.36888, -75.59367, 'lights', 0]]
        md = [[38.36889, -75.59368, 'lights', 0], [38.5, -76.0, None, 0]]
        self.assertEqual(R.pool({'MD': md, 'DE': de}), [('DE', de[0]), ('MD', md[1])])

class Join(unittest.TestCase):
    def fra(self, *rows): return [R.fra_row(r) for r in rows]

    def test_snap_fra_only_osm_only(self):
        stats = collections.Counter()
        osm = [('DE', [39.730487, -75.618556, 'gates', 9]),     # Centerville's node, 2 m off: snapped, its spread kept
               ('DE', [39.8124, -75.4334, None, 0]),             # 59 m from Honeywell, which found no node within 50 m: that crossing, left out
               ('DE', [39.7500, -75.6000, None, 0])]             # 2.6 km from any FRA crossing: added on its own
        out = R.join(self.fra(CENTERVILLE, HONEYWELL), osm, stats, cells={R.cell_key(39.75, -75.6): 'DE'}, states_of=lambda p: self.fail('no border'))
        self.assertEqual([(r[2], r[12], r[13]) for r in out['DE']], [('140714A', 'both', 9), ('970428K', 'fra', None), (None, 'osm', 0)])
        self.assertEqual(out['DE'][0][:2], [39.730487, -75.618556])  # the OSM point, on the road
        self.assertEqual(out['DE'][2][5], None)
        self.assertEqual(dict(stats), {'both': 1, 'fra only': 1, 'osm only': 1})

    def test_next_crossing_along_a_snapped_one_is_kept(self):
        # Fable, 2026-12-14: an OSM crossing 80 m from an FRA crossing that snapped to its own node is the next street, not that crossing.
        osm = [('DE', [39.730487, -75.618556, 'gates', 0]), ('DE', [39.7312, -75.6186, None, 0])]
        out = R.join(self.fra(CENTERVILLE), osm, collections.Counter(), cells={R.cell_key(39.73, -75.62): 'DE'}, states_of=lambda p: self.fail('no border'))
        self.assertEqual([r[12] for r in out['DE']], ['both', 'osm'])

    def test_private_crossing_names_the_osm_one_at_it(self):
        at = lambda lat, i, phone='8002320144': dict(CENTERVILLE, crossingid=i, latitude=str(lat), emergencytelephonenumber=phone)
        osm = [('DE', [lat, -75.6185451, None, 0]) for lat in (39.60, 39.61, 39.62, 39.63, 39.64)]
        private = self.fra(at(39.60005, 'P1'),                           # 6 m: named
                           at(39.61025, 'P2'),                           # 28 m: too far to be sure
                           at(39.62005, 'P3'), at(39.61995, 'P4'),       # two at one crossing: not certain which
                           dict(at(39.63005, 'P5', '__________'), railroadname='No Line Railroad'),  # named, its phone is filler
                           at(39.70, 'P6'))                              # no OSM crossing: never added
        stats = collections.Counter()
        out = R.join([], osm, stats, cells={}, states_of=lambda p: ['DE'] * len(p), private=private)['DE']
        got = {r[0]: (r[2], r[4], r[10], r[12]) for r in out}
        self.assertEqual(got, {39.60: ('P1', 'CSX Transportation', '8002320144', 'osm'), 39.61: (None, None, None, 'osm'), 39.62: (None, None, None, 'osm'),
                               39.63: ('P5', 'No Line Railroad', None, 'osm'), 39.64: (None, None, None, 'osm')})
        self.assertEqual(stats['osm only, named by a private FRA crossing'], 2)
        self.assertTrue(all(len(r) == len(R.FIELDS) and r[3] is None and r[5:10] == [None] * 5 for r in out))

    def test_a_public_crossing_at_the_point_stops_the_private_one(self):
        # Two OSM points, one public FRA crossing between them that snapped to the nearer: the other point is within 20 m of it, so not certain.
        osm = [('DE', [39.73047, -75.618545, None, 0]), ('DE', [39.73064, -75.618545, None, 0])]
        private = self.fra(dict(CENTERVILLE, crossingid='P', latitude='39.73065'))
        out = R.join(self.fra(CENTERVILLE), osm, collections.Counter(), cells={}, states_of=lambda p: ['DE'] * len(p), private=private)
        self.assertEqual([r[2] for r in out['DE']], ['140714A', None])

    def test_duplicate_ids_keep_the_latest_revision(self):
        old, new = dict(CENTERVILLE, revisiondate='2019-01-02T00:00:00.000'), dict(CENTERVILLE, revisiondate='2024-05-06T00:00:00.000', street='NEW')
        self.assertEqual([r['street'] for r in R.latest([new, old, HONEYWELL])], ['NEW', HONEYWELL['street']])

    def test_outside_the_us_is_dropped(self):
        osm = [('WA', [49.01, -122.75, None, 0])]  # a Canadian node Washington's extract carries
        stats = collections.Counter()
        self.assertEqual(R.join([], osm, stats, cells={}, states_of=lambda p: ['OUT'] * len(p)), {})
        self.assertEqual(stats['osm outside the US'], 1)

    def test_state_lines_unreadable_stop_the_build(self):
        def fail(*a, **k): raise OSError('no node')
        with self.assertRaises(SystemExit): R.node_states([[38.4, -75.6]], run=fail)

    def test_each_osm_crossing_snaps_once_nearest_first(self):
        a = dict(CENTERVILLE, crossingid='A', latitude='39.73000', longitude='-75.61850')
        b = dict(CENTERVILLE, crossingid='B', latitude='39.73030', longitude='-75.61850')  # 33 m north of A
        osm = [('DE', [39.73025, -75.61850, None, 0])]                                       # 6 m from B, 28 m from A
        out = R.join(self.fra(a, b), osm, collections.Counter(), states_of=lambda p: [None] * len(p))
        self.assertEqual({r[2]: r[12] for r in out['DE']}, {'A': 'fra', 'B': 'both'})

    def test_border_osm_only_filed_by_state_lines(self):
        osm = [('DE', [38.36888, -75.59367, 'lights', 0])]  # Salisbury, MD, from Delaware's extract, in a cell the state line crosses
        cells = {R.cell_key(38.36888, -75.59367): 0}
        out = R.join([], osm, collections.Counter(), cells=cells, states_of=lambda p: ['MD'] * len(p))
        self.assertEqual(list(out), ['MD'])
        out = R.join([], osm, collections.Counter(), cells=cells, states_of=lambda p: [None] * len(p))  # lines not read: the extract's state
        self.assertEqual(list(out), ['DE'])

class Write(unittest.TestCase):
    def test_every_state_or_none(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(SystemExit): R.write(d, {'DE': []}, {})
            idx = R.write(d, {'DE': [[1, 2]]}, {}, partial=True)
            body = json.load(gzip.open(os.path.join(d, 'rail', 'DE.json.gz')))
            self.assertEqual((body['fields'], body['crossings']), (R.FIELDS, [[1, 2]]))
            meta = json.load(open(os.path.join(d, 'rail.json')))
            self.assertTrue(meta['partial']); self.assertEqual(meta['states'], idx)

if __name__ == '__main__':
    unittest.main()
