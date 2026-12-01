#!/usr/bin/env python3
"""A state's ALL-ROADS layer (public ArcGIS layer, read only, paged, one request at a time): street names with their geometry, from a recipe
(name-recipes/<ST>.json). The street-name counterpart of dot.py (numbered routes); meant to replace TIGER as the name source, whose additions
a Google check found about 30% wrong (stale, misspelt, wrong suffix).

Recipe: {"state", "url": "<ArcGIS layer URL ending in /<layer id>>", "where", "names": ["FullName", "FullName1", ...],
         "skip": [{"field", "match"}], "page": 2000, "orderBy": "OBJECTID" (the id field, as the layer spells it), "parts": [{url, where, names, ...}, ...]}
The first non-empty `names` field is the street's name, the others its aliases.

  python3 names_src.py <ST> [west,south,east,north] [--count]    JSON lines {name, aliases, id, pts: [[lat, lon], ...]} on stdout
  python3 names_src.py demo                                       self-check
"""
import json, os, re, sys, time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from dot import query, value  # same paged ArcGIS query (4 tries, 180 s), same "+"-joined field values

HERE = os.path.dirname(os.path.abspath(__file__))
PAUSE_S = 0.2  # between pages: one request at a time, never a burst


def recipe(st):
    return json.load(open(os.path.join(HERE, 'name-recipes', f'{st}.json')))


def clean(n):
    return re.sub(r'\s+', ' ', n or '').strip()


def names_of(r, a):
    for s in r.get('skip', []):
        if re.search(s['match'], value(a, s['field']), re.I): return []
    out = []
    for f in r['names']:
        n = clean(value(a, f))
        if n and n.upper() not in (x.upper() for x in out): out.append(n)
    return out


def geo_params(bbox):
    return {'geometry': ','.join(map(str, bbox)), 'geometryType': 'esriGeometryEnvelope', 'inSR': 4326,
            'spatialRel': 'esriSpatialRelIntersects'} if bbox else {}


def count(r, bbox=None):
    return sum(query(p['url'], {'where': p['where'], 'returnCountOnly': 'true', **geo_params(bbox), 'f': 'json'})['count'] for p in parts(r))


def parts(r):
    return [{**{k: v for k, v in r.items() if k != 'parts'}, **p} for p in (r.get('parts') or [{}])]


def fetch(r, bbox=None):
    """{name, aliases, id, pts}, one per path of every named feature, page by page; `bbox` (west, south, east, north) limits it to an area."""
    for i, p in enumerate(parts(r)):
        off, page = 0, p.get('page', 2000)
        oid = p.get('orderBy', 'OBJECTID')
        fields = ','.join(dict.fromkeys([oid] + [f for x in p['names'] + [s['field'] for s in p.get('skip', [])] for f in x.split('+')]))
        while True:
            d = query(p['url'], {'where': p['where'], 'outFields': fields, 'returnGeometry': 'true', 'outSR': 4326, 'geometryPrecision': 6,
                                 **geo_params(bbox), 'resultOffset': off, 'resultRecordCount': page,
                                 'orderByFields': oid, 'f': 'json'})
            if 'error' in d: raise SystemExit(f"layer error: {d['error']}")
            fs = d.get('features', [])
            for f in fs:
                a = f['attributes']; ns = names_of(p, a)
                for k, path in enumerate((f.get('geometry') or {}).get('paths', [])):
                    pts = [[round(y, 6), round(x, 6)] for x, y in path]
                    if ns and len(pts) > 1: yield {'name': ns[0], 'aliases': ns[1:], 'id': f"{i}:{a.get(oid, off)}.{k}", 'pts': pts}
            if bbox is None: print(p['url'], off, len(fs), file=sys.stderr)
            if not fs or (len(fs) < page and not d.get('exceededTransferLimit')): break
            off += len(fs); time.sleep(PAUSE_S)


def demo():
    r = {'names': ['FullName', 'FullName1', 'FullName2'], 'skip': [{'field': 'FullName', 'match': r'\bRAMP\b|^UNNAMED$'}]}
    assert names_of(r, {'FullName': ' E  MARY LEE ST', 'FullName1': 'e mary lee st', 'FullName2': 'LA 2'}) == ['E MARY LEE ST', 'LA 2']
    assert names_of(r, {'FullName': 'I-10 RAMP'}) == [] and names_of(r, {'FullName': 'UNNAMED'}) == []
    print('names_src demo ok')


if __name__ == '__main__':
    if sys.argv[1:] == ['demo']: demo(); sys.exit()
    args = [a for a in sys.argv[1:] if not a.startswith('--')]
    r = recipe(args[0]); bbox = [float(x) for x in args[1].split(',')] if len(args) > 1 else None
    if '--count' in sys.argv: print(count(r, bbox)); sys.exit()
    for x in fetch(r, bbox): print(json.dumps(x))
