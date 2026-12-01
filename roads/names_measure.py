#!/usr/bin/env python3
"""How good is a state's name source (names_src.py) against OpenStreetMap? Measured on TILES random
OSM residential-and-up ways pick (tiles of TILE_DEG, so dense areas weigh as much as they hold ways), never the whole state.

  python3 names_measure.py <ST> <hw.geojsonseq> <out.json>    out: summary + one row per sampled way
  python3 names_measure.py demo                                self-check
hw.geojsonseq: `osmium tags-filter <state pbf> w/highway=motorway,trunk,primary,secondary,tertiary,unclassified,residential -o hw.pbf &&
                osmium export hw.pbf -f geojsonseq --geometry-types=linestring -a id -o hw.geojsonseq`

Per OSM way: the state layer's name is the one its lines run along (within TOL_M, bearing within ANGLE) for at least SHARE of the way's
samples. Counted:
coverage (OSM-unnamed ways the source names), agreement with OSM's own name (exact, after nad.key; and on the base name with suffix
and direction words dropped; disagreements split into spelling (base names >= 0.8 alike) and other), and how often NAD confirms
(nad.confirmed) the source's name, OSM's, or both. Source names that are route numbers ('Hwy 44', 'I-49') or junk ('Private') are not
street names and are counted apart.
"""
import difflib, json, math, random, re, sys
from collections import Counter, defaultdict

import nad, names_src
from nad import key

TILES, TILE_DEG = 25, 0.015
STEP_M, TOL_M, ANGLE, SHARE, END_M = 10.0, 20.0, 30.0, 0.5, 15.0
MIN_WAY_M = 30.0  # shorter ways are junction stubs, named by whichever cross street lies closest (ingest.MIN_NEW_M)
M = nad.M_PER_DEG
AFFIX = {'RD', 'ST', 'AVE', 'DR', 'LN', 'BLVD', 'HWY', 'CT', 'CIR', 'PL', 'PKWY', 'TRL', 'TER', 'WAY', 'CV', 'LOOP', 'RUN', 'PATH', 'PIKE',
         'N', 'S', 'E', 'W', 'NE', 'NW', 'SE', 'SW', 'EXD', 'EXPY', 'FWY', 'SQ', 'ROW', 'XING', 'TRCE', 'TRACE', 'BND', 'BEND', 'ALY', 'ALLEY'}


def base(k):
    w = k.split()
    while len(w) > 1 and w[-1] in AFFIX: w.pop()
    while len(w) > 1 and w[0] in AFFIX: w.pop(0)
    return ' '.join(w)


def xy(pts, lat0, lon0):
    k = M * math.cos(lat0 * math.pi / 180)
    return [((lo - lon0) * k, (la - lat0) * M) for la, lo in pts]


def samples(line):
    """Points every STEP_M along the line, with their bearing (degrees mod 180), leaving END_M at each end (the cross streets)."""
    segs = [(a, b, math.dist(a, b)) for a, b in zip(line, line[1:]) if math.dist(a, b) > 0]
    total = sum(s[2] for s in segs)
    end = END_M if total > 4 * END_M else 0
    out, at, d = [], end + STEP_M / 2, 0.0
    for a, b, L in segs:
        while at <= d + L and at <= total - end:
            t = (at - d) / L
            out.append(((a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1])), math.degrees(math.atan2(b[1] - a[1], b[0] - a[0])) % 180))
            at += STEP_M
        d += L
    return out, total


class Lines:
    def __init__(self, lines, cell=50.0):
        self.cell, self.g = cell, defaultdict(list)
        for name, line in lines:
            for a, b in zip(line, line[1:]):
                if a == b: continue
                br = math.degrees(math.atan2(b[1] - a[1], b[0] - a[0])) % 180
                for i in range(int(min(a[0], b[0]) // cell) - 1, int(max(a[0], b[0]) // cell) + 2):
                    for j in range(int(min(a[1], b[1]) // cell) - 1, int(max(a[1], b[1]) // cell) + 2):
                        self.g[(i, j)].append((a, b, br, name))

    def name_at(self, p, br):
        best = None
        for a, b, sbr, name in self.g.get((int(p[0] // self.cell), int(p[1] // self.cell)), ()):
            if min(abs(br - sbr), 180 - abs(br - sbr)) > ANGLE: continue
            d = nad.dist_line(p, [a, b])
            if d <= TOL_M and (best is None or d < best[0]): best = (d, name)
        return best and best[1]


def tiles(ways, st):
    random.seed(f'{st}-names-1201')
    out = []
    for w in random.sample(ways, TILES):
        la, lo = w['pts'][len(w['pts']) // 2]
        out.append((lo - TILE_DEG / 2, la - TILE_DEG / 2, lo + TILE_DEG / 2, la + TILE_DEG / 2))
    return out


def read_ways(path):
    ways = []
    for line in open(path):
        f = json.loads(line.lstrip('\x1e'))
        p = f['properties']
        ways.append({'id': p.get('@id') or f.get('id'), 'name': p.get('name'), 'highway': p.get('highway'),
                     'pts': [[y, x] for x, y in f['geometry']['coordinates']]})
    return ways


def way_names_lines(ws, src_lines, lat0, lon0):
    ix = Lines([(n, xy(pts, lat0, lon0)) for n, pts in src_lines])
    out = {}
    for w in ws:
        ss, length = samples(xy(w['pts'], lat0, lon0))
        votes = Counter(n for n in (ix.name_at(p, br) for p, br in ss) if n)
        top = votes.most_common(1)
        out[w['id']] = (top[0][0] if top and top[0][1] >= SHARE * len(ss) else None, length)
    return out


ROUTE = re.compile(r'^(I|IH|US|SR|SH|CR|STATE|INTERSTATE|HWY|HIGHWAY|RTE|ROUTE|CO RD|COUNTY RD|COUNTY ROAD|[A-Z]{2})[\s-]*\d+\w?$|^\d+\w? (HWY|HIGHWAY)$|^\d+( \d+)?$|^\d+(BU|BUS|AL|ALT|SP|BY|CO|LO)$')
JUNK = {'PRIVATE', 'PRIVATE RD', 'UNNAMED', 'UNKNOWN', 'NONE', 'DRIVEWAY', 'ALLEY', 'ALY'}


def kind(src):
    """'route' (a number, not a street name: dot.py's job), 'junk', else 'street'."""
    k = key(src)
    return 'junk' if k in JUNK else 'route' if ROUTE.match(k) else 'street'


def measure(st, ways):
    """Per OSM way in the sample: [id, highway, osm name, source name, km, NAD confirms source, NAD confirms OSM]."""
    r = names_src.recipe(st)
    rows, seen = [], set()
    for t_i, bb in enumerate(tiles(ways, st)):
        ws = [w for w in ways if w['id'] not in seen and bb[0] <= w['pts'][len(w['pts']) // 2][1] <= bb[2]
              and bb[1] <= w['pts'][len(w['pts']) // 2][0] <= bb[3]]
        seen.update(w['id'] for w in ws)
        pad = 0.002
        big = (bb[0] - pad, bb[1] - pad, bb[2] + pad, bb[3] + pad)
        lat0, lon0 = (bb[1] + bb[3]) / 2, (bb[0] + bb[2]) / 2
        src = way_names_lines(ws, [(x['name'], x['pts']) for x in names_src.fetch(r, big)], lat0, lon0)
        aix = nad.Index(nad.around(big))
        for w in ws:
            sname, length = src[w['id']]
            if length < MIN_WAY_M: continue
            rows.append([w['id'], w['highway'], w['name'], sname, round(length / 1000, 4),
                         sname and nad.confirmed(aix, w['pts'], sname)[0], w['name'] and nad.confirmed(aix, w['pts'], w['name'])[0]])
        print(st, t_i, len(ws), len(rows), file=sys.stderr)
    return rows


def summary(rows):
    """Counts and km per outcome. Streets only: a source 'name' that is a route number or junk is counted apart."""
    c, km = Counter(), Counter()
    def tally(k, L): c[k] += 1; km[k] += L
    for wid, hw, oname, sname, L, nad_s, nad_o in rows:
        tally('ways', L)
        sk = kind(sname) if sname else None
        if sk and sk != 'street': tally(f'src_{sk}', L); sname = None
        if not oname:
            tally('osm_unnamed', L)
            if sname:
                tally('unnamed_src_named', L)
                if nad_s: tally('unnamed_src_nad_confirmed', L)
            continue
        tally('osm_named', L)
        if not sname: tally('named_src_none', L); continue
        tally('named_src_named', L)
        ok, ko = key(oname), key(sname)
        if ok == ko:
            tally('agree', L)
            if nad_o: tally('agree_nad_confirmed', L)
        elif base(ok) == base(ko): tally('agree_base_only', L)
        else:
            tally('disagree_spelling' if difflib.SequenceMatcher(None, base(ok), base(ko)).ratio() >= 0.8 else 'disagree_other', L)
            tally('disagree_nad_src' if nad_s and not nad_o else 'disagree_nad_osm' if nad_o and not nad_s else 'disagree_nad_both' if nad_s else 'disagree_nad_neither', L)
    return {'count': dict(c), 'km': {k: round(v, 1) for k, v in km.items()}}


def demo():
    line = [[30.0, -91.0], [30.0009, -91.0]]  # ~100 m north
    lat0, lon0 = 30.0, -91.0
    got = way_names_lines([{'id': 1, 'pts': line}], [('Cabot Rd', [[29.9999, -90.99985], [30.001, -90.99985]]),  # ~15 m east, parallel
                                                     ('Cross St', [[30.0005, -91.001], [30.0005, -90.999]])], lat0, lon0)  # crossing
    assert got[1][0] == 'Cabot Rd', got
    assert [kind(n) for n in ('Hwy 44', 'I-49', '43.00', '441BU', 'Private', 'M35', '1ST', 'Praire Ct')] == ['route'] * 4 + ['junk'] + ['street'] * 3
    s = summary([[1, 'residential', 'Praire Court', 'Prairie Ct', 0.2, False, False], [2, 'residential', 'Oak Drive', 'Oak St', 0.1, False, True],
                 [3, 'residential', None, 'Main St', 0.1, True, None], [4, 'primary', 'Burnside Ave', 'Hwy 44', 0.3, False, False]])['count']
    assert (s['disagree_spelling'], s['agree_base_only'], s['unnamed_src_nad_confirmed'], s['src_route'], s['named_src_none']) == (1, 1, 1, 1, 1), s
    print('names_measure demo ok')


if __name__ == '__main__':
    if sys.argv[1:] == ['demo']: demo(); sys.exit()
    st, path, out = sys.argv[1:4]
    rows = measure(st, read_ways(path))
    json.dump({'state': st, 'tiles': TILES, 'tile_deg': TILE_DEG, **summary(rows), 'rows': rows}, open(out, 'w'))
