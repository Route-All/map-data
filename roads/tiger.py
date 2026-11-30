#!/usr/bin/env python3
"""U.S. Census Bureau TIGER/Line roads (public domain), read with the standard library: county zips of a shapefile (polylines) and its
dBASE table. Moved from the road-names audit (road-names-audit/tiger_state.py). ingest.py reads it.

Roads kept (owner, 2026-11-30: "every highway, every alleyway, anything that a car can drive"): every MTFCC a vehicle can use, named or not.
S1100 primary, S1200 secondary, S1400 local, S1500 vehicular trail, S1630 ramp, S1640 service drive, S1730 alley, S1740 private road,
S1750 internal census use, S1780 parking lot road. Left out: walkways, stairways, bike and bridle paths (S1710 S1720 S1820 S1830).
"""
import io, os, re, struct, sys, time, urllib.request, zipfile

YEAR = os.environ.get('TIGER_YEAR', '2025')
BASE = f'https://www2.census.gov/geo/tiger/TIGER{YEAR}/ROADS/'
FIPS = dict(AL='01', AK='02', AZ='04', AR='05', CA='06', CO='08', CT='09', DE='10', DC='11', FL='12', GA='13', HI='15', ID='16', IL='17', IN='18',
            IA='19', KS='20', KY='21', LA='22', ME='23', MD='24', MA='25', MI='26', MN='27', MS='28', MO='29', MT='30', NE='31', NV='32', NH='33',
            NJ='34', NM='35', NY='36', NC='37', ND='38', OH='39', OK='40', OR='41', PA='42', RI='44', SC='45', SD='46', TN='47', TX='48', UT='49',
            VT='50', VA='51', WA='53', WV='54', WI='55', WY='56')
KEEP = {'S1100', 'S1200', 'S1400', 'S1500', 'S1630', 'S1640', 'S1730', 'S1740', 'S1750', 'S1780'}
UA = {'User-Agent': 'RouteAll roads build'}


def get(url: str) -> bytes:
    for attempt in range(5):
        try:
            return urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=180).read()
        except Exception as e:
            print('retry', url, e, file=sys.stderr); time.sleep(5 * (attempt + 1))
    raise SystemExit(f'no answer from {url}')


def get_zip(url: str) -> bytes:
    """A county zip, asked for again (up to 8 times, waiting longer each time) while the Census answers with something else: with 20 states
    downloading at once it sent an HTML page for one Illinois county (dry run, 2026-11-30: "File is not a zip file")."""
    # The Census's firewall also rejects some files by their exact URL, every time ("Request Rejected" for Richland County, IL,
    # tl_2025_17159_roads.zip, 2026-11-30): the same file with a query string, or from its FTP server, comes back.
    tries = [url] + [f'{url}?try={k}' for k in range(1, 6)] + [url.replace('https://www2.census.gov/', 'ftp://ftp2.census.gov/')]
    for attempt, u in enumerate(tries):
        data = get(u)
        if data[:4] == b'PK\x03\x04':
            return data
        print('not a zip, retry', u, data[:80], file=sys.stderr); time.sleep(10 * (attempt + 1))
    raise SystemExit(f'{url} never came back as a zip')


def dbf_rows(b: bytes):
    """dBASE III records as dicts (TIGER's .dbf: ASCII/Latin-1 text fields)."""
    n, hlen, rlen = struct.unpack('<IHH', b[4:12])
    fields, off = [], 32
    while b[off] != 0x0D:
        name = b[off:off + 11].split(b'\0')[0].decode('ascii'); flen = b[off + 16]; fields.append((name, flen)); off += 32
    for i in range(n):
        r, pos, row = b[hlen + i * rlen: hlen + (i + 1) * rlen], 1, {}
        for name, flen in fields:
            row[name] = r[pos:pos + flen].decode('latin-1').strip(); pos += flen
        yield row


def shp_lines(b: bytes):
    """Polyline (type 3) records of a .shp, each a list of parts, each a list of (x, y)."""
    off = 100
    while off < len(b):
        clen = struct.unpack('>i', b[off + 4:off + 8])[0] * 2; rec = b[off + 8: off + 8 + clen]; off += 8 + clen
        if struct.unpack('<i', rec[:4])[0] != 3: yield []; continue
        nparts, npts = struct.unpack('<ii', rec[36:44])
        parts = list(struct.unpack(f'<{nparts}i', rec[44:44 + 4 * nparts])) + [npts]
        xy = struct.unpack(f'<{2 * npts}d', rec[44 + 4 * nparts: 44 + 4 * nparts + 16 * npts])
        yield [[(xy[2 * j], xy[2 * j + 1]) for j in range(parts[p], parts[p + 1])] for p in range(nparts)]


def counties(fips: str):
    page = get(BASE).decode('latin-1')
    return sorted(set(re.findall(rf'tl_{YEAR}_({fips}\d{{3}})_roads\.zip', page)))


def county_roads(zip_bytes: bytes, county: str):
    """Every kept edge of one county zip: {tlid, name, rttyp, mtfcc, parts: [[(lon, lat), ...], ...]}."""
    z = zipfile.ZipFile(io.BytesIO(zip_bytes))
    shp = z.read(f'tl_{YEAR}_{county}_roads.shp'); dbf = z.read(f'tl_{YEAR}_{county}_roads.dbf')
    for row, parts in zip(dbf_rows(dbf), shp_lines(shp)):
        if row.get('MTFCC') in KEEP and parts:
            yield {'tlid': row.get('TLID') or row.get('LINEARID', ''), 'name': row.get('FULLNAME', ''), 'rttyp': row.get('RTTYP', ''),
                   'mtfcc': row['MTFCC'], 'parts': parts}


if __name__ == '__main__':
    # python3 tiger.py <ST> <dir>: every county zip of a state into <dir> (the Ingest workflow's fetch job; ingest.py --tiger reads them).
    st, out = sys.argv[1].upper(), sys.argv[2]
    os.makedirs(out, exist_ok=True)
    cs = counties(FIPS[st])
    if not cs:
        raise SystemExit(f'{st}: the Census lists no county files')
    for c in cs:
        with open(os.path.join(out, f'tl_{YEAR}_{c}_roads.zip'), 'wb') as f:
            f.write(get_zip(f'{BASE}tl_{YEAR}_{c}_roads.zip'))
    print(st, len(cs), 'county files')
