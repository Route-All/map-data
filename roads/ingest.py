#!/usr/bin/env python3
"""
Ingest everything (owner, 2026-11-30): every road a car can drive, in every state, with every name and number any source gives it. "No more
misses." OSM way 12640110 near Ville Platte, LA is "Whiteville Road", ref "LA 29"; LaDOTD and the Census call it Cabot Rd, LA 3247, and a
permit printing "LA-3247 > Cabot Rd" could not be built on our map.

  python3 ingest.py <ST> <osm.opl | -> <out dir> [--tiger <dir of tl_<year>_<county>_roads.zip>] [--dot <roadbeds.json> | --no-dot]

reads one state's OpenStreetMap highways (OPL with node locations, as build.sh makes them:
`osmium tags-filter <pbf> w/highway w/waterway w/railway -o hw.pbf && osmium add-locations-to-ways hw.pbf -f opl -o -`), the Census Bureau's TIGER/Line roads
(tiger.py: every county zip, downloaded unless --tiger names a folder of them) and the state DOT's route network (dot.py, from
dot-recipes/<ST>.json, unless --dot names a saved [{printed, pts}] file), and writes <out dir>/<ST>.json.gz: gzip JSON lines, mtime 0, a
header { state, year, format: "ingest-jsonl-2", sources }, then one OSM way entry or new way per line:

  { way, len, first, box, names, refs, at? }            an OSM way, and the names / numbers it lacks (`at`: value -> [[from, to] m], its
                                                         spans along the way from `first`, its first node, when not the whole way)
  { id, geom, names, refs, class, service?, src, srcId } a road no OSM way covers

- way entries: OSM ways a source runs along, with every source name / number the way's own `name` / `ref` (what the tiles index) lacks.
  `box` [south, west, north, east] is the way's extent at ingest time, padded ~20 m: tile.mjs and names.py apply an entry only while
  every point of the way still lies inside it (a later OSM merge that stretches the id onto other pavement turns it into a no-op).
- new ways: source roads (pieces of them) no OSM way runs along: their own geometry, with a synthetic id that cannot collide with OSM's.
  ids are negative: -(first 52 bits of SHA-1 of "<ST>:<src>:<stable source id>:<piece's first point>:<piece's last point>"; TIGER's
  LINEARID, a DOT route's number), the same on every rerun and unique inside the file. [[lon, lat], ...] at 5 decimals.

Matching is line to line, never point to nearest (a point pass once tied I-10 to a cross street). Both lines are sampled every STEP_M
(midpoints of equal cuts of each segment, weighted by length); a sample counts where a segment of the other line lies within TOL_M and runs
within ANGLE degrees of the same bearing (either direction).
  Each source sample goes to ONE OSM way: the nearest it can run on. A way takes a number its samples cover for SHARE of its length; a
  name for SHARE or MIN_ALONG_M, and only where TIGER does not confirm the way's own different name on the same stretch (a TIGER street
  drawn a block off is another street); across a class gap (guard_m: an Interstate onto anything not a freeway, a US or state route onto
  a local way, a local name onto a freeway) only on a way GUARD[...] long, covered for GUARD_SHARE of it.
  A source sample is on our map where an OSM drivable way (any class) runs beside it within TOL_M. Else it is an OFFSET COPY of an OSM way
  (TIGER is often 40-150 m off in rural Louisiana), unless both are named and the names differ, or a local TIGER road lies beside a bigger
  OSM class (copyable): beside any such OSM way within NEAR_SAME_M (an alley or service drive,
  which lie beside other streets by design, only beside a way no TIGER line runs along); or, 60-150 m off, beside an OSM way no TIGER line
  runs along, when at least ORPHAN_SHARE of what the line lacks runs beside that one way and the way is at least half as long. A copy's
  names and numbers go to the OSM way it copies. A DOT line within NEAR_SAME_M of TIGER or OSM is that road (DOT lines are generalised).
  Every other run of samples is a road our map lacks: a new way, kept whatever its class, its name or its connections. At a cut it joins
  the pavement the next sample lies on (the nearest point, added as a vertex); at the line's own ends, OSM pavement within LINK_M (the
  nearest node within SNAP_NODE_M, else the nearest point); never across water or rail, onto a bridge, tunnel or other layer, or (for a
  road that is not one) onto a freeway (joinable, crosses); everywhere else it keeps TIGER's own vertices, so new ways meet each other at
  the nodes TIGER's lines share (a subdivision OSM lacks comes in whole and joined).
Accuracy (owner, 2026-12-01: a Google check of 76 additions found 19 wrong; precision beats recall, when in doubt nothing is added), on top
of the above (finish_ways new_why; coverage.json `refused_by_rule` counts what each rule alone refused):
  1 a number only where its line runs along ALONG_ALL (80%) of the way, same bearing (unless OSM's own name says the number: County Road 88);
  2 never a number that contradicts OSM's own: the same number as another variant (US 62 onto US 62B), a plain number of a network the way
    carries only as a variant (US 412 onto it), another county number;
    nor a number OSM marks retired on the way (old_ref, any spelling) unless a current name says it (not old_name, not "Old Highway 90"),
    nor any route number on a ramp (*_link) unless the ramp's own ref says it (MoPac's ramp to US 183 is not US 183);
  3 never a name that is a suffix or 1-2 letter variant of an OSM name within CARRIER_M (Oak St / Oak Drive, Welness / Wellness);
  4 on a way OSM names, only OSM's own name spelled another way (Bragaw St / South Bragaw Street), or another name when a DOT number OSM lacks
    is added to the way too (Cabot Rd with LA 3247 on Whiteville Road);
  5 on an unnamed way, a name only on a class of residential or above (no service, track, link or median crossing under MIN_UNNAMED_M), from
    a TIGER road line (S1100-S1400) along 80% of it, that looks like a street (a street-type word, or an S1100/S1200 line);
  6 no number from a TIGER name with a fraction, decimal, slash or lone letter ("County Road 43 1/10" gave "CR 12", "Parish Rd 217 C" PR 217);
    a county or parish number only when two sources say it (TIGER and the DOT, or OSM's own name or ref) and no number one off lies within
    NEAR_SAME_M, nor the same with a letter within CARRIER_M (round 2: Lee Road 897 beside County Road 896);
  7 every TIGER name needs ADDR_NEED distinct National Address Database addresses on it (the same base, and the same suffix and direction
    where both have one) whose nearest street is the way (nad.py extract: NAD_DIR/<ST>.csv.gz; a state without one fails unless
    NAD_OPTIONAL lists it, and then gets no TIGER names). New ways (not routed) get rules 6 and 7 too, by the addresses nearest them.
  9 never a value ingest-refuse.json refuses on that way (hand-kept, with its source): a source line wrong in a way no rule can tell from
    a true one (TIGER's WI 26 on US 151 past the Waupun exit gore, where WisDOT's layer, one number per segment, cannot confirm it).
Memory: lines are cut into chunks of at most CHUNK_M and spooled to BLOCK-degree block files; each block is matched on its own, so a state
of any size fits a 7 GB runner (pass_osm, pass_sources, finish_ways).
New ways are stored in the file but kept out of the tiles (tile.mjs ROUTE_NEW_WAYS=false); only values that pass the rules above reach them.
"""
import argparse, gzip, hashlib, json, math, os, re, shutil, sys, time
from collections import defaultdict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

STEP_M = 10.0
TOL_M = 25.0
ANGLE = 30.0
SHARE = 0.5
MIN_NEW_M = 30.0
ALONG_ALL = 0.8  # a number, or a name on an unnamed way, only where its line runs along this share of the way (owner, 2026-12-01)
MIN_UNNAMED_M = 60.0  # an unnamed link or median crossing shorter than this never takes a name
NAME_CLASSES = {'motorway', 'trunk', 'primary', 'secondary', 'tertiary', 'unclassified', 'residential', 'living_street',
                'motorway_link', 'trunk_link', 'primary_link', 'secondary_link', 'tertiary_link'}  # residential or above: never service or track
ROAD_MTFCC = {'S1100', 'S1200', 'S1400'}  # TIGER roads; not trails, ramps, drives, alleys, private or parking roads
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


FRACTION = re.compile(r'\d\s*[./]\s*\d')
LONE_LETTER = re.compile(r'[0-9]\s+[A-Z]$', re.I)  # "Parish Rd 217 C" (or 217 E) is not Parish Rd 217 (Google: its neighbour is)
_TIGER_NUM = re.compile(r'(?<![\d-])(\d+)([A-Z]?)\b(?![-/.]\d)(?:\s+(Bus|Business|Byp|Bypass|Alt|Truck|Spur|Conn|Loop)\b)?', re.I)  # not "2-25", "12 1/2"


def tiger_refs(st, name, rttyp):
    """The route number a TIGER road name says: "State Rte 1170" (RTTYP S) -> "LA 1170", "US Hwy 167 Bus" (U) -> "US 167 Business",
    "I- 49" (I) -> "I 49", "Hwy 65" (U) -> "US 65", "Co Rd 12" (C) -> "CR 12", "Parish Rd 859" (C) -> "PR 859", "Co Rd HH" (C) -> "CR HH",
    "Farm to Market Rd 123" -> "FM 123". RTTYP M (common name) / O: none. The FULLNAME itself is always kept as a name too."""
    if rttyp not in ('I', 'U', 'S', 'C') or not name:
        return []
    if FRACTION.search(name) or LONE_LETTER.search(name):
        # "County Road 43 1/10", "Co Rd 43.12": no number of its own (the digits after the mark became "CR 12" / "CR 6"; owner, 2026-12-01);
        # nor "Parish Rd 217 C" (it became PR 217, the road beside it)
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


# ---- accuracy rules (owner, 2026-12-01: a Google check of 76 additions found 19 wrong; precision beats recall) ----
# Street-type words (name_key spelling). A name on an unnamed way must carry one (or come from a TIGER S1100/S1200 line): "Arnold Gulch" is a
# creek, "Dtc" an office park. Also the suffix that tells Oak St from Oak Dr.
STREET_TYPES = {'RD', 'ST', 'AVE', 'DR', 'LN', 'BLVD', 'HWY', 'CT', 'CIR', 'PL', 'PKWY', 'TRL', 'TER', 'CV', 'RTE', 'EXPY', 'FWY', 'SQ', 'XING',
                'BRG', 'BR', 'EXD', 'WAY', 'LOOP', 'RUN', 'PASS', 'PIKE', 'ROW', 'PATH', 'ALY', 'BND', 'BYP', 'CSWY', 'CRES', 'TPKE', 'TRCE', 'SPUR',
                'CON', 'WALK', 'PLZ', 'GRV', 'HOLW', 'RDG', 'VW', 'CALLE', 'CAMINO', 'VIA', 'PASEO'}
_SAME_TYPE = {'BR': 'BRG', 'SPR': 'SPUR', 'ALLEY': 'ALY', 'THROUGHWAY': 'THRUWAY', 'ACCESS': 'ACC', 'BL': 'BLVD', 'CONNECTOR': 'CON', 'CONN': 'CON', 'JUNIOR': 'JR', 'BRIDGE': 'BRG'}
DIRECTIONS = {'N', 'S', 'E', 'W', 'NE', 'NW', 'SE', 'SW'}
_DIRS = DIRECTIONS | {'CO'}  # and "County": Polk Road 418 is Polk County Road 418
# Ordinal words as numbers (nad.py uses the same table): Third = 3RD, Thirteenth = 13TH.
ORDINAL = {w: f'{i}{"TH" if 10 <= i % 100 <= 20 else {1: "ST", 2: "ND", 3: "RD"}.get(i % 10, "TH")}' for i, w in enumerate(
    'FIRST SECOND THIRD FOURTH FIFTH SIXTH SEVENTH EIGHTH NINTH TENTH ELEVENTH TWELFTH THIRTEENTH FOURTEENTH FIFTEENTH SIXTEENTH SEVENTEENTH '
    'EIGHTEENTH NINETEENTH TWENTIETH'.split(), 1)}


def name_parts(key):
    """A name key's base (no street type, direction or "County"; ordinals as numbers; spaces dropped: White Tail = Whitetail) and its types."""
    toks = [_SAME_TYPE.get(t, ORDINAL.get(t, t)) for t in key.split()]
    return ''.join(t for t in toks if t not in STREET_TYPES and t not in _DIRS), {t for t in toks if t in STREET_TYPES}


def same_name(a, b):
    """Two name keys for one name: South Bragaw Street / Bragaw St, Woodsedge / Woodsedge Road, 3rd Street / Third St. A suffix and a
    direction must agree where both names have one (S Main St is not N Main St, Oak Dr not Oak St)."""
    if a.replace(' ', '') == b.replace(' ', ''):
        return True  # River Walk Drive
    (ba, ta), (bb, tb) = name_parts(a), name_parts(b)
    da, db = DIRECTIONS.intersection(a.split()), DIRECTIONS.intersection(b.split())
    return bool(ba) and ba == bb and (not ta or not tb or ta == tb) and (not da or not db or da == db)


def near_miss(a, b):
    """Name key a is a TIGER variant of OSM's b, not its own name: the same base under another suffix (Oak St / Oak Drive, Gold Eagle Rd /
    Drive) or a base 1-2 letters off (Welness / Wellness, Clare / Clark; 1 under 7 letters, none under 4). Numbers must match (39th / 38th)."""
    (ba, ta), (bb, tb) = name_parts(a), name_parts(b)
    if not ba or not bb or re.findall(r'\d+', ba) != re.findall(r'\d+', bb):
        return False
    if ba == bb:
        return bool(ta and tb and ta != tb)
    n = min(len(ba), len(bb))
    return _edits(ba, bb, 2 if n >= 7 else 1 if n >= 4 else 0)


def _edits(a, b, most):
    """Whether Levenshtein(a, b) <= most."""
    if abs(len(a) - len(b)) > most:
        return False
    row = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        prev, row[0] = row[0], i
        for j, cb in enumerate(b, 1):
            prev, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, prev + (ca != cb))
        if min(row) > most:
            return False
    return row[-1] <= most


# Long forms of a network word, read before the generic words go: "Farm to Market Road 365" is FM 365, "Interstate 10" I 10.
_LONG_NET = [(r'^(?:FARM\s+TO\s+MARKET|FARM-TO-MARKET|FM)(?:\s+(?:ROAD|RD))?\s+', 'FM '),
             (r'^(?:RANCH\s+TO\s+MARKET|RANCH-TO-MARKET|RANCH\s+(?:ROAD|RD)|RM|RR)(?:\s+(?:ROAD|RD))?\s+', 'RM '),
             (r'^(?:INTERSTATE|IH)(?:\s+(?:HIGHWAY|HWY|ROUTE|RTE))?\s+', 'I '),
             (r'^(?:PARISH)\s+(?:ROAD|RD|HIGHWAY|HWY|ROUTE|RTE)\s+', 'PR '),
             (r'^(?:COUNTY|CO)\s+(?:ROAD|RD|HIGHWAY|HWY|ROUTE|RTE|TRUNK)\s+', 'CR '),
             (r'^(?:STATE|ST|SR|SH)(?:\s+(?:ROAD|RD|HIGHWAY|HWY|ROUTE|RTE))?\s+(?=\d)', '{state} '),
             (r'^(?:HIGHWAY|HWY|ROUTE|RTE)\s+(?=\d+[A-Z]?$)', '{state} ')]


def route_ids(st, text):
    """The routes an old_ref or a name states, as 'network|number|variant': "US-90", "US Highway 90" -> US|90|; TX "SH 87", "State Highway 87"
    -> TX|87|; OH "SR 5", AR "Hwy 5", FL "State Road 15" -> the state's own; "Farm to Market Road 365" FM|365|, "Ranch Road 12" / "RR 12"
    RM|12|, "Interstate 10" I|10|, "County Road 90" CR|90|. "Road 5" and "Avenue 90" name no route (ROAD|5|, AVENUE|90|)."""
    out = set()
    for r in text.split(';'):
        r = ' '.join(r.upper().replace('-', ' ').split())
        for pat, net in _LONG_NET:
            r2 = re.sub(pat, net.format(state=STATE_NET.get(st, st)), r)
            if r2 != r:
                r = r2
                break
        r = ' '.join(re.sub(r'\b(?:HIGHWAY|HWY|ROUTE|RTE)\b', ' ', r).split())  # "US Highway 90", "US Route 1"
        p = r and ref_parts(ref_key(map_ref(st, r) or r))
        if p:
            out.add('|'.join(p))
    return out


def ref_parts(key):
    """A ref key ("US62B", "US71BUSINESS", "BUS62", "CR431/10") as (network, number, variant): B/A/Y/T/S/L letters and BUS/ALT/... words are
    variants (Business, Alternate, ...); any other trailing letter or word (TOLL, a route letter) is not."""
    m = re.fullmatch(r'([A-Z]*?)(BUS|BUSINESS|ALT|ALTERNATE|BYP|BYPASS|TRUCK|TRK|SPUR|LOOP)?(\d+)(.*)', key)
    if not m:
        return None
    net, pre, num, rest = m.groups()
    word = WORDS.get(pre or rest) or {'B': 'Business', 'A': 'Alternate', 'Y': 'Bypass', 'T': 'Truck', 'S': 'Spur', 'L': 'Loop'}.get(rest, '')
    return net, num, word


COUNTY_NET = ('CR', 'PR')


def numbers(key):
    """The (number, letter) pairs a name or ref key says: "LEE RD 897" -> (897, ''), "PARISH RD 217 C" -> (217, 'C'), "CR217C" -> (217, 'C')."""
    m = re.fullmatch(r'[A-Z]+([0-9]+)([A-Z]?)', key)
    if m:
        return {(int(m.group(1)), m.group(2))}
    toks = key.split()
    return {(int(t), toks[i + 1] if i + 1 < len(toks) and re.fullmatch('[A-Z]', toks[i + 1]) else '')
            for i, t in enumerate(toks) if re.fullmatch('[0-9]+', t)}


# County and parish routes in every spelling: refs CR, PR, CO, CH, CSAH, CTH; names "CO RD 896", "CO HWY 12", "PARISH RD 217 C", "PAR RD 5",
# "CSAH 12", a county's own prefix ("LEE RD 897", not "ST RD" / "US RD").
COUNTY_REF = re.compile(r'(?:CR|PR|CO|CH|CSAH|CTH|CORD|COUNTY)[0-9]+[A-Z]?')
COUNTY_NAME = re.compile(r'\b(?:CO|PARISH|PAR|CR|PR|CSAH|CH|CTH)\b.*\b[0-9]+\b|(?<!\bST )(?<!\bUS )\bRD [0-9]+\b')


def county_numbers(keys):
    """The (number, letter) pairs of the county or parish numbers among name and ref keys (CR / PR refs, county-road names only)."""
    out = set()
    for k in keys:
        if COUNTY_REF.fullmatch(k) or COUNTY_NAME.search(k):
            out |= numbers(k)
    return out


ADDR_M = 150.0  # an address takes the nearest street within this (nad.py RADIUS_M)
ADDR_CELL = 0.002  # address grid cell, degrees
ADDR_NEED = 2   # a TIGER name needs this many NAD addresses on it whose nearest OSM way is the way (owner, 2026-12-01)
_NAD_MORE = {'WY': 'WAY', 'CI': 'CIR', 'PY': 'PKWY', 'TR': 'TRL', 'TRACE': 'TRCE', 'RIDGE': 'RDG'}  # nad.py MORE


def addr_key(key):
    """A street name key as nad.py key() writes the NAD's: CDOT's suffix codes spelt out, no "Jr"."""
    return ' '.join(_NAD_MORE.get(w, w) for w in key.split() if w != 'JR')


def addresses_on(points, key):
    """How many distinct NAD address points in points ({street key: {(x, y)}}) are on this name: the same base, and the same suffix and
    direction where both have one ("Oak Dr" addresses never confirm "Oak St", nor S Main N Main). One point listed under two spellings
    ("Oak St" and "N Oak St") is one address."""
    k = addr_key(key)
    return len(set().union(set(), *(pts for street, pts in points.items() if same_name(k, street))))


def ref_conflict(add, own):
    """Whether number `add` (ref key) contradicts OSM's own refs on the way: the same number as another variant (US 62 onto a US 62B road), a
    plain number of a network the way carries only as a variant (US 412 onto it), another county number (CR 12 onto CR 43 1/10)."""
    a = ref_parts(add)
    if not a:
        return False
    mine = [o for o in filter(None, map(ref_parts, own)) if o[0] == a[0]]
    if a in mine:
        return False  # the same number, spelt otherwise (US 71B / US 71 Business)
    plain = any(not o[2] for o in mine)  # OSM carries a plain number of the network too: the way is no business route only
    for o in mine:
        if (o[1] == a[1] and o[2] != a[2]) or (o[2] and not a[2] and not plain) or (a[0] in ('CR', 'PR') and o[1] != a[1]):
            return True
    return False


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
# vertex (its home), against every chunk whose box lies within PAD_M of that block. Segments longer than CHUNK_M are cut first (a 6 km
# straight DOT segment is three chunks), so every point of a chunk lies within CHUNK_M of its home vertex and everything within FAR_M of
# it is loaded. Totals per OSM way (one way can be several chunks in several blocks) are added up at the end.
BLOCK = 0.25
CHUNK_M = 2000.0
FAR_M = 150.0
PAD_M = CHUNK_M + FAR_M + 300.0  # spread() pads latitude and longitude by this many METRES (longitude degrees widen with latitude)
ORPHAN_SHARE = 0.7  # of a line's uncovered length beside ONE unmatched OSM way, 60-150 m off, for it to be that way drawn offset
STRICT = {'S1730', 'S1640'}  # alleys and service drives lie beside other streets by design: only beside an unmatched way are they its copy
PARTS = 64
LINK_M = TOL_M  # the longest edge a new way adds to reach OSM pavement
# A source line names or numbers a way only where it runs ALONG it: within TOL_M, same bearing, measured on the way itself, for at least
# ALONG_SHARE of the way or ALONG_M, whichever is less (OSM often runs one way across two TIGER roads: Abington Road carries Parish Rd 1108
# for part of its length). The way's last END_M at each of its own ends never count (a quarter of a short way): a line that only touches a
# way at a junction spills its name onto the next street (Orange Grove Rd onto the bend of Autumn Ridge Dr; J Robertson Rd onto a
# driveway leaving it). A number also needs SHARE of the way: a way under a number the route leaves halfway sends the router down the rest.
ALONG_SHARE = 0.5
ALONG_M = 150.0
END_M = 20.0
COPY_M = 40.0  # a source line beside an OSM way this close, same bearing, for most of a piece, is that way drawn off: never a new way
# Never a name or number an OSM way within CARRIER_M already carries (Turn Row on a lane by a barn, the real Turn Row just east; Easy St in an
# industrial yard; Orange Grove Rd down Autumn Ridge Drive, OSM's Orange Grove Road meeting it at the bend), unless that way continues this
# one: joined end to end within 2 m, bearings within ANGLE. A number may also be its other carriageway's (within NEAR_SAME_M, same bearing).
CARRIER_M = 300.0
CHAIN = 4  # ways followed end to end from a way's own end, looking for the way that carries a name and continues it
CARRIER_DEG = CARRIER_M / M_PER_DEG  # coarse cells: a point's 3x3 cells hold the ways within about CARRIER_M of it (less east-west far north)
# Class guard, for every source: a value crosses between a road and a way of another tier only onto a way at least GUARD[...] metres long
# that the source runs beside for GUARD_SHARE of its length. An Interstate or Kentucky parkway never numbers a road that is not a motorway or
# trunk (KYTC's HR 9006 line lies within 30 m of Car Wash Road, Francis Drive, Spriggs Street and Ousley Drive in Floyd and Knott counties; a
# tertiary frontage road beside an offset I-35 line), a US or state route never a parking aisle or a short street beside it, and a local
# street never names a freeway.
LIMITED_WAYS = {'motorway', 'motorway_link', 'trunk', 'trunk_link'}
MAJOR_WAYS = {'primary', 'primary_link', 'secondary', 'secondary_link', 'tertiary', 'tertiary_link'}
LIMITED_REF = re.compile(r'^(?:I|WK|BG|JC|AU|HR|LN|NP|GR|PP|CU|MP|DB) \d')
GUARD_SHARE = 0.8
GUARD = {('limited', 'major'): 1000.0, ('limited', 'local'): 1000.0, ('major', 'local'): 300.0, ('local', 'limited'): 1000.0}
NOT_RAILS = {'abandoned', 'disused', 'razed', 'dismantled', 'construction', 'proposed', 'platform', 'station', 'stop', 'halt', 'crossing',
             'level_crossing', 'signal', 'switch', 'buffer_stop', 'turntable', 'roundhouse'}


def way_tier(highway):
    return 'limited' if highway in LIMITED_WAYS else 'major' if highway in MAJOR_WAYS else 'local'


def src_tier(s):
    """'limited', 'major' or 'local' for a source chunk record (s / m / rf)."""
    if s.get('m') in ('S1100', 'S1630') or any(LIMITED_REF.match(r) for r in s.get('rf', ())):
        return 'limited'
    return 'major' if s.get('m') == 'S1200' or s.get('s') == 'dot' else 'local'


def guard_m(s, highway):
    """0, or the length a way of this class must have (run beside for GUARD_SHARE of it) to take this source's values."""
    return GUARD.get((src_tier(s), way_tier(highway)), 0.0)


# Managed lanes (Express, TEXpress, HOV, HOT, toll lanes) are their own road beside the free one: a DOT or TIGER line drawn along the free
# road (I-25 at Thornton, US 290 at Cypress, US 77 on I-35E) never gives them its number, or a permit printing the free road would be
# drawn in them. Only a source that is itself the managed lanes ("I 35E Express") may.
MANAGED = re.compile(r'\b(?:EXPRESS|EXPR|TEXPRESS|HOV|HOT|MANAGED|TOLL LANES?|EXPRESS LANES?)\b')


def managed(values):
    return any(MANAGED.search(str(v).upper()) for v in values)


def covers(s, o):
    """Whether OSM way o can be the pavement a source line runs on: never a freeway for a local road (a frontage road beside one), never
    managed lanes for a line that is not one."""
    if o.get('mg') and not managed([*s.get('rf', ()), *s.get('nm', ())]):
        return False
    return not (src_tier(s) == 'local' and o['h'] in LIMITED_WAYS)


def joinable(s, o):
    """Whether a new way may be joined onto OSM way o: never a bridge, tunnel or other layer (a local road ending under an overpass), never
    a freeway unless the source is one."""
    return not o['e'] and (src_tier(s) == 'limited' or o['h'] not in LIMITED_WAYS)


def chunked(coords):
    # Long segments cut first, so no chunk is longer than CHUNK_M whatever its vertices.
    dense = [coords[0]]
    for p in coords[1:]:
        if p == dense[-1]:
            continue
        a = dense[-1]
        n = math.ceil(seg_len(a[0], a[1], p[0], p[1]) / (CHUNK_M / 2))
        dense += [(a[0] + (p[0] - a[0]) * k / n, a[1] + (p[1] - a[1]) * k / n) for k in range(1, n)] + [p]
    out, cur, L = [], [dense[0]], 0.0
    for p in dense[1:]:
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
        dy = PAD_M / M_PER_DEG
        dx = dy / max(0.05, math.cos(max(abs(min(ys)), abs(max(ys))) * RAD))
        for r in range(math.floor((min(ys) - dy) / BLOCK), math.floor((max(ys) + dy) / BLOCK) + 1):
            for c in range(math.floor((min(xs) - dx) / BLOCK), math.floor((max(xs) + dx) / BLOCK) + 1):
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

    def lines(self, key):
        p = os.path.join(self.d, f'{key}.jsonl')
        if os.path.exists(p):
            with open(p, encoding='utf-8') as f:
                for l in f:
                    yield json.loads(l)

    def read(self, key):
        return list(self.lines(key))


def read_opl(lines, barriers=None):
    """OSM drivable ways from OPL with node locations, one at a time: (id, tags, [(lon, lat), ...]). Waterways and live railways go to
    `barriers` (a list, or a callable) when given: a new way's link to OSM never crosses one."""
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
        hw = tags.get('highway')
        if not hw or hw in NOT_FOR_VEHICLES:
            if barriers is not None and (tags.get('waterway') or (tags.get('railway') and tags['railway'] not in NOT_RAILS)):
                coords = [(float(m.group(1)), float(m.group(2))) for m in re.finditer(r'x(-?[\d.]+)y(-?[\d.]+)', fields.get('N') or '')]
                if len(coords) > 1:
                    barriers(coords)
            continue
        coords = [(float(m.group(1)), float(m.group(2))) for m in re.finditer(r'x(-?[\d.]+)y(-?[\d.]+)', fields.get('N') or '')]
        if len(coords) > 1:
            yield int(parts[0][1:]), tags, coords


def opl_way(wid, tags, coords):
    """One way as an OPL line with node locations (what read_opl reads), for tests and hand runs."""
    esc = lambda v: ''.join(c if c.isalnum() or c in '_:.-' else f'%{ord(c):x}%' for c in str(v))
    return f"w{wid} T{','.join(f'{esc(k)}={esc(v)}' for k, v in tags.items())} N{','.join(f'n{i}x{x}y{y}' for i, (x, y) in enumerate(coords))}"


# TIGER FULLNAMEs that only restate a number, never a street's name: "1048", "I- 10", "Cr-803", "LA 1", and every designation names.py
# leaves out ("State Rte 733", "US Hwy 171", "Co Rd 12": designation.py). Their number, when TIGER's route type says it is one, still
# becomes a ref (tiger_refs).
from designation import inventory_label_key, is_designation  # noqa: E402
JUNK_NAME = re.compile(r'\d+[A-Z]?|(?:I|IH|Interstate)\s*-?\s*\d+[A-Z]?|[A-Z]{1,3}\s*-\s*\d+[A-Z]?|[A-Z]{2}\s+\d+[A-Z]?', re.I)
def junk_name(n):
    return bool(JUNK_NAME.fullmatch(n.strip())) or is_designation(n.strip().upper())


def tiger_sources(st, county_zips):
    """TIGER roads as sources, county by county: one per kept feature (one record per name per county)."""
    import tiger
    n = 0
    for county, data in county_zips:
        n += 1
        yield from tiger_lines(st, county, tiger.county_roads(data, county))
    if not n:
        raise SystemExit(f'{st}: no TIGER county files')


def tiger_lines(st, county, roads):
    """tiger.county_roads records of one county as sources (tests feed saved records here)."""
    for r in roads:
        for k, part in enumerate(r['parts']):
            if len(part) > 1:
                yield {'src': 'tiger', 'srcId': f"{county}:{r['tlid']}" + (f':{k}' if k else ''), 'mtfcc': r['mtfcc'],
                       'names': [r['name']] if r['name'] and not junk_name(r['name']) else [],
                       'refs': tiger_refs(st, r['name'], r['rttyp']), 'coords': part}


def dot_sources(st, roadbeds):
    for i, x in enumerate(roadbeds):
        ref = map_ref(st, x['printed'])
        if ref:
            yield {'src': 'dot', 'srcId': str(x.get('id', i)), 'names': [], 'refs': [ref], 'coords': [(lon, lat) for lat, lon in x['pts']],
                   **({'inventory': x['inventory']} if x.get('inventory') else {})}


ALL_NAMES = ('name', 'alt_name', 'old_name', 'official_name', 'loc_name', 'short_name', 'name_1', 'name_2')  # tile.mjs OTHER_NAMES
COVER_M = 40.0  # the road-names audit's measure: a road (and its name) within 40 m of a TIGER point


def elevated(t):
    return t.get('bridge', 'no') not in ('no', '') or t.get('tunnel', 'no') not in ('no', '') or t.get('layer', '0') not in ('0', '')


def spool_inputs(st, osm_lines, sources, work, nad=()):
    """Phase 1: OSM ways, waterways and railways, and source lines, as chunks, into the block files. Returns (blocks, OSM ways, sources)."""
    blocks = Spool(os.path.join(work, 'blocks'))
    def barrier(coords):
        for c in chunked(coords):
            blocks.spread({'k': 'b', 'g': flat(c)}, c)
    n = 0
    for wid, tags, coords in read_opl(osm_lines, barrier):
        cs = chunked(coords)
        nk = [name_key(tags['name'])] if tags.get('name') else []
        rk = sorted({ref_key(r) for r in (tags.get('ref') or '').split(';') if r.strip()})
        ak = sorted({name_key(v) for k in ALL_NAMES for v in (tags.get(k) or '').split(';') if v.strip()})  # every name the tiles index
        # The numbers OSM says this pavement no longer carries (old_ref): a DOT layer that still lists one (TxDOT's Roadways keeps US 90 on
        # Beaumont's Park, Pearl and Wall Streets, which TxDOT removed from the state system and gave the city) never puts it back, unless
        # OSM's current names still say it (new_why). Kept as (network, number, variant), so "US Highway 90" and TX's "SH 87" match too.
        xk = sorted(route_ids(st, tags.get('old_ref') or '') - {'|'.join(ref_parts(k) or ()) for k in rk})
        # The names that still say what the road is: not old_name, and no name with the word "Old" ("Old Highway 90" is the retired route).
        ck = sorted({i for k in ALL_NAMES if k != 'old_name' for v in (tags.get(k) or '').split(';') if v.strip()
                     and 'OLD' not in name_key(v).split() for i in route_ids(st, v)})
        for ci, c in enumerate(cs):
            blocks.spread({'k': 'o', 'l': n, 'c': ci, 'n': len(cs), 'w': wid, 'h': tags['highway'], 'e': elevated(tags), 'nk': nk, 'rk': rk, 'ak': ak, 'xk': xk, 'ck': ck,
                           'ow': tags.get('oneway') in ('yes', '1', '-1', 'true') or tags.get('junction') == 'roundabout' or tags['highway'] == 'motorway',
                           'mg': managed(tags.get(k) or '' for k in ('ref', *ALL_NAMES) if k != 'old_name'),
                           'ra': tags.get('junction') in ('roundabout', 'circular'),
                           'g': flat(c)}, c)
        n += 1
    if not n:
        raise SystemExit(f'{st}: no OSM ways')
    m = 0
    for s in sources:
        cs = chunked([tuple(p) for p in s['coords']])
        for ci, c in enumerate(cs):
            blocks.spread({'k': 's', 'l': m, 'c': ci, 'n': len(cs), 's': s['src'], 'i': s['srcId'], 'm': s.get('mtfcc', ''),
                           'nm': s['names'], 'rf': s['refs'], 'g': flat(c), **({'inventory': s['inventory']} if s.get('inventory') else {})}, c)
        m += 1
    na = 0
    for lat, lon, street in nad or ():
        blocks.put(block_of(lon, lat), {'k': 'a', 'g': [round(lon, 6), round(lat, 6)], 'b': addr_key(street)})
        na += 1
    log(f'{st}: {n} OSM ways, {m} source lines, {na} NAD addresses spooled')
    return blocks, n, m


ADDR_LINE = '{"k":"a",'


def street_way(o):
    """Whether an address can be on OSM way o: never a freeway, ramp, track or unnamed service way."""
    return not (o['h'] in ('motorway', 'track') or o['h'].endswith('_link') or (o['h'] == 'service' and not o['ak']))


def nearest_street(oix, osm, x, y):
    """(metres, lid) of the street nearest (x, y) within ADDR_M, or None."""
    best = None
    for k_, m, _ in oix.near(x, y, ADDR_M):
        if street_way(osm[k_]) and (best is None or m < best[0]):
            best = (m, osm[k_]['l'])
    return best


def load(blocks, key, addresses=True):
    """A block's OSM chunks, source chunks, barriers and NAD addresses ([(x, y, street key)]; with addresses=False their raw lines, unparsed)."""
    osm, src, bar, adr = [], [], [], []
    p = os.path.join(blocks.d, f'{key}.jsonl')
    blocks.flush()
    if os.path.exists(p):
        with open(p, encoding='utf-8') as f:
            for line in f:
                if line.startswith(ADDR_LINE):
                    if addresses:
                        r = json.loads(line)
                        adr.append((r['g'][0], r['g'][1], r['b']))
                    else:
                        adr.append(line)
                    continue
                r = json.loads(line)
                r['g'] = unflat(r['g'])
                r['home'] = block_of(*r['g'][len(r['g']) // 2]) == key
                {'o': osm, 's': src}.get(r['k'], bar).append(r)
    return osm, src, bar, adr


def index(lines):
    ix = Index()
    for k, r in enumerate(lines):
        ix.add(r['g'], k)
    return ix


def heading(g, from_start, metres=50.0):
    """The DIRECTED bearing (0-360) from a line's start (or end) into it, over its first (last) `metres`, not one short segment: J Robertson
    Road's last 3 m bend towards the driveway OSM joins to it, but the road runs east-west."""
    pts = g if from_start else g[::-1]
    at, end = 0.0, pts[-1]
    for a, b in zip(pts, pts[1:]):
        at += seg_len(a[0], a[1], b[0], b[1])
        if at >= metres:
            end = b
            break
    k = math.cos((pts[0][1] + end[1]) / 2 * RAD)
    return math.degrees(math.atan2(end[1] - pts[0][1], (end[0] - pts[0][0]) * k)) % 360


def dturn(a, b):
    """The turn between two directed bearings: a ramp or driveway leaving at an acute angle turns back, never continues."""
    d = abs(a - b) % 360
    return min(d, 360 - d)


def pass_osm(blocks, keys, n_osm, parts):
    """Phase 2, on each OSM chunk: its length `t` and the part away from the way's own ends `ti`; how much of it TIGER runs along
    (`matched`: at least SHARE, so a TIGER line beside it is no copy of it); how much a TIGER line of its own name runs along (`conf`); and per
    source name or number, how much of its inner part a line carrying it runs along (`along`). A name counts only where TIGER does not
    confirm the way's own name on that stretch: there a line of another name beside it is another street drawn off. TIGER keeps a road's
    other names as lines on the very same vertices (Young Rd and Parish Rd 174): those are the road's own."""
    matched, multi = bytearray(n_osm), {}
    for key in keys:
        osm, src, _, adr = load(blocks, key)
        if not any(o['home'] for o in osm):
            continue
        six, oix = index(src), index(osm)
        has_inventory = any(s.get('inventory') for s in src)
        ends = defaultdict(list)  # chunk end nodes, for the chains of ways that continue one another
        for k_, o2 in enumerate(osm):
            for e in (o2['g'][0], o2['g'][-1]):
                ends[(round(e[0], 6), round(e[1], 6))].append(k_)
        # The names and numbers of OSM ways by coarse cell (CARRIER_M square): what ways near a point carry, without measuring every segment.
        carried = defaultdict(lambda: defaultdict(set))  # cell -> name / number key -> the ways (lids) carrying it there
        for k_, o2 in enumerate(osm):
            ks = {'n' + k for k in o2['ak']} | {'r' + k for k in o2['rk']}
            if ks:
                cells = set()
                for (ax, ay), (bx, by) in zip(o2['g'], o2['g'][1:]):
                    m = max(1, math.ceil(max(abs(bx - ax), abs(by - ay)) / (CARRIER_DEG / 2)))
                    cells |= {(math.floor((ay + (by - ay) * t / m) / CARRIER_DEG), math.floor((ax + (bx - ax) * t / m) / CARRIER_DEG)) for t in range(m + 1)}
                for c in cells:
                    for key in ks:
                        carried[c][key].add(o2['l'])
        # Each NAD address goes to its nearest street within ADDR_M (never a freeway, ramp, track or unnamed service way): per way, how many
        # address points carry each street key (a building's units are one point; addresses_on counts a point once per name).
        on_way = defaultdict(lambda: defaultdict(set))
        for x, y, street in set(adr):
            best = nearest_street(oix, osm, x, y) if street else None
            if best:
                on_way[best[1]][street].add((x, y))
        for lid, c in on_way.items():
            parts.put(str(lid % PARTS), {'l': lid, 'nad': {k: sorted(v) for k, v in c.items()}})
        keys_of = [[(name_key(v), v) for v in s['nm']] for s in src]  # name keys once per block, not per sample
        seg = lambda sid: (six.segs[sid][:2], six.segs[sid][2:4]) if six.segs[sid][:2] <= six.segs[sid][2:4] else (six.segs[sid][2:4], six.segs[sid][:2])
        for o in osm:
            if not o['home']:
                continue
            nk = set(o['nk'])
            ss = samples(o['g'])
            L = sum(q[3] for q in ss)
            end = END_M if o['n'] > 1 else min(END_M, L / 4)
            tot = ti = tcov = conf = 0.0
            along, spans, along_src = defaultdict(float), defaultdict(list), defaultdict(float)  # along_src: a number's along, per source
            inventory = None
            check_inventory = has_inventory and o['rk'] and not o['h'].endswith('_link')
            at = 0.0
            for x, y, br, w, _, _ in ss:
                at += w
                tot += w
                inner = not ((o['c'] == 0 and at - w / 2 < end) or (o['c'] == o['n'] - 1 and at - w / 2 > L - end))
                if inner:
                    ti += w
                hits = six.near(x, y, TOL_M, br)
                # A DOT line must follow the whole way and agree with its current signed ref.
                # Never add the inventory label as a normal map ref.
                if check_inventory and (inventory is None or inventory):
                    candidates = {(src[k]['inventory'], inventory_label_key(ref)) for k, _, _ in hits if src[k].get('inventory')
                                  for ref in src[k]['rf'] if ref_key(ref) in o['rk']}
                    inventory = candidates if inventory is None else inventory & candidates
                if not hits:
                    continue
                tig = [h for h in hits if src[h[0]]['s'] == 'tiger']
                if tig:
                    tcov += w
                own = {seg(sid) for k, _, sid in tig if any(kk in nk for kk, _ in keys_of[k])} if nk else ()
                if own:
                    conf += w
                got = {('n', v) for k, _, sid in tig if not own or seg(sid) in own for kk, v in keys_of[k] if kk not in nk}
                got |= {('r', v) for k, _, _ in hits for v in src[k]['rf'] if ref_key(v) not in o['rk']}
                by_src = {(v, src[k]['s']) for k, _, _ in hits for v in src[k]['rf'] if ref_key(v) not in o['rk']}
                for v in got:
                    sp = spans[v]  # where along the chunk (metres) the value runs: merged runs of samples
                    if sp and at - w - sp[-1][1] <= 2 * STEP_M:
                        sp[-1][1] = round(at, 1)
                    else:
                        sp.append([round(at - w, 1), round(at, 1)])
                if not inner:
                    continue
                for v in got:
                    along[v] += w
                for v in by_src:
                    along_src[v] += w
            # The names of the OSM ways that touch this way's own ends: a line that carries one of them on past the junction is that street
            # spilling over (TIGER's J Robertson Rd runs on up a driveway OSM keeps apart).
            # The ways that CONTINUE this one, joined through its own ends, way after way (up to CHAIN ways): at each join a way whose own end
            # node is there and that runs on at a similar bearing. A road is often several OSM ways, the next piece carrying the name this
            # piece lacks (round 5: the 300 m rule refused those). And the other ways touching its ends (`nb`): a name one of them carries
            # spilling on past the junction (TIGER's J Robertson Rd up a driveway OSM keeps apart) needs ALONG_M.
            nb, cont, oneway_at = set(), set(), set()  # oneway_at: the ends (True: first) where a one-way road it does not continue meets it
            keys = lambda o2: {'n' + k for k in o2['ak']} | {'r' + k for k in o2['rk']}
            for c_, p, start in ((0, o['g'][0], True), (o['n'] - 1, o['g'][-1], False)):
                if o['c'] != c_:
                    continue
                seen, todo = {o['l']}, [(p, (heading(o['g'], start) + 180) % 360, 0)]  # the way it arrives at this end
                while todo:
                    at_, out, depth = todo.pop()
                    for k2 in ends.get((round(at_[0], 6), round(at_[1], 6)), ()):
                        o2 = osm[k2]
                        if o2['l'] in seen:
                            continue
                        first = seg_len(at_[0], at_[1], o2['g'][0][0], o2['g'][0][1]) < seg_len(at_[0], at_[1], o2['g'][-1][0], o2['g'][-1][1])
                        if dturn(out, heading(o2['g'], first)) > ANGLE:
                            if depth == 0:
                                nb |= {'n' + k for k in o2['nk']} | {'r' + k for k in o2['rk']}
                                if o2['ow'] and not o2.get('ra'):
                                    oneway_at.add(start)
                            continue
                        seen.add(o2['l'])
                        cont |= keys(o2)
                        if depth + 1 < CHAIN:
                            todo.append((o2['g'][-1] if first else o2['g'][0], (heading(o2['g'], not first) + 180) % 360, depth + 1))
                for q in oix.near(p[0], p[1], 2.0):  # touching it mid-way (not at an end node): a junction
                    if osm[q[0]]['l'] not in seen:
                        nb |= {'n' + k for k in osm[q[0]]['nk']} | {'r' + k for k in osm[q[0]]['rk']}
                        if osm[q[0]]['ow'] and not osm[q[0]].get('ra'):
                            oneway_at.add(start)
            nb -= cont
            # The names and numbers OSM ways within CARRIER_M carry (every 100 m along the chunk), and numbers its other carriageway carries.
            # A NAME may also be its other carriageway's: a way of the same class, both one-way, within NEAR_SAME_M on the same bearing. Never
            # a number: a frontage or other road beside the mainline is not the mainline.
            near, twin, cnear = set(), set(), set()
            # The county numbers on every source line and OSM way within NEAR_SAME_M (every 30 m), any bearing, where a county number runs
            # along this chunk: one off beside it (TIGER's Lee Road 897 5 m from County Road 896) makes it ambiguous.
            if any(k == 'r' and v.split()[0] in COUNTY_NET for k, v in spans) or any(
                    county_numbers([ref_key(r)]) for x, y, _, _, _, _ in ((ss[0], ss[len(ss) // 2], ss[-1]) if ss else ()) for q in six.near(x, y, FAR_M)
                    for r in src[q[0]]['rf']):  # ... or a copy's, drawn 25-150 m off
                for x, y, _, _, _, _ in ss[::3] + ss[-1:]:
                    cnear |= {ref_key(r) for q in six.near(x, y, NEAR_SAME_M) for r in src[q[0]]['rf'] if county_numbers([ref_key(r)])}
                    cnear |= {k for q in oix.near(x, y, NEAR_SAME_M) if osm[q[0]]['l'] != o['l'] for k in osm[q[0]]['ak'] + osm[q[0]]['rk']
                              if county_numbers([k])}
            for k_, (x, y, br, _, _, _) in enumerate(ss):
                if k_ % 10 == 0 or k_ == len(ss) - 1:
                    cy, cx = math.floor(y / CARRIER_DEG), math.floor(x / CARRIER_DEG)
                    rx = math.ceil(1 / max(0.05, math.cos(y * RAD)))  # cells are CARRIER_DEG wide: a true CARRIER_M east-west too
                    for dy in (-1, 0, 1):
                        for dx in range(-rx, rx + 1):
                            for key, lids in carried.get((cy + dy, cx + dx), {}).items():
                                if key not in near and (len(lids) > 1 or o['l'] not in lids):
                                    near.add(key)
                    if o['ow']:
                        twin |= {'n' + k for q in oix.near(x, y, NEAR_SAME_M, br) for o2 in [osm[q[0]]]
                                 if o2['l'] != o['l'] and o2['ow'] and o2['h'] == o['h'] for k in o2['ak']}
            xs, ys = [p[0] for p in o['g']], [p[1] for p in o['g']]
            # A median crossing: a short way between the two one-way carriageways of a divided road (Lazy Lagoon Rd on one across US 113).
            mc = o['n'] == 1 and tot < MIN_UNNAMED_M and not o.get('ra') and len(oneway_at) == 2
            parts.put(str(o['l'] % PARTS), {'l': o['l'], 'c': o['c'], 'f0': [round(o['g'][0][0], 5), round(o['g'][0][1], 5)], 'w': o['w'], 'h': o['h'], 'nk': o['nk'], 'rk': o['rk'], 'xk': o.get('xk', []), 'ck': o.get('ck', []), 't': tot, 'ti': ti, 'conf': conf,
                                            'ak': o['ak'], 'cn': sorted(k for k in cont if k[0] == 'n'), 'mc': mc, 'cnear': sorted(cnear),
                                            'nb': sorted(nb), 'near': sorted(near - cont), 'twin': sorted(twin), 'a': [[k, v, w] for (k, v), w in along.items()], 'as': [[v, s_, w] for (v, s_), w in along_src.items()],
                                            'sp': [[k, v, x] for (k, v), x in spans.items()], 'b': [min(ys), min(xs), max(ys), max(xs)],
                                            **({'inventory': sorted(inventory)} if inventory else {})})
            if o['n'] == 1:
                matched[o['l']] = tcov >= SHARE * tot
            else:
                a = multi.setdefault(o['l'], [0.0, 0.0])
                a[0] += tcov
                a[1] += tot
    for lid, (c, t) in multi.items():
        matched[lid] = c >= SHARE * t
    return matched


def crosses(bix, a, b):
    """Whether segment a-b crosses a waterway or railway."""
    (ax, ay), (bx, by) = a, b
    if (ax, ay) == (bx, by):
        return False
    mx, my = (ax + bx) / 2, (ay + by) / 2
    def ccw(p, q, r):
        return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])
    for _, _, sid in bix.near(mx, my, seg_len(ax, ay, bx, by) / 2 + 1):
        c, d = bix.segs[sid][:2], bix.segs[sid][2:4]
        if (ccw(a, b, c) > 0) != (ccw(a, b, d) > 0) and (ccw(c, d, a) > 0) != (ccw(c, d, b) > 0):
            return True
    return False


def link_to(pt, hits, oix, osm, bix, node_m=SNAP_NODE_M):
    """The point on OSM pavement a new way's end at pt joins: among `hits` (index hits, already filtered), the nearest OSM node within
    node_m, else the nearest point on a way; only within LINK_M and not across water or rail. None when there is none."""
    x, y = pt
    best = None
    for owner, m, sid in sorted(hits, key=lambda h: h[1]):
        ax, ay, bx, by = oix.segs[sid][:4]
        cands = [((nx, ny), seg_len(x, y, nx, ny)) for nx, ny in ((ax, ay), (bx, by))]
        cands = [c for c in cands if c[1] <= node_m] or [(point_seg(x, y, ax, ay, bx, by)[1], m)]
        for p, d in sorted(cands, key=lambda c: c[1]):
            if d <= LINK_M and not crosses(bix, pt, p) and (best is None or d < best[1] or (d <= node_m and best[1] > node_m)):
                best = (p, d)
                break
    return best[0] if best else None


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
    """-(first 52 bits of SHA-1 of key): key is state, source, the source's own stable id and the piece's ends, so a rerun mints the same id
    and two states never mint one id for different roads (a clash inside one file takes the next hash)."""
    while True:
        i = -(int(hashlib.sha1(key.encode()).hexdigest()[:13], 16) or 1)
        if i not in used:
            used.add(i)
            return i
        key += '+'


def beside(oix, osm, hits, x, y):
    """The hits that lie BESIDE (x, y), not beyond a dead end of their way: a road that carries on past where OSM's way stops, with no
    other way there, is that road continued, not a copy of it. (An end where other ways meet is a junction: beside it is beside.)"""
    out = []
    for q in hits:
        o = osm[q[0]]
        ax, ay, bx, by = oix.segs[q[2]][:4]
        _, (px, py), _ = point_seg(x, y, ax, ay, bx, by)
        ends = ([o['g'][0]] if o['c'] == 0 else []) + ([o['g'][-1]] if o['c'] == o['n'] - 1 else [])
        dead = [e for e in ends if abs(px - e[0]) < 1e-9 and abs(py - e[1]) < 1e-9
                and not any(osm[r[0]]['l'] != o['l'] for r in oix.near(e[0], e[1], 2.0))]
        if not dead:
            out.append(q)
    return out


def copyable(s, o):
    """Whether a source line can be an offset copy of OSM way o at all: not when both carry a name and the names differ (Olivier Ave 43 m
    from Oak Tree Road, Eugene Evans Rd 52 m from Lewis Evans Road: two roads), nor a local road beside a bigger class (an unnamed S1400
    48 m from Natchitoches Highway is a side road, not the highway drawn off)."""
    if o.get('mg') and not managed([*s.get('rf', ()), *s.get('nm', ())]):
        return False
    if '_nk' not in s:
        s['_nk'] = {name_key(n) for n in s['nm']}
    if s['_nk'] and o['nk'] and not (s['_nk'] & set(o['nk'])):
        return False
    return not (s['s'] == 'tiger' and s['m'] not in ('S1100', 'S1200', 'S1630') and o['h'] not in LOCAL_WAYS_ALL)


LOCAL_WAYS_ALL = {'residential', 'unclassified', 'service', 'track', 'living_street', 'road', 'busway', 'escape'}


def pass_sources(st, blocks, keys, matched, parts, new_out, stats, cover):
    """Phase 3: each source sample goes to ONE OSM way, the nearest it can run on (within TOL_M, same bearing): that way may take the
    source's names and numbers (finish_ways). Else the sample is an offset copy of an OSM way (its values go to that way), or on no
    pavement of ours: a run of those is a new way, joined to OSM where it meets it and to the other new ways through the vertices TIGER's
    lines share."""
    used = set()
    for key in keys:
        osm, src, bar, adr_lines = load(blocks, key, addresses=False)
        if not any(s['home'] for s in src):
            continue
        oix, six, bix = index(osm), index(src), index(bar)
        grid = []  # the block's NAD addresses by cell, parsed the first time a named new way needs them

        def piece_addresses(geom):
            """{street key: distinct NAD addresses within ADDR_M of a new way, and nearer it than any OSM street}."""
            if not grid:
                g = defaultdict(list)
                for line in adr_lines:
                    r = json.loads(line)
                    g[(math.floor(r['g'][1] / ADDR_CELL), math.floor(r['g'][0] / ADDR_CELL))].append((r['g'][0], r['g'][1], r['b']))
                grid.append(g)
            pad = ADDR_M / M_PER_DEG
            xs, ys = [p[0] for p in geom], [p[1] for p in geom]
            dx = pad / max(0.05, math.cos(ys[0] * RAD))
            on = defaultdict(set)
            for cy in range(math.floor((min(ys) - pad) / ADDR_CELL), math.floor((max(ys) + pad) / ADDR_CELL) + 1):
                for cx in range(math.floor((min(xs) - dx) / ADDR_CELL), math.floor((max(xs) + dx) / ADDR_CELL) + 1):
                    for x, y, street in grid[0].get((cy, cx), ()):
                        d = min(point_seg(x, y, *geom[k], *geom[k + 1])[0] for k in range(len(geom) - 1))
                        if d > ADDR_M:
                            continue
                        osm_d = nearest_street(oix, osm, x, y)
                        if osm_d is None or d < osm_d[0]:
                            on[street].add((x, y))
            return on
        tig = [s for s in src if s['s'] == 'tiger']
        tix = index(tig)
        length, hw = defaultdict(float), {o['l']: o for o in osm}
        for o in osm:
            length[o['l']] += sum(seg_len(*o['g'][i], *o['g'][i + 1]) for i in range(len(o['g']) - 1))
        for s in src:
            if not s['home']:
                continue
            ss = samples(s['g'])
            if not ss:
                continue
            # state: 'c' on OSM pavement (way lid), ('d', lid) an offset copy of it, ('?', lid) / ('4', lid) maybe one, None not on our map;
            # link: where a new way ending next to this sample joins OSM; onto: the way its names and numbers may go to (None: nowhere).
            state, link, onto = [None] * len(ss), [None] * len(ss), [None] * len(ss)
            for i, (x, y, br, w, _, _) in enumerate(ss):
                h = [q for q in oix.near(x, y, TOL_M, br) if covers(s, osm[q[0]])]
                if h:
                    # The nearest way, but the way the previous sample went to while it is still in reach: one stretch is not handed
                    # back and forth between two ways at a junction.
                    prev = onto[i - 1] if i and state[i - 1] == 'c' else None
                    q = next((q for q in h if osm[q[0]]['l'] == prev), None) or min(h, key=lambda q: q[1])
                    state[i], onto[i] = 'c', osm[q[0]]['l']
                    link[i] = ((x, y), [q for q in h if joinable(s, osm[q[0]])])  # resolved by link_to only where a new way ends here
                    continue
                if s['s'] == 'dot':
                    h = [q for q in oix.near(x, y, NEAR_SAME_M, br) if covers(s, osm[q[0]])]
                    if h or tix.near(x, y, NEAR_SAME_M, br):
                        state[i] = 'c'  # a DOT line beside TIGER's or OSM's: generalised, not a road of its own
                        link[i] = ((x, y), [q for q in h if joinable(s, osm[q[0]])])
                        if h:
                            # A DOT number 25-60 m off lands as a copy's ('cr'), so it needs SHARE of the way.
                            state[i], onto[i] = 'dc', osm[min(h, key=lambda q: q[1])[0]]['l']
                        continue
                h = beside(oix, osm, [q for q in oix.near(x, y, NEAR_SAME_M, br) if copyable(s, osm[q[0]]) and (s['m'] not in STRICT or not matched[osm[q[0]]['l']])], x, y)
                if h:
                    state[i] = ('d', osm[min(h, key=lambda q: q[1])[0]]['l'])
                    continue
                # Within COPY_M of an OSM way no TIGER line runs along, same bearing, whatever its name or class: maybe that way drawn off
                # (Aikin Rd 20 m east of the road, a line 30 m off a dirt road in the woods), decided per run below. Not an alley (S1730,
                # beside streets by design), nor a local road beside a freeway (a frontage road OSM lacks).
                if s['m'] != 'S1730':
                    h = beside(oix, osm, [q for q in oix.near(x, y, COPY_M, br) if covers(s, osm[q[0]]) and not matched[osm[q[0]]['l']]], x, y)
                    if h:
                        state[i] = ('4', osm[min(h, key=lambda q: q[1])[0]]['l'])
                        continue
                h = beside(oix, osm, [q for q in oix.near(x, y, FAR_M, br) if copyable(s, osm[q[0]]) and not matched[osm[q[0]]['l']]], x, y)
                if h:
                    state[i] = ('?', osm[min(h, key=lambda q: q[1])[0]]['l'])
            # Per run of samples not on OSM pavement: a copy when most of it lies within COPY_M of OSM ways ('4'), or 60-150 m off when
            # most of it runs beside ONE unmatched way about as long ('?'); else the whole run is a road of its own.
            i, n = 0, len(ss)
            while i < n:
                if state[i] in ('c', 'dc') or (isinstance(state[i], tuple) and state[i][0] == 'd'):
                    i += 1
                    continue
                j = i
                while j + 1 < n and not (state[j + 1] in ('c', 'dc') or (isinstance(state[j + 1], tuple) and state[j + 1][0] == 'd')):
                    j += 1
                run = range(i, j + 1)
                total = sum(ss[k][3] for k in run)
                near40 = sum(ss[k][3] for k in run if state[k] and state[k][0] == '4')
                cand = defaultdict(float)
                for k in run:
                    if state[k] and state[k][0] == '?':
                        cand[state[k][1]] += ss[k][3]
                ok = {lid for lid, w in cand.items() if w >= ORPHAN_SHARE * total and length[lid] >= 0.5 * w}
                for k in run:
                    st_ = state[k]
                    if near40 >= SHARE * total and st_ and st_[0] == '4':
                        state[k] = ('d', st_[1])
                    elif near40 >= SHARE * total:
                        state[k] = ('d', None)  # inside a copy run, beside no single way
                    elif st_ and st_[0] == '?' and st_[1] in ok:
                        state[k] = ('d', st_[1])
                    else:
                        state[k] = None
                i = j + 1
            for i, st_ in enumerate(state):
                if isinstance(st_, tuple):
                    stats['dup_m'] += ss[i][3]
                    # Its names go to that way only when it could be its copy at all (copyable: same name or none, a class it fits).
                    onto[i] = st_[1] if st_[1] is not None and copyable(s, hw[st_[1]]) else None
                elif st_ == 'dc':
                    state[i] = ('d', onto[i])
            # Values: per OSM way, the length of this line's samples that went to it, for each name and number the way lacks.
            got = defaultdict(float)
            for q, lid, st_ in zip(ss, onto, state):
                if lid is not None:
                    got[(lid, 'c' if isinstance(st_, tuple) else '')] += q[3]
            for (lid, nkind), w in got.items():
                o = hw[lid]
                g = guard_m(s, o['h'])
                # Only what the way's own tags lack: its name, or any other name tag (the tiles index those too: tile.mjs OTHER_NAMES).
                v = [[nkind + 'n', x, g, s['m'] or s['s']] for x in s['nm'] if name_key(x) not in set(o['ak'])] + [[nkind + 'r', x, g, s['s']] for x in s['rf'] if ref_key(x) not in set(o['rk'])]
                if v:
                    parts.put(str(lid % PARTS), {'l': lid, 'v': [[k, x, g, w, tag] for k, x, g, tag in v]})
            # Coverage (the road-names audit's measure, one point per TIGER chunk, at most CHUNK_M apart): before, is there an OSM way within
            # COVER_M of it, and one carrying its name; after, is it on a new way, or its name on the way its sample went to.
            mid = len(ss) // 2
            if s['s'] == 'tiger':
                x, y = ss[mid][0], ss[mid][1]
                near = [osm[q[0]] for q in oix.near(x, y, COVER_M)]
                nkey = name_key(s['nm'][0]) if s['nm'] else ''
                point = {'road': bool(near), 'name': bool(nkey) and any(nkey in o['ak'] for o in near), 'named': bool(nkey), 'key': nkey,
                         'onto': onto[mid], 'state': 'copy' if isinstance(state[mid], tuple) else 'on' if state[mid] else 'new', 'new': None}
                cover.append(point)
            else:
                point = None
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
                if run >= MIN_NEW_M or (i == 0 and j == n - 1):
                    a = (ss[i - 1][4], ss[i - 1][5]) if i > 0 else (0, 0.0)
                    b = (ss[j + 1][4], ss[j + 1][5]) if j + 1 < n else (last, 1.0)
                    geom = sub_line(s['g'], a, b)
                    ends = [(round(geom[0][0], 5), round(geom[0][1], 5)), (round(geom[-1][0], 5), round(geom[-1][1], 5))]
                    # Joined to OSM: at a cut, onto the pavement the next sample lies on; at the line's own ends, onto OSM pavement within
                    # LINK_M. Never across water or rail, never onto a bridge or a freeway (joinable). A chunk's inner end is the next
                    # chunk's first vertex, as are TIGER's junctions.
                    def end_link(p):
                        return link_to(p, [q for q in oix.near(p[0], p[1], LINK_M) if joinable(s, osm[q[0]])], oix, osm, bix)
                    cut = lambda k: link_to(link[k][0], link[k][1], oix, osm, bix, 0) if link[k] and link[k][1] else None
                    head = cut(i - 1) if i > 0 else (end_link(geom[0]) if s['c'] == 0 else None)
                    tail = cut(j + 1) if j + 1 < n else (end_link(geom[-1]) if s['c'] == s['n'] - 1 else None)
                    geom = ([head] if head else []) + geom + ([tail] if tail else [])
                    geom = [(round(x, 5), round(y, 5)) for x, y in geom]
                    geom = [p for k, p in enumerate(geom) if k == 0 or p != geom[k - 1]]
                    if len(geom) > 1:
                        # The DOT's numbers along at least SHARE of the piece, within NEAR_SAME_M (a DOT number on a TIGER-only road:
                        # its corroboration). Nothing is borrowed from other TIGER lines.
                        pw, vw, by = 0.0, defaultdict(float), defaultdict(set)
                        for x, y, br, w, _, _ in ss[i:j + 1]:
                            pw += w
                            gv = set()
                            for k in {h[0] for h in six.near(x, y, NEAR_SAME_M, br) if src[h[0]]['s'] == 'dot'}:
                                for v in [('n', v) for v in src[k]['nm']] + [('r', v) for v in src[k]['rf']]:
                                    gv.add(v)
                                    by[v].add(src[k]['s'])
                            for v in gv:
                                vw[v] += w
                        names, refs, srcs = list(s['nm']), list(s['rf']), {s['s']}
                        for (kind, v), w in sorted(vw.items()):
                            if w >= SHARE * pw:
                                srcs |= by[(kind, v)]
                                if kind == 'n' and name_key(v) not in {name_key(q) for q in names}:
                                    names.append(v)
                                if kind == 'r' and ref_key(v) not in {ref_key(q) for q in refs}:
                                    refs.append(v)
                        # The rules OSM's ways get (round 2), though new ways are not routed: a county number from two sources (TIGER and a
                        # DOT line along it); a name only from a TIGER road line, that looks like a street, with ADDR_NEED NAD addresses on it
                        # nearest this piece.
                        rsrc = {v: ({s['s']} if v in s['rf'] else set()) | by[('r', v)] for v in refs}
                        keep_r = [v for v in refs if v.split()[0] not in COUNTY_NET or {'tiger', 'dot'} <= rsrc[v]]
                        pts = piece_addresses(geom) if names and s['s'] == 'tiger' and s['m'] in ROAD_MTFCC else {}  # once per piece
                        keep_n = [v for v in names if s['s'] == 'tiger' and s['m'] in ROAD_MTFCC
                                  and (set(name_key(v).split()) & STREET_TYPES or s['m'] in ('S1100', 'S1200'))
                                  and addresses_on(pts, name_key(v)) >= ADDR_NEED]
                        stats['new values refused'] += len(names) - len(keep_n) + len(refs) - len(keep_r)
                        names, refs = keep_n, keep_r
                        hw_, service = CLASS.get(s['m'], (None, None))
                        if hw_ is None:  # a DOT route: its network's class
                            r0 = (refs or [''])[0]
                            hw_ = 'motorway' if r0.startswith('I ') else 'primary' if r0.startswith('US ') else 'secondary'
                        stable = s['i'] if s['s'] == 'tiger' else '|'.join(s['rf'])  # TIGER's LINEARID; a DOT row id changes when the DOT republishes
                        sid = s['i'] + (f'#{s["c"]}' if s['n'] > 1 else '')
                        # Owner, 2026-11-30 (round 5): a road only TIGER has, named or not, stays out of routing until something
                        # confirms it (Google: of ten named TIGER-only roads two were real; Gulf View Rd lies in the Gulf). Routed:
                        # a DOT line along it, or the DOT's own line.
                        verified = 'dot' in srcs
                        reason = None if verified else ('TIGER only, named' if names or refs else 'TIGER only, unnamed')
                        piece_m = sum(seg_len(*geom[k], *geom[k + 1]) for k in range(len(geom) - 1))
                        stats[f"new_m {'routed' if verified else reason}, {'whole line' if i == 0 and j == n - 1 else 'part of a line'}"] += piece_m
                        if point is not None and i <= mid <= j:
                            point['new'] = 'routed' if verified else 'unverified'
                            point['newnames'] = [name_key(v) for v in names]
                        new_out.put('new', {'id': new_id(f"{st}:{s['s']}:{stable}:{ends[0]}:{ends[1]}", used), 'geom': [list(p) for p in geom],
                                            'names': names, 'refs': refs, 'class': hw_, **({'service': service} if service else {}),
                                            'src': s['s'], 'srcId': sid, **({'mtfcc': s['m']} if s['m'] else {}), 'srcs': sorted(srcs),
                                            # Stored with the reason it is not routed; tile.mjs leaves it out until a later source promotes it.
                                            **({} if verified else {'unverified': reason})})
                i = j + 1


# Hand-kept refusals (ingest-refuse.json): {"entries": [{"state", "way", "box": [s, w, n, e], "refuse": ["WI 26"], "source"}]}. A value is
# refused on the way only while the way lies inside the entry's box (as ways-extra.json): an id a mapper stretches onto other pavement is
# judged by the rules again.
REFUSE = {}
for _e in json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'ingest-refuse.json')))['entries']:
    REFUSE[int(_e['way'])] = (_e['box'], {ref_key(v) for v in _e['refuse']} | {'n' + name_key(v) for v in _e['refuse']})


def hand_refused(way, b, kind, x):
    e = REFUSE.get(way)
    if not e or b is None:
        return False
    (s, w, n, ea), values = e
    return s <= b[0] and w <= b[1] and b[2] <= n and b[3] <= ea and (ref_key(x) if kind == 'r' else 'n' + name_key(x)) in values


def finish_ways(parts, out, accepted=None, rejected=None, refused=None, nad_on=True, reasons=None):
    """Phase 4: per OSM way, the source values its samples went to (pass_sources), kept where the line runs along the way (pass_osm `along`)
    for ALONG_SHARE of its inner length or ALONG_M; a number also for SHARE of the whole way; a name a street touching the way's end already
    carries (that street spilling on past the junction) only for ALONG_M; a name a copy gives (a line drawn off the way) for as much of the
    copy, unless TIGER confirms the way's own name or two copies name it differently; across a class gap (guard_m) only on a way that long,
    beside it for GUARD_SHARE. A value along only part of the way carries `at`: [from, to] metres from the way's first node, so the tiles
    list it on that part alone (TIGER's Orange Grove Rd runs 571 m of OSM's 909 m Autumn Ridge Drive, not its bend). Writes each entry as
    it is decided; returns how many. Then the accuracy rules (new_why); `refused` (a dict) counts, per rule, the values only they refuse."""
    count = 0
    for key in parts.keys():
        agg = {}
        for r in parts.lines(key):
            a = agg.setdefault(r['l'], {'t': 0.0, 'ti': 0.0, 'conf': 0.0, 'b': None, 'nb': set(), 'near': set(), 'twin': set(), 'chunks': [],
                                        'along': defaultdict(float), 'v': defaultdict(float), 'tags': defaultdict(set), 'cn': set(), 'mc': False,
                                        'nad': defaultdict(set), 'cnear': set(), 'along_src': defaultdict(float), 'inventory': None})
            if 'nad' in r:
                for b, pts in r['nad'].items():
                    a['nad'][b] |= {tuple(p) for p in pts}
                continue
            if 'v' in r:
                for k, x, g, w, tag in r['v']:
                    e = (k, x, g, tag if k[-1] == 'r' else '')  # a number per source: each must pass the rules on its own
                    a['v'][e] += w
                    a['tags'][e].add(tag)
                continue
            a['w'], a['nk'], a['ak'], a['rk'], a['h'] = r['w'], r['nk'], r['ak'], r['rk'], r['h']
            a['xk'], a['ck'] = r.get('xk', []), r.get('ck', [])
            a['cn'] |= set(r['cn'])
            a['mc'] |= r['mc']
            a['cnear'] |= set(r['cnear'])
            if r['c'] == 0:
                a['first'] = r['f0']  # the way's first node: a span is read from here, and dropped if OSM reverses or splits the way
            a['t'] += r['t']
            a['ti'] += r['ti']
            a['conf'] += r['conf']
            a['nb'] |= set(r['nb'])
            a['near'] |= set(r['near'])
            a['twin'] |= set(r['twin'])
            a['chunks'].append((r['c'], r['t'], r['sp']))
            inventory = {tuple(pair) for pair in r.get('inventory', [])}
            a['inventory'] = inventory if a['inventory'] is None else a['inventory'] & inventory
            for k, x, w in r['a']:
                a['along'][(k, x)] += w
            for x, s_, w in r['as']:
                a['along_src'][(x, s_)] += w
            a['b'] = r['b'] if a['b'] is None else [min(a['b'][0], r['b'][0]), min(a['b'][1], r['b'][1]), max(a['b'][2], r['b'][2]), max(a['b'][3], r['b'][3])]
        for lid in sorted(agg):
            a = agg[lid]
            t = a['t']
            if (not a['v'] and not a['inventory']) or not t or a['b'] is None:
                continue
            need = max(min(ALONG_SHARE * a['ti'], ALONG_M), min(2 * STEP_M, 0.9 * a['ti']))  # never one sample (but most of a 13 m bridge)
            copied = {x for (k, x, g, _) in a['v'] if k == 'cn'}
            def why(k, x, g, w):
                """None when the value is kept, else the rule that refused it (counted in the coverage file)."""
                key = 'n' + name_key(x) if k[-1] == 'n' else 'r' + ref_key(x)
                if key in a['near'] and not (key[0] == 'n' and key in a['twin']):
                    return 'another way within 300 m carries it'  # and does not continue this one
                if k[0] == 'c':  # a copy ('cn', 'cr'): the line runs 25-150 m off the way, so pass_osm never saw it beside it
                    # ... and only for SHARE of the way: a copy has no span, so a 150 m copy never names a 4 km neighbour.
                    if g and not (t >= g and w >= GUARD_SHARE * t):
                        return 'class guard'
                    if k == 'cn' and len(copied) > 1:
                        return 'copies of two names'
                    if a['conf'] >= SHARE * t:
                        return 'TIGER confirms the way\'s own name'
                    return None if w >= SHARE * t else 'copy along under half the way'
                along = a['along'].get((k, x), 0.0)
                floor = ALONG_M if key in a['nb'] else need
                if not a['ti'] or along < floor or w < floor:
                    return 'junction spill (a touching way carries it)' if key in a['nb'] and along >= need and w >= need else 'not along enough of the way'
                if g and not (t >= g and w >= GUARD_SHARE * t):
                    return 'class guard'
                return None if k == 'n' or w >= SHARE * t else 'number along under half the way'
            own_names = {'n' + k for k in a['ak']}
            nearby = {k[1:] for k in (a['near'] | a['cn'] | own_names) if k[0] == 'n'}  # every OSM name within CARRIER_M, its own too
            def new_why(k, x, w, dot_ok, srcs, src=''):
                """The accuracy rules (owner, 2026-12-01), on a value the rules above keep: None, or the rule that refuses it."""
                if hand_refused(a['w'], a['b'], k[-1], x):
                    return '9 refused by hand (ingest-refuse.json)'
                # The line runs along (nearly) the whole way, same bearing: measured on the way (pass_osm), and by the samples that went to it
                # (a copy, 25-150 m off, by those alone). Never a way it crosses or only touches.
                along = a['along_src'].get((x, src), 0.0) if src else a['along'].get((k[-1], x), 0.0)  # a number: that source's own
                runs = (k[0] == 'c' or along >= ALONG_ALL * a['ti']) and w >= ALONG_ALL * t
                if k[-1] == 'r':
                    # ... unless OSM's own name says the number: County Road 88 takes CR 88 from a TIGER line drawn 8-40 m off it.
                    rk = ref_key(x)
                    net = (ref_parts(rk) or ('',))[0]
                    mine = set().union(set(), *(numbers(k_) for k_ in a['ak']), *(numbers(k_) for k_ in a['rk'] if (ref_parts(k_) or ('',))[0] == net))
                    said = numbers(rk) & mine  # OSM's own name, or own ref of that network, says this very number (217 C is not 217; CR U9 not CR 9)
                    if not runs and not said:
                        return '1 number along under 80% of the way'
                    # A ramp is never the route: a DOT line drawn along a freeway runs over its ramps too, and Austin's MoPac ramp to US 183 South
                    # (way 148902256, 1.1 km) numbered US 183 drew the permit's US-183 row up the ramp the wrong way.
                    # Only the ramp's own ref of that network excuses it: a ramp named "Exit 90" is not US 90.
                    own_ref = numbers(rk) & set().union(set(), *(numbers(k_) for k_ in a['rk'] if (ref_parts(k_) or ('',))[0] == net))
                    if str(a['h']).endswith('_link') and not own_ref:
                        return '3 a ramp never takes a route number'
                    # A number OSM marks retired (old_ref) comes back only when OSM's current names still say it (Louisiana's Ridge Road: old_ref
                    # LA 93, name_2 "State Route 93", LA 93 on Google); old_name and "Old Highway 90" are the retired route, not the road today.
                    rid = '|'.join(ref_parts(rk) or ())
                    if rid in a['xk'] and not (own_ref or rid in a['ck']):  # a current name states this very route, network and all
                        return '2 number OSM marks retired on the way (old_ref)'
                    if ref_conflict(rk, a['rk']):
                        return '2 number contradicts OSM\'s own'
                    if x.split()[0] in COUNTY_NET:
                        # A county or parish number: two sources (TIGER and the DOT, or OSM's own name or ref), and no number near it that
                        # it could be confused with (Lee Road 897 beside County Road 896; Parish Rd 217 C beside 217).
                        if not (said or {'tiger', 'dot'} <= srcs):
                            return '6 county number from one source only'
                        far = county_numbers(nearby | {k[1:] for k in a['near'] if k[0] == 'r'})
                        close = county_numbers(a['cnear'])
                        for n0, l0 in numbers(rk):
                            if any(n == n0 and l != l0 for n, l in far | close) or any(abs(n - n0) == 1 for n, _ in close):
                                return '6 county number beside one a letter or one off'
                    return None
                key = name_key(x)
                if any(same_name(key, o) for o in a['ak']):
                    return nad_gate(key)  # OSM's own name, spelled another way (South Bragaw Street / Bragaw St, Briarglen Drive / Briar Glen Dr)
                if any(near_miss(key, o) for o in nearby):
                    return '3 a suffix or spelling variant of an OSM name within 300 m'
                if a['ak']:
                    return nad_gate(key) if dot_ok else '4 another name than OSM\'s, and no DOT number agrees'
                if a['h'] not in NAME_CLASSES or a['mc'] or (a['h'].endswith('_link') and t < MIN_UNNAMED_M):
                    return '5a unnamed way of a class a name never goes on (service, track, short link, median crossing)'
                if not (srcs & ROAD_MTFCC):
                    return '5b unnamed way, and no TIGER road line (S1100-S1400) gives the name'
                if not runs:
                    return '5c unnamed way, line along under 80% of it'
                if not (set(key.split()) & STREET_TYPES or srcs & {'S1100', 'S1200'}):
                    return '5d unnamed way, and the name is no street name'
                return nad_gate(key)
            def nad_gate(key):
                # The National Address Database: ADDR_NEED distinct addresses on that street (its suffix and direction where both have one)
                # whose nearest OSM way is this one.
                if nad_on and addresses_on(a['nad'], key) < ADDR_NEED:
                    return '7 under 2 NAD addresses on the name nearest the way'
                return None
            vals, only_new, kept_srcs = defaultdict(float), {}, defaultdict(set)
            entries = sorted(a['v'].items(), key=lambda kv: kv[0][0][-1] == 'n')  # numbers first: a DOT number lets a name through
            old = {e: why(*e[:3], w) for e, w in entries}
            # The sources of a number: only its entries that pass on their own (the rules above, and along 80% of the way by that source
            # alone): TIGER's CR 561 along 800 m and a DOT line along 100 m are one source, not two.
            srcs_of = defaultdict(set)
            for e, w in entries:
                if old[e] is None and (e[0][-1] == 'n' or ((e[0][0] == 'c' or a['along_src'].get((e[1], e[3]), 0.0) >= ALONG_ALL * a['ti'])
                                                         and w >= ALONG_ALL * t)):
                    srcs_of[(e[0][-1], e[1])] |= a['tags'][e]
            for (k, x, g, src), w in entries:
                r = old[(k, x, g, src)]
                if r is None:
                    r = new_why(k, x, w, any(kk == 'r' and 'dot' in kept_srcs[(kk, xx)] for kk, xx in vals), srcs_of[(k[-1], x)], src)
                    if r is None:
                        vals[(k[-1], x)] += w
                        kept_srcs[(k[-1], x)] |= a['tags'][(k, x, g, src)]
                    else:
                        only_new.setdefault((k[-1], x), r)
                if r is not None and rejected is not None and k[-1] == 'n':
                    rejected.setdefault((lid, name_key(x)), r)
            if refused is not None:
                for kx, r in only_new.items():
                    if kx not in vals:
                        refused[r] = refused.get(r, 0) + 1
                        if reasons is not None:
                            reasons[(a['w'], kx[1])] = r
            # Where along the way each kept value runs: its runs over the way's chunks in order, each run its own span (never the hull of
            # two runs apart); none when they cover nearly the whole way.
            span, off = defaultdict(list), 0.0
            for c, ct, sp in sorted(a['chunks']):
                for k, x, runs in sp:
                    span[(k, x)] += [[off + p, off + q] for p, q in runs]
                off += ct
            at = {}
            for (k, x) in vals:
                runs = sorted(span.get((k, x)) or [])
                merged = []
                for p, q in runs:
                    if merged and p - merged[-1][1] <= 2 * STEP_M:
                        merged[-1][1] = max(merged[-1][1], q)
                    else:
                        merged.append([p, q])
                if merged and sum(q - p for p, q in merged) < 0.9 * t:
                    at[x] = [[round(p, 1), round(q, 1)] for p, q in merged]
            names = sorted({x for k, x in vals if k == 'n'}, key=lambda v: (name_key(v), v))
            names = [x for i, x in enumerate(names) if i == 0 or name_key(x) != name_key(names[i - 1])]
            refs = sorted({x for k, x in vals if k == 'r'})
            refs = [x for i, x in enumerate(refs) if i == 0 or ref_key(x) != ref_key(refs[i - 1])]
            if accepted is not None:
                for x in names:
                    accepted.add((lid, name_key(x)))
            if names or refs or a['inventory']:
                s, w, n, e = a['b']
                out({'way': a['w'], 'len': round(t, 1), 'first': a['first'], 'box': [round(s - 0.0002, 5), round(w - 0.0002, 5), round(n + 0.0002, 5), round(e + 0.0002, 5)],
                     'names': names, 'refs': refs, **({'at': {x: at[x] for x in names + refs if x in at}} if any(x in at for x in names + refs) else {}),
                     **({'inventory': sorted(a['inventory'])} if a['inventory'] else {})})
                count += bool(names or refs)
    return count


T0 = time.time()
def log(msg):
    print(f'  {time.time() - T0:7.0f} s  {msg}', file=sys.stderr, flush=True)


def conflate(st, osm_lines, sources, work, out, coverage=None, nad=(), reasons=None):
    """osm_lines: OPL lines; sources: iterable of {src, srcId, names, refs, coords, mtfcc?}; nad: NAD addresses (lat, lon, street key; none:
    no TIGER name passes); out(entry) gets each way entry, then each new way, in bounded memory (spooled through `work`). Returns (ways, new); `coverage` (a dict) gets the audit's numbers (summarise())."""
    blocks, n_osm, n_src = spool_inputs(st, osm_lines, sources, work, nad)
    if not n_src:
        raise SystemExit(f'{st}: no source lines')
    keys = blocks.keys()
    parts = Spool(os.path.join(work, 'parts'))
    matched = pass_osm(blocks, keys, n_osm, parts)
    log(f'{st}: OSM ways measured in {len(keys)} blocks')
    new_out, stats, cover, accepted = Spool(os.path.join(work, 'new')), defaultdict(float), [], set()
    pass_sources(st, blocks, keys, matched, parts, new_out, stats, cover)
    rejected, refused = {}, {}
    ways = finish_ways(parts, out, accepted, rejected, refused, reasons=reasons)  # reasons: {(way, value): the new rule that refused it}
    log(f'{st}: {ways} OSM ways named or numbered')
    new = unverified = 0
    if new_out.keys():
        for w in new_out.lines('new'):
            out(w)
            new += 1
            unverified += bool(w.get('unverified'))
    log(f'{st}: {new} new ways ({unverified} unverified); {stats["dup_m"] / 1000:.0f} km of source lines read as offset copies of OSM ways')
    log(f"{st}: values refused on new ways (round-2 rules): {int(stats['new values refused'])}")
    for k in sorted(k for k in stats if k.startswith('new_m ')):
        log(f'{st}: new ways, {k[6:]}: {stats[k] / 1000:.0f} km')
    if coverage is not None:
        coverage.update(summarise(cover, accepted, rejected), state=st, ways_named=ways, new_ways=new, new_unverified=unverified, new_routed=new - unverified,
                        refused_by_rule=dict(sorted({**refused, '8 values on new ways (rules 6-7)': int(stats['new values refused'])}.items())))
    return ways, new


def summarise(cover, accepted, rejected=None):
    """The audit's two numbers from the coverage points: of the TIGER points with no OSM road within COVER_M, how many now lie on a routed
    new way (or an unverified one, or are an offset copy of an OSM way); of the named points whose name no OSM way within COVER_M carries,
    how many now find it (added to the way the point went to, or on its new way)."""
    road_missing = [p for p in cover if not p['road']]
    name_missing = [p for p in cover if p['named'] and not p['name']]
    found = lambda p: (p['onto'] is not None and (p['onto'], p['key']) in accepted) or (p['new'] == 'routed' and p['key'] in p.get('newnames', ()))
    pct = lambda a, b: round(100 * a / b, 1) if b else 100.0
    routed = sum(p['new'] == 'routed' for p in road_missing)
    why = defaultdict(int)
    for p in name_missing:
        if found(p):
            continue
        if p['new'] == 'unverified':
            why['on a TIGER-only new way (unverified)'] += 1
        elif p['state'] == 'new':
            why['on a piece under 30 m (no new way)'] += 1
        elif p['onto'] is None:
            why['on no way it may name (a copy of no single way, or of another name)'] += 1
        else:
            why[(rejected or {}).get((p['onto'], p['key']), 'not offered (another way took the sample, or the way carries it already)')] += 1
    return {'points': len(cover), 'name_not_found_by_rule': dict(sorted(why.items(), key=lambda kv: -kv[1])), 'road_missing': len(road_missing), 'road_routed': routed,
            'road_unverified': sum(p['new'] == 'unverified' for p in road_missing), 'road_copy': sum(p['state'] == 'copy' for p in road_missing),
            'road_covered_pct': pct(routed, len(road_missing)), 'name_missing': len(name_missing),
            'name_found': sum(map(found, name_missing)), 'name_found_pct': pct(sum(map(found, name_missing)), len(name_missing))}


def nad_rows(path):
    """(lat, lon, street key) of a nad.py state file; nothing when there is none."""
    if os.path.exists(path):
        import csv
        with gzip.open(path, 'rt') as f:
            rows = csv.reader(f)
            if next(rows, None) != ['lat', 'lon', 'street']:
                raise SystemExit(f'{path}: not a nad.py state file (header lat,lon,street)')
            for r in rows:
                yield float(r[0]), float(r[1]), r[2]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('state')
    ap.add_argument('osm', help='OPL with node locations (highways, waterways, railways), or - for stdin')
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
            cs = tiger.counties(tiger.FIPS[st])
            if not cs:
                raise SystemExit(f'{st}: the Census lists no county files')
            for c in cs:
                yield c, tiger.get_zip(f'{tiger.BASE}tl_{tiger.YEAR}_{c}_roads.zip')  # read in memory, one county at a time: nothing unpacked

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
    os.makedirs(a.out, exist_ok=True)
    path, tmp = os.path.join(a.out, f'{st}.json.gz'), os.path.join(a.out, f'.{st}.json.gz.tmp')
    # JSON lines, gzip, mtime 0: a header, then one OSM way entry or new way per line (format: the module docstring).
    with gzip.GzipFile(tmp, 'wb', 9, mtime=0) as f:
        f.write((json.dumps({'state': st, 'year': tiger.YEAR, 'format': 'ingest-jsonl-2', 'sources': note}, separators=(',', ':')) + '\n').encode())
        write = lambda e: f.write((json.dumps(e, separators=(',', ':'), ensure_ascii=False) + '\n').encode())
        coverage = {}
        # NAD_DIR/<ST>.csv.gz (nad.py extract: lat,lon,street): every TIGER name needs NAD's addresses, so a state without its file adds no
        # TIGER names, and that is refused unless NAD_OPTIONAL is 1 or lists the state (a publish must never ship one by mistake).
        nad_path = os.path.join(os.environ.get('NAD_DIR') or '.', f'{st}.csv.gz')
        optional = os.environ.get('NAD_OPTIONAL', '')
        if not os.path.exists(nad_path):
            if not (optional == '1' or st in re.split(r'[\s,]+', optional.upper())):
                raise SystemExit(f'{st}: no NAD file {nad_path}: set NAD_DIR, or NAD_OPTIONAL={st} for a state the NAD lacks (no TIGER names then)')
            log(f'{st}: no NAD file ({nad_path}), NAD_OPTIONAL: no TIGER names')
        ways, new = conflate(st, sys.stdin if a.osm == '-' else open(a.osm), sources(), work, write, coverage, nad_rows(nad_path))
    os.replace(tmp, path)
    with open(os.path.join(a.out, f'{st}.coverage.json'), 'w') as f:
        json.dump(coverage, f, indent=1)
    shutil.rmtree(work, ignore_errors=True)
    print(json.dumps({'bytes': os.path.getsize(path), **coverage}))


if __name__ == '__main__':
    main()
