"""Checks on the bridge rows bridges.py builds from FHWA's SNBI files, before they are written (2026-12-09 validation, 632k rows):

1. location: the 2026 point must lie in the county its record names (Census 2024, 500 m tolerance for county-line rivers); when it does
   not and the live build's point does, the live point is kept (1,653 2025 points were wrong and are fixed by 2026; 750 2026 points were
   wrong and keep 2025's). A county code Census does not have (CT keeps its old counties in the NBI) checks the whole state.
2. carry forward: a rating, posting or status a state did not report this year keeps the live build's (FL sent no 2026 ratings).
3. OSM posted clearances (maxheight on a road way under 1 km, from Geofabrik's state extracts):
   - a low sign (< 16 ft) with no NBI structure or NTI tunnel near it is added: railroad-owned bridges over roads are not in the NBI
     (Durham's 11-foot-8 at 12'4", rail bridges over PA 34, ME 22, MD 648, all seen in Street View 2026-12-09);
   - a sign on a tunnel's own route within 1.5 km lowers the tunnel when lower: the NTI measures the highest roadway clearance, the sign
     is the legal limit (US 60 Queen Creek Tunnel: NTI 15.7 ft, signed 13'6");
   - a sign 2+ ft below an NBI under-clearance is NOT applied, only reported: one tagged way can pass under several structures (US 101
     under Grand Ave, 20.3 ft, and two ramps, 14.9 / 15.3 ft, one 15'1" way) and tags go stale (Rosecrans under the rebuilt I-5).
4. the map's own roads (bridges_roads.py): each row's roads against OSM at the structure, names mapped where they differ, railroad
   overpasses and posted short bridges added.
Every check is skipped, never fatal, when its input cannot be fetched: the NBI rows publish on their own."""
import os, re, io, json, math, gzip, zipfile, collections, subprocess

COUNTIES = 'https://www2.census.gov/geo/tiger/GENZ2024/kml/cb_2024_us_county_500k.zip'
GEOFABRIK = 'https://download.geofabrik.de/north-america/us/{name}-latest.osm.pbf'
NAME = dict(AK='alaska', AL='alabama', AR='arkansas', AZ='arizona', CA='california', CO='colorado', CT='connecticut', DC='district-of-columbia',
  DE='delaware', FL='florida', GA='georgia', HI='hawaii', IA='iowa', ID='idaho', IL='illinois', IN='indiana', KS='kansas', KY='kentucky',
  LA='louisiana', MA='massachusetts', MD='maryland', ME='maine', MI='michigan', MN='minnesota', MO='missouri', MS='mississippi', MT='montana',
  NC='north-carolina', ND='north-dakota', NE='nebraska', NH='new-hampshire', NJ='new-jersey', NM='new-mexico', NV='nevada', NY='new-york',
  OH='ohio', OK='oklahoma', OR='oregon', PA='pennsylvania', RI='rhode-island', SC='south-carolina', SD='south-dakota', TN='tennessee',
  TX='texas', UT='utah', VA='virginia', VT='vermont', WA='washington', WI='wisconsin', WV='west-virginia', WY='wyoming')
ROADS = {'motorway', 'trunk', 'primary', 'secondary', 'tertiary', 'unclassified', 'residential', 'motorway_link', 'trunk_link', 'primary_link',
         'secondary_link', 'tertiary_link'}
GENERIC = {'AVE', 'AVENUE', 'STREET', 'ROAD', 'BLVD', 'BOULEVARD', 'DRIVE', 'LANE', 'HIGHWAY', 'HWY', 'ROUTE', 'STATE', 'COUNTY', 'NORTH',
           'SOUTH', 'EAST', 'WEST', 'PARKWAY', 'PKWY', 'FREEWAY', 'EXPRESSWAY', 'RAMP', 'INTERSTATE', 'CONN', 'CONNECTOR', 'PLACE', 'COURT'}
LAT, LNG, ID, ON, CARRIED, UNDER, UNDER_REF, OVER, UNDER_FT, WIDTH, OPR_T, POSTING, STATUS, MIN_FT, METHOD = range(15)

key = lambda s: str(s).strip().lstrip('0').upper()
nums = lambda s: set(re.findall(r'\d+', str(s or '')))

def m(a, b):
    """Metres between (lat, lng) pairs (flat, fine under a few km)."""
    return math.hypot((a[0] - b[0]) * 110574, (a[1] - b[1]) * 111320 * math.cos(math.radians(a[0])))

# ---- 1. location ------------------------------------------------------------------------------------------------------------------------

def counties(data):
    """Census cb_*_county KML zip -> {'<state fips>-<county fips>' (ints): rings [[(lng, lat), ...], ...]}."""
    z = zipfile.ZipFile(io.BytesIO(data)); kml = z.read(next(n for n in z.namelist() if n.endswith('.kml'))).decode()
    out = {}
    for pm in re.findall(r'<Placemark.*?</Placemark>', kml, re.S):
        a = dict(re.findall(r'<th>(\w+)</th>\s*<td>([^<]*)</td>', pm))
        rings = [[tuple(map(float, p.split(',')[:2])) for p in c.split()] for c in re.findall(r'<outerBoundaryIs>.*?<coordinates>(.*?)</coordinates>', pm, re.S)]
        if a.get('STATEFP') and rings: out[f"{int(a['STATEFP'])}-{int(a['COUNTYFP'])}"] = rings
    return out

def inside(lat, lng, rings):
    for r in rings:
        c, j = False, len(r) - 1
        for i in range(len(r)):
            (xi, yi), (xj, yj) = r[i], r[j]
            if (yi > lat) != (yj > lat) and lng < (xj - xi) * (lat - yi) / (yj - yi) + xi: c = not c
            j = i
        if c: return True
    return False

def near_edge(lat, lng, rings, tol=500):
    # ponytail: point-segment distance in a flat local projection, every ring; fine at 500 m, once per bridge outside its county
    kx, ky = 111320 * math.cos(math.radians(lat)), 110574
    for r in rings:
        for (x1, y1), (x2, y2) in zip(r, r[1:]):
            ax, ay, bx, by = (x1 - lng) * kx, (y1 - lat) * ky, (x2 - lng) * kx, (y2 - lat) * ky
            dx, dy = bx - ax, by - ay; L = dx * dx + dy * dy
            t = max(0, min(1, -(ax * dx + ay * dy) / L)) if L else 0
            if math.hypot(ax + t * dx, ay + t * dy) <= tol: return True
    return False

def in_county(cty, fips, county, pt, state_rings):
    """True / False, or None when the state has no county polygons at all."""
    rings = cty.get(f'{fips}-{int(county)}') if str(county or '').strip().isdigit() else None
    if not rings:
        if fips not in state_rings: state_rings[fips] = [r for k, v in cty.items() if k.split('-')[0] == str(fips) for r in v]
        rings = state_rings[fips]
        if not rings: return None
    return inside(pt[0], pt[1], rings) or near_edge(pt[0], pt[1], rings)

# ---- 1 + 2, per state ---------------------------------------------------------------------------------------------------------------------

def check_state(st, fips, rows, records, old_rows, cty, stats, state_rings):
    """Location and carry-forward on one state's NBI rows, in place. records: the SNBI records; old_rows: the live build's rows or []."""
    raw = {key(b.get('BID01')): b for b in records}
    exact, old = {str(r[ID]).strip(): r for r in old_rows}, {key(r[ID]): r for r in old_rows}
    raw_exact = {str(b.get('BID01') or '').strip(): b for b in records}
    for r in rows:
        k = key(r[ID]); b = raw_exact.get(str(r[ID]).strip()) or raw.get(k, {}); o = exact.get(str(r[ID]).strip()) or old.get(k)
        if cty:
            here = in_county(cty, fips, b.get('BL02'), (r[LAT], r[LNG]), state_rings)
            if here is None: stats['location: no county polygons'] += 1
            elif here: stats['location: 2026 point in its county'] += 1
            elif o and in_county(cty, fips, b.get('BL02'), (o[LAT], o[LNG]), state_rings):
                r[LAT], r[LNG] = o[LAT], o[LNG]; stats['location: 2026 point outside its county, live point kept'] += 1
            else: stats['location: outside its county in both builds (kept)'] += 1
        if not o: continue
        if not r[UNDER] and o[UNDER]: r[UNDER], r[UNDER_REF] = o[UNDER], r[UNDER_REF] or o[UNDER_REF]; stats['under road: not reported, live kept'] += 1
        if o[UNDER_FT] is not None and not any(f.get('BH13') not in (None, '') for f in b.get('Features') or []
                                               if str(f.get('BF02') or '').upper() == 'B' and str(f.get('BF01') or '').upper().startswith('H')):
            if r[UNDER_FT] is None or o[UNDER_FT] < r[UNDER_FT]: r[UNDER_FT] = o[UNDER_FT]; stats['under clearance: BH13 blank, live kept'] += 1
        if r[OPR_T] is None and b.get('BLR06') in (None, '') and o[OPR_T] is not None:
            r[OPR_T], r[METHOD] = o[OPR_T], o[METHOD]; stats['rating: not reported, live kept'] += 1
        if r[POSTING] is None and b.get('BLR07') in (None, '') and o[POSTING] is not None:
            r[POSTING] = o[POSTING]; stats['posting: not reported, live kept'] += 1
        if r[STATUS] is None and not b.get('PostingStatuses') and o[STATUS] is not None:
            r[STATUS] = o[STATUS]; stats['status: not reported, live kept'] += 1

# ---- 3. OSM posted clearances -------------------------------------------------------------------------------------------------------------

def feet_of(s):
    """OSM maxheight -> feet: 13'6", 13 ft 6 in, 4.1, 4.1 m; None for default / none / below_default / unsigned."""
    s = str(s or '').strip().lower().replace('″', '"').replace('′', "'")
    a = re.fullmatch(r"(\d+)\s*(?:'|ft|feet)\s*-?\s*(?:(\d+(?:\.\d+)?)\s*(?:\"|in|inch|inches)?)?", s)
    if a: return round(int(a.group(1)) + float(a.group(2) or 0) / 12, 2)
    b = re.fullmatch(r'(\d+(?:\.\d+)?)\s*(?:m)?', s)
    if b: v = float(b.group(1)); return round(v * 3.28084, 2) if v < 10 else None
    return None

def samples(c):
    """(lat, lng) every ~25 m along a GeoJSON line: a sign is matched by its nearest point, not its centre."""
    out = []
    for i in range(len(c) - 1):
        a, b = (c[i][1], c[i][0]), (c[i + 1][1], c[i + 1][0]); n = max(1, int(m(a, b) / 25))
        out += [(a[0] + (b[0] - a[0]) * k / n, a[1] + (b[1] - a[1]) * k / n) for k in range(n)]
    return out + [(c[-1][1], c[-1][0])]

def osm_signs(lines):
    """GeoJSON-seq lines (osmium export of w/maxheight) -> posted clearances on road ways shorter than 1 km (longer = a road-wide limit)."""
    ways = []
    for line in lines:
        f = json.loads(line.lstrip('\x1e')); t = f.get('properties', {}); g = f.get('geometry') or {}
        ft = feet_of(t.get('maxheight'))
        if ft is None or g.get('type') != 'LineString' or t.get('highway') not in ROADS: continue  # garage gates are nodes or service ways
        c = g['coordinates']
        ways.append({'c': c, 'ft': ft, 'raw': t.get('maxheight'), 'road': t.get('ref') or t.get('name'), 'name': t.get('name'),
                     'tunnel': t.get('tunnel'), 'highway': t.get('highway')})
    # A limit tagged on a road split into many short ways (I 10 in Los Angeles at 14'11", 15 pieces) is one limit: ways with the same
    # road and height that share an end are joined, and a chain of 1 km or more is a road-wide limit, not a structure.
    parent = list(range(len(ways)))
    def root(i):
        while parent[i] != i: parent[i] = parent[parent[i]]; i = parent[i]
        return i
    ends = {}
    for i, w in enumerate(ways):
        for e in (w['c'][0], w['c'][-1]):
            k = (w['road'], w['ft'], round(e[0], 6), round(e[1], 6))
            if k in ends: parent[root(i)] = root(ends[k])
            else: ends[k] = i
    chains = collections.defaultdict(list)
    for i in range(len(ways)): chains[root(i)].append(ways[i])
    out = []
    for ws in chains.values():
        pts = [p for w in ws for p in samples(w['c'])]
        if sum(line_m(w['c']) for w in ws) >= 1000: continue
        w = min(ws, key=lambda w: line_m(w['c']))  # the shortest piece is the one under the structure
        mid = samples(w['c']); mid = mid[len(mid) // 2]
        out.append({'pts': pts, 'pt': mid, 'ft': w['ft'], 'raw': w['raw'], 'road': w['road'], 'name': w['name'], 'tunnel': w['tunnel'],
                    'highway': w['highway']})
    return out

def line_m(c):
    return sum(m((c[i][1], c[i][0]), (c[i + 1][1], c[i + 1][0])) for i in range(len(c) - 1))

# the bridge-road check also reads driveways, forest tracks and other minor ways: an NBI bridge on 'Bear Rock' (FS-701, a track) is on the map
MINOR = {'service', 'track', 'living_street', 'road', 'busway'}
ROAD_FILTER = ['w/highway=' + ','.join(sorted(ROADS | MINOR)), 'w/railway=rail']

def fetch_osm(st, tmp, run=subprocess.run):
    """Geofabrik's extract for st -> (osm_signs, path of the roads-and-railways GeoJSON-seq for bridges_roads, caller deletes it). The pbf
    is deleted here. (None, None) when it cannot be had; a part that fails alone is None."""
    pbf, f, js, rf, rjs = (os.path.join(tmp, f'{st}{x}') for x in ('.pbf', '-f.pbf', '.geojsonl', '-r.pbf', '-roads.geojsonl'))
    signs = roads = None
    try:
        run(['curl', '-sfL', '--retry', '6', '--retry-delay', '30', '--retry-all-errors', '--max-time', '900', '-A', 'RouteAll map-data build', '-o', pbf, GEOFABRIK.format(name=NAME[st])], check=True)
    except Exception as e:
        print(f'bridges: {st} OSM extract skipped ({e})'); return None, None
    try:
        try:
            run(['osmium', 'tags-filter', '-O', '-o', f, pbf, 'w/maxheight'], check=True, capture_output=True)
            run(['osmium', 'export', '-O', '-f', 'geojsonseq', '-o', js, f], check=True, capture_output=True)
            with open(js) as h: signs = osm_signs(h)
        except Exception as e: print(f'bridges: {st} OSM signs skipped ({e})')
        try:
            run(['osmium', 'tags-filter', '-O', '-o', rf, pbf, *ROAD_FILTER], check=True, capture_output=True)
            run(['osmium', 'export', '-O', '-f', 'geojsonseq', '-o', rjs, rf], check=True, capture_output=True)
            roads = rjs
        except Exception as e: print(f'bridges: {st} OSM roads skipped ({e})')
        return signs, roads
    finally:
        for p in (pbf, f, js, rf):
            if os.path.exists(p): os.remove(p)

def same_road(sign_road, under):
    """A sign on the road under a structure: a shared route number or a distinctive name word (not I 10 for I 10 over La Brea Ave)."""
    a, b = str(sign_road or '').upper(), str(under or '').upper()
    if nums(a) & nums(b): return True
    wa, wb = (set(re.findall(r'[A-Z]{4,}', x)) - GENERIC for x in (a, b))
    return bool(wa & wb)

def grid(points, cell=0.003):  # 0.003 deg of longitude is > 150 m up to 69 N
    g = collections.defaultdict(list)
    for i, p in points: g[(math.floor(p[0] / cell), math.floor(p[1] / cell))].append((i, p))
    return g, cell

def within(g, pt, radius):
    gg, cell = g; cy, cx = math.floor(pt[0] / cell), math.floor(pt[1] / cell)
    return {i for dy in (-1, 0, 1) for dx in (-1, 0, 1) for i, p in gg.get((cy + dy, cx + dx), []) if m(pt, p) <= radius}

def merge_signs(st, rows, tunnels, signs, stats, review):
    """Adds OSM low clearances with no structure near, lowers tunnels to a lower sign on their route, reports signs below the NBI.
    rows: the state's NBI rows; tunnels: its NTI rows (changed in place). Returns the rows to add."""
    measured = grid((i, (r[LAT], r[LNG])) for i, r in enumerate(rows) if r[UNDER_REF] == 'H' or r[UNDER_FT] is not None)
    added, near_added = {}, collections.defaultdict(list)
    for s in signs:
        under = [rows[i] for i in {i for p in s['pts'] for i in within(measured, p, 120)} if same_road(s['road'], rows[i][UNDER])]
        if under:
            # one tagged way can pass under several structures: the tag is the lowest along it, so only the lowest is compared
            r = min((r for r in under if r[UNDER_FT] is not None), key=lambda r: r[UNDER_FT], default=None)
            if r is None:
                for r in under: r[UNDER_FT] = s['ft']
                stats['osm sign: NBI had no clearance, sign used'] += len(under); continue
            d = r[UNDER_FT] - s['ft']
            stats['osm sign: agrees (NBI 0-2 ft above)' if 0 <= d <= 2 else 'osm sign: NBI lower (kept)' if d < 0 else 'osm sign: 2+ ft below NBI (review)'] += 1
            if d > 2: review.append({'state': st, 'structure': r[ID], 'bridge': f'{r[CARRIED]} over {r[UNDER]}', 'nbi_ft': r[UNDER_FT],
                                     'sign': s['raw'], 'sign_road': s['road'], 'sign_at': [round(x, 5) for x in s['pt']]})
            continue
        tun = [t for t in tunnels if m((t[LAT], t[LNG]), s['pt']) < 1500 and nums(s['road']) & (nums(t[ON]) or set(re.findall(r'\d+', str(t[CARRIED] or ''))[:1]))]
        if tun:
            for t in tun:
                if t[OVER] is None or s['ft'] < t[OVER]: t[OVER] = t[MIN_FT] = s['ft']; stats['tunnel: lowered to its posted sign'] += 1
            continue
        if s['ft'] >= 16 or not s['road']: continue  # no ref or name: the app could never match it
        name = s['name'] if s['tunnel'] and s['name'] and 'tunnel' in s['name'].lower() else 'Low clearance'
        # both carriageways of one underpass are two ways: one row per road and height within 200 m
        if any(a[UNDER] == s['road'] and a[UNDER_FT] == s['ft'] and m(s['pt'], (a[LAT], a[LNG])) < 200 for a in near_added.get(s['road'], [])): continue
        sid = f"OSM {st} {s['pt'][0]:.5f},{s['pt'][1]:.5f}"
        if sid not in added or s['ft'] < added[sid][UNDER_FT]:
            added[sid] = [round(s['pt'][0], 6), round(s['pt'][1], 6), sid, None, name, s['road'], 'H', None, s['ft'], None, None, None, None, None, 'OSM']
            near_added[s['road']].append(added[sid])
    stats['osm: low clearances added'] += len(added)
    return list(added.values())
