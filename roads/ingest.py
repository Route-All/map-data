#!/usr/bin/env python3
"""
Ingest everything (owner, 2026-11-30): every road a car can drive, in every state, with every name and number any source gives it. "No more
misses." OSM way 12640110 near Ville Platte, LA is "Whiteville Road", ref "LA 29"; LaDOTD and the Census call it Cabot Rd, LA 3247, and a
permit printing "LA-3247 > Cabot Rd" could not be built on our map.

  python3 ingest.py <ST> <osm.opl | -> <out dir> [--tiger <dir of tl_<year>_<county>_roads.zip>] [--dot <roadbeds.json> | --no-dot]

reads one state's OpenStreetMap highways (OPL with node locations, as build.sh makes them:
`osmium tags-filter <pbf> w/highway -o hw.pbf && osmium add-locations-to-ways hw.pbf -f opl -o -`), the Census Bureau's TIGER/Line roads
(tiger.py: every county zip, downloaded unless --tiger names a folder of them) and the state DOT's route network (dot.py, from
dot-recipes/<ST>.json, unless --dot names a saved [{printed, pts}] file), and writes <out dir>/<ST>.json.gz (gzip JSON, mtime 0):

  { state, year, sources, ways: [{way, box, names, refs}], new: [{id, geom, names, refs, class, src, srcId}] }

- `ways`: OSM ways a source runs along, with every source name / number the way's own `name` / `ref` (what the tiles index) lacks.
  `box` [south, west, north, east] is the way's extent at ingest time, padded ~20 m: tile.mjs and names.py apply an entry only while
  every point of the way still lies inside it (a later OSM merge that stretches the id onto other pavement turns it into a no-op).
- `new`: source roads (pieces of them) no OSM way runs along: their own geometry, with a synthetic id that cannot collide with OSM's.
  ids are negative: -(first 52 bits of SHA-1 of "<src>:<srcId>:<piece>"), and unique inside the file. [[lon, lat], ...] at 5 decimals.

Matching is line to line, never point to nearest (a point pass once tied I-10 to a cross street). Both lines are sampled every STEP_M
(midpoints of equal cuts of each segment, weighted by length); a sample counts where a segment of the other line lies within TOL_M and runs
within ANGLE degrees of the same bearing (either direction).
  An OSM way takes a source value where samples weighing at least SHARE of its length lie on source lines carrying that value.
  A source line is covered where its samples lie on any OSM drivable way; a run of uncovered samples at least MIN_NEW_M long (or the
  whole line) becomes a new way. Also covered: a sample within NEAR_SAME_M of a parallel OSM way of the same name or number (TIGER and OSM
  disagree by more than TOL_M on badly aligned rural roads, and the same road twice is worse than none), and a highway-class sample between
  two parallel OSM motorway / trunk / primary carriageways within NEAR_SAME_M (a single TIGER centre line in a divided highway's median).
  A new piece runs one sample into the covered part at each cut end, and every end within TOL_M of OSM pavement is snapped onto it: to the
  nearest OSM node within SNAP_NODE_M, else to the nearest point on the way, so the app's road graph joins it (permitTrace RoadGraph keys
  nodes by 5-decimal coordinates and joins gaps by distance).
Order: TIGER pieces no OSM way covers become new ways first; then TIGER and DOT values are matched over OSM ways AND those new ways (a DOT
number on a TIGER-only road lands on its new way); then DOT pieces neither covers become new ways too.
No filtering: every source road and value is kept (tile.mjs applies the tiles' own unnamed-class rule to new ways as it does to OSM's).
"""
import argparse, gzip, hashlib, json, math, os, re, sys, time
from collections import defaultdict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

STEP_M = 10.0
TOL_M = 25.0
ANGLE = 30.0
SHARE = 0.5
MIN_NEW_M = 30.0
NEAR_SAME_M = 60.0
SNAP_NODE_M = 10.0
CELL = 0.0005  # index cell, degrees (~55 m north-south)
R, RAD = 6371008.8, math.pi / 180
M_PER_DEG = R * RAD

# The tile builder's rule (tile.mjs NOT_FOR_VEHICLES): everything else with a highway tag is pavement a vehicle can use.
NOT_FOR_VEHICLES = {'footway', 'path', 'cycleway', 'steps', 'pedestrian', 'bridleway', 'corridor', 'proposed', 'construction', 'platform', 'elevator'}
DIVIDED = {'motorway', 'trunk', 'primary'}
HIGHWAY_MTFCC = {'S1100', 'S1200', 'S1630'}
# TIGER MAF/TIGER feature class -> OSM highway (and service) for a new way.
CLASS = {'S1100': ('motorway', None), 'S1200': ('primary', None), 'S1400': ('residential', None), 'S1500': ('track', None),
         'S1630': ('motorway_link', None), 'S1640': ('tertiary', None), 'S1730': ('service', 'alley'), 'S1740': ('service', None),
         'S1750': ('service', None), 'S1780': ('service', 'parking_aisle')}

# ---- refs: printed DOT numbers and TIGER route names as the map writes them (format/names.md: "I 635", "US 59", "LA 3247", "N 2") ----
WORDS = {'BUS': 'Business', 'BUSINESS': 'Business', 'BR': 'Business', 'ALT': 'Alternate', 'ALTERNATE': 'Alternate', 'BYP': 'Bypass',
         'BYPASS': 'Bypass', 'TRUCK': 'Truck', 'TRK': 'Truck', 'SPUR': 'Spur', 'SPR': 'Spur', 'CONN': 'Connector', 'CON': 'Connector', 'LOOP': 'Loop'}
# A state's own network word on the map where it is not the state's code: Nebraska's "N 2", Michigan's "M 22", Kansas's "K 96".
STATE_NET = {'NE': 'N', 'MI': 'M', 'KS': 'K'}
# Printed network words the map spells otherwise, per state (None: every state).
NET = {(None, 'IH'): 'I', ('TX', 'SH'): 'TX', ('TX', 'SL'): 'Loop', ('TX', 'SS'): 'Spur', ('NE', 'NE'): 'N', ('MI', 'MI'): 'M', ('KS', 'KS'): 'K'}


def map_ref(st, printed):
    """A DOT's printed number ("LA-3247", "IH-35", "US-58 BUS", "WV-2SPR") as the map's ref ("LA 3247", "I 35", "US 58 Business"), or None."""
    m = re.fullmatch(r'([A-Z]+)[ -]?(\d+)([A-Z]?)\s*([A-Z]*)', printed.strip().upper())
    if not m:
        return None
    net, num, letter, word = m.groups()
    if letter and not word and (letter + word) in WORDS:
        letter, word = '', letter
    if word and word not in WORDS:
        # a glued variant word ("2SPR", "2BR"): the letter and the word were read apart
        if (letter + word) in WORDS:
            letter, word = '', letter + word
        else:
            return None
    net = NET.get((st, net)) or NET.get((None, net)) or net
    return f'{net} {num}{letter}' + (f' {WORDS[word]}' if word else '')


_TIGER_NUM = re.compile(r'(\d+)([A-Z]?)\b(?:\s+(Bus|Business|Byp|Bypass|Alt|Truck|Spur|Conn|Loop)\b)?', re.I)


def tiger_refs(st, name, rttyp):
    """The route number a TIGER road name says: "State Rte 1170" (RTTYP S) -> "LA 1170", "US Hwy 167 Bus" (U) -> "US 167 Business",
    "I- 49" (I) -> "I 49", "Hwy 65" (U) -> "US 65", "Co Rd 12" (C) -> "CR 12", "Parish Rd 859" (C) -> "PR 859", "Co Rd HH" (C) -> "CR HH",
    "Farm to Market Rd 123" -> "FM 123". RTTYP M (common name) / O: none. The FULLNAME itself is always kept as a name too."""
    if rttyp not in ('I', 'U', 'S', 'C') or not name:
        return []
    u = name.upper()
    # Louisiana's parish roads are "PR" on the map, as the router keys "Parish Rd 859" (app permitRoute roadClassKey).
    county = 'PR' if re.search(r'\bPARISH\b', u) else 'CR'
    m = _TIGER_NUM.search(name)
    if not m:
        # A lettered county road: "Co Rd HH", "County Hwy Q" -> "CR HH", as the router reads "County Highway Q".
        letters = re.fullmatch(r'.*\b(?:RD|ROAD|HWY|HIGHWAY|RTE|ROUTE|TRUNK)\s+([A-Z]{1,3})', u)
        return [f'{county} {letters.group(1)}'] if rttyp == 'C' and letters else []
    num, letter, word = m.group(1).lstrip('0') or '0', m.group(2).upper(), (m.group(3) or '').upper()
    if rttyp == 'I':
        net = 'I'
    elif rttyp == 'U':
        net = 'US'
    elif rttyp == 'C':
        net = county
    elif re.search(r'\bFARM TO MARKET\b|\bFM\b', u):
        net = 'FM'
    elif re.search(r'\bRANCH TO MARKET\b|\bRM\b', u):
        net = 'RM'
    elif re.search(r'\bLOOP\b', u) and not word:
        net = 'Loop'
    elif re.search(r'\bSPUR\b', u) and not word:
        net = 'Spur'
    else:
        net = STATE_NET.get(st, st)
    if word in ('LOOP', 'SPUR') and net in ('Loop', 'Spur'):
        word = ''
    return [f'{net} {num}{letter}' + (f' {WORDS[word]}' if word else '')]


# ---- names: one spelling for comparing, so "Cabot Road" carries "Cabot Rd" ----
ABBREV = {'ROAD': 'RD', 'STREET': 'ST', 'AVENUE': 'AVE', 'AV': 'AVE', 'DRIVE': 'DR', 'LANE': 'LN', 'BOULEVARD': 'BLVD', 'HIGHWAY': 'HWY',
          'COURT': 'CT', 'CIRCLE': 'CIR', 'PLACE': 'PL', 'PARKWAY': 'PKWY', 'TRAIL': 'TRL', 'TERRACE': 'TER', 'EXTENSION': 'EXD', 'EXT': 'EXD',
          'COVE': 'CV', 'ROUTE': 'RTE', 'RT': 'RTE', 'COUNTY': 'CO', 'EXPRESSWAY': 'EXPY', 'FREEWAY': 'FWY', 'SQUARE': 'SQ', 'POINT': 'PT',
          'NORTH': 'N', 'SOUTH': 'S', 'EAST': 'E', 'WEST': 'W', 'NORTHEAST': 'NE', 'NORTHWEST': 'NW', 'SOUTHEAST': 'SE', 'SOUTHWEST': 'SW',
          'SAINT': 'ST', 'MOUNT': 'MT', 'FORT': 'FT', 'CROSSING': 'XING', 'BRIDGE': 'BR', 'HEIGHTS': 'HTS', 'JUNCTION': 'JCT', 'STATE': 'ST'}


def name_key(n):
    words = re.sub(r"[^A-Z0-9 ]", ' ', n.upper().replace("'", '')).split()
    return ' '.join(ABBREV.get(w, w) for w in words)


def ref_key(r):
    return re.sub(r'[\s-]+', '', r.upper())


# ---- geometry ----
def seg_len(ax, ay, bx, by):
    k = math.cos((ay + by) / 2 * RAD)
    return math.hypot((bx - ax) * k, by - ay) * M_PER_DEG


def bearing(ax, ay, bx, by):
    k = math.cos((ay + by) / 2 * RAD)
    return math.degrees(math.atan2(by - ay, (bx - ax) * k)) % 180


def turn(a, b):
    d = abs(a - b) % 180
    return min(d, 180 - d)


def samples(coords):
    """[(x, y, bearing, weight_m, segment, t)]: the midpoints of equal cuts no longer than STEP_M of every segment."""
    out = []
    for i in range(len(coords) - 1):
        (ax, ay), (bx, by) = coords[i], coords[i + 1]
        L = seg_len(ax, ay, bx, by)
        if L == 0:
            continue
        n, br = max(1, math.ceil(L / STEP_M)), bearing(ax, ay, bx, by)
        for k in range(n):
            t = (k + 0.5) / n
            out.append((ax + (bx - ax) * t, ay + (by - ay) * t, br, L / n, i, t))
    return out


def point_seg(px, py, ax, ay, bx, by):
    """Metres from p to segment a-b, the nearest point, and its t (local equirectangular at p)."""
    k = math.cos(py * RAD)
    ax_, ay_, bx_, by_ = (ax - px) * k, ay - py, (bx - px) * k, by - py
    dx, dy = bx_ - ax_, by_ - ay_
    L = dx * dx + dy * dy
    t = max(0.0, min(1.0, -(ax_ * dx + ay_ * dy) / L)) if L else 0.0
    x, y = ax_ + t * dx, ay_ + t * dy
    return math.hypot(x, y) * M_PER_DEG, (px + x / k, py + y), t


class Index:
    """Segments of many lines in CELL-degree grid cells. owner: any value (the line's number in its list)."""

    def __init__(self):
        self.cells = defaultdict(list)
        self.segs = []  # (ax, ay, bx, by, bearing, owner)

    def add(self, coords, owner):
        for i in range(len(coords) - 1):
            (ax, ay), (bx, by) = coords[i], coords[i + 1]
            if ax == bx and ay == by:
                continue
            sid = len(self.segs)
            self.segs.append((ax, ay, bx, by, bearing(ax, ay, bx, by), owner))
            # The cells the segment passes through, sampled every third of a cell; near() reaches the neighbours.
            n = max(1, math.ceil(max(abs(bx - ax), abs(by - ay)) / (CELL / 3)))
            keys = {(math.floor((ay + (by - ay) * s / n) / CELL), math.floor((ax + (bx - ax) * s / n) / CELL)) for s in range(n + 1)}
            for key in keys:
                self.cells[key].append(sid)

    def near(self, x, y, tol, br=None):
        """[(owner, metres, segment id)] of segments within `tol` m of (x, y), running within ANGLE of `br` when given; one per segment."""
        ry = math.ceil(tol / (CELL * M_PER_DEG)) + 1
        rx = math.ceil(tol / (CELL * M_PER_DEG * max(0.05, math.cos(y * RAD)))) + 1
        cy, cx = math.floor(y / CELL), math.floor(x / CELL)
        seen, out = set(), []
        for dy in range(-ry + 1, ry):
            for dx in range(-rx + 1, rx):
                for sid in self.cells.get((cy + dy, cx + dx), ()):
                    if sid in seen:
                        continue
                    seen.add(sid)
                    ax, ay, bx, by, sb, owner = self.segs[sid]
                    if br is not None and turn(br, sb) > ANGLE:
                        continue
                    m = point_seg(x, y, ax, ay, bx, by)[0]
                    if m <= tol:
                        out.append((owner, m, sid))
        return out


def side(x, y, seg):
    ax, ay, bx, by = seg[:4]
    return (bx - ax) * (y - ay) - (by - ay) * (x - ax) > 0


# ---- inputs ----
def read_opl(lines):
    """OSM drivable ways from OPL with node locations: [(id, tags, [(lon, lat), ...])]."""
    unesc = lambda s: re.sub(r'%([0-9a-fA-F]+)%', lambda m: chr(int(m.group(1), 16)), s)
    out = []
    for line in lines:
        if not line.startswith('w'):
            continue
        parts = line.rstrip('\n').split(' ')
        fields = {p[0]: p[1:] for p in parts[1:] if p}
        tags = {}
        for kv in (fields.get('T') or '').split(','):
            if '=' in kv:
                k, v = kv.split('=', 1)
                tags[unesc(k)] = unesc(v)
        if not tags.get('highway') or tags['highway'] in NOT_FOR_VEHICLES:
            continue
        coords = [(float(m.group(1)), float(m.group(2))) for m in re.finditer(r'x(-?[\d.]+)y(-?[\d.]+)', fields.get('N') or '')]
        if len(coords) > 1:
            out.append((int(parts[0][1:]), tags, coords))
    return out


def tiger_sources(st, county_zips):
    """TIGER roads as sources: one per kept feature (one record per name per county)."""
    import tiger
    out = []
    for county, data in county_zips:
        for r in tiger.county_roads(data, county):
            for k, part in enumerate(r['parts']):
                if len(part) > 1:
                    out.append({'src': 'tiger', 'srcId': f"{county}:{r['tlid']}" + (f':{k}' if k else ''), 'mtfcc': r['mtfcc'],
                                'names': [r['name']] if r['name'] else [], 'refs': tiger_refs(st, r['name'], r['rttyp']), 'coords': part})
    return out


def dot_sources(st, roadbeds):
    out = []
    for i, x in enumerate(roadbeds):
        ref = map_ref(st, x['printed'])
        if ref:
            out.append({'src': 'dot', 'srcId': str(x.get('id', i)), 'names': [], 'refs': [ref], 'coords': [(lon, lat) for lat, lon in x['pts']]})
    return out


# ---- conflation ----
def new_id(key, used):
    while True:
        i = -(int(hashlib.sha1(key.encode()).hexdigest()[:13], 16) or 1)
        if i not in used:
            used.add(i)
            return i
        key += '+'


def snap(pt, osm_index, osm_lines):
    """pt moved onto OSM pavement within TOL_M: the nearest OSM node within SNAP_NODE_M, else the nearest point on a way; else pt."""
    x, y = pt
    hits = osm_index.near(x, y, TOL_M)
    if not hits:
        return pt
    best = None
    for _, _, sid in hits:
        ax, ay, bx, by = osm_index.segs[sid][:4]
        for nx, ny in ((ax, ay), (bx, by)):
            d = seg_len(x, y, nx, ny)
            if d <= SNAP_NODE_M and (best is None or d < best[0]):
                best = (d, (nx, ny))
    if best:
        return best[1]
    _, _, sid = min(hits, key=lambda h: h[1])
    ax, ay, bx, by = osm_index.segs[sid][:4]
    return point_seg(x, y, ax, ay, bx, by)[1]


def covered(s, line_index, lines_meta, src):
    """Whether a source sample lies on pavement already in the index (OSM ways, and new ways made before it)."""
    x, y, br = s[0], s[1], s[2]
    if line_index.near(x, y, TOL_M, br):
        return True
    wide = line_index.near(x, y, NEAR_SAME_M, br)
    if not wide:
        return False
    mine_n = {name_key(n) for n in src['names']}
    mine_r = {ref_key(r) for r in src['refs']}
    for owner, _, _ in wide:
        names, refs, hw = lines_meta[owner]
        if mine_n & names or mine_r & refs:
            return True
    if src.get('mtfcc') in HIGHWAY_MTFCC or src['src'] == 'dot':
        sides = {side(x, y, line_index.segs[sid]) for owner, _, sid in wide if lines_meta[owner][2] in DIVIDED}
        if len(sides) == 2:
            return True
    return False


def sub_line(coords, a, b):
    """The part of `coords` from position a to b, each (segment, t)."""
    def at(p):
        i, t = p
        (ax, ay), (bx, by) = coords[i], coords[i + 1]
        return (ax + (bx - ax) * t, ay + (by - ay) * t)
    pts = [at(a)] + [coords[i] for i in range(a[0] + 1, b[0] + 1)] + [at(b)]
    out = []
    for p in pts:
        if not out or p != out[-1]:
            out.append(p)
    return out


def new_pieces(src, line_index, lines_meta, osm_index, osm_lines, used):
    ss = samples(src['coords'])
    if not ss:
        return []
    cov = [covered(s, line_index, lines_meta, src) for s in ss]
    out, i, n = [], 0, len(ss)
    last = len(src['coords']) - 2
    while i < n:
        if cov[i]:
            i += 1
            continue
        j = i
        while j + 1 < n and not cov[j + 1]:
            j += 1
        length = sum(s[3] for s in ss[i:j + 1])
        if length >= MIN_NEW_M or (i == 0 and j == n - 1):
            # One sample into the covered part at each cut end, so the piece meets the OSM road it continues.
            a = (ss[i - 1][4], ss[i - 1][5]) if i > 0 else (0, 0.0)
            b = (ss[j + 1][4], ss[j + 1][5]) if j + 1 < n else (last, 1.0)
            geom = sub_line(src['coords'], a, b)
            geom[0], geom[-1] = snap(geom[0], osm_index, osm_lines), snap(geom[-1], osm_index, osm_lines)
            geom = [(round(x, 5), round(y, 5)) for x, y in geom]
            geom = [p for k, p in enumerate(geom) if k == 0 or p != geom[k - 1]]
            if len(geom) > 1:
                hw, service = CLASS.get(src.get('mtfcc'), (None, None))
                if hw is None:  # a DOT route: its network's class
                    r = (src['refs'] or [''])[0]
                    hw = 'motorway' if r.startswith('I ') else 'primary' if r.startswith('US ') else 'secondary'
                out.append({'id': new_id(f"{src['src']}:{src['srcId']}:{i}", used), 'geom': [list(p) for p in geom],
                            'names': list(src['names']), 'refs': list(src['refs']), 'class': hw, **({'service': service} if service else {}),
                            'src': src['src'], 'srcId': src['srcId']})
        i = j + 1
    return out


T0 = time.time()
def log(msg):
    print(f'  {time.time() - T0:7.0f} s  {msg}', file=sys.stderr, flush=True)


def conflate(st, osm, sources):
    """osm: [(id, tags, coords)]; sources: [{src, srcId, names, refs, coords, mtfcc?}] -> {'ways': [...], 'new': [...]}"""
    osm_lines = [c for _, _, c in osm]
    osm_meta = [({name_key(t['name'])} if t.get('name') else set(), {ref_key(r) for r in (t.get('ref') or '').split(';') if r.strip()}, t['highway'])
                for _, t, _ in osm]
    osm_index = Index()
    for k, c in enumerate(osm_lines):
        osm_index.add(c, k)
    # Pavement so far: OSM, then the new ways as they are made (same owner numbers as lines_meta).
    line_index, lines_meta, used = Index(), list(osm_meta), set()
    for k, c in enumerate(osm_lines):
        line_index.add(c, k)
    tiger_src = [s for s in sources if s['src'] == 'tiger']
    dot_src = [s for s in sources if s['src'] != 'tiger']
    new = []
    for s in tiger_src:
        new += new_pieces(s, osm_index, osm_meta, osm_index, osm_lines, used)
    log(f'{st}: {len(new)} new ways from {len(tiger_src)} TIGER roads')
    for w in new:
        lines_meta.append(({name_key(n) for n in w['names']}, {ref_key(r) for r in w['refs']}, w['class']))
        line_index.add([tuple(p) for p in w['geom']], len(lines_meta) - 1)
    # Values: every source line's names and refs, over OSM ways and the new TIGER ways.
    src_index = Index()
    for k, s in enumerate(sources):
        src_index.add(s['coords'], k)
    targets = [(w[0], w[1], w[2]) for w in osm] + [(None, {'name': '', 'ref': ''}, [tuple(p) for p in w['geom']]) for w in new]
    added = []
    for wid, tags, coords in targets:
        ss = samples(coords)
        total = sum(s[3] for s in ss)
        if not total:
            added.append(None)
            continue
        weight = defaultdict(float)
        for x, y, br, wgt, _, _ in ss:
            vals = set()
            for owner, _, _ in src_index.near(x, y, TOL_M, br):
                src = sources[owner]
                vals |= {('name', n) for n in src['names']} | {('ref', r) for r in src['refs']}
            for v in vals:
                weight[v] += wgt
        added.append({v for v, wt in weight.items() if wt >= SHARE * total})
    log(f'{st}: values matched over {len(targets)} ways')
    ways = []
    for (wid, tags, coords), vals in zip(osm, added[:len(osm)]):
        if not vals:
            continue
        have_n = {name_key(tags['name'])} if tags.get('name') else set()
        have_r = {ref_key(r) for r in (tags.get('ref') or '').split(';') if r.strip()}
        names = sorted({v for k, v in vals if k == 'name' and name_key(v) not in have_n}, key=lambda v: (name_key(v), v))
        refs = sorted({v for k, v in vals if k == 'ref' and ref_key(v) not in have_r})
        names = [n for k, n in enumerate(names) if k == 0 or name_key(n) != name_key(names[k - 1])]
        if not names and not refs:
            continue
        xs, ys = [c[0] for c in coords], [c[1] for c in coords]
        ways.append({'way': wid, 'box': [round(min(ys) - 0.0002, 5), round(min(xs) - 0.0002, 5), round(max(ys) + 0.0002, 5), round(max(xs) + 0.0002, 5)],
                     'names': names, 'refs': refs})
    for w, vals in zip(new, added[len(osm):]):
        for k, v in sorted(vals or ()):
            if k == 'ref' and ref_key(v) not in {ref_key(r) for r in w['refs']}:
                w['refs'].append(v)
            if k == 'name' and name_key(v) not in {name_key(n) for n in w['names']}:
                w['names'].append(v)
    for s in dot_src:
        made = new_pieces(s, line_index, lines_meta, osm_index, osm_lines, used)
        for w in made:
            lines_meta.append(({name_key(n) for n in w['names']}, {ref_key(r) for r in w['refs']}, w['class']))
            line_index.add([tuple(p) for p in w['geom']], len(lines_meta) - 1)
        new += made
    ways.sort(key=lambda e: e['way'])
    new.sort(key=lambda e: (e['src'], e['srcId'], e['id']))
    return {'ways': ways, 'new': new}


def write(out_dir, st, year, result, sources_note):
    body = {'state': st, 'year': year, 'sources': sources_note, **result}
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, f'{st}.json.gz')
    with open(path, 'wb') as f:
        f.write(gzip.compress(json.dumps(body, separators=(',', ':'), ensure_ascii=False).encode(), 9, mtime=0))
    return path


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('state')
    ap.add_argument('osm', help='OPL with node locations, or - for stdin')
    ap.add_argument('out')
    ap.add_argument('--tiger', help='folder of tl_<year>_<county>_roads.zip (default: download every county of the state)')
    ap.add_argument('--dot', help='saved DOT roadbeds [{printed, pts}] (default: fetch dot-recipes/<ST>.json)')
    ap.add_argument('--no-dot', action='store_true')
    a = ap.parse_args()
    st = a.state.upper()
    import tiger
    osm = read_opl(sys.stdin if a.osm == '-' else open(a.osm))
    zips = []
    if a.tiger:
        for f in sorted(os.listdir(a.tiger)):
            m = re.fullmatch(rf'tl_{tiger.YEAR}_(\d{{5}})_roads\.zip', f)
            if m and m.group(1).startswith(tiger.FIPS[st]):
                zips.append((m.group(1), open(os.path.join(a.tiger, f), 'rb').read()))
    else:
        for c in tiger.counties(tiger.FIPS[st]):
            zips.append((c, tiger.get(f'{tiger.BASE}tl_{tiger.YEAR}_{c}_roads.zip')))  # read in memory: nothing unpacked to disk
    log(f'{st}: {len(osm)} OSM ways, {len(zips)} TIGER county files')
    sources = tiger_sources(st, zips)
    del zips
    note = {'tiger': f'U.S. Census Bureau TIGER/Line {tiger.YEAR} roads (public domain)', 'osm': 'OpenStreetMap via Geofabrik (ODbL 1.0)'}
    import dot
    if a.dot or (not a.no_dot and os.path.exists(os.path.join(dot.HERE, 'dot-recipes', f'{st}.json'))):
        rb = json.load(open(a.dot)) if a.dot else dot.fetch_all(dot.recipe(st))
        sources += dot_sources(st, rb)
        if os.path.exists(os.path.join(dot.HERE, 'dot-recipes', f'{st}.json')):
            note['dot'] = dot.recipe(st)['url']
    result = conflate(st, osm, sources)
    path = write(a.out, st, tiger.YEAR, result, note)
    print(json.dumps({'state': st, 'osm_ways': len(osm), 'sources': len(sources), 'ways': len(result['ways']), 'new': len(result['new']),
                      'bytes': os.path.getsize(path)}))


if __name__ == '__main__':
    main()
