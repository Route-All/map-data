"""Bridge rows checked against the map's own roads (OSM, the source of the road tiles and the route's road names), 2026-12-09.

The app puts a bridge on a route only when the road at that point of the route is the bridge's road (app shared/bridgeChecks.ts roadIs:
a shared route number, or the route road's name words inside the bridge's text). The route's roads are OSM's, so each NBI row is
checked here with the same rule against OSM, at the structure itself:

1. the structure: the OSM highway bridge way within 300 m whose ref or name the NBI 'carried' text names (else the only one within 60 m);
2. the road under it: the OSM ways that cross that bridge way at a lower layer. When none of them meets the NBI 'under' text, their
   ref and name are added to it (the mapping), so the route on that road finds the bridge; NY's 2026 file names a road by its LRS code
   ("2 | 278I278IX2M14015 | Eastbound"), which no route road can meet.
3. railroad overpasses: OSM rail bridges over a road. The NBI lists highway bridges only, so every railroad bridge over a road is
   missing from it. Each is added as a row over that road, with the road's OSM maxheight where tagged (else none: a gray "no
   clearance on record" check in the app, which is what the driver needs to know).
4. short bridges: OSM highway bridges with no NBI structure near (the NBI lists spans over 20 ft only) that carry a posted limit
   (maxweight, maxwidth, maxheight) are added. One with no posted limit is counted only: it has nothing to check a load against.
"""
import bridges_tiger as T
import json, math, re, collections
from bridges_validate import LAT, LNG, ID, ON, CARRIED, UNDER, UNDER_REF, OVER, UNDER_FT, WIDTH, OPR_T, POSTING, STATUS, MIN_FT, METHOD
from bridges_validate import ROADS, MINOR, m, feet_of, key

US_CODES = set('AK AL AR AZ CA CO CT DC DE FL GA HI IA ID IL IN KS KY LA MA MD ME MI MN MO MS MT NC ND NE NH NJ NM NV NY OH OK OR PA '
               'RI SC SD TN TX UT VA VT WA WI WV WY'.split())

# ---- the app's road rule (shared/bridgeChecks.ts routeKeys / nameCore / nameIn / roadIs, app#fix/bridge-road-match), kept in step with it ------------------------------------

ROUTE_NO = re.compile(r'\b(INTERSTATE|IH|I|U\.?\s?S\.?|SR|SH|CR|STATE (?:ROUTE|HIGHWAY|HWY|RTE)|COUNTY (?:ROAD|RD|ROUTE)|ROUTE|RTE|RT|HWY|'
                      r'HIGHWAY|[A-Z]{2}|M|K)[\s-]*(\d+)([A-Z]?)\b')
SUFFIX = re.compile(r'\b(ROAD|RD|STREET|ST|AVENUE|AVE|DRIVE|DR|LANE|LN|BOULEVARD|BLVD|HIGHWAY|HWY|PIKE|PKWY|PARKWAY|WAY|COURT|CT|CIRCLE|'
                    r'CIR|TRAIL|TRL|PLACE|PL|NORTH|SOUTH|EAST|WEST|N|S|E|W)\b')
ABBR = dict(ROAD='RD', STREET='ST', AVENUE='AVE', DRIVE='DR', LANE='LN', BOULEVARD='BLVD', HIGHWAY='HWY', PARKWAY='PKWY', COURT='CT',
            CIRCLE='CIR', TRAIL='TRL', PLACE='PL', NORTH='N', SOUTH='S', EAST='E', WEST='W', NORTHEAST='NE', NORTHWEST='NW', SOUTHEAST='SE',
            SOUTHWEST='SW')
ROAD_WORD = '(?:RD|ST|AVE|DR|LN|BLVD|HWY|PKWY|CT|CIR|TRL|PL|WAY|PIKE)'

MATCH_M = 300  # the app's bridge match reach (shared/bridgeChecks.ts)

def route_keys(text):
    out = set()
    for mm in ROUTE_NO.finditer(re.sub(r'[.,;/&()]', ' ', str(text or '').upper())):
        p, n, l = re.sub(r'\s+', ' ', mm.group(1)), str(int(mm.group(2))), mm.group(3)
        c = ('I' if p in ('I', 'IH', 'INTERSTATE') else 'US' if re.fullmatch(r'U ?S', p) else
             'S' if re.match(r'(SR|SH|CR|STATE|COUNTY)', p) or p in ('M', 'K') or (len(p) == 2 and p in US_CODES) else
             '*' if p in ('ROUTE', 'RTE', 'RT', 'HWY', 'HIGHWAY') else None)
        if not c: continue
        if l: out.add(f'{c}{n}{l}')
        if not l or l in 'NSEW': out.add(f'{c}{n}')
    return out

def keys_meet(a, b):
    for k in a:
        n = re.sub(r'^\D+', '', k)
        for j in b:
            if j == k or ((k[0] == '*' or j[0] == '*') and re.sub(r'^\D+', '', j) == n): return True
    return False

ORDINAL = {w: str(i) for i, w in enumerate('FIRST SECOND THIRD FOURTH FIFTH SIXTH SEVENTH EIGHTH NINTH TENTH ELEVENTH TWELFTH THIRTEENTH '
                                            'FOURTEENTH FIFTEENTH SIXTEENTH SEVENTEENTH EIGHTEENTH NINETEENTH TWENTIETH'.split(), 1)}

def plain_name(s):
    s = re.sub(r"['’.]", '', str(s or '').upper()); s = re.sub(r'[^A-Z0-9 ]+', ' ', s)
    s = re.sub(r'\b([NSEW])(\d+)', r'\1 \2', s)  # E125 ST: East 125th Street
    s = re.sub(r'\b[A-Z]+\b', lambda m: ORDINAL.get(m.group(0), m.group(0)), s)  # THIRD STREET: 3rd Street
    s = re.sub(r'\b(\d+)(?:ST|ND|RD|TH)\b', r'\1', s); s = re.sub(r'\b[A-Z]+\b', lambda m: ABBR.get(m.group(0), m.group(0)), s)
    return f" {re.sub(r'\s+', ' ', s).strip()} "

def name_core(name):
    full = plain_name(name).strip()
    core = re.sub(r'\s+', ' ', re.sub(r'\b(RD|ST|AVE|DR|LN|BLVD|HWY|PKWY|CT|CIR|TRL|PL|NE|NW|SE|SW)\b', ' ', SUFFIX.sub(' ', full))).strip()
    if not core: return full if ' ' in full else None
    if core.isdigit(): return core if full != core else None
    return core if len(core) >= 3 else None

def name_in(core, text):
    if not core or not text: return False
    t = plain_name(text)
    return bool(re.search(f' (?:[NSEW] )?{core} {ROAD_WORD} ', t)) if core.isdigit() else f' {core} ' in t

def road_is(way, *texts):
    """The app's roadIs with an OSM way as the route's road: its ref / name against the bridge's texts."""
    keys = route_keys(way['ref']) | route_keys(way['name'])
    tk = set().union(*(route_keys(t) for t in texts))
    core = name_core(way['name'])
    return keys_meet(keys, tk) or any(name_in(core, t) for t in texts if t)

WORD_SKIP = {'ROAD', 'STREET', 'AVENUE', 'DRIVE', 'LANE', 'BOULEVARD', 'HIGHWAY', 'ROUTE', 'STATE', 'COUNTY', 'NORTH', 'SOUTH', 'EAST',
             'WEST', 'PARKWAY', 'FREEWAY', 'EXPRESSWAY', 'RAMP', 'INTERSTATE', 'CONNECTOR', 'PLACE', 'COURT', 'CIRCLE', 'TRAIL', 'PIKE',
             'BYPASS', 'BUSINESS', 'SPUR', 'LOOP', 'OVER', 'UNDER', 'BRIDGE', 'CREEK', 'RIVER', 'BRANCH', 'RAILROAD', 'RAILWAY', 'ACCESS',
             'EXIT', 'ENTRANCE', 'FRONTAGE', 'SERVICE', 'NORTHBOUND', 'SOUTHBOUND', 'EASTBOUND', 'WESTBOUND', 'TOLL', 'TURNPIKE'}

# States' own route spellings the app's rule does not read (all-states scan, 2026-12-09): VA "IS 95", AR "IR 440", WI "STH 213" / "USH 51",
# OH "USR 52" / "CH 56", IL "ILL 37", WY "WYO 230", MN "CSAH 58", TX "FM 370". Used only as evidence that two spellings are one road;
# federal-aid numbers (FAS, FAP, FAU, NFA) are not route numbers and are left out.
NUMBERED = re.compile(r'\b(INTERSTATE|IS|IR|IH|I|USH|USR|U\.?S\.?|STH|SR|SH|ILL|WYO|WIS|CSAH|CH|CR|FM|RM|RS|SH|STATE ROUTE|COUNTY ROAD|ROUTE|'
                      r'RTE|RT|HWY|HIGHWAY|STATE ROAD|TOWN ROAD|[A-Z]{2}|M|K)[\s-]*(?:[A-Z]-?)?(\d+)\b')  # SR T660: a Virginia town's route 660

def numbers(text):
    t = re.sub(r'\b([A-Z])\.\s?([A-Z])\.', r'\1\2', str(text or '').upper())  # C.R. 20: CR 20
    return {str(int(n)) for _, n in NUMBERED.findall(re.sub(r"[.,;/&()']", ' ', t))}

def plain(text):
    """Words without apostrophes or periods: DICKEY'S CREEK RD. -> DICKEYS CREEK RD."""
    t = re.sub(r"\.(?=[A-Za-z])", ' ', str(text or ''))  # "Old Orch.Loop" is two words
    t = re.sub(r'(?<=[a-z])(?=[A-Z])|(?<=[A-Za-z]{2})(?=\d)', ' ', t)  # FowlersFerryRd/635, AllgnySpringsRd637
    t = re.sub(r'\s+', ' ', re.sub(r'[^A-Z0-9 ]+', ' ', re.sub(r"['.]", '', t.upper()))).strip()
    return re.sub(r'\bMLK\b', 'MARTIN LUTHER KING', t)  # MLK Jr Way: Martin Luther King Jr. Way, in every state

KIND = {'RD': 'RD', 'ROAD': 'RD', 'ST': 'ST', 'STREET': 'ST', 'AVE': 'AVE', 'AV': 'AVE', 'AVENUE': 'AVE', 'DR': 'DR', 'DRIVE': 'DR',
        'LN': 'LN', 'LANE': 'LN', 'BLVD': 'BLVD', 'BOULEVARD': 'BLVD', 'CT': 'CT', 'COURT': 'CT', 'CIR': 'CIR', 'CIRCLE': 'CIR',
        'PL': 'PL', 'PLACE': 'PL', 'TRL': 'TRL', 'TRAIL': 'TRL', 'CONN': 'CONN', 'CONNECTOR': 'CONN', 'WAY': 'WAY', 'LOOP': 'LOOP',
        'TER': 'TER', 'TERRACE': 'TER', 'PKWY': 'PKWY', 'PARKWAY': 'PKWY', 'HWY': 'HWY', 'HIGHWAY': 'HWY', 'PIKE': 'HWY', 'TPKE': 'HWY'}

def road_kind(text):
    """The road word ending a name (Skiffes Creek Circle -> CIR, SKIFFES CR CONN -> CONN), or None. Direction words after it are skipped."""
    w = [x for x in plain(text).split() if x not in ('N', 'S', 'E', 'W', 'NE', 'NW', 'SE', 'SW', 'NORTH', 'SOUTH', 'EAST', 'WEST', 'EXT')]
    return KIND.get(w[-1]) if len(w) >= 2 else None

def abbreviates(short, full):
    """HMPT RDS C PW / HAMPTON ROADS CENTER PARKWAY: two or more words of 3+ letters, in order, each the start letter and some of the
    letters of a distinct word of the map's name, one of them shorter than its word (an abbreviation, not the same word)."""
    sub = lambda a, b: a[0] == b[0] and (it := iter(b)) is not None and all(c in it for c in a)
    words = [w for w in full.split() if len(w) >= 3 and w not in GENERIC_WORDS]
    toks = [w for w in short.split() if len(w) >= 3 and w.isalpha() and w not in DIRECTION_WORDS]
    i, hits, shorter = 0, 0, False
    for tk in toks:
        for j in range(i, len(words)):
            if sub(tk, words[j]): hits += 1; shorter |= len(tk) < len(words[j]); i = j + 1; break
    return hits >= 2 and shorter and hits >= len(words) - 1

GENERIC_WORDS = {'ROAD', 'STREET', 'AVENUE', 'DRIVE', 'LANE', 'BOULEVARD', 'HIGHWAY', 'PARKWAY', 'COURT', 'CIRCLE', 'TRAIL', 'PLACE', 'WAY',
                 'NORTH', 'SOUTH', 'EAST', 'WEST', 'THE', 'AND', 'OLD', 'NEW'}

def edits(a, b):
    """Levenshtein distance, stopping early past 2."""
    if abs(len(a) - len(b)) > 2: return 3
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i] + [0] * len(b)
        for j, cb in enumerate(b, 1): cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb))
        if min(cur) > 2: return 3
        prev = cur
    return prev[-1]

def similar(way, *texts):
    """The same road spelled another way: the app's rule; or the same route number in another class or spelling (SR 1 / US 1,
    IS 664 / I 664, Route 690 / CR 690); or a distinctive name word in common (Dickey's Creek Rd / Dickeys Creek Road); or the
    same letters run together (South Run Road / Southrun Road)."""
    if road_is(way, *texts): return True
    if any(similar({'name': a, 'ref': a if re.search(r'\d', a) else None}, *texts) for a in way.get('alts') or ()): return True
    t = ' '.join(str(x) for x in texts if x)
    if numbers(way['ref']) | numbers(way['name']) and (numbers(way['ref']) | numbers(way['name'])) & numbers(t): return True
    # an old alignment by its number: OLD 82 / Old Route 82
    old = lambda x: set(re.findall(r'\bOLD\s+(?:(?:STATE\s+)?(?:ROUTE|RTE|RT|HIGHWAY|HWY|SR|US|NY)\s+)?0*(\d{1,4})\b', plain(x)))
    if old(way['name']) & old(t): return True
    # initials: GWMP / George Washington Memorial Parkway, BW PKWY / Baltimore-Washington Parkway
    ini = ''.join(w[0] for w in plain(way['name']).split() if w not in ('OF', 'THE', 'AND'))
    if len(ini) >= 3 and any(len(w) >= 3 and ini.startswith(w) and len(w) >= len(ini) - 1 for w in plain(t).split()): return True
    words = lambda x: set(re.findall(r'[A-Z]{4,}', plain(x))) - WORD_SKIP
    a, b = words(way['name']), words(t)
    # a shared word with another kind of road is another road (Skiffes Creek Circle is not the SKIFFES CR CONNector)
    ka, kb = road_kind(way['name']), {road_kind(x) for x in re.split(r'\s*/\s*|;', t)} - {None}
    if ka and kb and ka not in kb: return False
    if a & b: return True
    if abbreviates(plain(t), plain(way['name'])): return True
    # one or two letters off (NAWNEY / NANNEYS CREEK): a typo, in a word of six letters or more
    if any(min(len(x), len(y)) >= 6 and edits(x, y) <= 2 for x in a for y in b): return True
    # a state's abbreviation of the same word (ORCH / ORCHARD, CEMTERY / CEMETERY is not): 4+ letters, the start of a 6+ letter word
    if any(len(y) >= 6 and y.startswith(x) or len(x) >= 6 and x.startswith(y) for x in a for y in b if min(len(x), len(y)) >= 4): return True
    # the whole name with the spaces taken out (EASTSIDE ROAD / EAST SIDE ROAD: the direction word is part of the name)
    joined = lambda x: re.sub(r'\s', '', plain(x))
    own = [way['name']] + [x for x in re.split(r';', way.get('ref') or '')]  # a road known by its number alone: MCB 8 / MCB-8
    if any(o and joined(o) and joined(o) == joined(x) for o in own for tx in texts if tx for x in re.split(r'\s*/\s*|;', str(tx))): return True
    core = re.sub(r'\s', '', SUFFIX.sub(' ', plain(way['name'])))
    if not core: return False
    parts = [re.sub(r'\s', '', SUFFIX.sub(' ', plain(x))) for x in re.split(r'\s*/\s*|;', t)]
    return any(core == q for q in parts) or (len(core) >= 6 and any(core in q for q in parts))

PLACEHOLDER = re.compile(r'^\W*(?:(?:US|SR|CR|I|ROUTE|RTE|RT)?\s*0+|ROAD|RD|STREET|ST|FOREST (?:ROAD|RD|SERVICE (?:ROAD|RD))|FS ROAD|UNNAMED(?: ROAD| STREET)?|'
                         r'N/?A|NONE|PRIVATE(?: ROAD| DRIVE)?|ACCESS(?: ROAD| RD)?|(?:\w+ )?CONNECTOR(?: \w)?|RAMPS?(?: \w{1,3})?|LOCAL ROAD|CITY STREET|'
                         r'COUNTY ROAD|TOWNSHIP ROAD|TOWN ROAD|PARK ROAD|NO DATA(?: ENTERED)?|UNKNOWN|\d+|'
                         r'(?:(?:NORTH|SOUTH|EAST|WEST)\s*BOUND|[NSEW]B)(?:\s+(?:LANES?|ROADWAY))?)\W*$', re.I)  # SOUTHBOUND: a direction, no road name

RAMP = re.compile(r'\b(RAMPS?|RMPS?|EXIT|ENTRANCE|ENTRY|ON-?RAMP|OFF-?RAMP|CD)\b|\bRAMP|RAMP\b', re.I)

def bare_number(*texts):
    """NBI road texts that are only a route number (ROUTE 1124, CR 680 E, SR 0612): no name to match on."""
    t = [str(x).strip() for x in texts if x and str(x).strip()]
    return bool(t) and all(re.fullmatch(r'\W*(?:[A-Z]{1,3}|ROUTE|RTE|STATE ROUTE|COUNTY ROAD|SECONDARY ROUTE)?[\s-]*\d+[A-Z]?(?:\s*[NSEW]B?L?)?\W*', x, re.I) for x in t)

def placeholder(*texts):
    """An NBI road text that names no road (ROUTE 0000, ROAD, FOREST ROAD, UNNAMED ROAD, RAMP G): only the map can say which it is."""
    t = [str(x).strip() for x in texts if x and str(x).strip()]
    return not t or all(PLACEHOLDER.match(x) for x in t)

def county_only(way):
    """A map road known only by its county number: CR 1 named "County Road 1", or no name at all."""
    by_number = bool(re.fullmatch(r'(County|Co\.?)\s+(Road|Route|Rd|Rte|Highway|Hwy)\s+\d+\w?', str(way['name'] or ''), re.I))
    if not way['ref']: return by_number  # "County Route 16" with no ref
    return bool(re.match(r'^(CR|C\.?R\.?)\s*\w+$', str(way['ref']).split(';')[0].strip(), re.I)) and (not way['name'] or by_number)

def label(way):
    """How a mapped road is written into a row: "I 278 / Brooklyn-Queens Expressway"."""
    refs = [r.strip() for r in str(way['ref'] or '').split(';') if r.strip()]
    return ' / '.join(dict.fromkeys(refs + ([way['name']] if way['name'] else []))) or None

# ---- OSM ways ----------------------------------------------------------------------------------------------------------------------------

def tons(v):
    """OSM maxweight -> metric tonnes (the rows' unit): "10 st" short tons, "40000 lbs", "20 t" / "20" tonnes."""
    s = str(v or '').strip().lower()
    a = re.fullmatch(r'(\d+(?:\.\d+)?)\s*(st|t|tons?|lbs?|kips?)?', s)
    if not a: return None
    x, u = float(a.group(1)), a.group(2) or 't'
    t = x * 0.90718 if u in ('st', 'ton', 'tons') else x / 2204.62 if u.startswith('lb') else x * 0.45359 if u.startswith('kip') else x
    return round(t, 1) if 0 < t < 200 else None

ALT_TAGS = ('alt_name', 'old_name', 'official_name', 'loc_name', 'short_name', 'reg_name', 'name_1', 'old_ref', 'alt_ref', 'official_ref',
            'unsigned_ref', 'nat_ref', 'reg_ref')

def alts(t):
    """The way's other names and numbers (a renamed road's old_name, TIGER's base name): evidence that a bridge's text is this road."""
    out = [x.strip() for k in ALT_TAGS for x in str(t.get(k) or '').split(';') if x.strip()]
    base = t.get('tiger:name_base')
    if base: out += [f"{b.strip()} {t.get('tiger:name_type') or ''}".strip() for b in str(base).split(';') if b.strip()]
    return out

def layer(t, bridge):
    try: return int(str(t.get('layer')).split(';')[0])
    except (TypeError, ValueError): return 1 if bridge else 0

CELL = 0.002

def cells_of(a, b):
    """The grid cells a segment's box covers ((lng, lat) points)."""
    y0, y1 = sorted((math.floor(a[1] / CELL), math.floor(b[1] / CELL))); x0, x1 = sorted((math.floor(a[0] / CELL), math.floor(b[0] / CELL)))
    if (y1 - y0 + 1) * (x1 - x0 + 1) > 400: return []  # a way across the state in one segment (a ferry line): never a bridge's road
    return [(y, x) for y in range(y0, y1 + 1) for x in range(x0, x1 + 1)]

def load_ways(path, rows):
    """GeoJSON-seq of the state's roads and railways -> the ways that matter: every bridge (road or rail), and every road with a point
    within ~400 m of an NBI row or a bridge. Two passes over the file, so a state's millions of residential ways are never all held."""
    def parse(line):
        f = json.loads(line.lstrip('\x1e')); t = f.get('properties', {}); g = f.get('geometry') or {}
        if g.get('type') != 'LineString': return None
        hw, rail = t.get('highway'), t.get('railway') == 'rail'
        if hw not in ROADS | MINOR and not rail: return None
        br = str(t.get('bridge') or 'no') not in ('no', 'abandoned') and not t.get('tunnel') in ('yes', 'building_passage')
        return {'c': g['coordinates'], 'ref': t.get('ref'), 'name': t.get('name'), 'hw': hw, 'rail': rail, 'bridge': br,
                'layer': layer(t, br), 'maxheight': t.get('maxheight'), 'maxweight': t.get('maxweight'), 'maxwidth': t.get('maxwidth'),
                'operator': t.get('operator'), 'alts': alts(t)}
    keep, interest = [], set()
    for r in rows: interest |= {(math.floor(r[LAT] / CELL) + dy, math.floor(r[LNG] / CELL) + dx) for dy in (-2, -1, 0, 1, 2) for dx in (-2, -1, 0, 1, 2)}
    with open(path) as h:
        for line in h:
            if '"bridge"' not in line: continue
            w = parse(line)
            if w and w['bridge']:
                keep.append(w)
                for p in w['c']: interest |= {(math.floor(p[1] / CELL) + dy, math.floor(p[0] / CELL) + dx) for dy in (-1, 0, 1) for dx in (-1, 0, 1)}
    with open(path) as h:
        for line in h:
            if '"bridge"' in line and '"bridge":"no"' not in line: continue  # taken in the first pass
            w = parse(line)
            if w and not w['bridge'] and any((math.floor(p[1] / CELL), math.floor(p[0] / CELL)) in interest for p in w['c']): keep.append(w)
    return keep

class Index:
    def __init__(self, ways):
        self.ways, self.g = ways, collections.defaultdict(set)
        for wi, w in enumerate(ways):
            c = w['c']
            for i in range(len(c) - 1):
                for k in cells_of(c[i], c[i + 1]): self.g[k].add((wi, i))
    def near(self, lat, lng, radius):
        """{way index: metres} for ways with a segment within radius of the point."""
        n = int(radius / 150) + 1; cy, cx = math.floor(lat / CELL), math.floor(lng / CELL); out = {}
        for dy in range(-n, n + 1):
            for dx in range(-n, n + 1):
                for wi, i in self.g.get((cy + dy, cx + dx), ()):
                    c = self.ways[wi]['c']; d = seg_m((lat, lng), c[i], c[i + 1])
                    if d <= radius and d < out.get(wi, 1e9): out[wi] = d
        return out
    def crossing(self, wi):
        """(other way index, (lat, lng)) for every way whose segments properly cross way wi's."""
        c, out = self.ways[wi]['c'], {}
        for i in range(len(c) - 1):
            for k in cells_of(c[i], c[i + 1]):
                for wj, j in self.g.get(k, ()):
                    if wj == wi or wj in out: continue
                    d = self.ways[wj]['c']; p = cross(c[i], c[i + 1], d[j], d[j + 1])
                    if p: out[wj] = p
        return out

def mid_of(c):
    """(lat, lng) of a way's middle vertex."""
    p = c[len(c) // 2]; return (p[1], p[0])

def seg_m(p, a, b):
    """Metres from p (lat, lng) to segment a-b ((lng, lat))."""
    k = math.cos(math.radians(p[0])) * 111320; ax, ay, bx, by = (a[0] - p[1]) * k, (a[1] - p[0]) * 110574, (b[0] - p[1]) * k, (b[1] - p[0]) * 110574
    dx, dy = bx - ax, by - ay; L = dx * dx + dy * dy
    t = 0 if L == 0 else max(0, min(1, -(ax * dx + ay * dy) / L))
    return math.hypot(ax + t * dx, ay + t * dy)

def cross(a, b, c, d):
    """The point (lat, lng) where segments a-b and c-d cross strictly inside both (a shared end is a junction, not a crossing)."""
    r, s = (b[0] - a[0], b[1] - a[1]), (d[0] - c[0], d[1] - c[1]); den = r[0] * s[1] - r[1] * s[0]
    if den == 0: return None
    t = ((c[0] - a[0]) * s[1] - (c[1] - a[1]) * s[0]) / den; u = ((c[0] - a[0]) * r[1] - (c[1] - a[1]) * r[0]) / den
    if 1e-6 < t < 1 - 1e-6 and 1e-6 < u < 1 - 1e-6: return (a[1] + t * r[1], a[0] + t * r[0])
    return None

# ---- the checks --------------------------------------------------------------------------------------------------------------------------

DIRECTION_WORDS = {'EASTBOUND', 'WESTBOUND', 'NORTHBOUND', 'SOUTHBOUND', 'EB', 'WB', 'NB', 'SB', 'EBL', 'WBL', 'NBL', 'SBL', 'EAST', 'WEST',
                   'NORTH', 'SOUTH', 'BOUND', 'N', 'S', 'E', 'W', 'LANES', 'LANE', 'AND', 'BOTH', 'DIRECTIONS'}

def no_name(text):
    """An under text that names no road: digits only (AZ 00000) or directions only (NY 'Eastbound / Westbound')."""
    return not set(re.findall(r'[A-Z]+', plain(text))) - DIRECTION_WORDS

def check_roads(st, rows, ways_path, stats, review, base=None, tiger=None, fixed=None):
    """Correlates the state's NBI rows with OSM's roads (in place: mapped road names added to 'carried' / 'under'), then returns the rows
    to add: railroad overpasses and short bridges with a posted limit. base: {structure: the 2025 build's under text}, kept as evidence:
    a road under the structure that 2025 named (NY's 2025 "RTE I278") and 2026 does not is mapped when OSM has it crossing there."""
    base = base or {}
    nbi = [r for r in rows if r[METHOD] not in ('OSM', 'NTI')]
    ways = load_ways(ways_path, nbi); ix = Index(ways)
    used, named_s = set(), set()  # bridge ways an NBI row took; those it took by name
    def review_kind(near):
        """Why a bridge is on the review list: the map has no road there, has one with no name or number, or names it otherwise."""
        close = [wi for wi, d in near.items() if d <= 30 and ways[wi]['hw']]
        if not any(ways[wi]['hw'] for wi, d in near.items() if d <= 150): return 'no map road'
        if close and not any(label(ways[wi]) for wi in close):
            # an unnamed driveway or track at the bridge, a named public road beside it: checked on Google in Virginia, these are private
            # driveways and school or church drives off the named road, which a truck on that road never crosses
            if any(ways[wi]['hw'] in ('service', 'track') for wi in close) and any(label(ways[wi]) and ways[wi]['hw'] in ROADS for wi, d in near.items() if d <= 60):
                return 'side road unnamed on the map'
            return 'map road unnamed'
        return 'named differently'
    def under_by_census(r):
        """The road under, placed by the Census road file within 300 m and a named map road on it: the map's name added."""
        tp = T.place(tiger, r[LAT], r[LNG], (r[UNDER],), ways, ix, similar, label, placeholder, radius=300)
        if not tp or tp[0] != 'map': return False
        lb = label(ways[tp[1]]); r[UNDER] = f'{r[UNDER]} / {lb}' if r[UNDER] else lb
        stats['map: road under placed by the Census road file, mapped'] += 1
        review.setdefault('mapped', []).append({'state': st, 'structure': r[ID], 'how': 'census under', 'at': [r[LAT], r[LNG]], 'under': r[UNDER]}); return True
    fixed = fixed or {}
    for r in nbi:
        # some states write the crossing as one text in the feature-under field, "HUNTER ST O ROCKFISH RUN" (Hunter Street over Rockfish
        # Run), with no name in the road field (ROUTE 0000): the road before the O is the one on the bridge, the feature after it is under
        if (ov := re.match(r'^(.+?)\s+O(?:VER)?\s+(.+)$', str(r[UNDER] or ''), re.I)) and road_kind(ov.group(1)):
            if placeholder(r[CARRIED], r[ON]): r[CARRIED] = ov.group(1)
            elif bare_number(r[CARRIED], r[ON]): r[CARRIED] = f'{r[CARRIED]} / {ov.group(1)}'
            r[UNDER] = ov.group(2)
        f = fixed.get(f'{st}:{key(r[ID])}')
        if f:
            # checked by hand on Google Maps and the map (bridges-mapping.json): the map's road names, and the place when the NBI's is off
            if f.get('at'): r[LAT], r[LNG] = f['at']
            if f.get('on'): r[CARRIED] = f"{r[CARRIED]} / {f['on']}" if r[CARRIED] else f['on']
            if f.get('under'): r[UNDER] = f"{r[UNDER]} / {f['under']}" if r[UNDER] else f['under']
            stats['map: checked by hand, a map gap (road missing from the map)' if f.get('gap') else 'map: checked by hand (bridges-mapping.json)'] += 1
            continue
        def one_county(at, under):
            """The county road on the point (within 20 m) when every other named road within 60 m is the same county road or the
            road the NBI lists under the bridge (I 88 below the CR 23 bridge)."""
            rest = [(wi, d) for wi, d in at if not (under and similar(ways[wi], under))]
            if not rest or rest[0][1] > 20 or not county_only(ways[rest[0][0]]): return None
            num = numbers(ways[rest[0][0]]['ref']) | numbers(ways[rest[0][0]]['name'])
            # every other named road is the same county road, or (the point within 5 m of the county road) at least 25 m off
            if all(county_only(ways[wi]) and (numbers(ways[wi]['ref']) | numbers(ways[wi]['name'])) == num or (rest[0][1] <= 5 and d >= 25)
                   for wi, d in rest[1:]): return rest[0][0]
            return None
        near = ix.near(r[LAT], r[LNG], 300)
        cands = {wi: d for wi, d in near.items() if ways[wi]['bridge'] and ways[wi]['hw']}
        under_of = lambda wi: [ways[wj] for wj in ix.crossing(wi) if ways[wj]['hw'] and ways[wj]['layer'] < ways[wi]['layer']]
        named = [wi for wi in cands if road_is(ways[wi], r[CARRIED], r[ON])]
        alike = [wi for wi in cands if cands[wi] <= 150 and similar(ways[wi], r[CARRIED], r[ON])]
        # a bare number on a map bridge that carries it (58 WBL BYPASS on the US 58 bridge): within 30 m only
        bare = set(re.findall(r'(?<![\w-])0*(\d{1,4})(?![\w-])', f'{r[CARRIED] or ""} {r[ON] or ""}'))
        alike += [wi for wi in cands if cands[wi] <= 30 and wi not in alike and bare & (numbers(ways[wi]['ref']) or set())]
        # by what it crosses: the one OSM bridge within 150 m whose road below the NBI names
        crosses = [wi for wi in cands if cands[wi] <= 150 and r[UNDER] and any(similar(w, r[UNDER]) for w in under_of(wi))]
        s = None
        if not named and not alike and not crosses:
            # the NBI point placed off (hundreds of metres, sometimes more): the bridge named the same within 1 km, when it is one
            # crossing (every such way within 100 m of the others: both carriageways) or the only one over the road the NBI names below
            far = {wi: d for wi, d in ix.near(r[LAT], r[LNG], 1000).items() if ways[wi]['bridge'] and ways[wi]['hw'] and similar(ways[wi], r[CARRIED], r[ON])}
            pick = None
            if far:
                mids = {wi: mid_of(ways[wi]['c']) for wi in far}
                first = min(far, key=far.get)
                if all(m(mids[wi], mids[first]) <= 100 for wi in far): pick = first
                elif r[UNDER]:
                    over = [wi for wi in far if any(similar(w, r[UNDER]) for w in under_of(wi))]
                    if over and all(m(mids[wi], mids[over[0]]) <= 100 for wi in over): pick = min(over, key=far.get)
            if pick is not None:
                review.setdefault('mapped', []).append({'state': st, 'structure': r[ID], 'how': 'moved', 'from': [r[LAT], r[LNG]], 'carried': r[CARRIED],
                                                        'at': [round(mids[pick][0], 6), round(mids[pick][1], 6)]})
                r[LAT], r[LNG] = round(mids[pick][0], 6), round(mids[pick][1], 6)
                stats['map: NBI point off, moved onto the map bridge named the same'] += 1
                cands = {pick: 0.0}; named = [pick] if road_is(ways[pick], r[CARRIED], r[ON]) else []; alike = [] if named else [pick]
        if named: s = min(named, key=cands.get); stats['map: on-road named the same'] += 1; named_s.add(s)
        elif alike or len(set(crosses)) == 1:
            s = min(alike, key=cands.get) if alike else crosses[0]
            lb = label(ways[s])
            if lb: r[CARRIED] = f'{r[CARRIED]} / {lb}' if r[CARRIED] else lb
            stats['map: on-road spelled differently, mapped' if alike else 'map: on-road found by the road it crosses, mapped'] += 1
        elif placeholder(r[CARRIED], r[ON]) and len({label(ways[wi]) for wi, d in cands.items() if d <= 100}) == 1:
            # the NBI names no road: the one OSM bridge road within 100 m is it
            s = min((wi for wi, d in cands.items() if d <= 100), key=cands.get); lb = label(ways[s])
            if lb: r[CARRIED] = lb if not r[CARRIED] else f'{r[CARRIED]} / {lb}'
            stats['map: NBI names no road, the one map bridge there used'] += 1
        else:
            plain = [wi for wi, d in near.items() if d <= MATCH_M and ways[wi]['hw'] and road_is(ways[wi], r[CARRIED], r[ON])]  # the app's own reach
            if plain: stats['map: on-road named the same (no OSM bridge tag)'] += 1
            elif sim := sorted(((wi, d) for wi, d in near.items() if d <= 150 and ways[wi]['hw'] and label(ways[wi]) and similar(ways[wi], r[CARRIED], r[ON])),
                               key=lambda t: t[1]):
                lb = label(ways[sim[0][0]]); r[CARRIED] = f'{r[CARRIED]} / {lb}' if r[CARRIED] else lb
                stats['map: on-road spelled differently, mapped (no OSM bridge tag)'] += 1
            else:
                tp = T.place(tiger, r[LAT], r[LNG], (r[CARRIED], r[ON]), ways, ix, similar, label, placeholder)
                ramps = [wi for wi, d in cands.items() if d <= 150 and str(ways[wi]['hw']).endswith('_link')]
                at = sorted(((wi, d) for wi, d in near.items() if d <= 60 and ways[wi]['hw'] and label(ways[wi]) and not str(ways[wi]['hw']).endswith('_link')),
                            key=lambda t: t[1])
                one = at and at[0][1] <= 20 and len({label(ways[wi]) for wi, _ in at}) == 1
                if RAMP.search(f'{r[CARRIED]} {r[ON]}') and ramps:
                    s = min(ramps, key=cands.get); stats['map: on-road is a ramp, the map\'s ramp bridge there'] += 1
                elif one and (placeholder(r[CARRIED], r[ON]) or (bare_number(r[CARRIED], r[ON]) and not numbers(ways[at[0][0]]['ref']) | numbers(ways[at[0][0]]['name']))):
                    # the NBI names no road (ROUTE 0000), or only a number the map does not carry (Route 1124 = Stokesland Avenue): the one
                    # named road on the point (within 20 m, no other within 60 m) is it
                    lb = label(ways[at[0][0]]); r[CARRIED] = f'{r[CARRIED]} / {lb}' if r[CARRIED] else lb
                    stats['map: NBI gives no road name, the one road on the point'] += 1
                    review.setdefault('mapped', []).append({'state': st, 'structure': r[ID], 'how': 'one road', 'at': [r[LAT], r[LNG]], 'carried': r[CARRIED]})
                elif (cty := one_county(at, r[UNDER])) is not None and not RAMP.search(f'{r[CARRIED]} {r[ON]}') \
                        and not (numbers(f'{r[CARRIED] or ""} {r[ON] or ""}') - (numbers(ways[cty]['ref']) | numbers(ways[cty]['name']))):
                    # the NBI gives the road's local name (Clarksville Road) and the map only its county number (CR 1): with no other
                    # named road within 60 m of the point and the NBI carrying no other number, the county road on the point is it
                    lb = label(ways[cty]); r[CARRIED] = f'{r[CARRIED]} / {lb}' if r[CARRIED] else lb
                    stats['map: NBI local name, the one county road on the point (map has only its number)'] += 1
                    review.setdefault('mapped', []).append({'state': st, 'structure': r[ID], 'how': 'county road', 'at': [r[LAT], r[LNG]], 'carried': r[CARRIED]})
                elif tp and tp[0] == 'map' and not RAMP.search(f'{r[CARRIED]} {r[ON]}'):  # a ramp is never its highway's main line
                    # the Census road file has the bridge's road here, and the map's road lies on it: the map's name is added; the point
                    # moves onto the map's bridge on that road within 300 m, or onto the road when the NBI point is off it by over 150 m
                    wi, p = tp[1], tp[2]; lb = label(ways[wi])
                    r[CARRIED] = f'{r[CARRIED]} / {lb}' if r[CARRIED] else lb
                    on_br = [(wj, dd) for wj, dd in ix.near(p[0], p[1], 300).items() if ways[wj]['bridge'] and ways[wj]['hw'] and label(ways[wj]) == lb]
                    if on_br: s = min(on_br, key=lambda x: x[1])[0]; mp = mid_of(ways[s]['c']); r[LAT], r[LNG] = round(mp[0], 6), round(mp[1], 6)
                    elif m((r[LAT], r[LNG]), p) > 150: r[LAT], r[LNG] = round(p[0], 6), round(p[1], 6)
                    stats['map: on-road placed by the Census road file, mapped'] += 1
                    review.setdefault('mapped', []).append({'state': st, 'structure': r[ID], 'how': 'census on', 'at': [r[LAT], r[LNG]], 'carried': r[CARRIED]})
                else:
                    stats['map: on-road not found on the map (review)'] += 1
                    if len(review['on']) < 50000: review['on'].append({'state': st, 'structure': r[ID], 'at': [r[LAT], r[LNG]], 'nbi': [r[ON], r[CARRIED]],
                        'map_near': sorted({label(ways[wi]) or '?' for wi, d in near.items() if d <= 150 and ways[wi]['hw']})[:4],
                        'kind': review_kind(near),
                        'census': ('road there, not on the map', tp[2]) if tp else None})
        if s is not None: used.add(s)
        was = base.get(key(r[ID]))
        if r[UNDER_REF] != 'H' and not route_keys(r[UNDER]) and not route_keys(was): continue  # water, rail or nothing below: no road to meet
        below = under_of(s) if s is not None else []
        if below and not no_name(r[UNDER]) and not any(road_is(w, r[UNDER]) for w in below) and not any(similar(w, r[UNDER]) or (was and similar(w, was)) for w in below) \
                and not re.search(r'\b(RAMPS?|RMPS?|EXIT|ENTRANCE|FRONTAGE|CD)\b', str(r[UNDER]), re.I):
            below = []  # what the map bridge crosses is another road: look for the NBI's road near the point instead
        if not below:
            # no map bridge (or none crossing a road): the road the NBI names below, by name, within 150 m of the point
            around = [ways[wi] for wi, d in ix.near(r[LAT], r[LNG], 150).items() if ways[wi]['hw'] and not ways[wi]['bridge']]
            if any(road_is(w, r[UNDER]) for w in around): stats['map: road under named the same (near, no crossing in the map)'] += 1; continue
            near_same = [w for w in around if similar(w, r[UNDER]) or (was and similar(w, was))]
            if near_same:
                add = [lb for lb in dict.fromkeys(label(w) for w in near_same) if lb]
                r[UNDER] = ' / '.join([r[UNDER]] + add) if r[UNDER] else ' / '.join(add)
                stats['map: road under spelled differently, mapped (near, no crossing in the map)'] += 1; continue
            if re.search(r'\b(RAMPS?|RMPS?|EXIT|ENTRANCE|FRONTAGE|CD)\b', str(r[UNDER]), re.I):
                stats['map: road under is a ramp or frontage (app matches by route number)'] += 1; continue
            if under_by_census(r): continue
            stats['map: road under not found on the map (review)'] += 1
            if len(review['under']) < 50000: review['under'].append({'state': st, 'structure': r[ID], 'at': [r[LAT], r[LNG]], 'nbi_under': r[UNDER],
                'map_under': sorted({label(w) or '?' for w in around})[:4]})
            continue
        if any(road_is(w, r[UNDER]) for w in below): stats['map: road under named the same'] += 1; continue
        same = [w for w in below if similar(w, r[UNDER]) or (was and similar(w, was))]
        if not same and no_name(r[UNDER]) and s in named_s:  # AZ "00000", NY "Eastbound / Westbound": no road named, the structure named
            same = below; stats['map: road under had no name, map road used'] += 1
        add = [lb for lb in dict.fromkeys(label(w) for w in same) if lb]
        if not add and re.search(r'\b(RAMPS?|RMPS?|EXIT|ENTRANCE|FRONTAGE|CD)\b', str(r[UNDER]), re.I):
            stats['map: road under is a ramp or frontage (app matches by route number)'] += 1; continue
        if not add and under_by_census(r): continue
        if not add:
            stats['map: road under differs from the map (review)'] += 1
            if len(review['under']) < 50000: review['under'].append({'state': st, 'structure': r[ID], 'at': [r[LAT], r[LNG]], 'nbi_under': r[UNDER],
                'map_under': sorted({label(w) or '?' for w in below})[:4]})
            continue
        r[UNDER] = ' / '.join([r[UNDER]] + add) if r[UNDER] else ' / '.join(add)
        stats['map: road under spelled differently, mapped'] += 1
    nbi_grid = collections.defaultdict(list)
    for r in rows: nbi_grid[(math.floor(r[LAT] / CELL), math.floor(r[LNG] / CELL))].append(r)
    def rows_near(lat, lng, radius):
        cy, cx, n = math.floor(lat / CELL), math.floor(lng / CELL), int(radius / 150) + 1
        return [r for dy in range(-n, n + 1) for dx in range(-n, n + 1) for r in nbi_grid.get((cy + dy, cx + dx), ()) if m((lat, lng), (r[LAT], r[LNG])) <= radius]
    added = []
    # 3. railroad bridges over roads (both carriageways of a road under one rail bridge: one row per road)
    for wi, w in enumerate(ways):
        if not (w['rail'] and w['bridge']): continue
        seen = set()
        for wj, p in ix.crossing(wi).items():
            u = ways[wj]
            if u['hw'] not in ROADS or u['bridge'] or u['layer'] >= w['layer']: continue  # rail over a public road, not a driveway or track
            lb = label(u)
            if not lb or lb in seen: continue
            seen.add(lb)
            if any(road_is(u, r[UNDER]) for r in rows_near(p[0], p[1], 150)): stats['rail overpass: already a row (OSM sign or NBI)'] += 1; continue
            ft = feet_of(u['maxheight'])
            row = [round(p[0], 6), round(p[1], 6), f'RR {st} {p[0]:.5f},{p[1]:.5f}', None, 'Railroad', lb, 'H', None, ft if ft and ft < 30 else None,
                   None, None, None, None, None, 'OSM']
            added.append(row); nbi_grid[(math.floor(p[0] / CELL), math.floor(p[1] / CELL))].append(row)
            stats['rail overpass: added' + (' with clearance' if row[UNDER_FT] else ' (no clearance on record)')] += 1
    # 4. short (or unlisted) highway bridges: added when posted
    for wi, w in enumerate(ways):
        if not (w['hw'] in ROADS and w['bridge']) or wi in used: continue
        c = w['c']; mid = c[len(c) // 2]
        # an NBI bridge on the same road within 300 m is this one placed off (NBI points run hundreds of metres out): never a second row
        if rows_near(mid[1], mid[0], 100) or any(road_is(w, r[CARRIED], r[ON]) for r in rows_near(mid[1], mid[0], 300)): continue
        wt, wd, ht = tons(w['maxweight']), feet_of(w['maxwidth']), feet_of(w['maxheight'])
        if wt is None and wd is None and ht is None: stats['unlisted bridge: no posted limit (counted only)'] += 1; continue
        lb = label(w)
        if not lb: stats['unlisted bridge: posted but unnamed (app cannot match)'] += 1; continue
        row = [round(mid[1], 6), round(mid[0], 6), f'OSMB {st} {mid[1]:.5f},{mid[0]:.5f}', w['ref'], lb, None, None, ht, None, wd, wt, None,
               'P' if wt is not None else None, ht, 'OSM']
        added.append(row); nbi_grid[(math.floor(mid[1] / CELL), math.floor(mid[0] / CELL))].append(row)
        stats['unlisted bridge: posted limit, added'] += 1
    return added
