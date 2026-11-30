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
  A source sample is on our map where an OSM drivable way (any class) runs beside it within TOL_M. Else it is an OFFSET COPY of an OSM way
  (TIGER is often 40-150 m off in rural Louisiana), unless both are named and the names differ, or a local TIGER road lies beside a bigger
  OSM class (copyable): beside any such OSM way within NEAR_SAME_M (an alley or service drive,
  which lie beside other streets by design, only beside a way no TIGER line runs along); or, 60-150 m off, beside an OSM way no TIGER line
  runs along, when at least ORPHAN_SHARE of what the line lacks runs beside that one way and the way is at least half as long. A copy's
  names and numbers go to the OSM way it copies. A DOT line within NEAR_SAME_M of TIGER or OSM is that road (DOT lines are generalised).
  Every other run of samples is a road our map lacks: a new way, kept whatever its class, its name or its connections. At a cut it joins
  the pavement the next sample lies on (the nearest point, added as a vertex); at the line's own ends, OSM pavement within TOL_M (the
  nearest node within SNAP_NODE_M, else the nearest point); everywhere else it keeps TIGER's own vertices, so new ways meet each other at
  the nodes TIGER's lines share (a subdivision OSM lacks comes in whole and joined).
Memory: lines are cut into chunks of at most CHUNK_M and spooled to BLOCK-degree block files; each block is matched on its own, so a state
of any size fits a 7 GB runner (pass_osm, pass_sources, finish_ways).
No filtering: every source road and value is kept, and tile.mjs puts every class in the tiles.
"""
import argparse, gzip, hashlib, json, math, os, re, shutil, sys, time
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




# ---- streaming: every line cut into chunks of at most CHUNK_M, each spooled to the blocks it can reach ----
# A state is worked in BLOCK-degree blocks so Texas and California fit a 7 GB runner: a chunk is matched in the block holding its middle
# vertex (its home), against every chunk whose box lies within PAD of that block. A chunk is at most CHUNK_M long, so everything within
# FAR_M of any of its samples is there. Totals per OSM way (one way can be several chunks in several blocks) are added up at the end.
BLOCK = 0.25
CHUNK_M = 2000.0
PAD = 0.025  # > CHUNK_M + FAR_M, in degrees of latitude; longitude is padded by the same degrees, wider in metres
FAR_M = 150.0
ORPHAN_SHARE = 0.7  # of a line's uncovered length beside ONE unmatched OSM way, 60-150 m off, for it to be that way drawn offset
STRICT = {'S1730', 'S1640'}  # alleys and service drives lie beside other streets by design: only beside an unmatched way are they its copy
PARTS = 64
# A name along at least MIN_ALONG_M of a way is its name there too, whatever share of the way that is: OSM often runs one way across two TIGER
# roads (Abington Road carries Parish Rd 1108 for part of its length). Names only: a number marks a route, and a way under a number the route
# leaves halfway would send the router down the rest of it.
MIN_ALONG_M = 200.0
# Class guard: a road a truck enters only at interchanges (an Interstate, a Kentucky parkway, TIGER's primary roads) never lends its name or
# number to a local street that merely runs beside it (KYTC's HR 9006 line lies within 30 m of Car Wash Road, Francis Drive, Spriggs Street
# and Ousley Drive in Floyd and Knott counties), nor a local street its name to a freeway. Across that gap a value counts only on a way at
# least GUARD_LONG_M long that runs beside the source for GUARD_SHARE of its length.
LIMITED_WAYS = {'motorway', 'motorway_link', 'trunk', 'trunk_link'}
LOCAL_WAYS = {'residential', 'unclassified', 'service', 'track', 'living_street', 'road', 'busway', 'escape'}
LIMITED_REF = re.compile(r'^(?:I|WK|BG|JC|AU|HR|LN|NP|GR|PP|CU|MP|DB) \d')
GUARD_LONG_M = 1000.0
GUARD_SHARE = 0.8


def tier(src):
    """'limited', 'major' or 'local' for a source line (record or dict with s/m/rf)."""
    if src.get('m') in ('S1100', 'S1630') or any(LIMITED_REF.match(r) for r in src.get('rf', ())):
        return 'limited'
    return 'major' if src.get('m') == 'S1200' or src.get('s') == 'dot' else 'local'


def guarded(src, highway):
    """Whether the source's values reach a way of this class only by the long-and-parallel rule."""
    t = tier(src)
    return (t == 'limited' and highway in LOCAL_WAYS) or (t == 'local' and highway in LIMITED_WAYS)


def chunked(coords):
    out, cur, L = [], [coords[0]], 0.0
    for p in coords[1:]:
        if p == cur[-1]:
            continue
        d = seg_len(cur[-1][0], cur[-1][1], p[0], p[1])
        if L + d > CHUNK_M and len(cur) > 1:
            out.append(cur)
            cur, L = [cur[-1]], 0.0
        cur.append(p)
        L += d
    if len(cur) > 1:
        out.append(cur)
    return out


def flat(coords):
    return [round(v, 6) for p in coords for v in p]


def unflat(g):
    return [(g[i], g[i + 1]) for i in range(0, len(g), 2)]


def block_of(x, y):
    return f'{math.floor(y / BLOCK)}_{math.floor(x / BLOCK)}'


class Spool:
    """Files of JSON lines by key, appended in batches."""

    def __init__(self, d):
        self.d, self.buf, self.n = d, defaultdict(list), 0
        os.makedirs(d, exist_ok=True)

    def put(self, key, rec):
        line = json.dumps(rec, separators=(',', ':'), ensure_ascii=False) + '\n'
        self.buf[key].append(line)
        self.n += len(line)
        if self.n > 100e6:
            self.flush()

    def spread(self, rec, coords):
        xs, ys = [c[0] for c in coords], [c[1] for c in coords]
        for r in range(math.floor((min(ys) - PAD) / BLOCK), math.floor((max(ys) + PAD) / BLOCK) + 1):
            for c in range(math.floor((min(xs) - PAD) / BLOCK), math.floor((max(xs) + PAD) / BLOCK) + 1):
                self.put(f'{r}_{c}', rec)

    def flush(self):
        for k, lines in self.buf.items():
            with open(os.path.join(self.d, f'{k}.jsonl'), 'a', encoding='utf-8') as f:
                f.write(''.join(lines))
        self.buf.clear()
        self.n = 0

    def keys(self):
        self.flush()
        return sorted(f[:-6] for f in os.listdir(self.d) if f.endswith('.jsonl'))

    def read(self, key):
        p = os.path.join(self.d, f'{key}.jsonl')
        if not os.path.exists(p):
            return []
        with open(p, encoding='utf-8') as f:
            return [json.loads(l) for l in f]


def read_opl(lines):
    """OSM drivable ways from OPL with node locations, one at a time: (id, tags, [(lon, lat), ...])."""
    unesc = lambda s: re.sub(r'%([0-9a-fA-F]+)%', lambda m: chr(int(m.group(1), 16)), s)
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
            yield int(parts[0][1:]), tags, coords


def tiger_sources(st, county_zips):
    """TIGER roads as sources, county by county: one per kept feature (one record per name per county)."""
    import tiger
    for county, data in county_zips:
        for r in tiger.county_roads(data, county):
            for k, part in enumerate(r['parts']):
                if len(part) > 1:
                    yield {'src': 'tiger', 'srcId': f"{county}:{r['tlid']}" + (f':{k}' if k else ''), 'mtfcc': r['mtfcc'],
                           'names': [r['name']] if r['name'] else [], 'refs': tiger_refs(st, r['name'], r['rttyp']), 'coords': part}


def dot_sources(st, roadbeds):
    for i, x in enumerate(roadbeds):
        ref = map_ref(st, x['printed'])
        if ref:
            yield {'src': 'dot', 'srcId': str(x.get('id', i)), 'names': [], 'refs': [ref], 'coords': [(lon, lat) for lat, lon in x['pts']]}


def spool_inputs(st, osm, sources, work):
    """Phase 1: OSM ways and source lines, as chunks, into the block files. Returns the number of OSM ways."""
    blocks = Spool(os.path.join(work, 'blocks'))
    n = 0
    for wid, tags, coords in osm:
        cs = chunked(coords)
        nk = [name_key(tags['name'])] if tags.get('name') else []
        rk = sorted({ref_key(r) for r in (tags.get('ref') or '').split(';') if r.strip()})
        for ci, c in enumerate(cs):
            blocks.spread({'k': 'o', 'l': n, 'c': ci, 'n': len(cs), 'w': wid, 'h': tags['highway'], 'nk': nk, 'rk': rk, 'g': flat(c)}, c)
        n += 1
    m = 0
    for s in sources:
        cs = chunked([tuple(p) for p in s['coords']])
        for ci, c in enumerate(cs):
            blocks.spread({'k': 's', 'l': m, 'c': ci, 'n': len(cs), 's': s['src'], 'i': s['srcId'], 'm': s.get('mtfcc', ''),
                           'nm': s['names'], 'rf': s['refs'], 'g': flat(c)}, c)
        m += 1
    log(f'{st}: {n} OSM ways, {m} source lines spooled')
    return blocks, n


def load(blocks, key):
    osm, src = [], []
    for r in blocks.read(key):
        r['g'] = unflat(r['g'])
        r['home'] = block_of(*r['g'][len(r['g']) // 2]) == key
        (osm if r['k'] == 'o' else src).append(r)
    return osm, src


def index(lines):
    ix = Index()
    for k, r in enumerate(lines):
        ix.add(r['g'], k)
    return ix


def nearest_point(ix, hits, x, y):
    _, _, sid = min(hits, key=lambda h: h[1])
    ax, ay, bx, by = ix.segs[sid][:4]
    return point_seg(x, y, ax, ay, bx, by)[1]


def pass_osm(blocks, keys, n_osm, parts):
    """Phase 2: each OSM chunk's length, how much of it TIGER runs along, and each source value along it (spooled per way). Returns
    `matched`: the OSM ways TIGER runs along for at least SHARE of their length (a way TIGER misses is one a TIGER line may be an offset copy of)."""
    matched, multi = bytearray(n_osm), {}
    for key in keys:
        osm, src = load(blocks, key)
        if not any(o['home'] for o in osm):
            continue
        six = index(src)
        for o in osm:
            if not o['home']:
                continue
            nk, rk = set(o['nk']), set(o['rk'])
            tot, tcov, vw = 0.0, 0.0, defaultdict(float)
            for x, y, br, w, _, _ in samples(o['g']):
                tot += w
                vals, tig = set(), False
                for k in {h[0] for h in six.near(x, y, TOL_M, br)}:
                    s = src[k]
                    tig = tig or s['s'] == 'tiger'
                    g = '!' if guarded(s, o['h']) else ''  # '!': across the class gap (finish_ways)
                    vals |= {('n' + g, v) for v in s['nm'] if name_key(v) not in nk} | {('r' + g, v) for v in s['rf'] if ref_key(v) not in rk}
                if tig:
                    tcov += w
                for v in vals:
                    vw[v] += w
            xs, ys = [p[0] for p in o['g']], [p[1] for p in o['g']]
            parts.put(str(o['l'] % PARTS), {'l': o['l'], 'w': o['w'], 'nk': o['nk'], 'rk': o['rk'], 't': tot, 'b': [min(ys), min(xs), max(ys), max(xs)],
                                            'v': [[k, v, w] for (k, v), w in vw.items()]})
            if o['n'] == 1:
                matched[o['l']] = tcov >= SHARE * tot
            else:
                a = multi.setdefault(o['l'], [0.0, 0.0])
                a[0] += tcov
                a[1] += tot
    for lid, (c, t) in multi.items():
        matched[lid] = c >= SHARE * t
    return matched


def snap(pt, ix):
    """The point on OSM pavement within TOL_M of pt where a new way joins it: the nearest OSM node within SNAP_NODE_M, else the nearest
    point on a way; None when there is none."""
    x, y = pt
    hits = ix.near(x, y, TOL_M)
    if not hits:
        return None
    best = None
    for _, _, sid in hits:
        ax, ay, bx, by = ix.segs[sid][:4]
        for nx, ny in ((ax, ay), (bx, by)):
            d = seg_len(x, y, nx, ny)
            if d <= SNAP_NODE_M and (best is None or d < best[0]):
                best = (d, (nx, ny))
    return best[1] if best else nearest_point(ix, hits, x, y)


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


def new_id(key, used):
    while True:
        i = -(int(hashlib.sha1(key.encode()).hexdigest()[:13], 16) or 1)
        if i not in used:
            used.add(i)
            return i
        key += '+'


def copyable(s, o):
    """Whether a source line can be an offset copy of OSM way o at all: not when both carry a name and the names differ (Olivier Ave 43 m
    from Oak Tree Road, Eugene Evans Rd 52 m from Lewis Evans Road: two roads), nor a local road beside a bigger class (an unnamed S1400
    48 m from Natchitoches Highway is a side road, not the highway drawn off)."""
    if s['nm'] and o['nk'] and not ({name_key(n) for n in s['nm']} & set(o['nk'])):
        return False
    return not (s['s'] == 'tiger' and s['m'] not in ('S1100', 'S1200', 'S1630') and o['h'] not in LOCAL_WAYS)


def pass_sources(blocks, keys, matched, dup, new_out, stats):
    """Phase 3: each source chunk's samples: on OSM pavement (within TOL_M, same bearing), an offset copy of an OSM way (dup: its values go
    to that way), or not on our map: a new way, joined to OSM where it meets it and to the other new ways through the vertices TIGER's
    lines share."""
    used = set()
    for key in keys:
        osm, src = load(blocks, key)
        if not any(s['home'] for s in src):
            continue
        oix, six = index(osm), index(src)
        tix = index([s for s in src if s['s'] == 'tiger'])
        length, hw_of = defaultdict(float), {o['l']: o['h'] for o in osm}
        for o in osm:
            length[o['l']] += sum(seg_len(*o['g'][i], *o['g'][i + 1]) for i in range(len(o['g']) - 1))
        for s in src:
            if not s['home']:
                continue
            ss = samples(s['g'])
            if not ss:
                continue
            state, link = [None] * len(ss), [None] * len(ss)  # 'c' on OSM, ('d', lid) its copy, ('?', lid) maybe its copy, None not on our map
            for i, (x, y, br, w, _, _) in enumerate(ss):
                h = oix.near(x, y, TOL_M, br)
                if h:
                    state[i], link[i] = 'c', nearest_point(oix, h, x, y)
                    continue
                if s['s'] == 'dot' and (tix.near(x, y, NEAR_SAME_M, br) or oix.near(x, y, NEAR_SAME_M, br)):
                    state[i] = 'c'  # a DOT line beside TIGER's or OSM's: generalised, not a road of its own
                    continue
                h = [q for q in oix.near(x, y, NEAR_SAME_M, br) if copyable(s, osm[q[0]]) and (s['m'] not in STRICT or not matched[osm[q[0]]['l']])]
                if h:
                    q = min(h, key=lambda q: q[1])
                    state[i], link[i] = ('d', osm[q[0]]['l']), nearest_point(oix, [q], x, y)
                    continue
                h = [q for q in oix.near(x, y, FAR_M, br) if copyable(s, osm[q[0]]) and not matched[osm[q[0]]['l']]]
                if h:
                    q = min(h, key=lambda q: q[1])
                    state[i], link[i] = ('?', osm[q[0]]['l']), nearest_point(oix, [q], x, y)
            # 60-150 m: a copy only when most of what OSM lacks here runs beside ONE unmatched way, about as long.
            open_w = sum(w for (_, _, _, w, _, _), st in zip(ss, state) if st is None or st[0] == '?')
            cand = defaultdict(float)
            for (_, _, _, w, _, _), st in zip(ss, state):
                if st and st[0] == '?':
                    cand[st[1]] += w
            ok = {lid for lid, w in cand.items() if w >= ORPHAN_SHARE * open_w and length[lid] >= 0.5 * w}
            for i, st in enumerate(state):
                if st and st[0] == '?':
                    state[i] = ('d', st[1]) if st[1] in ok else None
                    if state[i] is None:
                        link[i] = None
            for (_, _, _, w, _, _), st in zip(ss, state):
                if st and st[0] == 'd':
                    stats['dup_m'] += w
                    g = '!' if guarded(s, hw_of[st[1]]) else ''
                    for v in [('n' + g, v) for v in s['nm']] + [('r' + g, v) for v in s['rf']]:
                        dup[st[1]][v] += w
            # Runs not on our map: new ways.
            i, n, last = 0, len(ss), len(s['g']) - 2
            while i < n:
                if state[i] is not None:
                    i += 1
                    continue
                j = i
                while j + 1 < n and state[j + 1] is None:
                    j += 1
                run = sum(q[3] for q in ss[i:j + 1])
                if run >= MIN_NEW_M or (i == 0 and j == n - 1) or (i == 0 and s['c'] > 0) or (j == n - 1 and s['c'] < s['n'] - 1):
                    a = (ss[i - 1][4], ss[i - 1][5]) if i > 0 else (0, 0.0)
                    b = (ss[j + 1][4], ss[j + 1][5]) if j + 1 < n else (last, 1.0)
                    geom = sub_line(s['g'], a, b)
                    # Joined to OSM: at a cut, onto the pavement the next sample lies on (or the way it is a copy of); at the line's own
                    # ends, onto OSM pavement within TOL_M. A chunk's inner end is the next chunk's first vertex, as are TIGER's junctions.
                    head = link[i - 1] if i > 0 else (snap(geom[0], oix) if s['c'] == 0 else None)
                    tail = link[j + 1] if j + 1 < n else (snap(geom[-1], oix) if s['c'] == s['n'] - 1 else None)
                    geom = ([head] if head else []) + geom + ([tail] if tail else [])
                    geom = [(round(x, 5), round(y, 5)) for x, y in geom]
                    geom = [p for k, p in enumerate(geom) if k == 0 or p != geom[k - 1]]
                    if len(geom) > 1:
                        # Every source's names and numbers along at least SHARE of the piece (a DOT number on a TIGER-only road).
                        pw, vw = 0.0, defaultdict(float)
                        for x, y, br, w, _, _ in ss[i:j + 1]:
                            pw += w
                            got = set()
                            for k in {h[0] for h in six.near(x, y, TOL_M, br)}:
                                got |= {('n', v) for v in src[k]['nm']} | {('r', v) for v in src[k]['rf']}
                            for v in got:
                                vw[v] += w
                        names, refs = list(s['nm']), list(s['rf'])
                        for (kind, v), w in sorted(vw.items()):
                            if w >= SHARE * pw:
                                if kind == 'n' and name_key(v) not in {name_key(q) for q in names}:
                                    names.append(v)
                                if kind == 'r' and ref_key(v) not in {ref_key(q) for q in refs}:
                                    refs.append(v)
                        hw, service = CLASS.get(s['m'], (None, None))
                        if hw is None:  # a DOT route: its network's class
                            r0 = (refs or [''])[0]
                            hw = 'motorway' if r0.startswith('I ') else 'primary' if r0.startswith('US ') else 'secondary'
                        sid = s['i'] + (f'#{s["c"]}' if s['n'] > 1 else '')
                        new_out.put('new', {'id': new_id(f"{s['s']}:{sid}:{i}", used), 'geom': [list(p) for p in geom], 'names': names, 'refs': refs,
                                            'class': hw, **({'service': service} if service else {}), 'src': s['s'], 'srcId': sid})
                i = j + 1


def finish_ways(parts, dup):
    """Phase 4: per OSM way, the source values along at least SHARE of its length (directly, or as the way a copy runs beside)."""
    ways = []
    for key in parts.keys():
        agg = {}
        for r in parts.read(key):
            a = agg.setdefault(r['l'], {'w': r['w'], 'nk': set(r['nk']), 'rk': set(r['rk']), 't': 0.0, 'b': list(r['b']), 'v': defaultdict(float)})
            a['t'] += r['t']
            a['b'] = [min(a['b'][0], r['b'][0]), min(a['b'][1], r['b'][1]), max(a['b'][2], r['b'][2]), max(a['b'][3], r['b'][3])]
            for k, v, w in r['v']:
                a['v'][(k, v)] += w
        for lid, a in agg.items():
            for (k, v), w in dup.get(lid, {}).items():
                if (k[0] == 'n' and name_key(v) not in a['nk']) or (k[0] == 'r' and ref_key(v) not in a['rk']):
                    a['v'][(k, v)] += w
            t = a['t']
            def ok(k, w):
                if k.endswith('!'):
                    return t >= GUARD_LONG_M and w >= GUARD_SHARE * t
                return w >= SHARE * t or (k == 'n' and w >= MIN_ALONG_M)
            vals = [(k[0], v) for (k, v), w in a['v'].items() if t and ok(k, w)]
            names = sorted({v for k, v in vals if k == 'n'}, key=lambda v: (name_key(v), v))
            names = [x for i, x in enumerate(names) if i == 0 or name_key(x) != name_key(names[i - 1])]
            refs = sorted({v for k, v in vals if k == 'r'})
            refs = [x for i, x in enumerate(refs) if i == 0 or ref_key(x) != ref_key(refs[i - 1])]
            if names or refs:
                s, w, n, e = a['b']
                ways.append({'way': a['w'], 'box': [round(s - 0.0002, 5), round(w - 0.0002, 5), round(n + 0.0002, 5), round(e + 0.0002, 5)],
                             'names': names, 'refs': refs})
    ways.sort(key=lambda e: e['way'])
    return ways


T0 = time.time()
def log(msg):
    print(f'  {time.time() - T0:7.0f} s  {msg}', file=sys.stderr, flush=True)


def conflate(st, osm, sources, work):
    """osm: iterable of (id, tags, coords); sources: iterable of {src, srcId, names, refs, coords, mtfcc?} -> {'ways': [...], 'new': [...]},
    in bounded memory (spooled through `work`)."""
    blocks, n_osm = spool_inputs(st, osm, sources, work)
    keys = blocks.keys()
    parts = Spool(os.path.join(work, 'parts'))
    matched = pass_osm(blocks, keys, n_osm, parts)
    log(f'{st}: OSM ways measured in {len(keys)} blocks')
    dup, new_out, stats = defaultdict(lambda: defaultdict(float)), Spool(os.path.join(work, 'new')), defaultdict(float)
    pass_sources(blocks, keys, matched, dup, new_out, stats)
    new = sorted(new_out.read('new') if new_out.keys() else [], key=lambda e: (e['src'], e['srcId'], e['id']))
    log(f'{st}: {len(new)} new ways; {stats["dup_m"] / 1000:.0f} km of source lines read as offset copies of OSM ways')
    ways = finish_ways(parts, dup)
    log(f'{st}: {len(ways)} OSM ways named or numbered')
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
    ap.add_argument('--tiger', help='folder of tl_<year>_<county>_roads.zip (default: download every county of the state, one at a time)')
    ap.add_argument('--dot', help='saved DOT roadbeds [{printed, pts}] (default: fetch dot-recipes/<ST>.json)')
    ap.add_argument('--no-dot', action='store_true')
    ap.add_argument('--work', help='scratch folder (default: <out>/<ST>-work, removed at the end)')
    a = ap.parse_args()
    st = a.state.upper()
    import tiger, dot
    work = a.work or os.path.join(a.out, f'{st}-work')
    shutil.rmtree(work, ignore_errors=True)

    def zips():
        if a.tiger:
            for f in sorted(os.listdir(a.tiger)):
                m = re.fullmatch(rf'tl_{tiger.YEAR}_(\d{{5}})_roads\.zip', f)
                if m and m.group(1).startswith(tiger.FIPS[st]):
                    yield m.group(1), open(os.path.join(a.tiger, f), 'rb').read()
        else:
            for c in tiger.counties(tiger.FIPS[st]):
                yield c, tiger.get(f'{tiger.BASE}tl_{tiger.YEAR}_{c}_roads.zip')  # read in memory, one county at a time: nothing unpacked

    note = {'tiger': f'U.S. Census Bureau TIGER/Line {tiger.YEAR} roads (public domain)', 'osm': 'OpenStreetMap via Geofabrik (ODbL 1.0)'}
    has_recipe = os.path.exists(os.path.join(dot.HERE, 'dot-recipes', f'{st}.json'))
    if has_recipe:
        note['dot'] = dot.recipe(st)['url']
    def sources():
        yield from tiger_sources(st, zips())
        if a.dot:
            yield from dot_sources(st, json.load(open(a.dot)))
        elif has_recipe and not a.no_dot:
            yield from dot_sources(st, dot.fetch_all(dot.recipe(st)))
    osm = read_opl(sys.stdin if a.osm == '-' else open(a.osm))
    result = conflate(st, osm, sources(), work)
    path = write(a.out, st, tiger.YEAR, result, note)
    shutil.rmtree(work, ignore_errors=True)
    print(json.dumps({'state': st, 'ways': len(result['ways']), 'new': len(result['new']), 'bytes': os.path.getsize(path)}))


if __name__ == '__main__':
    main()
