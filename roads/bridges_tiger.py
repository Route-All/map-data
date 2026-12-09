"""The Census Bureau's TIGER/Line roads (free, every public road by name, per county) as the second source for a bridge whose road the
map does not name the same way (2026-12-09, owner: "if you cannot map it ... correlate both of them"; free, no Google key).

For each bridge row bridges_roads.py could not place: the TIGER road named like the bridge's road nearest the NBI point (within 1 km) says
where that road is; the OSM road at that spot (within 25 m) is the map's road. Its ref / name is added to the row (and an 'on' row moves onto
the map's bridge of that road when one is within 300 m), so the app, which reads the map's names, finds the bridge. A bridge TIGER does not
place, or where no OSM road lies on the TIGER road, stays on the review list for a look in Google Maps.
"""
import io, math, struct, zipfile, collections, subprocess, os, re
from bridges_validate import LAT, LNG, ID, ON, CARRIED, UNDER, m, inside

TIGER = 'https://www2.census.gov/geo/tiger/TIGER2024/ROADS/tl_2024_{st:02d}{co:03d}_roads.zip'

def read_roads(data):
    """A TIGER roads zip -> [(FULLNAME, [(lng, lat), ...]), ...] (one entry per part; unnamed roads left out). Shapefile and dBase by
    hand: the standard library is enough for type-3 polylines."""
    z = zipfile.ZipFile(io.BytesIO(data))
    shp = z.read(next(n for n in z.namelist() if n.endswith('.shp'))); dbf = z.read(next(n for n in z.namelist() if n.endswith('.dbf')))
    n, hlen, rlen = struct.unpack('<IHH', dbf[4:12])
    fields, off, at = [], 32, 1
    while dbf[off] != 0x0D:
        name = dbf[off:off + 11].split(b'\0')[0].decode(); size = dbf[off + 16]
        fields.append((name, at, size)); at += size; off += 32
    fn = next((a, s) for f, a, s in fields if f == 'FULLNAME')
    names = [dbf[hlen + i * rlen + fn[0]: hlen + i * rlen + fn[0] + fn[1]].decode('latin-1').strip() for i in range(n)]
    out, pos, i = [], 100, 0
    while pos + 8 <= len(shp) and i < n:
        clen = struct.unpack('>I', shp[pos + 4:pos + 8])[0] * 2; rec = shp[pos + 8:pos + 8 + clen]; pos += 8 + clen
        if struct.unpack('<i', rec[:4])[0] == 3 and names[i]:
            nparts, npts = struct.unpack('<ii', rec[36:44])
            parts = list(struct.unpack(f'<{nparts}i', rec[44:44 + 4 * nparts])) + [npts]
            pts = struct.unpack(f'<{2 * npts}d', rec[44 + 4 * nparts:44 + 4 * nparts + 16 * npts])
            for a, b in zip(parts, parts[1:]): out.append((names[i], [(pts[2 * k], pts[2 * k + 1]) for k in range(a, b)]))
        i += 1
    return out

def fetch_county(st_fips, co, run=subprocess.run):
    """One county's TIGER roads, or [] when it cannot be had."""
    try:
        r = run(['curl', '-sfL', '--retry', '6', '--retry-delay', '20', '--retry-all-errors', '--max-time', '300', '-A', 'RouteAll map-data build', TIGER.format(st=st_fips, co=co)],
                check=True, capture_output=True)
        return read_roads(r.stdout)
    except Exception as e:
        print(f'bridges: TIGER {st_fips:02d}{co:03d} not read ({e})'); return []

class Tiger:
    """TIGER roads near a point, county files read once each (the county found from Census's county polygons)."""
    def __init__(self, st_fips, cty, fetch=None):
        self.st, self.counties, self.cache, self.fetch = st_fips, {k: v for k, v in (cty or {}).items() if k.split('-')[0] == str(st_fips)}, {}, fetch or fetch_county
    def county(self, lat, lng):
        return next((int(k.split('-')[1]) for k, rings in self.counties.items() if inside(lat, lng, rings)), None)
    def roads(self, co):
        if co not in self.cache:
            segs, g = self.fetch(self.st, co), collections.defaultdict(list)
            for si, (_, c) in enumerate(segs):
                for p in c: g[(math.floor(p[1] / 0.005), math.floor(p[0] / 0.005))].append(si)
            self.cache[co] = (segs, g)
        return self.cache[co]
    def near(self, lat, lng, radius=1000):
        """[(name, metres, nearest point (lat, lng), the road's points [(lng, lat)])] for TIGER roads within radius, nearest first."""
        co = self.county(lat, lng)
        if co is None: return []
        segs, g = self.roads(co); n = int(radius / 400) + 1; cy, cx = math.floor(lat / 0.005), math.floor(lng / 0.005); best = {}
        for si in {si for dy in range(-n, n + 1) for dx in range(-n, n + 1) for si in g.get((cy + dy, cx + dx), ())}:
            name, c = segs[si]
            for a, b in zip(c, c[1:]):
                p = closest((lat, lng), a, b); d = m((lat, lng), p)
                if d <= radius and d < best.get(si, (None, 1e9))[1]: best[si] = (name, d, p, c)
        return sorted(best.values(), key=lambda x: x[1])

def closest(p, a, b):
    """The point (lat, lng) of segment a-b ((lng, lat)) nearest p."""
    k = math.cos(math.radians(p[0])); ax, ay, bx, by = (a[0] - p[1]) * k, a[1] - p[0], (b[0] - p[1]) * k, b[1] - p[0]
    dx, dy = bx - ax, by - ay; L = dx * dx + dy * dy; t = 0 if L == 0 else max(0, min(1, -(ax * dx + ay * dy) / L))
    return (a[1] + t * (b[1] - a[1]), a[0] + t * (b[0] - a[0]))

def place(tiger, lat, lng, texts, ways, ix, similar, label, placeholder, radius=1000):
    """Where TIGER puts the road the bridge names: ('map', OSM way index, (lat, lng)) when a named map road lies on it there,
    ('gap', None, (lat, lng)) when TIGER has the road and the map does not, None when TIGER has no road named so within radius."""
    if tiger is None or placeholder(*texts): return None
    for name, d, p, c in tiger.near(lat, lng, radius):
        if not similar({'name': name, 'ref': name if re.search(r'\d', name) else None, 'alts': []}, *texts): continue
        # the map road that runs along the TIGER road (also within 30 m of its other points 30-300 m off), not one crossing it there
        others = [(q[1], q[0]) for q in c if 30 <= m(p, (q[1], q[0])) <= 300]
        at = [(wi, dd) for wi, dd in ix.near(p[0], p[1], 25).items() if ways[wi]['hw'] and label(ways[wi])
              and all(wi in ix.near(q[0], q[1], 30) for q in others[:3])]
        if at: return 'map', min(at, key=lambda x: x[1])[0], p
        return 'gap', None, p
    return None
