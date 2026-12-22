"""mileposts.py HPMS: sections read as our refs, whole miles placed along the line, the per-state check (python3 -m unittest discover -s tests -p 'test_*.py').
The sections here are made up (a straight line due north), shaped as data.transportation.gov's 42um-tgh5 answers rows: numbers as strings, the
line as a GeoJSON object in its own column. No real HPMS rows are in this test: none could be downloaded where it was written."""
import os, sys, json, gzip, math, tempfile, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
import mileposts as M

DEG = 3958.8 * math.pi / 180  # miles in one degree of latitude, as M.miles measures

def section(begin, end, lat0=35.0, lng=-92.4, signing='2', number='40', qualifier='1', name='I-40', county='45', length=None):
    """A section running due north from lat0, its line `length` miles long (by default its milepoint range)."""
    n = (end - begin) if length is None else length
    pts = [[lng, lat0 + k * n / 4 / DEG] for k in range(5)]
    return {'route_id': f'X{number}', 'route_signing': signing, 'route_number': number, 'route_qualifier': qualifier, 'routename': name,
            'county_id': county, 'begin_point': str(begin), 'end_point': str(end), 'stateid': '5', 'the_geom': {'type': 'LineString', 'coordinates': pts}}

class Route(unittest.TestCase):
    def test_signed_routes_only_and_no_variant_as_mainline(self):
        r = lambda **k: M.hpms_route(section(0, 1, **k), 'OK')
        self.assertEqual([r(), r(signing='3', number='64', name='US-64'), r(signing='4', number='367', name='OK-367')], ['I 40', 'US 64', 'OK 367'])
        self.assertEqual([r(qualifier=None)], ['I 40'])  # a blank qualifier is no qualifier
        # a business route, a county road, an unsigned section, no number: none
        self.assertEqual([r(qualifier='3'), r(signing='6'), r(signing='1'), r(number=None)], [None, None, None, None])
        # I-35E: the letter comes from the section's own name; a name for another route adds nothing
        # West Virginia's "I-64E" is I-64 eastbound, not a route of its own
        self.assertEqual(r(number='64', name='I-64E'), 'I 64')
        self.assertEqual([r(number='35', name='I-35E'), r(number='35', name='US-35E'), r(number='35', name='I-40')], ['I 35E', 'I 35', 'I 35'])

class Place(unittest.TestCase):
    def test_whole_miles_by_share_of_the_line(self):
        got = M.hpms_section_rows(section(10.5, 12.5), 'OK')
        self.assertEqual([(r[2], r[3], r[4], r[6]) for r in got], [('I 40', 11.0, '045', 'hpms'), ('I 40', 12.0, '045', 'hpms')])
        self.assertAlmostEqual(got[0][0], 35.0 + 0.5 / DEG, places=5)
        self.assertAlmostEqual(got[1][0], 35.0 + 1.5 / DEG, places=5)
        self.assertEqual(got[0][1], -92.4)

    def test_a_multilinestring_skips_the_gap_between_parts(self):
        a = section(0, 2)
        pts = a['the_geom']['coordinates']
        a['the_geom'] = {'type': 'MultiLineString', 'coordinates': [pts[:3], [[p[0] + 0.5, p[1]] for p in pts[2:]]]}  # second half moved east
        got = M.hpms_section_rows(a, 'OK')
        self.assertEqual([r[3] for r in got], [0.0, 1.0, 2.0])
        self.assertAlmostEqual(got[2][1], -91.9, places=5)

    def test_a_line_that_is_not_its_range_places_nothing(self):
        self.assertEqual(M.hpms_section_rows(section(0, 10, length=6), 'OK'), [])  # 6 mi of line for 10 milepoints: no mile measure
        self.assertNotEqual(M.hpms_section_rows(section(0, 10, length=9), 'OK'), [])  # within a quarter
        self.assertEqual(M.hpms_section_rows(section(3, 3), 'OK'), [])                # empty range
        self.assertEqual(M.hpms_section_rows(dict(section(0, 2), the_geom=None), 'OK'), [])

    def test_run_ends_are_kept_as_printed(self):
        got = M.hpms_rows('OK', [section(0, 10.5), section(10.5, 12.22, lat0=35.0 + 10.5 / DEG)])
        self.assertEqual([r[3] for r in got if r[3] != int(r[3])], [12.22])  # the run's end, not the join at 10.5
        self.assertAlmostEqual(next(r for r in got if r[3] == 12.22)[0], 35.0 + 12.22 / DEG, places=5)

    def test_arkansas_log_miles_by_county_and_section(self):
        r = lambda rid: M.hpms_section_rows(dict(section(5.8, 7.19, number='82', signing='3', name='US-82'), route_id=rid), 'AR')
        self.assertEqual([(x[2], x[3], x[4]) for x in r('28x82x9xA')], [('US 82', 6.0, 'GREENE'), ('US 82', 7.0, 'GREENE')])
        self.assertEqual([r('28x82x9xB'), r('28x82x208xA'), r('28x82x8BxA')], [[], [], []])  # reversed log, frontage road, business section

    def test_arkansas_two_sections_with_one_value_tie(self):
        # US-82 in Chicot: section 10 (0 to 9.988) and section 11 (0 to 7.169, at the Mississippi line). "CHICOT 7.19" must not read as section 10 alone.
        s = lambda rid, end, lng: dict(section(0, end, number='82', signing='3', name='US-82', lng=lng, county='17'), route_id=rid)
        got = M.hpms_rows('AR', [s('9x82x10xA', 9.988, -91.4), s('9x82x11xA', 7.169, -91.2)])
        values = lambda lng: sorted({r[3] for r in got if r[1] == lng and 7 <= r[3] <= 7.3})
        self.assertEqual((values(-91.4), values(-91.2)), ([7.0, 7.169, 7.219], [7.0, 7.169, 7.219]))

    def test_line_ends_only_where_the_post_and_the_ground_agree(self):
        post = [[35.0 + m / DEG, -92.4, 'US 81', float(m), None, None, 'dot'] for m in range(1, 215)]
        end = lambda mp, at: [35.0 + at / DEG, -92.4, 'US 81', mp, None, None, 'hpms']
        self.assertEqual([h[3] for h in M.line_ends([end(214.95, 214.95), end(0.0, 0.0), end(214.95, 214.4), end(217.0, 217.0), end(100.0, 100.0)], post)], [214.95, 0.0])

class Check(unittest.TestCase):
    def hpms(self):
        return M.hpms_rows('WI', [section(0, 40, lat0=44.0, lng=-89.5, number='39', name='I-39')])

    def test_markers_that_agree_pass(self):
        h = self.hpms()
        held = [[r[0] + 0.05 / DEG, r[1], 'I 39', r[3], None, None, 'osm'] for r in h[:25]]       # 0.05 mi off: agree
        held += [[r[0], r[1] + 0.002, None, r[3], None, None, 'osm'] for r in h[25:30]]           # a milestone naming no road, 0.1 mi off
        held += [[44.0, -89.5, 'US 51', 7.0, None, None, 'osm'], [44.0, -89.5, 'I 39', 7.4, None, None, 'osm']]  # not on HPMS / not a whole mile
        n, med, share = M.hpms_check(h, held)
        self.assertEqual((n, share), (30, 1.0))
        self.assertLess(med, 0.06)
        self.assertEqual(M.hpms_good('WI', h, held, []), {'I 39'})

    def test_a_measure_that_is_not_the_posted_marker_is_held(self):
        h = self.hpms()
        held = [[r[0] + 3 / DEG, r[1], 'I 39', r[3], None, None, 'osm'] for r in h[:30]]          # posts 3 mi off the measure
        n, med, share = M.hpms_check(h, held)
        self.assertEqual((n, share), (30, 0.0))
        self.assertEqual(M.hpms_good('WI', h, held, []), set())
        far = [[r[0] + 8 / DEG, r[1], 'I 39', r[3], None, None, 'osm'] for r in h[:30]]          # nothing of the value within 5 mi
        self.assertEqual(M.hpms_check(h, far)[1], math.inf)
        self.assertEqual(M.hpms_good('WI', h, [[r[0], r[1], 'I 39', r[3], None, None, 'osm'] for r in h[:4]], []), set())  # too few places

    def test_each_route_is_judged_by_itself(self):
        # As North Dakota: the Interstate agrees, US-83's measure is 22 miles off its posts, nothing is known of ND-5.
        mk = lambda r, lng, n=30: [[40 + m / DEG, lng, r, float(m), None, None, 'hpms'] for m in range(n)]
        h = mk('I 94', -100) + mk('US 83', -101) + mk('ND 5', -102)
        ev = lambda r, lng, off, src: [[40 + (m + off) / DEG, lng, r, float(m), None, None, src] for m in range(5, 15)]
        self.assertEqual(M.hpms_good('ND', h, ev('I 94', -100, 0.1, 'osm') + ev('US 83', -101, 22, 'osm'), []), {'I 94'})
        # exit numbers judge a route with no marker of its own: within a mile passes, exits numbered in sequence do not
        self.assertEqual(M.hpms_good('ND', h, [], ev('I 94', -100, 0.6, 'exit') + ev('US 83', -101, 3, 'exit')), {'I 94'})
        # a route with no evidence passes only with its class: four state routes agreeing at 20 places or more
        more = [x for k in range(4) for x in mk(f'ND {k + 10}', -103 - k)]
        held = [x for k in range(4) for x in ev(f'ND {k + 10}', -103 - k, 0.0, 'dot')]
        self.assertEqual(M.hpms_good('ND', h + more, held, []), {'ND 5', 'ND 10', 'ND 11', 'ND 12', 'ND 13'})

    def test_a_measure_that_restarts_is_never_published(self):
        h = [[40 + (m + 40 * k) / DEG, -100, 'I 10', float(m), None, None, 'hpms'] for k in range(2) for m in range(30)]
        self.assertEqual(M.hpms_good('LA', h, [[r[0], r[1], 'I 10', r[3], None, None, 'osm'] for r in h], []), set())

class Build(unittest.TestCase):
    def setUp(self):
        self.work = tempfile.mkdtemp()
        os.makedirs(os.path.join(self.work, 'milestones'))
        self.secs = [section(0, 40, lat0=44.0, lng=-89.5, number='39', name='I-39')]
        self.fetched = []
        self._fetch, self._stamp, self._exits, self._sources = M.hpms_fetch, M.stamp, M.exit_rows, dict(M.SOURCES)
        M.exit_rows = lambda st: []
        M.SOURCES.pop('WI', None)
        M.hpms_fetch = lambda st: self.fetched.append(st) or self.secs
        M.stamp = lambda *a: (_ for _ in ()).throw(AssertionError('a DOT layer was read'))

    def tearDown(self):
        M.hpms_fetch, M.stamp, M.exit_rows = self._fetch, self._stamp, self._exits
        M.SOURCES.clear(); M.SOURCES.update(self._sources)

    def milestones(self, off_mi):
        h = M.hpms_rows('WI', self.secs)
        with open(os.path.join(self.work, 'milestones', 'wisconsin.geojsonseq'), 'w') as f:
            for r in h[:25]:
                f.write(json.dumps({'type': 'Feature', 'geometry': {'type': 'Point', 'coordinates': [r[1], r[0] + off_mi / DEG]},
                                    'properties': {'highway': 'milestone', 'distance': str(int(r[3])), 'ref': 'I 39'}}) + '\n')

    def test_off_by_default(self):
        self.milestones(0.05)
        files, stamps, notes = M.build(self.work, ['WI'], None)
        self.assertEqual(self.fetched, [])
        self.assertEqual({r[6] for r in json.loads(gzip.decompress(files['WI']))['mileposts']}, {'osm'})

    def test_a_state_that_agrees_is_published_with_its_licence_and_stamp(self):
        self.milestones(0.05)
        stamp = {'url': M.HPMS, 'edited': 1700000000, 'count': None, 'parser': M.PARSER}
        files, stamps, notes = M.build(self.work, ['WI', 'CA'], None, stamp)
        d = json.loads(gzip.decompress(files['WI']))
        self.assertEqual(sum(r[6] == 'hpms' for r in d['mileposts']), 41)
        self.assertIn(M.HPMS_LICENCE, d['sources'])
        self.assertEqual(stamps['WI'], [stamp])
        self.assertEqual(self.fetched, ['WI'])  # California is never read
        self.assertTrue(any(n.startswith('CA: HPMS not read') for n in notes), notes)
        self.assertRegex(notes[-1], r'^WI: HPMS 25 checks, median 0\.05 mi, 100% within 0\.3 mi; 1 of 1 routes agree with their posts; published$')

    def test_a_dot_layer_wins_on_its_own_routes_and_hpms_fills_the_rest(self):
        self.secs.append(section(0, 30, lat0=44.0, lng=-90.5, signing='3', number='51', name='US-51'))
        on_39 = [r for r in M.hpms_rows('WI', self.secs) if r[2] == 'I 39'][:25]
        feats = [{'attributes': {'r': 'I 39', 'm': r[3]}, 'geometry': {'x': r[1], 'y': r[0] + 0.05 / DEG}} for r in on_39]
        old = M.SOURCES.get('WI'), M.fetch
        M.SOURCES['WI'] = {'layers': ['https://example.invalid/0'], 'where': '1=1', 'licence': 'open data', 'row': lambda a: (a['r'], a['m'], None, None)}
        M.stamp = lambda u, w, q=False: ({'url': u, 'edited': 1, 'count': len(feats), 'parser': M.PARSER}, {})
        M.fetch = lambda u, w, i: feats
        M.exit_rows = lambda st: [[r[0], r[1], 'US 51', r[3], None, None, 'exit'] for r in M.hpms_rows('WI', self.secs) if r[2] == 'US 51']
        try:
            files, stamps, notes = M.build(self.work, ['WI'], None, {'url': M.HPMS, 'edited': 1, 'count': None, 'parser': M.PARSER})
        finally:
            if old[0] is None: M.SOURCES.pop('WI')
            else: M.SOURCES['WI'] = old[0]
            M.fetch = old[1]
        got = json.loads(gzip.decompress(files['WI']))['mileposts']
        self.assertEqual({(r[2], r[6]) for r in got if r[3] < 25}, {("I 39", "dot"), ("US 51", "hpms")}, notes)
        self.assertEqual([r[3] for r in got if r[2] == 'I 39' and r[6] == 'hpms'], [25.0, 26.0])  # two miles on from the last post, by value and ground alike
        self.assertRegex(notes[-1], r'^WI: HPMS 25 checks, .*; published$')

    def test_a_state_that_disagrees_is_held(self):
        self.milestones(3)
        files, stamps, notes = M.build(self.work, ['WI'], None, {'url': M.HPMS, 'edited': 1, 'count': None, 'parser': M.PARSER})
        self.assertEqual({r[6] for r in json.loads(gzip.decompress(files['WI']))['mileposts']}, {'osm'})
        self.assertEqual(stamps['WI'], [{'url': M.HPMS, 'edited': 1, 'count': None, 'parser': M.PARSER, 'held': True}])
        self.assertRegex(notes[0], r'; held$')
        # The next day, the dataset unchanged: a held state is not downloaded again, and stays held.
        self.fetched.clear()
        live = {'path': 'x', 'states': {}, 'sources': stamps}
        files2, stamps2, notes2 = M.build(self.work, ['WI'], live, {'url': M.HPMS, 'edited': 1, 'count': None, 'parser': M.PARSER})
        self.assertEqual(self.fetched, [])
        self.assertEqual((stamps2, notes2), (stamps, ['WI: HPMS held, dataset unchanged']))
        # A new dataset is checked again.
        M.build(self.work, ['WI'], live, {'url': M.HPMS, 'edited': 2, 'count': None, 'parser': M.PARSER})
        self.assertEqual(self.fetched, ['WI'])

    def test_a_failed_download_keeps_the_live_rows_and_stamp(self):
        self.milestones(0.05)
        stamp = {'url': M.HPMS, 'edited': 5, 'count': None, 'parser': M.PARSER}
        files, stamps, _ = M.build(self.work, ['WI'], None, stamp)
        live_rows = json.loads(gzip.decompress(files['WI']))['mileposts']
        old_rows, M.live_rows = M.live_rows, (lambda live, st: live_rows)
        M.hpms_fetch = lambda st: (_ for _ in ()).throw(RuntimeError('503'))
        try:
            files2, stamps2, notes2 = M.build(self.work, ['WI'], {'path': 'x', 'states': {}, 'sources': stamps}, dict(stamp, edited=6))
        finally:
            M.live_rows = old_rows
        self.assertEqual((files2['WI'], stamps2, notes2), (files['WI'], stamps, ['WI: HPMS 503; live HPMS rows kept']))

    def test_an_unchanged_dataset_reuses_the_live_rows_and_a_dot_state_is_left_alone(self):
        self.milestones(0.05)
        stamp = {'url': M.HPMS, 'edited': 5, 'count': None, 'parser': M.PARSER}
        files, _, _ = M.build(self.work, ['WI'], None, stamp)
        live_rows = json.loads(gzip.decompress(files['WI']))['mileposts']
        live = {'path': 'x', 'states': {}, 'sources': {'WI': [stamp]}}
        old = M.live_rows
        M.live_rows = lambda live, st: live_rows
        try:
            self.fetched.clear()
            files2, stamps2, notes2 = M.build(self.work, ['WI'], live, stamp)
        finally:
            M.live_rows = old
        self.assertEqual(self.fetched, [])
        self.assertEqual(files2['WI'], files['WI'])
        self.assertTrue(M.hpms_wanted('SD'))   # read, but only for routes SD's own layer has no markers on
        self.assertTrue(M.hpms_wanted('TX'))   # Interstates only (HPMS_SIGNS)
        self.assertFalse(M.hpms_wanted('CA'))
        self.assertIsNone(M.hpms_route({'route_signing': 3, 'route_number': 59}, 'TX'))
        self.assertEqual(M.hpms_route({'route_signing': 2, 'route_number': 45}, 'TX'), 'I 45')

    def test_a_state_that_leaves_hpms_for_a_dot_layer_is_not_held_by_its_old_count(self):
        self.milestones(0.05)
        stamp = {'url': M.HPMS, 'edited': 5, 'count': None, 'parser': M.PARSER}
        files, stamps, _ = M.build(self.work, ['WI'], None, stamp)
        rows = json.loads(gzip.decompress(files['WI']))['mileposts']
        live = {'path': 'x', 'states': {'WI': {'count': len(rows)}}, 'sources': stamps}
        old = M.live_rows, M.live_gz, M.hpms_wanted
        M.live_rows, M.live_gz = (lambda live, st: rows), (lambda live, st: files['WI'])
        try:
            # A day HPMS can't be reached: the shrunken set is refused and the live file kept.
            _, _, notes = M.build(self.work, ['WI'], live, None)
            self.assertEqual(notes, [f'WI: 25 markers against {len(rows)} live; live file kept'])
            # A DOT layer now covers the state (HPMS no longer wanted): weighed against the live DOT and OSM rows only, so it is published.
            M.hpms_wanted = lambda st: False
            files2, _, notes2 = M.build(self.work, ['WI'], live, stamp)
        finally:
            M.live_rows, M.live_gz, M.hpms_wanted = old
        self.assertEqual(notes2, [])
        self.assertEqual({r[6] for r in json.loads(gzip.decompress(files2['WI']))['mileposts']}, {'osm'})

if __name__ == '__main__':
    unittest.main()
