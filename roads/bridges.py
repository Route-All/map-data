#!/usr/bin/env python3
"""
Bridges: every highway bridge in the FHWA National Bridge Inventory (NBI), one file per state, so the app can warn where a leg the permit does not
print (the driver's own legs, unprinted connectors, Mapbox fill-ins) passes under a bridge lower than the load, or over a posted, closed or weak one.
Permit offices have already cleared the printed roads.
  python3 bridges.py <work>               asks FHWA for its newest delimited all-states file; builds only when it differs from the live build
  python3 bridges.py <work> <zip or txt>  builds from a file on disk, no check
It writes <work>/bridges/<ST>.json.gz (gzip, mtime 0, so an unchanged state is byte-identical) and <work>/bridges.json, the index publish.mjs
(KIND=bridges) uploads like the exits: bridges/v1/<buildId>/<ST>.json.gz and the pointer bridges/current.json. bridges.json also carries `source`
(FHWA's URL, year, Last-Modified and size), and the next run compares it with FHWA's HEAD, so the yearly file is downloaded once, not daily.

  bridges: [lat, lng, structure, on, carried, under, under_ref, over_ft, under_ft, width_ft, opr_t, posting, status, min_ft, opr_method],
  one per bridge:
    lat, lng     items 16/17 (DDMMSS.ss) in decimal degrees. Some states code decimal degrees instead (see location()). NBI coordinates can be
                 hundreds of metres off: match a bridge to a road by its route and name, not by the point alone.
    structure    item 8, the state's structure number.
    on           the route on the bridge from items 5B-5E: "I 84 W", "US 98 Bus", "SR 24", "CR 279"; null for a city street or unnumbered road.
                 A trailing N/E/S/W is item 5E, which states use both for a split route (I 35 E) and for one carriageway (I 84 W on the
                 westbound bridge of I-84): match with and without it.
    carried      item 7, the road on the bridge as the state names it ("RISING SUN LANE").  under: item 6A, what it crosses ("US 11").
    under_ref    item 54A: "H" highway or "R" railroad beneath; null when neither (water, a valley, or a state that codes N over a highway).
    over_ft      item 53, vertical room for traffic ON the bridge (a truss, an overhead sign), in feet.
    under_ft     item 54B, vertical room for what passes UNDER the bridge, in feet; kept whatever 54A says (Alabama codes I-65 South over
                 I-65 North as N, with 4.95 m).
    width_ft     item 47, horizontal room between the rails for traffic on the bridge, in feet.
                 A clearance is null when the NBI codes it as unrestricted (99.99; states also code 100 ft as 30.17-32.68 m) or does not record it.
    opr_t        item 64, the operating rating in metric tons as FHWA publishes it (rating-factor submissions are already converted, RF x 32.4 t, MS18);
                 null for 99.9 (the field's ceiling, not a rating) and for 0 with no rating analysis (item 63 = 5).
    posting      item 70: 5 = at or above legal loads, 4..0 = increasingly below legal (should be posted).
    status       item 41: A open, B open with posting recommended, D open only because of temporary shoring, E temporary structure,
                 G new and not yet open, K closed, P posted for load, R posted for other limits (speed, one truck at a time).
    min_ft       item 10, the inventory route's minimum vertical clearance over the bridge roadway, in feet (Alabama's W Fairview Ave over CSX: 4.37 m,
                 where item 53 says unrestricted). Check both over_ft and min_ft.
    opr_method   item 63, how opr_t was found: 0 field evaluation, 1 load factor, 2 allowable stress, 3 LRFR, 4 load test, 5 no rating analysis,
                 6-8 the same as rating factors, A-F assigned ratings.
"""
import time, sys, os, io, csv, json, gzip, hashlib, math, re, zipfile, datetime, email.utils, urllib.request, urllib.error

FHWA = 'https://www.fhwa.dot.gov/bridge/nbi/{year}hwybronefiledel.zip'
LIVE = 'https://tiles.routeall.app/bridges/current.json'
UA = {'User-Agent': 'RouteAll map-data build'}
SOURCE = 'FHWA National Bridge Inventory {year}, https://www.fhwa.dot.gov/bridge/nbi.cfm; U.S. government work, public domain'
FIELDS = ['lat', 'lng', 'structure', 'on', 'carried', 'under', 'under_ref', 'over_ft', 'under_ft', 'width_ft', 'opr_t', 'posting', 'status',
          'min_ft', 'opr_method']
BOUNDARIES = 'https://tiles.routeall.app/boundaries/v1/current.json'
FLOOR = 0.9  # a new build with fewer than 90 % of the live build's bridges is refused: a truncated download, a changed format
# FIPS state codes of the 50 states and DC, the states the road build covers; Puerto Rico (72) and the Virgin Islands (78) are left out.
STATES = {'01': 'AL', '02': 'AK', '04': 'AZ', '05': 'AR', '06': 'CA', '08': 'CO', '09': 'CT', '10': 'DE', '11': 'DC', '12': 'FL', '13': 'GA',
  '15': 'HI', '16': 'ID', '17': 'IL', '18': 'IN', '19': 'IA', '20': 'KS', '21': 'KY', '22': 'LA', '23': 'ME', '24': 'MD', '25': 'MA', '26': 'MI',
  '27': 'MN', '28': 'MS', '29': 'MO', '30': 'MT', '31': 'NE', '32': 'NV', '33': 'NH', '34': 'NJ', '35': 'NM', '36': 'NY', '37': 'NC', '38': 'ND',
  '39': 'OH', '40': 'OK', '41': 'OR', '42': 'PA', '44': 'RI', '45': 'SC', '46': 'SD', '47': 'TN', '48': 'TX', '49': 'UT', '50': 'VT', '51': 'VA',
  '53': 'WA', '54': 'WV', '55': 'WI', '56': 'WY'}
PREFIX = {'1': 'I', '2': 'US', '3': 'SR', '4': 'CR'}                                  # item 5B; 5-8 (city, federal / state lands, other) have no number to match
LEVEL = {'2': 'Alt', '3': 'Byp', '4': 'Spur', '6': 'Bus', '7': 'Ramp', '8': 'Frontage'}  # item 5C; 1 mainline
SUFFIX = {'1': 'N', '2': 'E', '3': 'S', '4': 'W'}                                      # item 5E
FT = 3.28084

def feet(m, unrestricted=30.0):
    """Metres to feet (2 decimals); None for blank, 0 and 'unrestricted'. 99.99 is the coding guide's unrestricted, and states also code 100 ft
    (30.17-32.68 m: Kansas 30.47 on 19,119 bridges), so a clearance of 30 m or more is unrestricted. Widths pass unrestricted=99 (99.9)."""
    try: v = float(m)
    except ValueError: return None
    return round(v * FT, 2) if 0 < v < unrestricted else None

def dms(s, digits):
    """Items 16/17 as the coding guide has them: DDMMSSss (latitude, 8 digits) or DDDMMSSss (longitude, 9); None when blank or not a number.
    Minutes or seconds of 60 or more carry, as a rounding state's do: AZ 04191 34437000 is 34 deg 43' 70" = 34.73611, on I-40 where it is.
    Arizona's values always end in 000, so they may instead be degrees and decimal minutes (34 deg 43.700' = 34.72833): within ~1 km of the
    carried reading, inside the NBI's own error. TODO: check Arizona against OSM bridges and read DDMM.mmm there if it fits better."""
    s = s.strip()
    if not s.isdigit() or not s.strip('0'): return None
    s = s.zfill(digits); return round(int(s[:-6]) + int(s[-6:-4]) / 60 + int(s[-4:]) / 360000, 5)

def decimal(s, digits):
    """The same digits read as decimal degrees with six decimals: 39539243 = 39.539243."""
    s = s.strip()
    if not s.isdigit() or not s.strip('0'): return None
    s = s.zfill(digits); return round(int(s[:-6]) + int(s[-6:]) / 1e6, 5)

def cell_key(lat, lng):
    return f'{math.floor(lat * 4)}_{math.floor(lng * 4)}'  # format/stateBoundary.mjs cellKey, 0.25 degree cells

def location(lat_s, lon_s, st, cells):
    """(lat, lng) for one row, or None. A row is DMS or decimal degrees (Maryland codes decimal), never one coordinate of each, so both are read
    the same way. The state grid (`cells`, format/stateBoundary.mjs) decides: the first reading, DMS then decimal, that lands in the row's state
    (or a cell a state line crosses). MD 39539243,078455459 "MD 51 on West Virginia line" is 39.53924,-78.45546 at Paw Paw; read as DMS it
    lands in Pennsylvania. With no grid, or when neither lands in the state, the first plausible reading is kept, as the NBI has it.
    ponytail: state cells, not county boxes; a decimal row whose DMS reading also lands in its state keeps the DMS reading (up to ~0.4 deg off)."""
    readings = [(f(lat_s, 8), f(lon_s, 9)) for f in (dms, decimal)]
    plausible = [(la, -lo) for la, lo in readings if la is not None and lo is not None and 17 < la < 72 and 64 < lo < 180]
    if cells:
        inside = [p for p in plausible if cells.get(cell_key(*p)) in (st, 0)]
        if inside: return inside[0]
    return plausible[0] if plausible else None

def rating(value, method):
    """Item 64 in tonnes, or None: blank, the 99.9 ceiling, or 0 from a bridge never rated (item 63 = 5)."""
    v = number(value, float)
    return None if v is None or v >= 99.9 or (v == 0 and method == '5') else round(v, 1)

def route(prefix, level, number, suffix):
    n = number.strip().lstrip('0')
    if prefix not in PREFIX or not n: return None
    return ' '.join(x for x in (PREFIX[prefix], n, SUFFIX.get(suffix), LEVEL.get(level)) if x)

def text(s):
    return ' '.join(s.split()) or None

def number(s, kind):
    try: return kind(s)
    except ValueError: return None

NEED = ['STATE_CODE_001', 'STRUCTURE_NUMBER_008', 'ROUTE_PREFIX_005B', 'SERVICE_LEVEL_005C', 'ROUTE_NUMBER_005D', 'DIRECTION_005E',
        'FEATURES_DESC_006A', 'FACILITY_CARRIED_007', 'LAT_016', 'LONG_017', 'VERT_CLR_OVER_MT_053', 'VERT_CLR_UND_REF_054A', 'VERT_CLR_UND_054B',
        'HORR_CLR_MT_047', 'OPERATING_RATING_064', 'POSTING_EVAL_070', 'OPEN_CLOSED_POSTED_041', 'MIN_VERT_CLR_010', 'OPR_RATING_METH_063']

def build(lines, cells=None):
    """NBI delimited rows (text in single quotes) -> ({ST: [bridge, ...]}, {reason: rows dropped}). `cells`: the state grid, see location()."""
    rows = csv.reader(lines, quotechar="'")
    head = [h.strip() for h in next(rows)]
    missing = [k for k in NEED if k not in head]
    # The NBI is moving to the SNBI format; a renamed column must stop the build, not publish nulls.
    if missing: raise SystemExit(f'NBI header lacks {missing}: the file format changed')
    at = {k: head.index(k) for k in NEED}
    out, dropped = {}, {'other territory': 0, 'no location': 0}
    for r in rows:
        if len(r) < len(head): continue
        g = lambda k: r[at[k]].strip()
        st = STATES.get(g('STATE_CODE_001'))
        if not st: dropped['other territory'] += 1; continue
        where = location(g('LAT_016'), g('LONG_017'), st, cells)
        if not where: dropped['no location'] += 1; continue
        ref, method = g('VERT_CLR_UND_REF_054A').upper(), g('OPR_RATING_METH_063').upper() or None
        out.setdefault(st, []).append([*where, g('STRUCTURE_NUMBER_008'),
            route(g('ROUTE_PREFIX_005B'), g('SERVICE_LEVEL_005C'), g('ROUTE_NUMBER_005D'), g('DIRECTION_005E')),
            text(g('FACILITY_CARRIED_007')), text(g('FEATURES_DESC_006A')), ref if ref in ('H', 'R') else None,
            feet(g('VERT_CLR_OVER_MT_053')), feet(g('VERT_CLR_UND_054B')), feet(g('HORR_CLR_MT_047'), 99.0),
            rating(g('OPERATING_RATING_064'), method), number(g('POSTING_EVAL_070'), int), g('OPEN_CLOSED_POSTED_041').upper() or None,
            feet(g('MIN_VERT_CLR_010')), method])
    for b in out.values(): b.sort(key=lambda x: (x[0], x[1], x[2]))
    return out, dropped

# ---- SNBI (2026 on): FHWA publishes one JSON file per state in the Specifications for the NBI format ---------------------------------------
# Spec: https://www.fhwa.dot.gov/bridge/snbi/snbi_march_2022_publication.pdf. Feet, not metres; 99.9 = 100 ft or more / no restriction.
SNBI = 'https://www.fhwa.dot.gov/bridge/nbi/{year}/JSON/{st}{yy}.json'
ROUTE_TYPE = {'1': 'I', '2': 'US', '3': 'SR', '4': 'CR'}                    # B.RT.04; 5 city, 6/7 federal / state lands, X other: no number to match
SERVICE = {'2': 'Alt', '3': 'Byp', '4': 'Spur', '6': 'Bus', '7': 'Ramp', '8': 'Frontage'}  # B.RT.05; 1 mainline
HEADING = {'NB': 'N', 'EB': 'E', 'SB': 'S', 'WB': 'W'}                      # B.RT.03; NS / EW = both directions, no letter
# B.PS.01 (Table 15) to item 41: closed K, new G, temporary bridge E, shored D, posted for weight P, other limits R, posting recommended B, open A.
# Temporary and shored win over their posting (the app flags them amber either way); a posted temporary bridge reads E, as item 41 had it.
POSTED = {'C': 'K', 'N': 'G', 'PO': 'A', 'PA': 'B', 'PP': 'P', 'PR': 'R', 'PD': 'P', 'PM': 'P'}
HL93_T = 32.4  # the tonnes FHWA multiplied a rating factor by in the 2025 file (MS18), so opr_t means the same in both years

def ft(v, unrestricted=99.9):
    """An SNBI dimension in feet, or None for blank, 0 and 99.9 (100 ft or more / no restriction)."""
    try: v = float(v)
    except (TypeError, ValueError): return None
    return round(v, 2) if 0 < v < unrestricted else None

def snbi_route(r):
    """'I 35 W', 'US 98 Bus', 'SR 9A N' from one B.RT record; None for a route type with no number (city, federal or state lands, other)."""
    kind, num = ROUTE_TYPE.get(str(r.get('BRT04') or '').strip()), str(r.get('BRT02') or '').strip().upper().lstrip('0')
    if not kind or not num: return None
    m = re.fullmatch(r'(\d+)([NESW])', num)  # I-35W: the split route's letter, as item 5E had it
    num, letter = (m.group(1), m.group(2)) if m else (num, HEADING.get(str(r.get('BRT03') or '').strip().upper()))
    return ' '.join(x for x in (kind, num, letter, SERVICE.get(str(r.get('BRT05') or '').strip())) if x)

def snbi_status(b):
    """Item 41's letter from the newest B.PS.01."""
    ps = sorted((p for p in b.get('PostingStatuses') or [] if p.get('BPS01')), key=lambda p: str(p.get('BPS02') or ''))
    if not ps: return None
    code = ps[-1]['BPS01'].strip().upper().split('-')[0]  # PP-T, PR-T, PA-T: the same status, temporary
    if code in POSTED: return POSTED[code]
    return {'T': 'E', 'S': 'D'}.get(code[:1])

def legal_factor(b):
    """The load rating factor that counts for a truck: B.LR.07, unless an emergency vehicle (EV2, EV3) alone sets it. Then the lowest of the
    ordinary legal trucks: 900 open bridges read "below legal" for a fire engine only. Kept as reported unless at least three
    ordinary trucks are rated, every one has a factor, and the emergency vehicle's is exactly the controlling one."""
    def f(v):
        try: return float(v)
        except (TypeError, ValueError): return None
    rf, ev, trucks = f(b.get('BLR07')), [], []
    evals = b.get('PostingEvaluations') or []
    # A sign for an ordinary truck (B.EP.03 its type, B.EP.04 its value) stands, whatever the factors say.
    if any(e.get('BEP03') or str(e.get('BEP04') or '0') != '0' for e in evals if not str(e.get('BEP01') or '').upper().startswith('EV')): return b.get('BLR07')
    for e in evals: (ev if str(e.get('BEP01') or '').upper().startswith('EV') else trucks).append(f(e.get('BEP02')))
    ev = [v for v in ev if v is not None]
    if rf is None or rf >= 1 or not ev or len(trucks) < 3 or None in trucks or abs(min(ev) - rf) > 0.011: return b.get('BLR07')
    return max(rf, min(trucks))

def snbi_posting(rf):
    """Item 70 from the controlling legal load rating factor (B.LR.07): 5 at or above legal, 4..0 for each 10 % below it."""
    try: rf = float(rf)
    except (TypeError, ValueError): return None
    if rf >= 1: return 5
    return max(0, 4 - int((1 - rf) * 10))

FILLER_WIDTH_FT = 6.0  # no road bridge is narrower than a car
MIN_ROAD_FT = 8.0  # B.H.16 under this is a sidewalk, a shoulder or a filler, not a road's width
SIDE_NAME = re.compile(r'RAMP|\b((?:OFF|ON)?RMP|FRONTAGE|FTG|[NSEW]BFR|[NSEW]FR|SERVICE RD|SERVICE ROAD|TURNAROUND|TURN ?AROUND|U-?TURN|HOV|CONN(ECTOR)?)\b')
TWO_WAY = ('NS', 'EW', '2-T', '2T', 'BOTH', '')

def snbi_width(b, on_f, st):
    """The room on the road that `on` names, in feet, or None: B.H.16 of that road, never a ramp's or a sidewalk's beside it.

    One structure lists every road it carries: I-12 at US 190 (LA) read 15 ft wide, its ramp's width. States also type 0-7 ft, or one
    lane's width, where the road's belongs, and more than the deck itself. The curb-to-curb width (B.G.06) stands in where the deck, the
    approach and the lanes agree with it, and never where it may add two directions. A low number no other field contradicts stays."""
    def f(v):
        try: v = float(v)
        except (TypeError, ValueError): return None
        return v if 0 < v < 2000 else None
    def kind(r):
        t, s = str(r.get('BRT04') or '').strip(), str(r.get('BRT05') or '').strip()
        return (s, '1') if st == 'NC' and t == '1' and s in ('2', '3', '5') else (t, s)  # NC codes the class as the service
    routes = lambda x: [kind(r) for r in x.get('Routes') or []]
    if not on_f: return ft(b.get('BG06'))
    side = lambda x: bool(routes(x)) and all(s in ('7', '8') for _, s in routes(x)) or bool(SIDE_NAME.search(str(x.get('BF03') or '').upper()))
    best = lambda x: min((t for t, s in routes(x) if t and t in '1234' and s not in ('7', '8')), default='9')
    main = [x for x in on_f if not side(x)] or on_f
    top = min(map(best, main)); main = [x for x in main if best(x) == top]
    deck, curb, approach = f(b.get('BG05')), f(b.get('BG06')), f(b.get('BG09'))
    divided = str(b.get('BG10') or '').strip() not in ('', '0')
    room = curb if curb and MIN_ROAD_FT <= curb < 99.9 and not (deck and deck >= MIN_ROAD_FT and curb > deck + 2) else None
    width = lambda x: w if (w := f(x.get('BH16'))) and MIN_ROAD_FT <= w < 99.9 else None
    two = lambda x: any(str(r.get('BRT03') or '').strip().upper() in TWO_WAY for r in x.get('Routes') or [])
    def lanes(x): return int(f(x.get('BH08')) or 0)
    def least(x):
        """8 ft for each of the road's lanes; one direction's lanes on a divided bridge."""
        n = lanes(x)
        if not 1 <= n <= 12: return 0
        return 8 * (n // 2 if n > 2 and (two(x) or not x.get('Routes') or divided) or n == 2 and divided else n)
    # Both directions together under 32 ft: whatever else is unclear, it is narrow for a wide load. Not 8 ft for four lanes on a 40 ft approach (metres).
    low = curb if curb and MIN_ROAD_FT <= curb < 32 and not (approach and approach >= curb + 8) else None
    if len(on_f) > 1:
        c = [(width(x), x) for x in main if width(x)]
        good = [w for w, x in c if not (w < least(x) and curb and curb >= w + 4)] or [w for w, _ in c]
        return round(min(good), 2) if good else low and round(low, 2)
    x = on_f[0]; w = width(x)
    if room and room < least(x) and approach and approach >= room + 8: room = None
    both = divided or lanes(x) > 2 and two(x)
    if w is None: out = None if both else room
    elif divided: out = None if w < least(x) and curb and curb >= w + 4 else w
    elif not room: out = None if curb and curb >= 99.9 and w < least(x) else w
    elif w < least(x) and room >= w + 4 and (not approach or approach >= w + 4): out = None if both else room
    # Wider than its own deck. On a highway the record may be half the road (US 2 over a slope, MT: deck 16 ft, road 34), so there the
    # approach and the lanes must agree with the deck too.
    elif room < w and deck and deck >= MIN_ROAD_FT and w > deck + 1 and (top not in '123' or approach and approach < room + 4 and room >= least(x)): out = room
    else: out = w
    # On one or two lanes a narrow number the deck does not contradict stays: Long Bridge Rd, Tangier VA, 6.9 ft on an 8.9 ft deck.
    if out is None and curb and (not deck or deck > 900 or curb <= deck <= curb + 6) and lanes(x) <= 2 and not divided: out = curb
    if out is None: out = low
    # Under 8 ft, and the approach is hardly wider: a single track, kept as written.
    raw = f(x.get('BH16'))
    if w is None and raw and FILLER_WIDTH_FT <= raw < MIN_ROAD_FT and approach and approach < raw + 4 and lanes(x) <= 2: out = raw
    return None if out is None else round(out, 2)

def snbi_row(b, st, cells):
    """One SNBI bridge -> the FIELDS row, or a reason it is dropped."""
    try: lat, lng = float(b['BL05']), float(b['BL06'])
    except (KeyError, TypeError, ValueError): return 'no location'
    if lng > 0: lng = -lng  # a few states drop the sign
    if not (17 < lat < 72 and -180 < lng < -64): return 'no location'
    feats = b.get('Features') or []
    hwy = lambda f: str(f.get('BF01') or '').upper().startswith('H')
    on_f = [f for f in feats if hwy(f) and str(f.get('BF02') or '').upper() in ('C', 'T', 'L')]
    under = [f for f in feats if str(f.get('BF02') or '').upper() == 'B']
    under_h = [f for f in under if hwy(f)]
    under_r = [f for f in under if str(f.get('BF01') or '').upper().startswith('R')]
    # The route on the bridge: the highest class of all routes the carried highway features list (I-35 before US-77).
    routes = sorted((r for f in on_f for r in f.get('Routes') or []), key=lambda r: str(r.get('BRT04') or 'Z'))
    on = next((x for x in map(snbi_route, routes) if x), None)
    name = lambda fs: text(' / '.join(dict.fromkeys(str(f.get('BF03') or '').strip() for f in fs if str(f.get('BF03') or '').strip()))) if fs else None
    under_ft = [v for v in [ft(f.get('BH13')) if f.get('BH13') not in (None, '') else ft(f.get('BH12')) for f in under_h]
                + [ft(f.get('BRR02')) for f in under_r] if v is not None]  # BH13 blank and BH12 filled: TX 7,241, PA 4,284
    over = [v for v in (ft(f.get('BH13')) for f in on_f) if v is not None]
    usable = [v for v in (ft(f.get('BH12')) for f in on_f) if v is not None]
    rf = b.get('BLR06')
    try: opr = round(float(rf) * HL93_T, 1) if rf not in (None, '') else None
    except (TypeError, ValueError): opr = None
    below = under_h or under_r or under
    # a ramp label would hide the mainline from the app (overRoad skips RAMP unless the truck is on one): ramps only when all are ramps
    rts = [r for f in under_h for r in f.get('Routes') or []]
    main = [r for r in rts if str(r.get('BRT05') or '').strip() != '7'] or rts
    below_routes = [x for x in dict.fromkeys(map(snbi_route, main)) if x]
    parts = [x for x in below_routes + (name(below) or '').split(' / ') if x]
    # 2026 lists every feature below, ramps too ('I-82 EB / I-82 WB / I-82 S-W RAMP'); the app skips an under naming RAMP unless the truck
    # is on a ramp, so ramp parts are dropped when anything else is below (the clearance stays the lowest of all of them).
    parts = [x for x in parts if not re.search(r'\bRAMP\b', x, re.I)] or parts
    under_name = ' / '.join(dict.fromkeys(parts)) or None
    if under_name: under_name = re.sub(r'\b(\d+)I\b', r'I \1', under_name)  # NY: '95I 95IX1M21017' is I-95
    return [round(lat, 5), round(lng, 5), str(b.get('BID01') or '').strip(), on, name(on_f), under_name,
            'H' if under_h else 'R' if under_r else None, min(over) if over else None, min(under_ft) if under_ft else None,
            snbi_width(b, on_f, st), opr, snbi_posting(legal_factor(b)), snbi_status(b),
            min(usable) if usable else None, str(b.get('BLR04') or '').strip().upper() or None]

def build_snbi(by_state, cells=None):
    """{ST: [SNBI bridge, ...]} -> ({ST: [bridge, ...]}, {reason: rows dropped}), the same rows build() makes from the old format."""
    out, dropped = {}, {'other territory': 0, 'no location': 0, 'outside state': 0}
    for st, records in by_state.items():
        if st not in STATES.values(): dropped['other territory'] += len(records); continue
        for b in records:
            row = snbi_row(b, st, cells)
            if isinstance(row, str): dropped[row] += 1; continue
            # Kept: a point outside its state is the NBI's own error (a border bridge, a typo); it is counted for the validation report.
            if cells and cells.get(cell_key(row[0], row[1])) not in (st, 0): dropped['outside state'] += 1
            out.setdefault(st, []).append(row)
    for b in out.values(): b.sort(key=lambda x: (x[0], x[1], x[2]))
    return out, dropped

def snbi_head(year):
    """FHWA's SNBI files for that year: {url, year, lastModified (newest), bytes (sum), format}, or None when any state's file is missing."""
    found = []
    for st in sorted(STATES.values()):
        url = SNBI.format(year=year, st=st, yy=str(year)[2:])
        try:
            with urllib.request.urlopen(urllib.request.Request(url, method='HEAD', headers=UA), timeout=30) as r:
                found.append((email.utils.parsedate_to_datetime(r.headers['Last-Modified']), r.headers['Last-Modified'], int(r.headers.get('Content-Length') or 0)))
        except Exception as e:
            # Said, not swallowed: on 2026-12-27 every shard stopped with "no FHWA NBI file found" while the same
            # HEADs answered 200 from elsewhere, and nothing showed why.
            print(f'bridges: SNBI {year} {st}: {type(e).__name__}: {e}', file=sys.stderr)
            return None
    newest = max(found)
    return {'url': SNBI.format(year=year, st='{st}', yy=str(year)[2:]), 'year': year, 'lastModified': newest[1], 'bytes': sum(f[2] for f in found), 'format': 'snbi'}

def snbi_states(source, folder=None):
    """{ST: [records]} from FHWA (source['url'] with {st}) or a folder of <ST><yy>.json[.gz] files."""
    yy = str(source['year'])[2:]; out = {}
    for st in sorted(STATES.values()):
        if folder:
            p = next((os.path.join(folder, f'{st}{yy}.json{z}') for z in ('', '.gz') if os.path.exists(os.path.join(folder, f'{st}{yy}.json{z}'))), None)
            if not p: raise SystemExit(f'no {st}{yy}.json in {folder}')
            out[st] = json.load(gzip.open(p) if p.endswith('.gz') else open(p))
        else:
            out[st] = json.loads(get(source['url'].format(st=st)))
    return out

def fhwa_head(year):
    """FHWA's HEAD for that year's file, or None (FHWA answers 503, not 404, for a year it has not published)."""
    try:
        with urllib.request.urlopen(urllib.request.Request(FHWA.format(year=year), method='HEAD', headers=UA), timeout=30) as r:
            return {'url': FHWA.format(year=year), 'year': year, 'lastModified': r.headers.get('Last-Modified'), 'bytes': int(r.headers.get('Content-Length') or 0)}
    except Exception as e:
        print(f'bridges: FHWA {year} zip: {type(e).__name__}: {e}', file=sys.stderr)
        return None

def get(url):
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=60) as r: return r.read()

def live_build():
    """The live build's build.json, or None when there is no live build yet (the pointer answers 404). Any other failure stops the run:
    without the live build there is no knowing whether FHWA's file is older or the new build short."""
    try: ptr = json.loads(get(LIVE))
    except urllib.error.HTTPError as e:
        if e.code == 404: return None
        raise SystemExit(f'live bridges pointer could not be read ({e.code}); not building')
    except Exception as e: raise SystemExit(f'live bridges pointer could not be read ({e}); not building')
    try: return json.loads(get(f"https://tiles.routeall.app/{ptr['path']}/build.json"))
    except Exception as e: raise SystemExit(f'live bridges build.json could not be read ({e}); not building')

def state_cells(work):
    """The state grid's cells { "row_col": ST | 0 } (format/stateBoundary.mjs): this run's boundaries build when there is one, else the live one;
    None when neither reads, and main() then stops."""
    try:
        m = os.path.join(work, 'boundaries', 'manifest.json')
        if os.path.exists(m):
            with open(os.path.join(work, 'boundaries', 'objects', json.load(open(m))['index']['key'].split('/')[-1]), 'rb') as f: raw = f.read()
        else:
            raw = get('https://tiles.routeall.app/' + json.loads(get('https://tiles.routeall.app/' + json.loads(get(BOUNDARIES))['manifest']))['index']['key'])
        return json.loads(gzip.decompress(raw))['cells']
    except Exception:
        return None

def short(count, live):
    """True when the new build has under FLOOR of the live build's bridges."""
    return bool(live and live.get('count')) and count < FLOOR * live['count']

def should_build(found, live):
    """Build unless FHWA's file is the one live (same URL, Last-Modified and size) or older than it (a newer year's file gone missing, a 503)."""
    if not live: return True
    if found['year'] < live.get('year', 0): return False
    return any(found.get(k) != live.get(k) for k in ('url', 'lastModified', 'bytes'))

OPEN_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'bridges-open.json')

def closed_since(records):
    """{(ST, structure): 'YYYY-MM-DD'} the date of the newest B.PS.01 of every bridge FHWA's file has closed."""
    out = {}
    for st, rows in records.items():
        for b in rows:
            if snbi_status(b) != 'K': continue
            d = max(str(p.get('BPS02') or '') for p in b['PostingStatuses'] if p.get('BPS01'))
            if len(d) == 8: out[st, str(b.get('BID01') or '').strip()] = f'{d[:4]}-{d[4:6]}-{d[6:]}'
    return out

def reopen(states, proved=None, since=None):
    """Bridges the NBI lists closed (item 41 'K') and later proof shows open: status set to open ('A'), or to the entry's own `status` ('P', open
    but posted for weight), in place. The proof is a RouteAll driver's crossing, the state's current inventory, or the DOT's own page.

    The NBI is a yearly file and a closure in it can be long over (US 380 over the Salt Fork Brazos, TX, listed closed in 2026, driven
    both ways in December). bridges-open.json names each one by state and structure number with its proof; a structure the file names
    that FHWA no longer lists closed is left as FHWA has it, and so is one closed again after its proof was `checked` (`since`: closed_since).
    Returns the structures changed."""
    if proved is None: proved = json.load(open(OPEN_FILE))
    want = {(p['state'], p['structure'].strip()): p.get('status', 'A') for p in proved
            if not since or since.get((p['state'], p['structure'].strip()), '') <= p.get('checked', '')}
    done = []
    for st, rows in states.items():
        for r in rows:
            if r[12] != 'K' or (st, r[2].strip()) not in want: continue
            r[12] = want[st, r[2].strip()]; done.append(r[2])
            # The rating of a closed bridge is the closure's (0 t, far below legal): kept, an open bridge reads "weight limit 0 lbs".
            if r[10] is not None and r[10] <= 1: r[10] = r[11] = None
    return done

def write(work, states, source):
    count = sum(len(b) for b in states.values())
    d = os.path.join(work, 'bridges'); os.makedirs(d, exist_ok=True)
    index = {}
    for st, rows in sorted(states.items()):
        body = json.dumps({'state': st, 'source': SOURCE.format(year=source['year']), 'fields': FIELDS, 'bridges': rows},
                          separators=(',', ':'), ensure_ascii=False).encode()
        gz = gzip.compress(body, 9, mtime=0)
        with open(os.path.join(d, f'{st}.json.gz'), 'wb') as f: f.write(gz)
        index[st] = {'bytes': len(gz), 'sha256': hashlib.sha256(gz).hexdigest()}
    # A short set would drop a whole state's bridges: every state the roads cover, or nothing.
    if len(index) != len(STATES): raise SystemExit(f'{len(index)} bridge files for {len(STATES)} states')
    built = datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
    with open(os.path.join(work, 'bridges.json'), 'w') as f:
        json.dump({'buildId': re.sub(r'[-:]', '', built), 'builtAt': built, 'count': count, 'states': index, 'source': source}, f, indent=1); f.write('\n')
    return index

def lines_of(path):
    if path.endswith('.zip'):
        z = zipfile.ZipFile(path); name = next(n for n in z.namelist() if n.lower().endswith('.txt'))
        return io.TextIOWrapper(z.open(name), encoding='latin-1', newline='')
    return open(path, encoding='latin-1', newline='')

NTI = 'https://www.fhwa.dot.gov/bridge/inspection/tunnel/inventory/download/{year}NTI.xlsx'  # National Tunnel Inventory (SNTI 2015)
NTI_STATUS = set('ABDEGKPR')  # L.4: the same letters as bridge item 41, which the app reads

def xlsx_rows(data):
    """The first sheet of an .xlsx as dicts keyed by header text; stdlib only (shared strings + inline numbers)."""
    import xml.etree.ElementTree as ET
    z = zipfile.ZipFile(io.BytesIO(data)); M = '{http://schemas.openxmlformats.org/spreadsheetml/2006/main}'
    ss = [''.join(t.text or '' for t in si.iter(M + 't')) for si in ET.fromstring(z.read('xl/sharedStrings.xml')).iter(M + 'si')]
    head = None
    for r in ET.fromstring(z.read('xl/worksheets/sheet1.xml')).iter(M + 'row'):
        row = {}
        for c in r.iter(M + 'c'):
            v = c.find(M + 'v')
            if v is not None: row[re.match(r'[A-Z]+', c.get('r')).group()] = ss[int(v.text)] if c.get('t') == 's' else v.text
        if head is None: head = {k: re.search(r'\(([A-Z]\.\d+)\)', ' '.join(v.split())).group(1) for k, v in row.items() if re.search(r'\([A-Z]\.\d+\)', v)}
        else: yield {head[k]: v for k, v in row.items() if k in head}

def nti_row(t):
    """One tunnel as a bridge row the app checks as a structure ON the route: its clearance is overhead (over_ft, min_ft), its
    roadway width is the width. Tunnels are not in the NBI (US 60 Queen Creek Tunnel, 13'6", Street View 2026-10)."""
    num = lambda k: (lambda v: v if v and v > 0 else None)(float(t[k]) if re.fullmatch(r'-?[\d.]+', str(t.get(k) or '').strip()) else None)
    lat = num('I.13'); lng = (lambda v: -abs(float(v)) if re.fullmatch(r'-?[\d.]+', v) and float(v) else None)(str(t.get('I.14') or '').strip())
    if lat is None or lng is None: return None  # every U.S. state is west of Greenwich: a positive longitude lost its sign
    kind, rn = ROUTE_TYPE.get(str(t.get('I.9') or '').strip()), str(t.get('I.7') or '').strip().lstrip('0')
    clear = num('G.2'); clear = clear if clear and clear < 99 else None
    status = str(t.get('L.4') or '').strip().upper()
    name, fac = str(t.get('I.2') or '').strip(), str(t.get('I.10') or '').strip()
    return [round(lat, 6), round(lng, 6), 'NTI ' + str(t.get('I.1') or '').strip().lstrip('0'), f'{kind} {rn}' if kind and rn else None,
            f'{fac} ({name})' if name and name.lower() not in fac.lower() else fac or name or None, None, None, clear, None,
            num('G.3'), None, None, status if status in NTI_STATUS else None, clear, 'NTI']

def nti_states(year, data=None):
    """{state: [rows]} from FHWA's tunnel inventory for year (fetched when data is None); {} when FHWA has none for it."""
    if data is None:
        try:
            with urllib.request.urlopen(urllib.request.Request(NTI.format(year=year), headers=UA), timeout=120) as r: data = r.read()
        except urllib.error.HTTPError as e:
            if e.code == 404: return {}
            raise
    out = {}
    for t in xlsx_rows(data):
        st = STATES.get(str(t.get('I.3') or '').strip().zfill(2)); row = st and nti_row(t)
        if row: out.setdefault(st, []).append(row)
    return out

def live_rows(st):
    """The live build's rows for st ([] when there is none). LIVE_DIR=<folder of <ST>.json.gz> reads a saved copy instead."""
    d = os.environ.get('LIVE_DIR')
    try:
        if d: return json.load(gzip.open(os.path.join(d, f'{st}.json.gz')))['bridges'] if os.path.exists(os.path.join(d, f'{st}.json.gz')) else []
        ptr = json.loads(get(LIVE))
        return json.loads(gzip.decompress(get(f"https://tiles.routeall.app/{ptr['path']}/{st}.json.gz")))['bridges']
    except Exception as e:
        print(f'bridges: live {st} not read ({e}); nothing carried forward'); return []

def validate(states, records, work, year):
    """bridges_validate's checks on an SNBI build, and the year's tunnels added, in place. Each input is optional: a check whose source
    cannot be read is skipped and said so. Writes <work>/bridges-review.json (totals, per state, signs to look at). Local runs:
    CENSUS_FILE, NTI_FILE, LIVE_DIR, OSM_DIR=<folder of <ST>.geojsonl>, BRIDGES_OSM=off."""
    import collections, tempfile, bridges_validate as V
    try: cty = V.counties(open(os.environ['CENSUS_FILE'], 'rb').read() if os.environ.get('CENSUS_FILE') else get(V.COUNTIES))
    except Exception as e: cty = None; print(f'bridges: county check skipped ({e})')
    tunnels = None
    for y in (year, year - 1):
        try: tunnels = nti_states(y, open(os.environ['NTI_FILE'], 'rb').read() if os.environ.get('NTI_FILE') else None)
        except Exception as e: print(f'bridges: tunnels {y} not read ({e})'); continue
        if tunnels: break
    if not tunnels: print('bridges: no tunnel inventory read; live tunnel rows kept')
    fips = {v: int(k) for k, v in STATES.items()}
    totals, per, review, state_rings = collections.Counter(), {}, [], {}
    shards_dir, shard = os.environ.get('BRIDGES_SHARDS_DIR'), os.environ.get('BRIDGES_SHARD')
    if shards_dir:
        # the per-state work was done by the parallel jobs (BRIDGES_SHARD): take their rows, counts and review lists; every state or none
        for fn in sorted(os.listdir(shards_dir) if os.path.isdir(shards_dir) else []):
            if not fn.startswith('shard-'): continue
            d = json.load(gzip.open(os.path.join(shards_dir, fn)))
            for st, v in d['states'].items(): states[st][:] = v['rows']; per[st] = v['stats']; totals.update(v['stats'])
            review += d['review']
        if missing := sorted(set(states) - set(per)): sys.exit(f'bridges: no checked rows for {missing}; not building')
        report = {'totals': dict(totals), 'states': per, 'signs_below_nbi': review}
        with open(os.path.join(work, 'bridges-review.json'), 'w') as f: json.dump(report, f, indent=1)
        return report
    order = sorted(states)
    if shard:
        # one of n parallel jobs ('i/n'): the states dealt by code, round the jobs. Not by row count: each job reads FHWA itself, and a
        # republish mid-run could reorder the counts and put a state in two jobs or none (none stops the build: the missing check above)
        i, n = map(int, shard.split('/'))
        order = sorted(states)[i::n]
    tmp = tempfile.mkdtemp(dir=work); failed = []
    t0 = time.time()
    for st in order:
        print(f'bridges: {st} ({len(states[st])} rows) at {(time.time() - t0) / 60:.0f} min')
        stats = collections.Counter(); rows = states[st]; live = live_rows(st)
        tun = tunnels.get(st, []) if tunnels else [r for r in live if r[14] == 'NTI']
        try: V.check_state(st, fips[st], rows, records.get(st, []), [r for r in live if r[14] not in ('NTI', 'OSM')], cty, stats, state_rings)
        except Exception as e: print(f'bridges: {st} checks skipped ({e!r})'); stats['checks: failed'] += 1
        signs = None
        if os.environ.get('BRIDGES_OSM') != 'off':
            od = os.environ.get('OSM_DIR')
            if od and os.path.exists(os.path.join(od, f'{st}.geojsonl')):
                with open(os.path.join(od, f'{st}.geojsonl')) as h: signs = V.osm_signs(h)
            elif not od:
                signs = V.fetch_signs(st, tmp)
                if signs is None: failed.append(st)
        try: added = V.merge_signs(st, rows, tun, signs, stats, review) if signs is not None else None
        except Exception as e: print(f'bridges: {st} OSM merge skipped ({e!r})'); added = None
        if added is None: added = [r for r in live if r[14] == 'OSM']; stats['osm: not checked, live rows kept'] += 1
        rows += tun + added; stats['tunnels (NTI)'] += len(tun)
        per[st] = dict(stats); totals.update(stats)
    os.rmdir(tmp)
    if shard:
        # a check job whose map download failed has not checked its states: fail it, so the publishing job (needs: every check) never runs
        if failed: sys.exit(f'bridges: shard {shard}: the OSM extract could not be had for {failed}; not handing these states on')
        out = os.path.join(work, f"shard-{shard.split('/')[0]}.json.gz")
        with gzip.open(out, 'wt') as f: json.dump({'states': {st: {'rows': states[st], 'stats': per[st]} for st in order}, 'review': review}, f)
        print(f'bridges: shard {shard} done, {len(order)} states, {time.time() - t0:.0f} s -> {out}'); sys.exit(0)
    report = {'totals': dict(totals), 'states': per, 'signs_below_nbi': review}
    with open(os.path.join(work, 'bridges-review.json'), 'w') as f: json.dump(report, f, indent=1)
    return report

# A driver's warning comes from these. More of them changed than this and a person looks before drivers get it: FHWA's yearly file, or a rule
# that went wrong. The workflow's `accept` publishes it.
WATCHED = {'on': 3, 'under_ft': 8, 'width_ft': 9, 'opr_t': 10, 'posting': 11, 'status': 12}
MOST_CHANGED = 0.02

def changed(states, live_states):
    """{field: rows of the live build whose value the new build changes}, and 'gone': rows it no longer has."""
    out = dict.fromkeys(['rows', 'gone', *WATCHED], 0)
    for st, rows in live_states.items():
        new = {r[2]: r for r in states.get(st, [])}
        for r in rows:
            out['rows'] += 1; n = new.get(r[2])
            if n is None: out['gone'] += 1; continue
            for k, i in WATCHED.items(): out[k] += n[i] != r[i]
    return out

def few_changes(diff):
    """Stops the publishing job when a field changed on more than MOST_CHANGED of the live rows."""
    over = {k: n for k, n in diff.items() if k != 'rows' and n > MOST_CHANGED * diff['rows']}
    if over: sys.exit(f"bridges: {over} of {diff['rows']} live rows changed, over {MOST_CHANGED:.0%}; look at the bridges-build artifact, then run with accept")

def main(argv):
    if len(argv) < 2: sys.exit('usage: python3 bridges.py <work> [<NBI zip or txt, or a folder of SNBI <ST><yy>.json[.gz]>]')
    work = argv[1]; os.makedirs(work, exist_ok=True)
    # Without the grid a decimal-degree row cannot be told from DMS, and what is published stays live until FHWA's next file: stop instead.
    cells = state_cells(work)
    if cells is None: sys.exit('bridges: the state grid could not be read (boundaries build or live); not building')
    live, path, folder = None, None, None
    if len(argv) > 2:
        m = re.search(r'(20\d\d)', os.path.basename(os.path.normpath(argv[2])))
        year = int(m.group(1)) if m else None
        if os.path.isdir(argv[2]):
            folder = argv[2]
            if not year: year = 2000 + int(re.search(r'[A-Z]{2}(\d\d)\.json', ' '.join(os.listdir(folder))).group(1))
            source = {'url': None, 'year': year, 'lastModified': None, 'bytes': None, 'format': 'snbi'}
        else:
            path = argv[2]; source = {'url': None, 'year': year, 'lastModified': None, 'bytes': os.path.getsize(path)}
    else:
        # The newest year FHWA has published, in either format: SNBI JSON per state (2026 on) or the old delimited zip (to 2025).
        # Until 2026-12 only the zip was looked for, so the daily check kept finding 2025 after FHWA moved to SNBI (Aug 2026).
        this = datetime.date.today().year
        source = next((h for y in range(this, this - 3, -1) for h in (snbi_head(y), fhwa_head(y)) if h), None)
        if not source: sys.exit('no FHWA NBI file found for the last three years')
        live = live_build()
        if live and source['year'] < live.get('source', {}).get('year', 0): sys.exit(f"bridges: found {source['year']}, older than live; not building")
        if os.environ.get('BRIDGES_FORCE') != '1' and not should_build(source, live and live.get('source')):
            print(f"bridges: FHWA's {source['year']} file is the one live ({source['lastModified']}); nothing to build"); return
        if source.get('format') != 'snbi':
            path = os.path.join(work, 'nbi.zip')
            req = urllib.request.Request(source['url'], headers=UA)
            with urllib.request.urlopen(req, timeout=300) as r, open(path, 'wb') as f:
                while chunk := r.read(1 << 20): f.write(chunk)
            if source['bytes'] and os.path.getsize(path) != source['bytes']: sys.exit(f"downloaded {os.path.getsize(path)} bytes, FHWA said {source['bytes']}")
    report = since = None
    if source.get('format') == 'snbi':
        records = snbi_states(source, folder)
        states, dropped = build_snbi(records, cells)
        report = validate(states, records, work, source['year'])
        since = closed_since(records)
    else:
        states, dropped = build(lines_of(path), cells)
        if len(argv) == 2: os.remove(path)
    import bridges_fix
    fixed, stale = bridges_fix.fix(states, federal=report is not None)
    print('bridges: corrected', json.dumps(fixed), f'; {len(stale)} entries of bridges-fixed.json no longer apply', file=sys.stderr)
    reopened = reopen(states, since=since)
    if reopened: print(f'bridges: {len(reopened)} listed closed, proved open (bridges-open.json)')
    n = sum(len(b) for b in states.values())
    if short(n, live): sys.exit(f"{n} bridges, under {FLOOR:.0%} of the live build's {live['count']}; not publishing")
    diff = changed(states, {st: live_rows(st) for st in (live or {}).get('states', {})})
    print('bridges: changed from live', json.dumps(diff), file=sys.stderr)
    with open(os.path.join(work, 'bridges-changed.json'), 'w') as f: json.dump(diff, f)
    index = write(work, states, source)
    if report: print('bridges: checks', json.dumps(report['totals']))
    print(f"bridges: {n} in {len(index)} states, {sum(s['bytes'] for s in index.values()) / 1e6:.1f} MB gzip; dropped {dropped}")

if __name__ == '__main__':
    main(sys.argv)
