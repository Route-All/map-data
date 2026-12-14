#!/usr/bin/env python3
"""
Railroad crossings: every open public highway-rail crossing at grade, one file per state, so the app can show and announce the crossings on a
route (a lowboy grounding on a humped crossing, a long load stopped on the tracks by a red light beyond them, a busy line with no gates).
Built like the bridges (bridges.yml): the per-state OpenStreetMap work in parallel jobs, then one job joins it with FRA's inventory and publishes.
  python3 rail.py <work>                     every state: Geofabrik's extracts, then FRA's inventory, joined (one machine)
  RAIL_SHARD=i/n python3 rail.py <work>      one parallel job: the OSM crossings of every n-th state, from i, into <work>/shard-<i>.json.gz
  RAIL_SHARDS_DIR=<dir> python3 rail.py <work>   the publishing job: the jobs' shard files, FRA's inventory, joined; every state or none
  Local runs: OSM_DIR=<folder of <ST>.geojsonl> (osmium export of n/railway=level_crossing), FRA_FILE=<the API's JSON rows, as fetched>,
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

  crossings: [lat, lng, id, street, railroad, warn, low, trains, mph, tracks, phone, storage_ft, src], one per crossing:
    id          FRA's crossing number ("531967N"), null for an OSM-only crossing.
    street      FRA's street or highway name as the inventory spells it ("MAIN ST", "SR 1"); null when it gives none.
    railroad    the operating railroad ("Norfolk Southern Corporation").
    warn        the highest warning at the crossing: "gates" (roadway gate arms), "lights" (flashing lights, no gates), "signs" (crossbucks, stop
                or yield signs only). OSM-only: from crossing:barrier / crossing:light when tagged, else null (not known, never "signs").
    low         True when FRA lists Low Ground Clearance signs (W10-5, the humped crossing sign), False when it says none, null when it does not say.
    trains      trains a day: daylight + night through trains + switching; null when FRA records none of the three.
    mph         maximum timetable speed over the crossing; null for 0 or none.
    tracks      main tracks; null for 0 or none.
    phone       the Emergency Notification System number posted at the crossing (call it when a load is stuck on the tracks).
    storage_ft  FRA's storage distance: the room between the rail and the next intersection's stop line, in feet; null when none recorded. A load
                longer than it stops on the tracks when that light is red.
    src         "both", "fra" or "osm" (above).
"""
import sys, os, json, gzip, hashlib, math, re, time, datetime, subprocess, tempfile, urllib.request, urllib.parse, urllib.error, collections

FRA = 'https://data.transportation.gov/resource/m2f8-22s6.json'
LIVE = 'https://tiles.routeall.app/rail/current.json'
GEOFABRIK = 'https://download.geofabrik.de/north-america/us/{name}-latest.osm.pbf'
UA = {'User-Agent': 'RouteAll map-data build'}
SOURCE = ('FRA Highway-Rail Crossing Inventory (Form 71), https://data.transportation.gov/d/m2f8-22s6, U.S. government work, public domain; '
          'OpenStreetMap railway=level_crossing nodes, (c) OpenStreetMap contributors, ODbL 1.0')
FIELDS = ['lat', 'lng', 'id', 'street', 'railroad', 'warn', 'low', 'trains', 'mph', 'tracks', 'phone', 'storage_ft', 'src']
COLUMNS = ['crossingid', 'statecode', 'street', 'highwayname', 'railroadname', 'latitude', 'longitude', 'countroadwaygatearms',
           'countmastmountedflashinglight', 'countflashinglightpair', 'signsorsignals', 'lowgroundclearancesigns', 'totaldaylightthrutrains',
           'totalnighttimethrutrains', 'totalswitchingtrains', 'maximumtimetablespeed', 'numberofmaintracks', 'emergencytelephonenumber',
           'storagedistance']
WHERE = "crossingclosed='No' AND crossingposition='At Grade' AND crossingtype='Public' AND crossingpurpose='Highway'"
PAGE = 50000
SNAP_M, ABSORB_M, CLUSTER_M = 50, 100, 30
FLOOR = 0.9  # a build with fewer than 90 % of the live build's crossings is refused: a truncated download, a changed dataset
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
    """GeoJSON-seq lines (osmium export of n/railway=level_crossing) -> one [lat, lng, warn] per crossing: nodes within CLUSTER_M of each other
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
    out = [[round(sum(p[0] for p in ps) / len(ps), 6), round(sum(p[1] for p in ps) / len(ps), 6), max((p[2] for p in ps), key=rank.get)]
           for ps in groups.values()]
    return sorted(out)

def fetch_osm(st, tmp, run=subprocess.run):
    """Geofabrik's extract for st -> osm_crossings; the files are deleted after. None when it cannot be had."""
    pbf, f, js = (os.path.join(tmp, f'{st}{x}') for x in ('.pbf', '-f.pbf', '.geojsonl'))
    try:
        run(['curl', '-sfL', '--retry', '6', '--retry-delay', '30', '--retry-all-errors', '--max-time', '900', '-A', UA['User-Agent'], '-o', pbf,
             GEOFABRIK.format(name=NAME[st])], check=True)
        run(['osmium', 'tags-filter', '-O', '-o', f, pbf, 'n/railway=level_crossing'], check=True, capture_output=True)
        run(['osmium', 'export', '-O', '-f', 'geojsonseq', '-x', 'print_record_separator=false', '--geometry-types=point', '-o', js, f],
            check=True, capture_output=True)
        with open(js) as h: return osm_crossings(h)
    except Exception as e:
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
            if isinstance(data, dict) and data.get('errorCode'): raise RuntimeError(data.get('message') or data['errorCode'])
            return data
        except urllib.error.HTTPError as e:
            if e.code == 404: raise
            err = e
        except Exception as e:
            err = e
        print(f'rail: {url[:90]}... try {n + 1}: {err}'); time.sleep(min(15 * (n + 1), 90))
    raise SystemExit(f'rail: {url} failed {tries} times ({err}); not building')

def fra_rows():
    """Every row WHERE selects, paged by crossing id, and the count the service gives for it: a short read stops the build."""
    q = lambda **p: FRA + '?' + urllib.parse.urlencode({'$where': WHERE, **p})
    want = int(get(q(**{'$select': 'count(*)'}))[0]['count'])
    rows = []
    while True:
        page = get(q(**{'$select': ','.join(COLUMNS), '$order': 'crossingid', '$limit': PAGE, '$offset': len(rows)}))
        rows += page
        if len(page) < PAGE: break
    if len(rows) != want: sys.exit(f'rail: FRA gave {len(rows)} rows, its count says {want}; not building')
    print(f'rail: FRA {len(rows)} open public highway crossings at grade')
    return rows

def num(v):
    try: x = float(v)
    except (TypeError, ValueError): return None
    return x if math.isfinite(x) else None

def text(v):
    v = re.sub(r'\s+', ' ', str(v or '')).strip()
    return v or None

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
                text(r.get('emergencytelephonenumber')), pos('storagedistance')]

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
    """[[lat, lng]] -> the state each lies plainly inside, by the live state-line grid (rail-states.mjs); Nones when it cannot be read."""
    if not points: return []
    try:
        r = run(['node', os.path.join(os.path.dirname(os.path.abspath(__file__)), 'rail-states.mjs')], input=json.dumps([[p[1], p[0]] for p in points]),
                capture_output=True, text=True, check=True, timeout=1800)
        out = json.loads(r.stdout)
        if len(out) == len(points): return out
    except Exception as e:
        print(f'rail: state lines not read ({e}); border OSM-only crossings filed under their extract\'s state')
    return [None] * len(points)

def join(fra, osm, stats, cells=None, states_of=node_states):
    """FRA rows [(ST, [..12 fields])] and pooled OSM crossings [(ST, [lat, lng, warn])], nationally (a border crossing's OSM node may come from
    the next state's extract) -> {ST: rows}, sorted by id then point. Each FRA crossing, nearest pair first, takes the nearest OSM crossing within
    SNAP_M that no closer FRA crossing took, and keeps its own state. OSM crossings with no FRA crossing within ABSORB_M are added on their own,
    filed under the state the grid (`cells`, the boundaries build) gives their cell; in a cell a state line crosses, the state the precise
    lines put them in (states_of), else their extract's state."""
    fp, op = [f for _, f in fra], [o for _, o in osm]
    g = grid(op); taken = set(); snap = {}
    for d, k, i in sorted((d, k, i) for k, f in enumerate(fp) for d, i in near(g, op, f[0], f[1], SNAP_M)):
        if k in snap or i in taken: continue
        snap[k] = i; taken.add(i)
    out = collections.defaultdict(list)
    for k, (st, f) in enumerate(fra):
        if k in snap:
            o = op[snap[k]]; out[st].append([o[0], o[1], *f[2:], 'both']); stats['both'] += 1
        else:
            out[st].append([*f, 'fra']); stats['fra only'] += 1
    gf = grid(fp)
    alone = [(st, o) for st, o in osm if not near(gf, fp, o[0], o[1], ABSORB_M)]
    homes = [(cells or {}).get(cell_key(o[0], o[1])) for _, o in alone]
    border = [i for i, h in enumerate(homes) if not (isinstance(h, str) and h in NAME)]
    for i, h in zip(border, states_of([alone[i][1] for i in border]) if border else []): homes[i] = h
    for (st, o), home in zip(alone, homes):
        out[home if isinstance(home, str) and home in NAME else st].append([o[0], o[1], None, None, None, o[2], None, None, None, None, None, None, 'osm'])
        stats['osm only'] += 1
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
    fra, stats = [], collections.Counter()
    for r in raw:
        x = fra_row(r)
        if not x: stats['fra dropped (no state or point)'] += 1
        elif x[0] in order: fra.append(x)
    from bridges import state_cells  # the same grid, read the same way (this run's boundaries build, else the live one)
    cells = state_cells(work)
    if cells is None: print('rail: no state grid; OSM-only crossings filed under their extract\'s state')
    joined = join(fra, pool({st: osm[st] for st in order}), stats, cells)
    states = {st: joined.get(st, []) for st in order}
    stats.update({k: sum(1 for rows in states.values() for r in rows if r[i] == v) for k, i, v in
                  (('gates', 5, 'gates'), ('lights', 5, 'lights'), ('signs only', 5, 'signs'), ('low clearance signs', 6, True))})
    n = sum(len(v) for v in states.values())
    if live and live.get('count') and n < FLOOR * live['count']: sys.exit(f"rail: {n} crossings, under {FLOOR:.0%} of the live {live['count']}; not publishing")
    index = write(work, states, dict(stats), partial=bool(only))
    print('rail:', json.dumps(dict(stats)))
    print(f"rail: {n} crossings in {len(index)} states, {sum(s['bytes'] for s in index.values()) / 1e6:.1f} MB gzip")

if __name__ == '__main__':
    main(sys.argv)
