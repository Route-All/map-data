#!/usr/bin/env python3
"""Fills for the confirmed route-number gaps continuity-all.py found: ways-extra.json entries that give each gap way its route's
number, so the next roads build (tile.mjs) and road-name index (names.py) carry it to the router.

  python3 continuity-fill.py <continuity out dir> [ways-extra.json]     prints a per-state count; rewrites ways-extra.json

A way gets the number only when
  - its gap is confirmed (continuity.mjs: the DOT's line along >= 80% of it, the same kind of road as the route);
  - the way ITSELF lies along the DOT's line for that route: >= 90% of its own vertices within 25 m (a cross street the gap path
    clips gets nothing);
  - OSM today still has it with the highway class the tiles had, and it is not already in ways-extra.json.
Each entry pins `when` to the way's class and to OSM's own ref if it has one (then `set` appends to it), and its box is the
ways' own extent plus ~50 m, as ways-extra.json requires. Way tags come from the OSM API (read only, batched, paced).
"""
import json, math, os, re, subprocess, sys, time, urllib.request
from collections import defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
# REST=1: the holes the first passes left (long or winding paths, service roads): no hole-level limits, every per-way rule, plus
# continuity-beside.mjs (no number on a way running beside one that already carries the route).
REST = os.environ.get('REST') == '1'
# CONFIRMED=<results.jsonl,...>: only the holes a Google check marked CORRECT one by one (ids "<ST>-<index in the audit's gaps>"). Google
# settled the route, so the hole-level limits, the tertiary rule and the Interstate-concurrency rule are lifted; every way must still lie
# on the DOT line itself, and only a HIGHER-class way carrying the route makes a way "beside" (a frontage along the main lanes).
CONFIRMED = set()
for _f in filter(None, os.environ.get('CONFIRMED', '').split(',')):
    for _l in open(_f):
        _r = json.loads(_l)
        if _r.get('verdict') == 'CORRECT':
            CONFIRMED.add(_r['id'])
REST = REST or bool(CONFIRMED)
PIN_M = 600
DOT_M, SHARE = 25, 0.9  # The detour's ways were within 23 m; 35 m let a neighbouring freeway through (I 5 / Colorado St Fwy Ext, Google check 12-02)
if CONFIRMED:  # Google settled the route: the DOT test only picks which ways of the hole are on it
    DOT_M, SHARE = 35, 0.6
RANKS = ['motorway', 'trunk', 'primary', 'secondary', 'tertiary', 'unclassified']
rank = lambda hw: RANKS.index(hw.replace('_link', '')) if hw.replace('_link', '') in RANKS else 9
# Inventory numbers a DOT keeps on roads that are signed otherwise (Fable review 12-02): VA 48 = Blue Ridge Parkway / Skyline Drive.
SKIP_ROUTES = {'VA 48', 'GA 992'}  # GA 992: unsigned, Google could not confirm it (12-02)
# Ways FDOT's line puts a route on that Google shows ends elsewhere: US 41 on A1A in Miami Beach (Google check 12-02).
SKIP_WAYS = {47471628}
SECONDARY = {'NC': 1000, 'VA': 600, 'HI': 1000}  # HI: 4-digit numbers are internal route ids, not signed
UA = {'User-Agent': 'RouteAll road data (continuity-fill.py)'}


def route_of(ref, st):  # continuity.mjs routeOf, for the DOT's printed numbers ("US-59", "SH-21", "M-22")
    import re
    m = re.match(r'^(INTERSTATE|IH|I|USH|US|SH|SR|STATE HIGHWAY|LOOP|SPUR|[A-Z]{1,2})[\s-]*0*(\d+)([A-Z]?)(?:[\s-]+(BUSINESS|BUS|ALTERNATE|ALT|BYPASS|BYP|TRUCK|TRK|SPUR|LOOP|CONNECTOR|CONN))?$', str(ref).strip().upper())
    if not m or (m[3] and m[4]):
        return None
    VARIANT = {'BUSINESS': 'B', 'BUS': 'B', 'ALTERNATE': 'A', 'ALT': 'A', 'BYPASS': 'Y', 'BYP': 'Y', 'TRUCK': 'T', 'TRK': 'T', 'SPUR': 'S', 'LOOP': 'L', 'CONNECTOR': 'C', 'CONN': 'C'}
    p = {'INTERSTATE': 'I', 'IH': 'I', 'I': 'I', 'USH': 'US', 'US': 'US', 'SH': st, 'SR': st, 'STATE HIGHWAY': st}.get(m[1])
    if p is None and m[1] in (st, {'MI': 'M', 'KS': 'K', 'NE': 'N'}.get(st)):
        p = st
    if p is None and st == 'TX':
        p = {'FM': 'FM', 'RM': 'RM', 'RR': 'RM', 'LOOP': 'Loop', 'SL': 'Loop', 'SPUR': 'Spur', 'SS': 'Spur', 'PR': 'PR'}.get(m[1])
    return p and f"{p} {m[2]}{m[3] or (VARIANT[m[4]] if m[4] else '')}"


def seg_m(p, a, b):
    kx = 111320 * math.cos(math.radians(p[1])); ky = 111320
    px, py, ax, ay, bx, by = p[0] * kx, p[1] * ky, a[0] * kx, a[1] * ky, b[0] * kx, b[1] * ky
    dx, dy = bx - ax, by - ay
    t = max(0, min(1, ((px - ax) * dx + (py - ay) * dy) / ((dx * dx + dy * dy) or 1)))
    return math.hypot(px - ax - t * dx, py - ay - t * dy)


def dot_index(path, st):
    grid = defaultdict(list)
    for line in open(path):
        d = json.loads(line); r = route_of(d['printed'].replace('-', ' '), st)
        if not r:
            continue
        pts = [(x, y) for y, x in d['pts']]
        for a, b in zip(pts, pts[1:]):
            for la in range(math.floor((min(a[1], b[1]) - 5e-4) * 100), math.floor((max(a[1], b[1]) + 5e-4) * 100) + 1):
                for lo in range(math.floor((min(a[0], b[0]) - 5e-4) * 100), math.floor((max(a[0], b[0]) + 5e-4) * 100) + 1):
                    grid[(r, la, lo)].append((a, b))
    return grid


def share(grid, route, coords):
    near = sum(1 for x, y in coords if any(seg_m((x, y), a, b) <= DOT_M for a, b in grid.get((route, math.floor(y * 100), math.floor(x * 100)), ())))
    return near / len(coords) if coords else 0


def osm_tags(ids):
    out = {}
    ids = sorted(ids)
    for i in range(0, len(ids), 200):
        url = 'https://api.openstreetmap.org/api/0.6/ways.json?ways=' + ','.join(map(str, ids[i:i + 200]))
        for attempt in range(4):
            try:
                with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=60) as r:
                    for e in json.load(r)['elements']:
                        out[e['id']] = e.get('tags', {})
                break
            except Exception as ex:  # a deleted way 404s the batch: fetch that batch one by one
                if getattr(ex, 'code', None) == 404:
                    for w in ids[i:i + 200]:
                        try:
                            with urllib.request.urlopen(urllib.request.Request(f'https://api.openstreetmap.org/api/0.6/way/{w}.json', headers=UA), timeout=60) as r:
                                out[w] = json.load(r)['elements'][0].get('tags', {})
                        except Exception:
                            pass
                        time.sleep(0.5)
                    break
                time.sleep(5 * (attempt + 1))
        time.sleep(1)
    return out


def main():
    src = sys.argv[1]
    target = sys.argv[2] if len(sys.argv) > 2 else os.path.join(HERE, 'ways-extra.json')
    extra = json.load(open(target))
    taken = {int(w) for e in extra['entries'] for w in e['ways']}
    want = {}  # way id -> {st, hw, coords, add: {route: refAs}, dot: 'DOT source'}
    for f in sorted(os.listdir(src)):
        if not (len(f) == 7 and f.endswith('.json') and f[:2].isupper()):
            continue
        st = f[:2]
        gaps = [(i, g) for i, g in enumerate(json.load(open(os.path.join(src, f)))['gaps']) if g.get('confirmed')]
        if CONFIRMED:
            gaps = [(i, g) for i, g in gaps if f'{st}-{i}' in CONFIRMED]
        if not gaps:
            continue
        grid = dot_index(os.path.join(src, f'{st}-dot.jsonl'), st)
        for gi, g in gaps:
            # Only a hole in line with the route: short, nearly straight between the numbered ends (a frontage or a loop through an
            # interchange is neither; Google check 12-02: US 380 University Dr frontage, I 5 onto the Colorado St Fwy Ext).
            if g['route'] in SKIP_ROUTES or (not REST and (len(g['ways']) > 10 or g['unnumberedM'] > 1500)) or (not REST and g['pathM'] > 1.25 * max(g['straightM'], 1)):
                continue
            pin = g['path'][len(g['path']) // 2] if g.get('path') else g['from']
            # A gap of ramps alone is an interchange (TX 183 / TX 360 at DFW, Google check 12-02): no fill.
            if all(w['hw'].endswith('_link') for w in g['ways']):
                continue
            for w in g['ways']:
                wid = int(w['id'])
                if wid in SKIP_WAYS:
                    continue
                # The tiles already number it with a variant of this number (I 5S on the Colorado St Fwy Ext, Fable review 12-02).
                digits = re.match(r'\d+', g['route'].split()[1]).group()
                if any(digits in re.findall(r'\d+', r) for r in w.get('refs', [])):
                    continue
                if rank(w['hw']) >= 4 and not CONFIRMED:  # tertiary and below: city service roads (NY 25 on Queens Blvd's, Fable review 12-02); Google could not confirm any
                    continue
                # Google judged the road under the hole's pin: in CONFIRMED mode only ways near it (FL SR 582 was 1.4 km off, Fable 12-02).
                if CONFIRMED and min(math.hypot((y - pin[1]) * 111320, (x - pin[0]) * 111320 * math.cos(math.radians(y))) for x, y in w['coords']) > PIN_M:
                    continue
                if w['hw'].endswith('_link'):  # ramps: where the Google check found the wrong fills (interchanges); OSM leaves ramps unnumbered
                    continue
                # Plain numbers only: a lettered route (US 13A, I 35E) is written differently from state to state (US 13 Alt).
                # NC's SR 1000+ and VA's SR 600+ are unsigned secondary-road numbers (OSM unsigned_ref; names.py reads them), not signed routes.
                pre, num = g['route'].split()
                if num.isdigit() and (int(num) == 0 or (pre == st and int(num) >= SECONDARY.get(st, 10**9))):
                    continue
                # Each way the same kind of road as the route where it broke off (never a freeway's frontage road, a step down or more).
                if abs(rank(w['hw']) - rank(g.get('hw') or w['hw'])) > (1 if CONFIRMED else 0):  # the same class as the numbered road it continues
                    continue
                freeway = g['route'].startswith('I ') or rank(g.get('hw') or 'x') <= 1  # an Interstate, or the route is a freeway here
                if rank(w['hw']) > rank(g.get('hw') or w['hw']) + 1 or (freeway and rank(w['hw']) > 1):
                    continue
                if (not g['route'].split()[1].isdigit() and not CONFIRMED) or wid in taken or g['route'] in w['routes'] or share(grid, g['route'], w['coords']) < SHARE:
                    continue
                # A way shorter than twice DOT_M passes the share test when the DOT's line only crosses it (a junction's tiny pieces).
                if sum(math.hypot((b[0] - a[0]) * 111320 * math.cos(math.radians(a[1])), (b[1] - a[1]) * 111320) for a, b in zip(w['coords'], w['coords'][1:])) < 2 * DOT_M:
                    continue
                e = want.setdefault(wid, {'st': st, 'hw': w['hw'], 'coords': w['coords'], 'add': {}, 'gap': f'{st}{gi}'})
                e['add'][g['route']] = g.get('refAs') or g['route']
    # A way running beside one that already carries the route gets nothing: in a first pass, beside a higher-class way (SH 146's
    # unnamed local lanes along its freeway at Seabrook); for the holes left after it, beside any way.
    summary = json.load(open(os.path.join(src, 'summary.json')))
    by_st = defaultdict(list)
    for wid, e in want.items():
        for r in e['add']:
            by_st[e['st']].append({'id': wid, 'route': r, 'coords': e['coords'], 'hw': e['hw']})
    for st, cands in by_st.items():
        f = os.path.join(src, f'.beside-{st}.json'); json.dump(cands, open(f, 'w'))
        out = subprocess.run(['env', f"HIGHER_ONLY={'' if REST and not CONFIRMED else '1'}", 'node', '--max-old-space-size=10000', os.path.join(HERE, 'continuity-beside.mjs'), st, summary[st]['box'], f],
                             check=True, capture_output=True, text=True).stdout
        for wid in json.loads(out.strip().splitlines()[-1]):
            want.pop(int(wid), None)
    tags = osm_tags(want)
    groups = defaultdict(list)
    for wid, e in want.items():
        t = tags.get(wid)
        if t is None or t.get('highway') != e['hw'] or 'no' in (t.get('hgv'), t.get('motor_vehicle'), t.get('access')):
            continue  # deleted or reclassed since the build: the next audit sees it fresh
        own = [x.strip() for x in (t.get('ref') or '').split(';') if x.strip()]
        # A frontage road is beside the route, never on it (TX 183 Airport Fwy, US 380 University Dr: Google check 12-02).
        if t.get('frontage_road') == 'yes' or (rank(e['hw']) > 1 and re.search(r'\b(Fwy|Freeway|Expressway|Expwy|Frontage|Service Rd)\b', t.get('name', ''), re.I)):
            continue
        # A way OSM numbers with another route: the hole route runs with it (a concurrency); append it to OSM's own ref. Never a second
        # Interstate on an Interstate (MnDOT codes the I-694 beltway as I-494: Google check 12-02).
        # Concurrencies only between US and state routes: DOTs code beltways, loops and busways beside freeways under an Interstate
        # (MnDOT I-494 on I-694, NYSDOT I-490 on Rochester's Inner Loop, Caltrans I-10 by US 101, HI-92 on H-1: Google check and
        # Fable review 12-02), and managed or toll lanes keep their own number (the router uses them only where printed).
        if own and ((any(r.startswith('I ') for r in e['add']) or any(re.match(r'(I|IH|INTERSTATE)[\s-]', x, re.I) for x in own))
                    or any(re.search(r'\b(EXPR|EXPRESS|TEXPRESS|HOV|HOT|TOLL)\b', x, re.I) for x in own)
                    or any(not re.search(r'\d', x) for x in own)):  # a tollway's name for a ref (SRT, PGBT): its frontage keeps the free route
            continue
        # OSM's own variant of the same number (SR 112 Toll, I 30 TEXpress, US 77 Alt) is deliberate (toll or managed lanes): leave it.
        num = lambda r: r.split()[-1]
        add = [v for r, v in sorted(e['add'].items()) if all(route_of(x, e['st']) != r for x in own)
               and not any(re.match(r'\d+', num(r)).group() in re.findall(r'\d+', x) for x in own)]  # US 20 Business vs US 20B: one route (Fable 12-02)
        if not add:
            continue
        when = {'highway': e['hw'], **({'ref': t['ref']} if own else {})}
        groups[(e['st'], e['gap'], json.dumps(when, sort_keys=True), ';'.join(own + add))].append((wid, e['coords']))  # one entry per gap: a tight box
    made = defaultdict(int)
    for (st, _gap, when, ref), ws in sorted(groups.items()):
        xs = [x for _, c in ws for x, _ in c]; ys = [y for _, c in ws for _, y in c]
        extra['entries'].append({'state': st, 'set': {'ref': ref}, 'when': json.loads(when),
                                 'box': [round(min(ys) - 5e-4, 5), round(min(xs) - 5e-4, 5), round(max(ys) + 5e-4, 5), round(max(xs) + 5e-4, 5)],
                                 'ways': sorted(w for w, _ in ws),
                                 'source': f"{st} DOT route network (dot-recipes/{st}.json): the DOT's line for {ref.split(';')[-1]} lies within {DOT_M} m of at "
                                           f"least {int(SHARE * 100)}% of every listed way, where OSM's numbered ways for it stop and restart (route-continuity "
                                           f"audit, continuity.mjs, {time.strftime('%Y-%m-%d')}); OSM gives them no such number, so a route walk saw an unnumbered stretch"})
        made[st] += len(ws)
    with open(target, 'w') as out:  # one entry per line: a reviewable diff for a few thousand entries
        out.write('{\n  "about": ' + json.dumps(extra['about']) + ',\n  "entries": [\n')
        out.write(',\n'.join('    ' + json.dumps(e, separators=(',', ':')) for e in extra['entries']) + '\n  ]\n}\n')
    for st in sorted(made):
        print(st, made[st], 'ways')
    print('total', sum(made.values()), 'ways in', len(groups), 'entries')


if __name__ == '__main__':
    main()
