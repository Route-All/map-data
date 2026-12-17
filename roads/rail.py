#!/usr/bin/env python3
"""
Railroad crossings: every open public highway-rail crossing at grade, one file per state, so the app can show and announce the crossings on a
route (a lowboy grounding on a humped crossing, a long load stopped on the tracks by a red light beyond them, a busy line with no gates).
Built like the bridges (bridges.yml): the per-state OpenStreetMap work in parallel jobs, then one job joins it with FRA's inventory and publishes.
  python3 rail.py <work>                     every state: Geofabrik's extracts, then FRA's inventory, joined (one machine)
  RAIL_SHARD=i/n python3 rail.py <work>      one parallel job: the OSM crossings of every n-th state, from i, into <work>/shard-<i>.json.gz
  RAIL_SHARDS_DIR=<dir> python3 rail.py <work>   the publishing job: the jobs' shard files, FRA's inventory, joined; every state or none
  Local runs: OSM_DIR=<folder of <ST>.geojsonl> (osmium export of n/railway=level_crossing), FRA_FILE=<the API's JSON rows, as fetched>, FRA_PRIVATE_FILE=<the same, private>,
  RAIL_STATES=DE,MD (only these states; such a build is marked partial and publish.mjs refuses it).
It writes <work>/rail/<ST>.json.gz (gzip, mtime 0, so an unchanged state is byte-identical) and <work>/rail.json, the index publish.mjs
(KIND=rail) uploads like the bridges: rail/v1/<buildId>/<ST>.json.gz and the pointer rail/current.json.

Sources:
  FRA   the Highway-Rail Crossing Inventory (Form 71), current record per crossing, data.transportation.gov dataset m2f8-22s6: open, at grade,
        public, highway crossings (~126k). U.S. government work, public domain. Its points are good (Delaware, 2026-12-14: 240 of 249 within
        50 m of an OSM crossing node, median 1 m); the few that are not lie hundreds of metres to kilometres off and are kept, marked src "fra".
  OSM   nodes tagged railway=level_crossing (a road over rails; railway=crossing is a footpath), from Geofabrik's state extracts. A crossing has a
        node per track and per carriageway, so nodes within CLUSTER_M are one crossing. ODbL 1.0.
Join: each FRA crossing takes the nearest OSM crossing within SNAP_M (its point is then on the road itself; src "both"). OSM crossings more than
ABSORB_M from every FRA crossing are kept on their own (src "osm": no details) unless tagged access=private/no: they are real crossings on a road,
most of them private ones FRA lists as private (left out of FRA's rows here, whose points can sit beside a public road on a driveway).
An OSM-only crossing with exactly one FRA crossing within PRIVATE_M, a private one, takes that one's id, railroad and phone (src stays "osm",
the rest stays null). Nothing is added for a private FRA crossing with no OSM crossing. 20 m, not SNAP_M: of 75k private points (2026-12-16)
29k lie within 5 m of an OSM-only crossing; with the points moved 300 m, chance alone gives 79 within 20 m but a third of those at 30-50 m.

  crossings: [lat, lng, id, street, railroad, warn, low, trains, mph, tracks, phone, storage_ft, src, r], one per crossing:
    id          FRA's crossing number ("531967N"), null for an OSM-only crossing with no private FRA crossing at it.
    street      FRA's street or highway name as the inventory spells it ("MAIN ST", "SR 1"); null when it gives none.
    railroad    the operating railroad ("Norfolk Southern Corporation").
    warn        the highest warning at the crossing: "gates" (roadway gate arms), "lights" (flashing lights, no gates), "signs" (crossbucks, stop
                or yield signs only). OSM-only: from crossing:barrier / crossing:light when tagged, else null (not known, never "signs").
    low         True when FRA lists Low Ground Clearance signs (W10-5, the humped crossing sign), False when it says none, null when it does not say.
    trains      trains a day: daylight + night through trains + switching; null when FRA records none of the three.
    mph         maximum timetable speed over the crossing; null for 0 or none.
    tracks      main tracks; null for 0 or none.
    phone       the Emergency Notification System number posted at the crossing (call it when a load is stuck on the tracks), ten digits; null
                when FRA has none or filler ("__________", "5555555555", a cut-off number: 173 rows on 2026-12-16). Where FRA has none, the
                railroad's one published 24-hour line when rail-phones.json has it, with its source; never a guess, so most stay null.
    storage_ft  FRA's storage distance: the room between the rail and the next intersection's stop line, in feet; null when none recorded. A load
                longer than it stops on the tracks when that light is red.
    src         "both", "fra" or "osm" (above).
    r           metres from the point to the farthest OSM node merged into it (0 for one node, null for "fra"): a divided road's crossing
                has a node on each carriageway and its point lies in the median, so the app matches a route line within r of it, plus a few.
"""
import sys, os, json, gzip, hashlib, math, re, time, datetime, subprocess, tempfile, urllib.request, urllib.parse, urllib.error, collections

FRA = 'https://data.transportation.gov/resource/m2f8-22s6.json'
LIVE = 'https://tiles.routeall.app/rail/current.json'
UA = {'User-Agent': 'RouteAll map-data build'}
SOURCE = ('FRA Highway-Rail Crossing Inventory (Form 71), https://data.transportation.gov/d/m2f8-22s6, U.S. government work, public domain; '
          'OpenStreetMap railway=level_crossing nodes, (c) OpenStreetMap contributors, ODbL 1.0')
FIELDS = ['lat', 'lng', 'id', 'street', 'railroad', 'warn', 'low', 'trains', 'mph', 'tracks', 'phone', 'storage_ft', 'src', 'r']
COLUMNS = ['crossingid', 'revisiondate', 'statecode', 'street', 'highwayname', 'railroadname', 'latitude', 'longitude', 'countroadwaygatearms',
           'countmastmountedflashinglight', 'countflashinglightpair', 'signsorsignals', 'lowgroundclearancesigns', 'totaldaylightthrutrains',
           'totalnighttimethrutrains', 'totalswitchingtrains', 'maximumtimetablespeed', 'numberofmaintracks', 'emergencytelephonenumber',
           'storagedistance']
WHERE = "crossingclosed='No' AND crossingposition='At Grade' AND crossingtype='Public' AND crossingpurpose='Highway'"
PRIVATE = WHERE.replace("crossingtype='Public'", "crossingtype='Private'")
PAGE = 50000
SNAP_M, ABSORB_M, CLUSTER_M, PRIVATE_M = 50, 100, 30, 20
FLOOR = 0.9  # a build with fewer than 90 % of the live build's crossings is refused (RAIL_FORCE=1 to publish it anyway)
PRIVATE_MIN = 50_000  # 2026-12-16: 75,467 private rows
FRA_MIN, FRA_STATES_MIN, FRA_DROPPED_MAX = 100_000, 48, 1000  # 2026-12-14: 124,281 rows, 50 states (DC has none), 90 with no point
# FIPS state codes of the 50 states and DC (the states the roads cover) and Geofabrik's names for them.
STATES = {'01': 'AL', '02': 'AK', '04': 'AZ', '05': 'AR', '06': 'CA', '08': 'CO', '09': 'CT', '10': 'DE', '11': 'DC', '12': 'FL', '13': 'GA',
  '15': 'HI', '16': 'ID', '17': 'IL', '18': 'IN', '19': 'IA', '20': 'KS', '21': 'KY', '22': 'LA', '23': 'ME', '24': 'MD', '25': 'MA', '26': 'MI',
  '27': 'MN', '28': 'MS', '29': 'MO', '30': 'MT', '31': 'NE', '32': 'NV', '33': 'NH', '34': 'NJ', '35': 'NM', '36': 'NY', '37': 'NC', '38': 'ND',
  '39': 'OH', '40': 'OK', '41': 'OR', '42': 'PA', '44': 'RI', '45': 'SC', '46': 'SD', '47': 'TN', '48': 'TX', '49': 'UT', '50': 'VT', '51': 'VA',
  '53': 'WA', '54': 'WV', '55': 'WI', '56': 'WY'}
NAME = dict(AK='alaska', AL='alabama', AR='arkansas', AZ='arizona', CA='california', CO='colorado', CT='connecticut', DC='district-of-columbia',
  DE='delaware', FL='florida', GA='georgia', HI='hawaii', IA='iowa', ID='idaho', IL='illinois', IN='indiana', KS='kansas', KY='kentucky',
  LA='louisiana', MA='massachusetts', MD='maryland', ME='maine', MI='michigan', MN='minnesota', MO='missouri', MS='mississippi', MT='montana',
  NC='north-carolina', ND='north-dakota', NE='nebraska', NH='new-hampshire', NJ='new-jersey', NM='new-mexico', NV='nevada', NY='new-york',
  OH='ohio', OK='oklahoma', OR='oregon', PA='pennsylvania', RI='rhode-island', SC='south-carolina', SD='south-dakota', TN='tennessee',
  TX='texas', UT='utah', VA='virginia', VT='vermont', WA='washington', WI='wisconsin', WV='west-virginia', WY='wyoming')

def m(lat1, lng1, lat2, lng2):
    """Metres between two points (equirectangular: exact enough at crossing distances)."""
    return math.hypot((lng2 - lng1) * 111320 * math.cos(math.radians((lat1 + lat2) / 2)), (lat2 - lat1) * 110540)

def grid(points, cell=0.002):  # 0.002 deg of longitude is > 100 m up to 63 N; ABSORB_M looks one cell around, so up to 63 N it is exact
    g = collections.defaultdict(list)
    for i, p in enumerate(points): g[(math.floor(p[0] / cell), math.floor(p[1] / cell))].append(i)
    return g, cell

def near(g, points, lat, lng, radius):
    """(distance, index) of the points within radius, nearest first."""
    cells, cell = g
    r0, c0, out = math.floor(lat / cell), math.floor(lng / cell), []
    for dr in (-1, 0, 1):
        for dc in (-1, 0, 1):
            for i in cells.get((r0 + dr, c0 + dc), ()):
                d = m(lat, lng, points[i][0], points[i][1])
                if d <= radius: out.append((d, i))
    return sorted(out)

# ---- OSM ----------------------------------------------------------------------------------------------------------------------------------

def osm_warn(t):
    barrier, light = str(t.get('crossing:barrier') or 'no'), str(t.get('crossing:light') or 'no')
    if barrier not in ('no', 'none'): return 'gates'
    if light not in ('no', 'none'): return 'lights'
    return None

def osm_crossings(lines):
    """GeoJSON-seq lines (osmium export of n/railway=level_crossing) -> one [lat, lng, warn, r] per crossing: nodes within CLUSTER_M of each other
    (single linkage: a crossing's per-track and per-carriageway nodes), their mean, the strongest warning any of them has. access=private / no
    nodes are left out. ponytail: two separate crossings closer than CLUSTER_M merge; rare (a road over a siding beside the main line)."""
    pts = []
    for line in lines:
        line = line.strip().lstrip('\x1e')
        if not line: continue
        f = json.loads(line); t = f.get('properties') or {}; g = f.get('geometry') or {}
        if g.get('type') != 'Point' or t.get('railway') != 'level_crossing' or t.get('access') in ('private', 'no'): continue
        lng, lat = g['coordinates'][:2]
        pts.append((lat, lng, osm_warn(t)))
    parent = list(range(len(pts)))
    def root(i):
        while parent[i] != i: parent[i] = parent[parent[i]]; i = parent[i]
        return i
    g = grid(pts)
    for i, p in enumerate(pts):
        for _, j in near(g, pts, p[0], p[1], CLUSTER_M):
            if j != i: parent[root(j)] = root(i)
    groups = collections.defaultdict(list)
    for i in range(len(pts)): groups[root(i)].append(pts[i])
    rank = {None: 0, 'lights': 1, 'gates': 2}
    out = []
    for ps in groups.values():
        lat, lng = sum(p[0] for p in ps) / len(ps), sum(p[1] for p in ps) / len(ps)
        out.append([round(lat, 6), round(lng, 6), max((p[2] for p in ps), key=rank.get), round(max(m(lat, lng, p[0], p[1]) for p in ps))])
    return sorted(out)

def fetch_osm(st, tmp, run=subprocess.run):
    """Geofabrik's extract for st -> osm_crossings; the files are deleted after. None when it cannot be had."""
    pbf, f, js = (os.path.join(tmp, f'{st}{x}') for x in ('.pbf', '-f.pbf', '.geojsonl'))
    try:
        # extract.sh, as the roads build: Geofabrik for up to 15 min, then OpenStreetMap France's mirror when it has the state and its data is
        # at most 3 days old. Exit 75: Geofabrik refuses this runner outright (2026-12-14 shards 6 and 7, every state): stop the shard so
        # check-again takes a fresh runner, rather than try its other states one by one.
        run([os.path.join(os.path.dirname(os.path.abspath(__file__)), 'extract.sh'), NAME[st], pbf], check=True)
        run(['osmium', 'tags-filter', '-O', '-o', f, pbf, 'n/railway=level_crossing'], check=True, capture_output=True)
        run(['osmium', 'export', '-O', '-f', 'geojsonseq', '-x', 'print_record_separator=false', '--geometry-types=point', '-o', js, f],
            check=True, capture_output=True)
        with open(js) as h: return osm_crossings(h)
    except Exception as e:
        if getattr(e, 'returncode', None) == 75: sys.exit(f'rail: Geofabrik refuses this runner ({st}); stopping the shard for a fresh runner')
        print(f'rail: {st} OSM extract failed ({e})'); return None
    finally:
        for p in (pbf, f, js):
            if os.path.exists(p): os.remove(p)

def osm_states(order, work):
    """{ST: crossings} for the states in order: OSM_DIR's files when set, else Geofabrik's. Stops when a state cannot be had (a state with no
    OSM crossings would publish its FRA rows only and drop its OSM-only ones: every state checked, or none)."""
    od, out, failed, t0 = os.environ.get('OSM_DIR'), {}, [], time.time()
    tmp = tempfile.mkdtemp(dir=work)
    for st in order:
        print(f'rail: {st} OSM at {(time.time() - t0) / 60:.0f} min')
        if od:
            p = os.path.join(od, f'{st}.geojsonl')
            out[st] = osm_crossings(open(p)) if os.path.exists(p) else None
        else:
            out[st] = fetch_osm(st, tmp)
        if out[st] is None: failed.append(st)
    os.rmdir(tmp)
    if failed: sys.exit(f'rail: the OSM crossings could not be had for {failed}; not building')
    return out

# ---- FRA ----------------------------------------------------------------------------------------------------------------------------------

def get(url, tries=8):
    """The body of url; data.transportation.gov answers "Service unavailable" (503, or 200 with an error object) now and then: tried again."""
    for n in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=300) as r: body = r.read()
            data = json.loads(body)
            if not isinstance(data, list): raise RuntimeError(str(data.get('message') or data.get('errorCode') or data)[:200] if isinstance(data, dict) else 'not a list')
            return data
        except urllib.error.HTTPError as e:
            if e.code == 404: raise
            err = e
        except Exception as e:
            err = e
        print(f'rail: {url[:90]}... try {n + 1}: {err}'); time.sleep(min(15 * (n + 1), 90))
    raise SystemExit(f'rail: {url} failed {tries} times ({err}); not building')

def fra_rows(where=WHERE):
    """Every row `where` selects, paged in a total order (crossing id, then the row's own :id: FRA lists a few ids twice, and ties could
    straddle a page), checked against the count the service gives; then one row per crossing id, the latest revision."""
    q = lambda **p: FRA + '?' + urllib.parse.urlencode({'$where': where, **p})
    want = int(get(q(**{'$select': 'count(*)'}))[0]['count'])
    rows = []
    while True:
        page = get(q(**{'$select': ','.join(COLUMNS), '$order': 'crossingid,:id', '$limit': PAGE, '$offset': len(rows)}))
        rows += page
        if len(page) < PAGE: break
    if len(rows) != want: sys.exit(f'rail: FRA gave {len(rows)} rows, its count says {want}; not building')
    return latest(rows)

def latest(rows):
    """One row per crossing id, the latest revision (FRA lists 274940V twice, as a State and a Railroad record, 2026-12-14)."""
    by = {}
    for r in rows:
        k = r.get('crossingid')
        if k not in by or str(r.get('revisiondate') or '') > str(by[k].get('revisiondate') or ''): by[k] = r
    print(f"rail: FRA {len(rows)} rows, {len(by)} crossings (open highway crossings at grade)")
    return list(by.values())

def num(v):
    try: x = float(v)
    except (TypeError, ValueError): return None
    return x if math.isfinite(x) else None

def text(v):
    v = re.sub(r'\s+', ' ', str(v or '')).strip()
    return v or None

def phone_of(v):
    """A dialable US number as ten digits, else None: a driver with a load on the tracks calls it, so filler must never reach the Call button."""
    d = re.sub(r'[\s().-]', '', str(v or ''))
    if len(d) == 11 and d[0] == '1': d = d[1:]
    # 800-555-2580 is real (five Michigan railroads' 24-hour line); 555-5555 and the fictional 555-01xx are not
    return d if re.fullmatch(r'[2-9]\d\d(?!555(?:5555|01\d\d))[2-9]\d{6}', d) and len(set(d)) > 1 else None

def railroad_key(s):
    return re.sub(r'[^A-Z0-9&]+', ' ', str(s or '').upper()).strip()

with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'rail-phones.json')) as _f:
    PHONES = {e['railroad']: e['phone'] for e in json.load(_f)['railroads']}

def fra_row(r):
    """One API row -> (ST, [lat, lng, id, street, railroad, warn, low, trains, mph, tracks, phone, storage_ft]); None for no state or no point."""
    st, lat, lng = STATES.get(str(r.get('statecode') or '').zfill(2)), num(r.get('latitude')), num(r.get('longitude'))
    if not st or lat is None or lng is None or (lat == 0 and lng == 0) or not (-180 <= lng <= -60 and 15 <= lat <= 72): return None
    gates = num(r.get('countroadwaygatearms')) or 0
    lights = (num(r.get('countmastmountedflashinglight')) or 0) + (num(r.get('countflashinglightpair')) or 0)
    warn = 'gates' if gates > 0 else 'lights' if lights > 0 else 'signs'
    low = {'Yes': True, 'No': False}.get(str(r.get('lowgroundclearancesigns') or ''))
    counts = [num(r.get(k)) for k in ('totaldaylightthrutrains', 'totalnighttimethrutrains', 'totalswitchingtrains')]
    trains = int(sum(c for c in counts if c is not None)) if any(c is not None for c in counts) else None
    pos = lambda k: (int(x) if (x := num(r.get(k))) and x > 0 else None)
    return st, [round(lat, 6), round(lng, 6), text(r.get('crossingid')), text(r.get('street')) or text(r.get('highwayname')),
                text(r.get('railroadname')), warn, low, trains, pos('maximumtimetablespeed'), pos('numberofmaintracks'),
                phone_of(r.get('emergencytelephonenumber')) or PHONES.get(railroad_key(r.get('railroadname'))), pos('storagedistance')]

# ---- the join -----------------------------------------------------------------------------------------------------------------------------

def pool(osm):
    """{ST: OSM crossings from ST's extract} -> [(ST, [lat, lng, warn])], each crossing once: Geofabrik's extracts reach over state lines (the
    Delaware file holds Salisbury, MD), so a border crossing comes in two extracts; the first state, alphabetically, keeps it."""
    out = []
    for st in sorted(osm):
        pts = [p for _, p in out]; g = grid(pts)
        out += [(st, p) for p in osm[st] if not near(g, pts, p[0], p[1], CLUSTER_M)]
    return out

def cell_key(lat, lng):
    return f'{math.floor(lat * 4)}_{math.floor(lng * 4)}'  # format/stateBoundary.mjs cellKey, 0.25 degree cells (as bridges.py)

def node_states(points, run=subprocess.run):
    """[[lat, lng]] -> the state each lies plainly inside by the live state-line grid (rail-states.mjs), 'OUT' outside the US, None on a
    line. Stops the build when the lines cannot be read: a crossing filed under the wrong state is missed by a route in the right one."""
    if not points: return []
    try:
        r = run(['node', os.path.join(os.path.dirname(os.path.abspath(__file__)), 'rail-states.mjs')], input=json.dumps([[p[1], p[0]] for p in points]),
                capture_output=True, text=True, check=True, timeout=1800)
        out = json.loads(r.stdout)
    except Exception as e:
        sys.exit(f'rail: state lines not read ({e}); not building')
    if len(out) != len(points): sys.exit(f'rail: state lines gave {len(out)} answers for {len(points)} points; not building')
    return out

def join(fra, osm, stats, cells=None, states_of=node_states, private=()):
    """FRA rows [(ST, [..12 fields])] and pooled OSM crossings [(ST, [lat, lng, warn])], nationally (a border crossing's OSM node may come from
    the next state's extract) -> {ST: rows}, sorted by id then point. Each FRA crossing, nearest pair first, takes the nearest OSM crossing within
    SNAP_M that no closer FRA crossing took, and keeps its own state. OSM crossings with no FRA crossing within ABSORB_M are added on their own,
    filed under the state the grid (`cells`, the boundaries build) gives their cell; in a cell a state line crosses, the state the precise
    lines put them in (states_of), else their extract's state. One with a single FRA crossing at it, of `private`, takes its id, railroad, phone."""
    fp, op = [f for _, f in fra], [o for _, o in osm]
    g = grid(op); taken = set(); snap = {}
    for d, k, i in sorted((d, k, i) for k, f in enumerate(fp) for d, i in near(g, op, f[0], f[1], SNAP_M)):
        if k in snap or i in taken: continue
        snap[k] = i; taken.add(i)
    out = collections.defaultdict(list)
    for k, (st, f) in enumerate(fra):
        if k in snap:
            o = op[snap[k]]; out[st].append([o[0], o[1], *f[2:], 'both', o[3]]); stats['both'] += 1
        else:
            out[st].append([*f, 'fra', None]); stats['fra only'] += 1
    # An OSM crossing near an FRA crossing that found no node of its own is that crossing (FRA's point a little off): left out. One
    # near an FRA crossing that snapped elsewhere is a crossing of its own (the next street along the same line): kept.
    loose = [f for k, f in enumerate(fp) if k not in snap]
    gf = grid(loose)
    alone = [(st, o) for i, (st, o) in enumerate(osm) if i not in taken and not near(gf, loose, o[0], o[1], ABSORB_M)]
    ids = fp + [f for _, f in private]
    gi = grid(ids); named = {}
    for n, (_, o) in enumerate(alone):
        at = near(gi, ids, o[0], o[1], PRIVATE_M)
        if len(at) == 1 and at[0][1] >= len(fp): named.setdefault(at[0][1], []).append((at[0][0], n))  # two there: not certain which, left out
    named = {min(v)[1]: ids[k] for k, v in named.items()}  # one private crossing names one OSM crossing, the nearest
    homes = [(cells or {}).get(cell_key(o[0], o[1])) for _, o in alone]
    border = [i for i, h in enumerate(homes) if not (isinstance(h, str) and h in NAME)]
    for i, h in zip(border, states_of([alone[i][1] for i in border]) if border else []): homes[i] = h
    for n, ((st, o), home) in enumerate(zip(alone, homes)):
        if home == 'OUT': stats['osm outside the US'] += 1; continue  # Canada / Mexico nodes the border extracts carry
        f = named.get(n) or [None] * 11
        out[home if isinstance(home, str) and home in NAME else st].append([o[0], o[1], f[2], None, f[4], o[2], None, None, None, None, f[10], None, 'osm', o[3]])
        stats['osm only'] += 1
        if f[2]: stats['osm only, named by a private FRA crossing'] += 1
    return {st: sorted(rows, key=lambda r: (r[2] is None, r[2] or '', r[0], r[1])) for st, rows in out.items()}

# ---- writing ------------------------------------------------------------------------------------------------------------------------------

def live_build():
    """The live build's build.json, or None when there is none yet (404). Any other failure stops the run: without it a short build would
    not be caught."""
    try:
        with urllib.request.urlopen(urllib.request.Request(LIVE, headers=UA), timeout=60) as r: ptr = json.loads(r.read())
    except urllib.error.HTTPError as e:
        if e.code == 404: return None
        raise SystemExit(f'rail: live pointer could not be read ({e.code}); not building')
    except Exception as e: raise SystemExit(f'rail: live pointer could not be read ({e}); not building')
    try:
        with urllib.request.urlopen(urllib.request.Request(f"https://tiles.routeall.app/{ptr['path']}/build.json", headers=UA), timeout=60) as r:
            return json.loads(r.read())
    except Exception as e: raise SystemExit(f'rail: live build.json could not be read ({e}); not building')

def write(work, states, stats, partial=False):
    count = sum(len(v) for v in states.values())
    if len(states) != len(STATES) and not partial: raise SystemExit(f'rail: {len(states)} states built for {len(STATES)}')
    d = os.path.join(work, 'rail'); os.makedirs(d, exist_ok=True)
    index = {}
    for st, rows in sorted(states.items()):
        body = json.dumps({'state': st, 'source': SOURCE, 'fields': FIELDS, 'crossings': rows}, separators=(',', ':'), ensure_ascii=False).encode()
        gz = gzip.compress(body, 9, mtime=0)
        with open(os.path.join(d, f'{st}.json.gz'), 'wb') as f: f.write(gz)
        index[st] = {'bytes': len(gz), 'sha256': hashlib.sha256(gz).hexdigest()}
    built = datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
    with open(os.path.join(work, 'rail.json'), 'w') as f:
        json.dump({'buildId': re.sub(r'[-:]', '', built), 'builtAt': built, 'count': count, 'stats': stats, 'states': index,
                   **({'partial': True} if partial else {})}, f, indent=1)
        f.write('\n')
    return index

def main(argv):
    if len(argv) != 2: sys.exit('usage: python3 rail.py <work>  (RAIL_SHARD=i/n, RAIL_SHARDS_DIR=<dir>, OSM_DIR=<dir>, FRA_FILE=<json>)')
    work = argv[1]; os.makedirs(work, exist_ok=True)
    only = [s.strip().upper() for s in os.environ.get('RAIL_STATES', '').split(',') if s.strip()]
    if bad := sorted(set(only) - set(STATES.values())): sys.exit(f'rail: RAIL_STATES names {bad}, not states the roads cover')
    order, shard, shards_dir = sorted(only or STATES.values()), os.environ.get('RAIL_SHARD'), os.environ.get('RAIL_SHARDS_DIR')
    if shard:
        # one of n parallel jobs ('i/n'): the states dealt by code, round the jobs (as bridges.py deals them)
        i, n = map(int, shard.split('/'))
        mine = order[i::n]
        osm = osm_states(mine, work)
        out = os.path.join(work, f'shard-{i}.json.gz')
        with gzip.open(out, 'wt') as f: json.dump({'states': osm}, f)
        print(f'rail: shard {shard} done, {len(mine)} states, {sum(len(v) for v in osm.values())} OSM crossings -> {out}'); return
    if shards_dir:
        osm = {}
        for fn in sorted(os.listdir(shards_dir) if os.path.isdir(shards_dir) else []):
            if fn.startswith('shard-'): osm.update(json.load(gzip.open(os.path.join(shards_dir, fn)))['states'])
        if missing := sorted(set(order) - set(osm)): sys.exit(f'rail: no OSM crossings for {missing}; not building')
    else:
        osm = osm_states(order, work)
    live = None if os.environ.get('FRA_FILE') or only else live_build()
    raw = json.load(open(os.environ['FRA_FILE'])) if os.environ.get('FRA_FILE') else fra_rows()
    pf = os.environ.get('FRA_PRIVATE_FILE')
    private = latest(json.load(open(pf))) if pf else [] if os.environ.get('FRA_FILE') else fra_rows(PRIVATE)
    if not only and not os.environ.get('FRA_FILE') and len(private) < PRIVATE_MIN:
        sys.exit(f'rail: FRA gave {len(private)} private crossings (need {PRIVATE_MIN}+); the dataset may have changed; not building')
    fra, stats = [], collections.Counter()
    for r in raw:
        x = fra_row(r)
        if not x: stats['fra dropped (no state or point)'] += 1
        elif x[0] in order: fra.append(x)
    from bridges import state_cells  # the same grid, read the same way (this run's boundaries build, else the live one)
    cells = state_cells(work)
    if cells is None: sys.exit('rail: the state grid could not be read (boundaries build or live); not building')
    joined = join(fra, pool({st: osm[st] for st in order}), stats, cells, private=[x for r in private if (x := fra_row(r))])
    states = {st: joined.get(st, []) for st in order}
    if not only and not os.environ.get('FRA_FILE'):
        with_fra = sum(1 for st in order if any(r[12] != 'osm' for r in states[st]))
        if len(fra) < FRA_MIN or with_fra < FRA_STATES_MIN or stats['fra dropped (no state or point)'] > FRA_DROPPED_MAX:
            sys.exit(f"rail: FRA gave {len(fra)} crossings in {with_fra} states, {stats['fra dropped (no state or point)']} with no state or point "
                     f'(need {FRA_MIN}+, {FRA_STATES_MIN}+ states, at most {FRA_DROPPED_MAX}); the dataset may have changed; not building')
    stats.update({k: sum(1 for rows in states.values() for r in rows if r[i] == v) for k, i, v in
                  (('gates', 5, 'gates'), ('lights', 5, 'lights'), ('signs only', 5, 'signs'), ('low clearance signs', 6, True))})
    stats['with a phone'] = sum(1 for rows in states.values() for r in rows if r[10])
    n = sum(len(v) for v in states.values())
    if live and live.get('count') and n < FLOOR * live['count'] and os.environ.get('RAIL_FORCE') != '1': sys.exit(f"rail: {n} crossings, under {FLOOR:.0%} of the live {live['count']}; not publishing")
    index = write(work, states, dict(stats), partial=bool(only))
    print('rail:', json.dumps(dict(stats)))
    print(f"rail: {n} crossings in {len(index)} states, {sum(s['bytes'] for s in index.values()) / 1e6:.1f} MB gzip")

if __name__ == '__main__':
    main(sys.argv)
