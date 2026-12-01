#!/usr/bin/env python3
"""USDOT National Address Database (NAD; public domain): address points with their street names, to confirm a street name near a way.

A candidate name is ADDRESS-CONFIRMED on a way when the NAD has at least NEED (2) addresses on that street (names compared through key():
ingest.name_key's suffix and direction abbreviations, case and punctuation dropped, plus ordinal words as numbers and no "Jr") within
RADIUS_M (150 m) of the way.

Where it is (checked 2026-11-30, release 24, compiled 2026-09-30):
- bulk: https://data.transportation.gov/api/views/fc2s-wawr/files/596a301b-d548-4589-8c63-6b6a8dc34f30?filename=TXT.zip
  (landing page data.transportation.gov/d/fc2s-wawr), 8,477,543,836 bytes, one national CSV inside (TXT/NAD_r24.txt, Deflate64 + Zip64:
  Python's zipfile cannot read it, Info-ZIP `unzip` can). No per-state files. One state's rows:
      unzip -p TXT.zip TXT/NAD_r24.txt | python3 nad.py extract GA GA-nad.csv.gz
  The geodatabase (data.transportation.gov/d/yw36-suxr, NAD_r24.gdb.zip) is 10,949,783,397 bytes.
- service: USDOT's own hosted layer (same fields, spatially indexed; envelope queries answer in about 1.5 s, a `State = 'GA'` count times
  out): ADDR_URL below. `around(bbox)` reads it, one page at a time.

  python3 nad.py extract <ST> <out.csv.gz>          stdin: the national CSV
  python3 nad.py check <lat,lon;lat,lon;...> <name>   the NAD addresses on <name> within 150 m of that line (service)
"""
import csv, gzip, io, json, math, os, sys, time
from collections import Counter, defaultdict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from dot import query
from ingest import name_key

ADDR_URL = 'https://services.arcgis.com/xOi1kZaI0eWDREZv/arcgis/rest/services/Address_Points_from_National_Address_Database_view/FeatureServer/0'
RADIUS_M = 150.0
NEED = 2
CELL = 0.002  # grid cell, degrees (~220 m north-south)
M_PER_DEG = 111195.0


ORDINAL = {w: f'{i}{"TH" if 10 <= i % 100 <= 20 else {1: "ST", 2: "ND", 3: "RD"}.get(i % 10, "TH")}' for i, w in enumerate(
    'FIRST SECOND THIRD FOURTH FIFTH SIXTH SEVENTH EIGHTH NINTH TENTH ELEVENTH TWELFTH THIRTEENTH FOURTEENTH FIFTEENTH SIXTEENTH SEVENTEENTH '
    'EIGHTEENTH NINETEENTH TWENTIETH'.split(), 1)}


MORE = {'WY': 'WAY', 'CI': 'CIR', 'PY': 'PKWY', 'TR': 'TRL', 'TRACE': 'TRCE', 'RIDGE': 'RDG'}  # CDOT's codes, USPS forms ingest.ABBREV lacks


def key(n):
    """One spelling for comparing names: "Third Street" = "3rd St", "Martin Luther King Jr Boulevard" = "MARTIN LUTHER KING BLVD"."""
    return ' '.join(MORE.get(w, ORDINAL.get(w, w)) for w in name_key(n).split() if w != 'JR')


def street(a):
    """The address's full street name; the parsed parts when StNam_Full is empty."""
    full = (a.get('StNam_Full') or '').strip()
    return full or ' '.join(str(a.get(k) or '').strip() for k in ('St_PreMod', 'St_PreDir', 'St_PreTyp', 'St_Name', 'St_PosTyp', 'St_PosDir', 'St_PosMod')).strip()


def extract(st, out, src=sys.stdin):
    """One state's rows of the national CSV -> gzip CSV lat,lon,street."""
    r = csv.DictReader(src)
    n = 0
    with gzip.open(out, 'wt', newline='') as fh:
        w = csv.writer(fh); w.writerow(['lat', 'lon', 'street'])
        for a in r:
            if a.get('State') != st: continue
            try: lat, lon = float(a['Latitude']), float(a['Longitude'])
            except (TypeError, ValueError): continue
            s = street(a)
            if s: w.writerow([round(lat, 6), round(lon, 6), s]); n += 1
    print(st, n, 'addresses', file=sys.stderr)


def load(path):
    with gzip.open(path, 'rt') as fh:
        return [(float(a['lat']), float(a['lon']), a['street']) for a in csv.DictReader(fh)]


def around(bbox, page=2000):
    """Every NAD address in bbox (west, south, east north), from the USDOT service: [(lat, lon, street)]."""
    out, off = [], 0
    while True:
        d = query(ADDR_URL, {'geometry': ','.join(map(str, bbox)), 'geometryType': 'esriGeometryEnvelope', 'inSR': 4326,
                             'spatialRel': 'esriSpatialRelIntersects', 'where': '1=1',
                             'outFields': 'StNam_Full,St_PreMod,St_PreDir,St_PreTyp,St_Name,St_PosTyp,St_PosDir,St_PosMod,Latitude,Longitude',
                             'returnGeometry': 'false', 'resultOffset': off, 'resultRecordCount': page, 'orderByFields': 'OBJECTID', 'f': 'json'})
        if 'error' in d: raise SystemExit(f"NAD service error: {d['error']}")
        fs = d.get('features', [])
        for f in fs:
            a = f['attributes']; s = street(a)
            if s and a.get('Latitude') is not None: out.append((float(a['Latitude']), float(a['Longitude']), s))
        if not fs or (len(fs) < page and not d.get('exceededTransferLimit')): return out
        off += len(fs); time.sleep(0.2)


class Index:
    """Addresses on a grid, for `near`."""
    def __init__(self, addrs):
        self.g = defaultdict(list)
        for a in addrs: self.g[(int(a[0] // CELL), int(a[1] // CELL))].append(a)

    def near(self, pts, radius=RADIUS_M):
        """Addresses within radius metres of the polyline pts [[lat, lon], ...]."""
        lat0 = pts[0][0]; kx = M_PER_DEG * math.cos(lat0 * math.pi / 180)
        pad = radius / M_PER_DEG / max(math.cos(lat0 * math.pi / 180), 0.2)
        cand = {}
        for la, lo in pts:
            for i in range(int((la - pad) // CELL), int((la + pad) // CELL) + 1):
                for j in range(int((lo - pad) // CELL), int((lo + pad) // CELL) + 1):
                    for a in self.g.get((i, j), ()): cand[id(a)] = a
        xy = [((lo - pts[0][1]) * kx, (la - lat0) * M_PER_DEG) for la, lo in pts]
        out = []
        for a in cand.values():
            p = ((a[1] - pts[0][1]) * kx, (a[0] - lat0) * M_PER_DEG)
            if dist_line(p, xy) <= radius: out.append(a)
        return out


def dist_line(p, xy):
    if len(xy) == 1: return math.dist(p, xy[0])
    best = float('inf')
    for (ax, ay), (bx, by) in zip(xy, xy[1:]):
        dx, dy = bx - ax, by - ay; L = dx * dx + dy * dy
        t = 0 if L == 0 else max(0, min(1, ((p[0] - ax) * dx + (p[1] - ay) * dy) / L))
        best = min(best, math.hypot(p[0] - ax - t * dx, p[1] - ay - t * dy))
    return best


def streets_near(ix, pts, radius=RADIUS_M):
    """Counter of key(street) -> addresses within radius of the line."""
    return Counter(key(a[2]) for a in ix.near(pts, radius))


def confirmed(ix, pts, name):
    """(address-confirmed?, how many NAD addresses on that street lie within RADIUS_M of the line)."""
    n = streets_near(ix, pts)[key(name)]
    return n >= NEED, n


def demo():
    assert key('Marion Barry Avenue Southeast') == key('MARION BARRY AVE SE')
    assert key('Third Street') == key('3Rd St') and key('Twenty Second St') != key('22nd St')  # ponytail: compound ordinals not mapped
    assert key('Martin Luther King Jr Boulevard') == key('MARTIN LUTHER KING BLVD')
    assert key('FLAT ROCK WY') == key('Flat Rock Way') and key('ARIZONA CI') == key('Arizona Circle')
    line = [[38.86, -76.99], [38.861, -76.99]]  # ~111 m north-south
    ix = Index([(38.8605, -76.9895, 'Marion Barry Avenue Southeast'), (38.8601, -76.9893, 'Marion Barry Ave SE'),
                (38.8605, -76.9800, 'Marion Barry Ave SE'),  # ~870 m east: too far
                (38.8605, -76.9898, 'Good Hope Rd SE')])
    assert confirmed(ix, line, 'Marion Barry Ave SE') == (True, 2)
    assert confirmed(ix, line, 'Good Hope Road Southeast') == (False, 1)
    rows = 'State,Latitude,Longitude,StNam_Full,St_Name\nGA,33.75,-84.39,Edgewood Avenue Northeast,Edgewood\nAL,33.5,-86.8,1st Ave N,1st\n'
    tmp = os.path.join(os.environ.get('TMPDIR', '/tmp'), 'nad-demo.csv.gz')
    extract('GA', tmp, io.StringIO(rows)); assert load(tmp) == [(33.75, -84.39, 'Edgewood Avenue Northeast')]
    print('nad demo ok')


if __name__ == '__main__':
    cmd = sys.argv[1] if len(sys.argv) > 1 else 'demo'
    if cmd == 'extract': extract(sys.argv[2], sys.argv[3])
    elif cmd == 'check':
        pts = [[float(v) for v in p.split(',')] for p in sys.argv[2].split(';')]
        la, lo = [p[0] for p in pts], [p[1] for p in pts]; pad = 0.002
        ix = Index(around((min(lo) - pad, min(la) - pad, max(lo) + pad, max(la) + pad)))
        print(json.dumps({'name': sys.argv[3], 'confirmed': confirmed(ix, pts, sys.argv[3]), 'streets': streets_near(ix, pts).most_common(8)}))
    else: demo()
