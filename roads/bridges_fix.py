#!/usr/bin/env python3
"""Corrections to the bridge rows, applied last: rules for values a state's file is known to get wrong, then bridges-fixed.json, the records
checked one by one, then the closed bridges proved open (bridges.reopen).

  python3 bridges_fix.py <work>          the live build with these corrections, written to <work> as bridges.py writes a build, for publish.mjs
  LIVE_DIR=<folder of <ST>.json.gz>      reads a saved copy of the live build instead (with its build.json beside the states)
  OSM_DIR=<folder of <ST>.geojsonl>      adds the posted low clearances of a state the live build has none for (California had none)

Correcting the live build matters when FHWA's site is down, and because it keeps the road matches a full build from this branch would not make.
An entry changes a record only while the record still holds the wrong value it names (`was`), so a corrected federal file always wins."""
import os, re, sys, json, collections

HERE = os.path.dirname(os.path.abspath(__file__))
FIXED = os.path.join(HERE, 'bridges-fixed.json')
EMERGENCY = 'below legal for emergency vehicles only'
FILLER_FT = 6  # no road runs under 6 ft of clearance; all 50 such records over a road were fillers (I-75, I-95, I-285), none real
SERVICE_ROAD = re.compile(r'\b(SERVICE|FRONTAGE|SERV|SVC|SRVC|SVCE)\b', re.I)
F = {n: i for i, n in enumerate(['lat', 'lng', 'structure', 'on', 'carried', 'under', 'under_ref', 'over_ft', 'under_ft', 'width_ft', 'opr_t',
                                 'posting', 'status', 'min_ft', 'opr_method'])}

def nc_route(label, said):
    """North Carolina codes every state-system road as an Interstate and its real class in the service code: 'I 87 Byp' is NC 87, 'I 74 Alt' is
    US 74. Left alone when the bridge's own name says I-n. A number no road carries (I 30007 Alt, an inventory code) is dropped: the name stays."""
    m = re.fullmatch(r'I (\d+)( [NESW])? (Byp|Alt)', label)
    if not m or re.search(rf'\bI[- ]?{m[1]}(?!\d)', said, re.I): return label
    if m[1] in ('295', '885'): return f'I {m[1]}{m[2] or ""}'  # NC 295 and NC 885 are signed as Interstates now
    if len(m[1]) > (4 if m[3] == 'Byp' else 3): return None
    return ('SR ' if m[3] == 'Byp' else 'US ') + m[1] + (m[2] or '')

def ny_route(label):
    """New York writes its own text in the route number and its own codes in the class: 'I NY211 |' is NY 211, 'US | FOX CREEK RD' names no
    route (the road's name is on the bridge). The number's own prefix gives the class. A ramp whose text is no number keeps its label."""
    m = re.fullmatch(r'(I|US|SR|CR) (.*?)( [NESW])?( (?:Ramp|Frontage|Spur|Bus|Byp|Alt|Conn))?', label)
    if not m: return label
    kind, text, way, service = m[1], m[2].strip(), m[3] or '', m[4] or ''
    if re.fullmatch(r'\d+[A-Z]?', text) and not re.fullmatch(r'9\d\d[A-Z]', text): return label
    n = re.fullmatch(r'(NY|US|I)?[ -]?0*(\d+)([A-Z]?)', text.split('|')[0].strip())
    if n and n[2] != '0':
        # 9xx and a letter: the state's reference routes (parkways, ramps), whatever class it gives them
        kind = {'NY': 'SR', 'US': 'US', 'I': 'I'}.get(n[1]) or ('SR' if re.fullmatch(r'9\d\d[A-Z]', n[2] + n[3]) else kind)
        return f'{kind} {n[2]}{n[3]}{way}{service}'
    return label if service == ' Ramp' else None

def rules(st, rows, ny_frontage, stats):
    """The corrections that follow from the value itself, in place."""
    for r in rows:
        federal = r[F['opr_method']] not in ('OSM', 'NTI')
        for k in ('over_ft', 'min_ft'):
            # 99.0 and 99.8 are "no restriction" too: New York writes the first on every deck bridge, Colorado the second
            if r[F[k]] is not None and r[F[k]] >= 99: r[F[k]] = None; stats[f'{k}: 99 is no limit'] += 1
        if federal and r[F['under_ref']] == 'H' and r[F['under_ft']] is not None and r[F['under_ft']] <= FILLER_FT:
            r[F['under_ft']] = None; stats['under_ft: filler'] += 1
        # 0 t is "not rated", not "carries nothing": the app said "weight limit 0 lbs". Kept where the bridge is posted, closed or rated below legal.
        if federal and r[F['opr_t']] == 0 and r[F['status']] in ('A', 'D', 'E') and r[F['posting']] in (None, 5):
            r[F['opr_t']] = None; stats['opr_t: 0 is not rated'] += 1
        if st == 'NC':
            on = r[F['on']] and nc_route(r[F['on']], r[F['carried']] or '')
            if on != r[F['on']]: r[F['on']] = on; stats['on: NC class'] += 1
            parts = (r[F['under']] or '').split(' / ')
            said = ' '.join(p for p in parts if not re.fullmatch(r'I \d+( [NESW])? (Byp|Alt)', p))
            under = ' / '.join(dict.fromkeys(x for x in (nc_route(p, said) for p in parts) if x)) or None
            if under != r[F['under']]: r[F['under']] = under; stats['under: NC class'] += 1
        if st != 'NY': continue
        # New York numbers each feature, the road on the bridge first: "1 | HYLAN BLVD" over "2 | RAMP TO NB / 3 | Ramp to 440 NB". Only such rows:
        # "787 | NB Ramp" is the road's own number.
        if (r[F['carried']] or '').startswith('1 | '):
            for k in ('carried', 'under'):
                v = r[F[k]] and re.sub(r'(^| / )\d+ \| ', r'\1', r[F[k]])
                if v != r[F[k]]: r[F[k]] = v or None; stats[f'{k}: NY feature number'] += 1
        # New York's service code 8 is not SNBI's "frontage": 9,214 of the 9,649 it marks were ordinary roads in the 2025 file, and the app
        # never warns of a frontage-road bridge on the road itself. Kept where the bridge's own name says so, and on the listed ones.
        if (r[F['on']] or '').endswith(' Frontage') and r[F['structure']] not in ny_frontage and not SERVICE_ROAD.search(r[F['carried']] or ''):
            r[F['on']] = r[F['on']][:-len(' Frontage')]; stats['on: NY service code 8'] += 1
        on = r[F['on']] and ny_route(r[F['on']])
        if on != r[F['on']]: r[F['on']] = on; stats['on: NY route text'] += 1

def listed(states, fixes, stats):
    """bridges-fixed.json's entries: {state, structure, set: {field: [was, now]}, drop?}, in place. Returns the entries that no longer apply."""
    by = {(st, r[F['structure']].strip()): r for st, rows in states.items() for r in rows}
    stale = []
    for f in fixes:
        r = by.get((f['state'], f['structure'].strip()))
        if not r or any(r[F[k]] != was for k, (was, _) in f['set'].items()): stale.append(f); continue
        for k, (_, now) in f['set'].items(): r[F[k]] = now
        if f.get('drop'): states[f['state']].remove(r)  # a temporary bridge taken away
        stats[f['kind']] += 1
    return stale

def widths(states, want, stats):
    """The widths bridges.snbi_width gives on the 2026 file, for a build made before it: {ST: {structure: [was, now]}}, in place."""
    for st, rows in states.items():
        by = want.get(st) or {}
        for r in rows:
            w = by.get(r[F['structure']].strip())
            if w and r[F['opr_method']] not in ('NTI', 'OSM') and r[F['width_ft']] == w[0]: r[F['width_ft']] = w[1]; stats['width: the road\'s own, not a ramp\'s or a filler'] += 1

def side_roads(states, want, stats):
    """A narrower road beside the highway on one structure (a frontage road, a local street) gets a row of its own: the bridge's row holds one
    width, the highway's, and a truck on the frontage road would be cleared by it. {ST: {structure: [[name, on, width_ft]]}}, in place."""
    for st, rows in states.items():
        have, new = {r[F['structure']] for r in rows}, []
        for r in rows:
            for name, on, w in (want.get(st) or {}).get(r[F['structure']].strip(), []):
                sid = f"{r[F['structure']].strip()} {name}"
                if sid in have: continue
                have.add(sid); x = list(r); x[F['structure']], x[F['on']], x[F['carried']], x[F['width_ft']] = sid, on, name, w
                # The highway's row answers for the road below.
                x[F['under']] = x[F['under_ref']] = x[F['under_ft']] = None; new.append(x); stats['narrower road beside the highway: its own row'] += 1
        rows += new

def fix(states, data=None, federal=False):
    """Every correction, in place. Returns (counts, entries that no longer apply). `federal`: the rows come from FHWA's own file, where
    bridges.legal_factor has judged the emergency vehicles already: a bridge still below legal there is below it for an ordinary truck too."""
    data = data or json.load(open(FIXED)); stats = collections.Counter()
    if federal: data = {**data, 'fixes': [f for f in data['fixes'] if f['kind'] != EMERGENCY]}
    # Listed first: an entry names the value as the build has it, before a rule blanks it.
    stale = listed(states, data['fixes'], stats)
    if not federal: widths(states, data.get('widths') or {}, stats)
    for st, rows in states.items(): rules(st, rows, set(data['nyFrontage']), stats)
    side_roads(states, data.get('sideRoads') or {}, stats)
    return dict(stats), stale

def main(work):
    import bridges as B, bridges_validate as V
    os.makedirs(work, exist_ok=True)
    d = os.environ.get('LIVE_DIR')
    live = json.load(open(os.path.join(d, 'build.json'))) if d else B.live_build()
    states = {st: B.live_rows(st) for st in sorted(live['states'])}
    empty = [st for st, rows in states.items() if not rows]
    if empty: sys.exit(f'bridges: live rows not read for {empty}; not building')
    count = sum(map(len, states.values()))
    if count != live['count']: sys.exit(f"bridges: read {count} live rows, build.json says {live['count']}; not building")
    stats, stale = fix(states)
    reopened = B.reopen(states)
    od, added = os.environ.get('OSM_DIR'), {}
    for st, rows in states.items():
        p = od and os.path.join(od, f'{st}.geojsonl')
        if not p or not os.path.exists(p) or any(r[F['opr_method']] == 'OSM' for r in rows): continue
        nbi, tun = ([r for r in rows if (r[F['opr_method']] == 'NTI') == t] for t in (False, True))
        with open(p) as h: new = V.merge_signs(st, nbi, tun, V.osm_signs(h), collections.Counter(), [])
        rows += new; added[st] = len(new)
    B.write(work, states, live['source'])
    print(json.dumps({'fixed': stats, 'no longer apply': len(stale), 'proved open': len(reopened), 'low clearances added': added}, indent=1))
    for f in stale: print('no longer applies:', f['state'], f['structure'], f['kind'])

if __name__ == '__main__':
    if len(sys.argv) != 2: sys.exit('usage: python3 bridges_fix.py <work>')
    main(sys.argv[1])
