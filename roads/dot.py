#!/usr/bin/env python3
"""A state DOT's own route network (public ArcGIS layer, read only, paged), from a recipe (dot-recipes/<ST>.json). Moved from the road-names
audit (road-names-audit/fetch_state.py); ingest.py reads it. The owner approved every state's DOT data, restricted and disclaimer-only ones
included (2026-11-30).

Recipe: {"state", "url": "<ArcGIS layer URL ending in /<layer id>>", "where", "fields": "A,B",
         "printed": [{"field": "A", "match": "<regex>", "out": "<template with $1, $2>"}, ...]  first match wins; no match -> skipped
         "skip": [{"field", "match"}], "page": 2000, "orderBy": "OBJECTID", "parts": [{url, where, fields, printed, ...}, ...]}
A rule's `field` may join fields with "+" ("HWYTYPE+HWYNUM"). Printed numbers come out as permits print them: "I-10", "US-90", "LA-3247",
"M-96", "US-58 BUS"; ingest.py turns them into the map's refs.
"""
import json, os, re, sys, time, urllib.parse, urllib.request

from designation import inventory_label_key

HERE = os.path.dirname(os.path.abspath(__file__))


def recipe(st):
    return json.load(open(os.path.join(HERE, 'dot-recipes', f'{st}.json')))


def value(a, field):
    return ' '.join(str(a.get(f) if a.get(f) is not None else '').strip() for f in field.split('+')).strip()


def first_label(rules, a):
    for p in rules:
        m = re.search(p['match'], value(a, p['field']), re.I)
        if m:
            out = p['out']
            for i, g in enumerate(m.groups(), 1): out = out.replace(f'${i}', (g or '').lstrip('0') or '0' if re.fullmatch(r'\d+', g or '') else (g or ''))
            return re.sub(r'(\d[A-Z]?)(BUS|BUSINESS|ALT|ALTERNATE|BYP|BYPASS|TRUCK|TRK|SPUR|LOOP|CONN)$', r'\1 \2', out.upper().replace(' ', ''))
    return None


def printed_of(r, a):
    for s in r.get('skip', []):
        if re.search(s['match'], value(a, s['field']), re.I): return None
    return first_label(r['printed'], a)


def query(url, params):
    q = urllib.parse.urlencode(params)
    for _ in range(4):
        try:
            req = urllib.request.Request(f'{url}/query?{q}', headers={'User-Agent': 'RouteAll roads build'})
            return json.load(urllib.request.urlopen(req, timeout=180))
        except Exception as e:
            print('retry', e, file=sys.stderr); time.sleep(5)
    raise SystemExit('no answer from the layer')


def fetch(r):
    """{printed, id, pts: [[lat, lon], ...]}, one per path of every kept feature, page by page."""
    off, page = 0, r.get('page', 2000)
    while True:
        d = query(r['url'], {'where': r['where'], 'outFields': r['fields'], 'returnGeometry': 'true', 'outSR': 4326,
                             **({'maxAllowableOffset': r.get('offset', 0.0001)} if r.get('offset', 0.0001) else {}),
                             'geometryPrecision': 5, 'resultOffset': off, 'resultRecordCount': page, 'orderByFields': r.get('orderBy', 'OBJECTID'), 'f': 'json'})
        if 'error' in d: raise SystemExit(f"layer error: {d['error']}")
        fs = d.get('features', [])
        for f in fs:
            a = f['attributes']; p = printed_of(r, a)
            inventory = first_label(r.get('inventory', []), a) if p else None
            for k, path in enumerate((f.get('geometry') or {}).get('paths', [])):
                pts = [[round(y, 5), round(x, 5)] for x, y in path]
                if p and len(pts) > 1:
                    rec = {'printed': p, 'id': f"{a.get('OBJECTID', off)}.{k}", 'pts': pts}
                    if inventory and inventory_label_key(inventory) != inventory_label_key(p):
                        rec['inventory'] = inventory_label_key(inventory)
                    yield rec
        print(off, len(fs), file=sys.stderr)
        if not fs or (len(fs) < page and not d.get('exceededTransferLimit')): break
        off += len(fs)


def fetch_all(r):
    """A recipe, or one with `parts` (several layers): their rows together."""
    n = 0
    for i, part in enumerate(r.get('parts') or [r]):
        for x in fetch({**{k: v for k, v in r.items() if k != 'parts'}, **part}):
            n += 1
            yield {**x, 'id': f'{i}:{x["id"]}'}
    if not n:  # a layer that answers with nothing has moved or changed its fields: never an empty state
        raise SystemExit(f"{r['state']}: the DOT layer gave no routes ({r['url']})")
