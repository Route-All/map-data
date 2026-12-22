#!/usr/bin/env python3
"""
Mileposts: the mile markers / reference posts state DOTs publish as open data, one file per state, so the app can place a permit end printed only
as a milepost ("END ON US-85 AT MP BUTTE 53.29", "END ON MN-65 AT MP 97.28"): the road tiles carry no mileposts, and those ends were held for a
person (2 SD trips, an MN trip, 2026-11-27).
  python3 mileposts.py <work>                      every state in SOURCES, plus OSM milestones build.sh left in <work>/milestones
  python3 mileposts.py <work> --states SD,MN       only these states (a local copy for the bench)
  python3 mileposts.py <work> --hpms               also FHWA HPMS markers, on routes no DOT layer carries, where they pass their check (hpms_good)
  python3 mileposts.py <work> --compare [--states AZ,WI]  print how HPMS agrees with the markers we hold in each state; writes nothing
It writes <work>/mileposts/<ST>.json.gz (gzip, mtime 0, so an unchanged state is byte-identical) and <work>/mileposts.json, the index publish.mjs
(KIND=mileposts) uploads like the exits: mileposts/v1/<buildId>/<ST>.json.gz and the pointer mileposts/current.json. mileposts.json also carries
each DOT layer's `sources` stamp (its edit date, where the layer gives one, its row count and PARSER); the next run reuses the live rows of a layer
whose stamp is unchanged, and writes nothing at all when every state's file would be byte-identical to the live build's (a normal day). Only KY's
layer gives an edit date today (NC's does too, but NC is not published), so the reuse covers KY; every other layer is fetched each run.
Guards: a layer must return exactly the rows its service counts; a state is never published with fewer than SHRINK of the markers its live file
has (the live file is kept, and the run says so); and when the live build cannot be read (anything but a 404) nothing is written.

  mileposts: [lat, lng, route, mp, county, dir, src], one per marker:
    route   our refs: "I 29", "US 85", "US 14A", and a state's own routes as "<ST> <n>" ("SD 34", "MN 65", "OH 176"); null for an OSM milestone
            that names no road (the app matches it by where it lies on the printed road). A route variant keeps its own ref, never the mainline's:
            SD's suffixed highways as SDDOT prints them ("US 16B" business, "I 90L" loop, "I 90P" spur), NC's "US 70 Bypass", ND's "ND 200A". ID's
            business loops / spurs and ID's equation points are left out; a county road or an unknown prefix (OSM "CR 12", KY parkways) names none.
    mp      the value the permit prints: the posted marker number, with the DOT's decimal where it publishes one (SD's 53.29-style junction markers).
            SD's DUMMY markers and MnDOT's Theoretical posts are kept: they are the DOT's own reference points at measured places (an SD trip's
            "MP DEUEL 412.45" is a DUMMY marker at the MN line; a Theoretical post fills a gap in the post sequence), which permits print.
    county  the county the DOT gives the marker, upper case ("BUTTE", "CUY", "085"); null where it gives none. RESTARTS_BY_COUNTY (KY, NV) restart
            their posts in each county (KY-90 has a post 3 in counties 027 and 085, I-75 a post 1 in 008, 034 and 118), so there the county is part
            of the marker: a row with no county is left out and the file says "county_restarts": true. Everywhere else the posts run statewide
            (Ohio's SR 4 runs 0-10 in HAM, 11-37 in BUT ...) and the county is only a place name.
    dir     the carriageway or direction the DOT gives ("N", "I", "Eastbound"), else null.
    src     "dot", "osm" or "hpms" (a whole mile placed along an FHWA HPMS section by its milepoint range; county is its FIPS code).
Sources and licences: each SOURCES entry's `licence` and the terms page it was read from, written into every state file. Only public-domain and
open (attribution / disclaimer) layers; a layer whose terms could not be found is `licence: unverified` and is not published (MO, NC, ND, NV).
"""
import sys, os, json, gzip, hashlib, math, re, time, datetime, urllib.request, urllib.parse, urllib.error

LIVE = 'https://tiles.routeall.app/mileposts/current.json'
UA = {'User-Agent': 'RouteAll map-data build'}
FIELDS = ['lat', 'lng', 'route', 'mp', 'county', 'dir', 'src']
OSM_LICENCE = 'OpenStreetMap highway=milestone nodes, (c) OpenStreetMap contributors, ODbL 1.0'
ABBR = {'alabama': 'AL', 'alaska': 'AK', 'arizona': 'AZ', 'arkansas': 'AR', 'california': 'CA', 'colorado': 'CO', 'connecticut': 'CT',
  'delaware': 'DE', 'district-of-columbia': 'DC', 'florida': 'FL', 'georgia': 'GA', 'hawaii': 'HI', 'idaho': 'ID', 'illinois': 'IL',
  'indiana': 'IN', 'iowa': 'IA', 'kansas': 'KS', 'kentucky': 'KY', 'louisiana': 'LA', 'maine': 'ME', 'maryland': 'MD', 'massachusetts': 'MA',
  'michigan': 'MI', 'minnesota': 'MN', 'mississippi': 'MS', 'missouri': 'MO', 'montana': 'MT', 'nebraska': 'NE', 'nevada': 'NV',
  'new-hampshire': 'NH', 'new-jersey': 'NJ', 'new-mexico': 'NM', 'new-york': 'NY', 'north-carolina': 'NC', 'north-dakota': 'ND', 'ohio': 'OH',
  'oklahoma': 'OK', 'oregon': 'OR', 'pennsylvania': 'PA', 'rhode-island': 'RI', 'south-carolina': 'SC', 'south-dakota': 'SD',
  'tennessee': 'TN', 'texas': 'TX', 'utah': 'UT', 'vermont': 'VT', 'virginia': 'VA', 'washington': 'WA', 'west-virginia': 'WV',
  'wisconsin': 'WI', 'wyoming': 'WY'}

INTERSTATE, US_ROUTE = {'I', 'IS', 'IR', 'IH', 'INT'}, {'US', 'USH', 'U'}
STATE_ROUTE = {'SR', 'SH', 'STH', 'S'}  # with the state's own letters (and MI's M, KS's K); any other prefix (CR, KY's AU/BG/HR parkways, MA's N) names none
VARIANT = {'BYPASS': 'Bypass', 'BYP': 'Bypass', 'BUSINESS': 'Business', 'BUS': 'Business', 'ALTERNATE': 'Alternate', 'ALT': 'Alternate',
           'TRUCK': 'Truck', 'SPUR': 'Spur', 'LOOP': 'Loop', 'CONNECTOR': 'Connector'}
PARSER = 4         # in every layer stamp: bump it when a row() changes, so the next run re-reads layers whose edit date did not move
SHRINK = 0.9       # a state's new marker set must hold at least this share of its live file's, or the live file is kept
RESTARTS_BY_COUNTY = {'KY', 'NV', 'CA', 'GA'}
ARNOLD_STATES = {'AR', 'MD'}  # county mileposts from FHWA ARNOLD (arnold_rows)
UNVERIFIED = 'unverified'
# Terms that grant no reuse but forbid none, only disclaim accuracy: published on RouteAll's decision of 2026-12-18 (taken by its owner).
DISCLAIMER_ONLY = 'the publisher states no licence, only a disclaimer; published on the owner\'s decision of 2026-12-18'

NO_TERMS = 'the publisher states no terms at all, on a public open service; published on the owner\'s decision of 2026-12-21'

def ref(kind, number, st):
    """Our ref for a DOT's route: kind I / US / anything else (the state's own system), number "085", "14A", "35E". None when there is no number."""
    m = re.match(r'^0*(\d+)\s*([A-Z]?)\s*$', str(number or '').strip().upper())
    if not m or m.group(1) == '': return None
    k = str(kind or '').strip().upper()
    return f"{'I' if k in INTERSTATE else 'US' if k in US_ROUTE else st} {m.group(1)}{m.group(2)}"

def il_mile(v):
    """IDOT's sign legend as read from its imagery: "57", "mile 74", "123; .5", "west i 70 mile 19; .8". Anything else on the sign: none."""
    m = re.match(r'^(?:(?:north|south|east|west) i [\d-]+ )?(?:mile )?(\d{1,3})(?:; (\.\d))?$', str(v or '').strip().lower())
    return float(m.group(1) + (m.group(2) or '')) if m else None

def sign_mile(v):
    """A sign note that is a mile and nothing else: "66", "29.5"."""
    m = re.match(r'^\s*(\d{1,3}(?:\.\d+)?)\s*$', str(v or ''))
    return float(m.group(1)) if m else None

def ok_route(v):
    """Oklahoma DOT's route: system and three-digit number ("I044", "U412", "S375"); turnpikes ("T...") carry no signed number."""
    m = re.match(r'^([IUS])0*(\d+)([A-Z]?)$', str(v or '').strip().upper())
    return ref({'I': 'I', 'U': 'US', 'S': 'OK'}[m.group(1)], m.group(2) + m.group(3), 'OK') if m else None

def named(name, st):
    """A DOT's route name ("I-84", "US-93", "SH-55", "KY-90", "M-59", "SR443", "IS 255 N", "I190 NB", "US-70 Bypass") as our ref, or None.
    A variant word stays on the ref ("US 70 Bypass"); a prefix that is no Interstate, US or state route ("CR 12", "AU-9005") gives None."""
    m = re.match(r'^\s*([A-Z]{1,3})[- ]?0*(\d+)([A-Z]?)\b(?:[ -]+([A-Z]+)\b)?', str(name or '').upper())
    if not m or m.group(1) not in INTERSTATE | US_ROUTE | STATE_ROUTE | {st, {'MI': 'M', 'KS': 'K'}.get(st)}: return None
    r = ref(m.group(1), m.group(2) + m.group(3), st)
    return f'{r} {VARIANT[m.group(4)]}' if r and m.group(4) in VARIANT else r

def ky_parkway(v):
    """A Kentucky parkway by the route-log code permits print and the map carries ("WK-9001" Western Kentucky, "BG-9002" Blue Grass): "WK 9001"."""
    m = re.match(r'^(WK|BG|JC|EB|AU|HR|WN|LN)-(900\d)$', str(v or '').strip().upper())
    return f'{m.group(1)} {m.group(2)}' if m else None

def nv_route(v):
    """NDOT's PostedRoute: system, zero-padded number, a route letter, then the direction ("IR580N" I 580 north, "US095AN" US 95A north)."""
    m = re.match(r'^(IR|US|SR|FR)0*(\d+)([A-Z]??)([NSEW]?)$', str(v or '').strip().upper())
    return (ref(m.group(1), m.group(2) + m.group(3), 'NV'), m.group(4) or None) if m else (None, None)

def field(a, name):
    """An attribute by name, whatever its case: map services hand some layers' fields over in lower case ("route", "legend")."""
    if name in a: return a[name]
    return next((v for k, v in a.items() if k.lower() == name.lower()), None)

def nm_route(v):
    """NMDOT's RouteID: system, number, a route letter, then P / M for the direction ("I25P", "US550P", "NM14P"). Business loops (BL), frontage
    roads (FR, FL) and other systems carry NMDOT's own numbers, never the signed route's, so they are left out."""
    m = re.match(r'^(I|US|NM)0*(\d+)([A-Z]?)[PM]$', str(v or '').strip().upper())
    return ref(m.group(1), m.group(2) + m.group(3), 'NM') if m else None

# UDOT and WSDOT number every route once, Interstates and US routes included, so the number says the system.
UT_I, UT_US = {15, 70, 80, 84, 215}, {6, 40, 50, 89, 91, 163, 189, 191, 491}
WA_I, WA_US = {5, 82, 90, 182, 205, 405, 705}, {2, 12, 97, 101, 195, 395, 730}

def ut_route(v):
    """UDOT's ROUTE_ID: the four-digit route, a route letter, P / N for the direction, then M ("0015PM" I-15, "089APM" US-89A)."""
    m = re.match(r'^0*(\d+)([A-Z]?)([PN])M$', str(v or '').strip().upper())
    if not m: return None, None
    n = int(m.group(1))
    return ref('I' if n in UT_I else 'US' if n in UT_US else 'UT', m.group(1) + m.group(2), 'UT'), m.group(3)

def wa_route(a):
    """WSDOT's StateRouteNumber ("002" US-2, "005" I-5); a related route (spur, alternate, couplet: RelRouteType set) is left out."""
    if str(field(a, 'RelRouteType') or '').strip(): return None
    n = num(field(a, 'StateRouteNumber'))
    if n is None or n != int(n): return None
    n = int(n)
    return ref('I' if n in WA_I else 'US' if n in WA_US else 'WA', str(n), 'WA')

def hi_route(v):
    """HDOT's route: Hawaii's own Interstates as "H-1" ("I H1", as the map writes them), state routes by number with any letter ("83", "36A").
    Longer numbers (county and private roads in the inventory) and odd codes ("HI14P") are left out."""
    s = str(v or '').strip().upper()
    m = re.match(r'^H-?0*(\d+)$', s)
    if m: return f'I H{m.group(1)}'
    m = re.match(r'^0*(\d{1,3})([A-Z]?)$', s)
    return f'HI {m.group(1)}{m.group(2)}' if m else None

def signed_table(spec):
    """A DOT's signed routes along its own route ids, from its route event layer: key -> [(lo, hi, refs)]."""
    out = {}
    for f in [f for u in spec['layers'] for f in fetch(u, spec.get('where', '1=1'), arcgis(u), returnGeometry='false')]:
        a = f.get('attributes') or {}
        try: lo, hi = spec['span'](a); key, refs = spec['key'](a), [r for r in spec['refs'](a) if r]
        except (KeyError, ValueError, TypeError): continue
        if refs and lo is not None and hi is not None: out.setdefault(key, []).append((min(lo, hi), max(lo, hi), refs))
    return out

def signed_refs(table, key, m, slack=0.01):
    """Every signed route on this stretch at measure m (concurrent routes share the stretch's markers)."""
    got = []
    if m is None: return got
    for lo, hi, refs in table.get(key, []):
        if lo - slack <= m <= hi + slack: got += [r for r in refs if r not in got]
    return got

def legend_mile(v, tenths=False):
    """The mile on a sign's legend text: "MILE MARKER 16.0" 16.0, "MILEPOST 133.00" 133.0; WVDOT's spaced tenths ("69 0", "77 N 10 0") with tenths."""
    m = re.match(r'^\s*(\d+)\s*;\s*(\.\d)\s*$', str(v or ''))  # DelDOT's two lines, "77; .5"
    if m: return float(m.group(1) + m.group(2))
    ns = re.findall(r'\d+(?:\.\d+)?', str(v or ''))
    if not ns: return None
    if tenths and len(ns) >= 2 and re.fullmatch(r'\d', ns[-1]) and '.' not in ns[-2]: return float(f'{ns[-2]}.{ns[-1]}')
    return float(ns[-1])

def system_ref(kind, number, st, interstates, us):
    """A route by its number where the state numbers every route once (UT, WA, CA): the number says the system."""
    m = re.match(r'^0*(\d+)([A-Z]?)$', str(number or '').strip().upper())
    if not m: return None
    n = int(m.group(1))
    return ref('I' if n in interstates else 'US' if n in us else st, m.group(1) + m.group(2), st)

CA_I = {5, 8, 10, 15, 40, 80, 105, 110, 205, 210, 215, 238, 280, 380, 405, 505, 580, 605, 680, 710, 780, 805, 880, 980}
CA_US = {6, 50, 95, 97, 101, 199, 395}

def az_route(v):
    """ADOT's RouteId: system I / U / S, a qualifier letter (A alternate, B business; others are spurs and loops, left out), the three-digit number."""
    m = re.match(r'^([IUS])\s*([A-Z]?)\s*(\d{3})\d*$', str(v or '').strip().upper())
    if not m or m.group(2) not in ('', 'A', 'B'): return None
    # Alternates are signed with the letter ("US 89A"), as the map names them; business routes keep their own ref ("I 10 Business").
    r = ref({'I': 'I', 'U': 'US', 'S': 'AZ'}[m.group(1)], m.group(3) + ('A' if m.group(2) == 'A' else ''), 'AZ')
    return f"{r} {VARIANT['BUS']}" if r and m.group(2) == 'B' else r

def ga_route(v):
    """GDOT's MP_ID: system, number, then county and post ("SR_1_215_8", "I_75_104"). State routes also carry the US routes they share."""
    p = str(v or '').split('_')
    return ref({'I': 'I', 'US': 'US', 'SR': 'GA'}[p[0]], p[1], 'GA') if len(p) >= 3 and p[0] in ('I', 'US', 'SR') else None

def ks_route(v):
    """KDOT's RouteID: county, system 1 I / 2 US / 3 K, five-digit number, then a letter on alternates and business routes ("0642000560000000" US 56).
    The lettered ones are left out: their posts are another road's."""
    m = re.match(r'^\d{3}([123])(\d{5})\d{7}$', str(v or '').strip().upper())
    return ref({'1': 'I', '2': 'US', '3': 'KS'}[m.group(1)], m.group(2), 'KS') if m else None

def nh_route(v):
    """NHDOT's SRI: system I / U / S, number, a route letter, direction ("I0000089_S", "S000012A__"). Turnpike, ramp and local ids are left out."""
    m = re.match(r'^([IUS])0*(\d+)([A-Z]?)_*[NSEW]?$', str(v or '').strip().upper())
    return ref({'I': 'I', 'U': 'US', 'S': 'NH'}[m.group(1)], m.group(2) + m.group(3), 'NH') if m else None

CO_I, CO_US = {25, 70, 76, 225, 270}, {6, 24, 34, 36, 40, 50, 84, 85, 87, 138, 160, 285, 287, 350, 385, 400, 491, 550}
# CDOT's lettered stretches of a number whose miles start again at 1: business loops and spurs, not the route itself.
CO_SIDE = {'024E', '025B', '025C', '034C', '034D', '034Z', '050C', '050D', '050Z', '070B', '070Z', '078B', '085E', '085F', '085G', '085H', '121B',
           '160D', '257B', '270B', '287Z'}
NE_I, NE_US = {76, 80, 129, 180, 480, 680}, {6, 20, 26, 30, 34, 73, 75, 77, 81, 83, 136, 138, 159, 183, 275, 281, 283, 385}

# Alaska posts its miles by named highway; the route number follows the highway, and changes part way along some of them.
def ak_routes(a):
    """DOT&PF's milepost as the highway's name and its number there ("Sterling Highway", "AK 1"). The old Glenn and other local roads: name only."""
    name, mp = ' '.join(str(a.get('Route_Name_Unique') or '').split()), num(a.get('Milepost_Number'))
    name = re.sub(r'\s*\(.*', '', re.sub(r'\s+[NSEW]B\b', '', name))
    if not name or mp is None or '@' in name or '/' in name.replace('Expressway/', ''): return None
    n = {'Sterling Highway': 1, 'Seward Highway': 9 if mp < 37 else 1, 'Glenn Highway': 1, 'Tok Cutoff Highway': 1, 'Alaska Highway': 2,
         'Parks Highway': 3, 'Richardson Highway': 4 if mp < 266 else 2, 'Taylor Highway': 5, 'Steese Expressway/Highway': 2 if mp < 11 else 6,
         'Elliott Highway': 2, 'Denali Highway': 8, 'Dalton Highway': 11}.get(name)
    return [name.replace('Expressway/', '').upper().replace('HIGHWAY', 'HWY')] + ([f'AK {n}'] if n else [])

def va_route(v):
    """VDOT's HTRIS_DEF: system, five-digit number, a direction letter on Interstates ("IS00064E", "US00013", "SR00014")."""
    m = re.match(r'^(IS|US|SR)0*(\d+)([NSEW]?)$', str(v or '').strip().upper())
    return ref({'IS': 'I', 'US': 'US', 'SR': 'VA'}[m.group(1)], m.group(2), 'VA') if m else None

def num(v):
    try: f = float(str(v).strip())
    except (TypeError, ValueError): return None
    return f if math.isfinite(f) else None  # "nan" / "inf" would write invalid JSON

def text(v):
    v = ' '.join(str(v).split()) if v is not None else ''
    return v.upper() or None

def pa_row(a):
    """PennDOT's Interstate mile markers (ST_RT_NO "0080") or the Turnpike Commission's mileposts by route letter. The mainline counts I-76's
    miles, I-276's east of Valley Forge (326); markers right at that interchange name neither. The I-95 letter is left to PennDOT's own layer."""
    if 'ST_RT_NO' in a: return ref('I', a['ST_RT_NO'], 'PA'), num(a['MILE_MARKER']), None, None
    mp, k = num(a.get('MILEPOST_NO')), a.get('ROUTE_LETTER')
    if k == 'T': r = None if mp is None or 326 < mp < 327 else 'I 76' if mp <= 326 else 'I 276'
    else: r = {'A': 'I 476', 'B': 'I 376', 'G': 'PA 66', 'M': 'PA 43', 'S': 'PA 576'}.get(k)
    return r, mp, None, None

# One entry per state: the layers (ArcGIS REST, queried as JSON in WGS84), the filter, and row(attributes) -> (route, mp, county, dir) or None.
DISCLAIMER = 'open data; the publisher disclaims accuracy and asks to be credited as the source'
def ia_own_post(a):
    """True unless the row's post name belongs to another route or direction ("680E-12" on an I-29 row)."""
    name = str(a.get('REFERENCE_POST_NAME') or '')
    if '-' not in name:
        return True
    return name.split('-', 1)[0].upper() == f"{a.get('OFFICIAL_ROUTE_NUMBER')}{a.get('OFFICIAL_ROUTE_DIRECTION') or ''}".upper()


SOURCES = {
  'SD': {'layers': ['https://sdgis.sd.gov/dot/rest/services/TIM/DOT_MileageReferenceMarkers/FeatureServer/0'], 'where': "data_class='1'",
         'licence': 'South Dakota DOT Mileage Reference Markers; ' + DISCLAIMER,
         # Mainline (data_class 1, not ramps or frontage). mrm is the marker as posted and printed ("053.29"); highway "014A" is US-14A. suffix_hwy_type
         # B / L / P (business, loop, spur) is a route of its own, kept as SDDOT prints it: "016" + "B" is US 16B, never US 16.
         'row': lambda a: (ref(a['highway_category'], str(a['highway'] or '').strip() + str(a.get('suffix_hwy_type') or '').strip(), 'SD'),
                           num(a['mrm']), text(a['county']), text(a['direction']))},
  'MN': {'layers': ['https://webgis.dot.state.mn.us/65agsf1/rest/services/sdw_infra/REFERENCE_POST/FeatureServer/0'], 'where': '1=1',
         # Terms (https://www.dot.state.mn.us/tda/docs/emma-metadata/reference-post.html, sections 5 and 6): redistributed only with MnDOT's
         # disclaimer, whose Section 6 text is quoted here in full.
         'licence': 'MnDOT Highway Reference Posts; redistributed with MnDOT\'s Distribution Liability (metadata '
                    'https://www.dot.state.mn.us/tda/docs/emma-metadata/reference-post.html section 6): "USE OF THIS DOCUMENT IS SUBJECT TO '
                    'MNDOT\'S DISCLAIMERS, LEGAL NOTICES AND POLICIES FOUND at https://www.dot.state.mn.us/information/disclaimer.html"',
         # ROUTE_ID SSGGGGGGGGGGNNNNAD: 01 Interstate, 02 US, 03 trunk highway; NNNN the number, A its letter ("-" for none, "B" business: US 2B,
         # MN 371B), D increasing / decreasing. Other systems (41, 52, 53: not trunk highways) are left out, never read as "MN n".
         'row': lambda a: (ref({'01': 'I', '02': 'US', '03': 'MN'}[a['ROUTE_ID'][:2]], a['ROUTE_ID'][12:16] + a['ROUTE_ID'][16].replace('-', ''), 'MN'),
                           num(a['REFERENCE_POST']), None, a['ROUTE_ID'][17:18] or None)
                          if len(a['ROUTE_ID'] or '') >= 18 and a['ROUTE_ID'][:2] in ('01', '02', '03') else None},
  'IA': {'layers': ['https://gis.iowadot.gov/agshost/rest/services/RAMS/Reference_Posts/FeatureServer/0'], 'where': 'EFFECTIVE_END_DATE IS NULL',
         'licence': 'Iowa DOT Reference Posts; CC BY 4.0',
         # REFERENCE_POST_NAME is "<route><dir>-<post>" ("29S-0"). A few virtual rows name another route's post ("680E-12" on I-29): that is the
         # other route's marker, not this one's, and is left out.
         'row': lambda a: (ref(a['OFFICIAL_ROUTE_PREFIX'], a['OFFICIAL_ROUTE_NUMBER'], 'IA') if a['OFFICIAL_ROUTE_PREFIX'] else None,
                           num(a['REFERENCE_POST_VALUE']), None, text(a['OFFICIAL_ROUTE_DIRECTION']))
                          if ia_own_post(a) else None},
  'ID': {'layers': ['https://gisp.itd.idaho.gov/server/rest/services/GDWarehouse/Assets/FeatureServer/3'], 'where': '1=1',
         'licence': 'Idaho Transportation Department Mile Post Signs; ' + DISCLAIMER,
         # Mainline signs only (RouteType 'Main Route'; a Spur row can have LoopSpur 'None', US-93 RID 02540AUS093): a LoopSpur row ("Blackfoot": the I-15 business loop) carries the parent's RouteName, and an "Equation" row is where the
         # mileage jumps, no sign ("Mile Marker/Equation" is a sign there, kept).
         'row': lambda a: (named(a['RouteName'], 'ID'), num(a['MilePostSigns']), None, text(a['TravelDirection']))
                          if a.get('MilePostType') != 'Equation' and a.get('RouteType') == 'Main Route' else None},
  # Interstates, US routes, state routes (layers 0-2); POST_NAME "U_41_204" is US-41 post 204.
  'IN': {'layers': [f'https://gis.indot.in.gov/ro/rest/services/DOT/ReferencePosts/FeatureServer/{i}' for i in (0, 1, 2)], 'where': '1=1',
         'licence': 'INDOT Reference Posts; ' + DISCLAIMER,
         'row': lambda a: (lambda p: (ref(p[0], p[1], 'IN'), num(p[2]), None, None) if len(p) == 3 else None)(str(a['POST_NAME'] or '').split('_'))},
  # Kentucky's milepoints restart in each county: the county number is part of the marker.
  'KY': {'layers': ['https://services2.arcgis.com/CcI36Pduqd0OR4W9/arcgis/rest/services/State_Road_Milepoints/FeatureServer/1'], 'where': '1=1',
         'licence': 'Kentucky Transportation Cabinet State Road Milepoints; CC0 1.0',
         'row': lambda a: (named(a['RTNAME'], 'KY') or ky_parkway(a['RTNAME']), num(a['MILEPOINT']), f"{int(a['CO_NUMBER']):03d}" if a['CO_NUMBER'] is not None else None, None)},
  'MA': {'layers': ['https://gis.massdot.state.ma.us/arcgis/rest/services/Assets/Mileposts/FeatureServer/0'], 'where': 'Signed=1',
         'licence': 'MassDOT Mileposts; public domain, "can be used by anyone for any purpose" '
                    '(https://www.arcgis.com/home/item.html?id=003018d6231541809fbb482a9041207f)',
         'row': lambda a: (named(a['Route_ID'], 'MA'), num(a['Mile_Point']), None, text((a['Route_ID'] or '').split(' ')[-1]))},
  'MI': {'layers': ['https://gisagomdot.state.mi.us/arcgis/rest/services/MDOT/MdotMileMarker/FeatureServer/0'], 'where': '1=1',
         'licence': 'MDOT Mile Markers; public record, no restrictions on use, reproduction or distribution (State of Michigan terms, '
                    'https://www.arcgis.com/home/item.html?id=8b0bd0ebaaa84166b6715011a1bf90ac)',
         'row': lambda a: (named(a['Route'], 'MI'), num(a['MileNumber']), None, text(a['Direction']))},
  'MO': {'layers': ['https://mapping.modot.mo.gov/arcgis/rest/services/BaseMap/EmergRefMkr/MapServer/6'], 'where': '1=1',
         # Terms not found: the service and MoDOT's site state none; MSDIS's copy (item f7129763b6094f769b6d75f4402eba00) has only a no-warranty note.
         'licence': 'MoDOT Highway Emergency Reference Markers; ' + DISCLAIMER_ONLY,
         'row': lambda a: (ref(a['DESIGNATION'], a['TRAVELWAY_NAME'], 'MO'), num(a['SIGN_NUM_LOG']), text(a['COUNTY_NAME']), text(a['DIRECTION']))},
  'NC': {'layers': ['https://services.arcgis.com/NuWFvHYDMVmmxMeM/arcgis/rest/services/NCDOT_Mile_Markers_Published_View/FeatureServer/0'], 'where': '1=1',
         # The item (a5b6be0eabbe46a1acd7b7a4af004cf4) has only a liability disclaimer; NCDOT's site terms
         # (https://www.ncdot.gov/about-us/how-we-operate/policy-process/Pages/terms-use.aspx) allow unaltered, non-commercial copies only.
         'licence': 'NCDOT Mile Markers; ' + DISCLAIMER_ONLY + ' (NCDOT\'s 2006 Interstate milemarker metadata added "may not be resold")',
         'row': lambda a: (named(a['RouteName'], 'NC'), num(a['SignMP']), text(a['County']), text(a['RouteDirection']))},
  'ND': {'layers': ['https://gis.dot.nd.gov/arcgis/rest/services/external/Transportation_Reference_Points/FeatureServer/0'], 'where': '1=1',
         # Only "general reference", as-is (item 3595ab4f9f534a30be21281ea5b8ef89, https://www.dot.nd.gov/policies-and-disclaimer): no grant of reuse.
         'licence': 'NDDOT Transportation Reference Points; ' + DISCLAIMER_ONLY,
         # RTE_SUFFIX is a route of its own (ND 200A, US 10B): kept on the number.
         'row': lambda a: (ref({'I': 'I', 'U': 'US'}.get(a['RTE_SIN'], 'ND'), f"{a['HWY']}{str(a.get('RTE_SUFFIX') or '').strip()}", 'ND'),
                           num(a['REF_PT_NUM']), None, text(a['DIRECTION']))},
  # Nevada posts county-cumulative mileage ("CoCum"): it restarts in each county, given as its two-letter code ("WA" Washoe).
  'NV': {'layers': ['https://gis.dot.nv.gov/arcgis/rest/services/Authoritative/MileMarker_CoCum/FeatureServer/0'], 'where': '1=1',
         # Only a disclaimer that reproduction "is subject to this disclaimer" (item c28d01851a634e278b06e3bf87f6b31e), no grant of reuse.
         'licence': 'NDOT Mile Markers (county cumulative); ' + DISCLAIMER_ONLY,
         'row': lambda a: (lambda r, d: (r, num(a['PostedMileage']), text(a['PostedCounty']), d))(*nv_route(a['PostedRoute']))},
  'OH': {'layers': ['https://tims.dot.state.oh.us/ags/rest/services/Roadway_Information/State_Milepost/MapServer/0'], 'where': '1=1',
         'licence': 'ODOT TIMS State Mileposts; public information',
         'row': lambda a: (ref(a['ROUTE_CODE'], a['RTE_NUMBER'], 'OH'), num(a['MILEPOST']), text(a['COUNTY']), None)},
  # Hawaii's 2023 sign inventory: legend is the number on the sign (mp is HDOT's route mile, which can differ).
  'HI': {'layers': ['https://geodata.hawaii.gov/arcgis/rest/services/Transportation/MapServer/14'], 'where': '1=1',
         'licence': 'Hawaii DOT Mile Markers (2023 inventory survey), from the Hawaii Statewide GIS Program; public domain '
                    '(https://planning.hawaii.gov/?p=2137), provided as is (https://hidot.hawaii.gov/highways/gis-data-disclaimer/)',
         'row': lambda a: (hi_route(field(a, 'route')), num(field(a, 'legend')), None, text(field(a, 'direction')))},
  # NMDOT's green mile marker signs, from LiDAR collected in 2013; Milepost is the number on the sign.
  'NM': {'layers': ['https://services.arcgis.com/hOpd7wfnKm16p9D9/ArcGIS/rest/services/Mileposts/FeatureServer/0'], 'where': '1=1',
         'licence': 'NMDOT Mileposts; open data, "USE LIMITATIONS: None", with NMDOT\'s no-warranty notice '
                    '(https://www.arcgis.com/home/item.html?id=ab88715f40614f7b868302ba837cd089)',
         'row': lambda a: (nm_route(field(a, 'RouteID')), num(field(a, 'Milepost')), None, None)},
  # UDOT's milepost signs as found in 2021 imagery (MUTCD D10); LEGEND_NUM is the number on the sign.
  'UT': {'layers': ['https://services.arcgis.com/pA2nEVnB6tquxgOW/arcgis/rest/services/Physical_Location_of_Reference_Post_Open_Data_RP/FeatureServer/3'],
         'where': '1=1',
         'licence': 'UDOT Reference Post signs (UGRC open data, https://www.arcgis.com/home/item.html?id=b831e7c7e94045969ae22d2c307c56c5); '
                    'the publisher disclaims accuracy and asks that it be field verified',
         'row': lambda a: (lambda r, d: (r, num(field(a, 'LEGEND_NUM')), None, d))(*ut_route(field(a, 'ROUTE_ID')))},
  # WSDOT's state route mileposts (SRMP, the numbers on its signs) at every whole mile of each mainline, from its linear reference system.
  'WA': {'layers': ['https://data.wsdot.wa.gov/arcgis/rest/services/Shared/MilepostValues/FeatureServer/2'], 'where': '1=1',
         'licence': 'WSDOT Milepost Values (1 mile); open data, no access or use constraints beyond WSDOT\'s liability notice '
                    '(https://data.wsdot.wa.gov/geospatial/DOT_TDO/Mileposts/MilepostOneMile.htm)',
         'row': lambda a: (wa_route(a), num(field(a, 'SRMP')), None, text(field(a, 'Direction')))},
  'AZ': {'layers': ['https://services6.arcgis.com/clPWQMwZfdWn4MQZ/arcgis/rest/services/Mileposts/FeatureServer/0'], 'where': '1=1',
         # ADOT's own server (gis.azdot.gov milepost_view) refuses this build; this is its hosted copy of the same posts.
         'licence': 'ADOT MPD GIS Mileposts; ' + DISCLAIMER_ONLY,
         'row': lambda a: (az_route(field(a, 'SHSRoute')), num(field(a, 'MPNumber')), None, None)},
  # Caltrans postmiles restart in each county ("LA", "SB", "MEN"); prefixes R and M are realignments of the route's own postmiles and kept,
  # the others (C commercial lanes, D / G duplicates, L overlaps, S spurs, T temporary) are another numbering and left out.
  'CA': {'layers': ['https://gisdata.dot.ca.gov/arcgis/rest/services/CHhighway/Postmiles_1_mile/FeatureServer/0'], 'where': '1=1',
         'licence': 'Caltrans State Highway Network Postmiles; open data, CC BY (data.gov record https://catalog.data.gov/dataset/shn-postmiles-tenth-972a0), '
                    'with Caltrans\'s as-is notice',
         'row': lambda a: (system_ref('CA', field(a, 'Route'), 'CA', CA_I, CA_US), num(field(a, 'PM')), text(field(a, 'County')), None)
                          if str(field(a, 'PMPrefix') or '').strip().upper() in ('', 'R', 'M') and str(field(a, 'RteSuffix') or '').strip().upper() in ('', 'U') else None},
  # DelDOT's sign inventory: milepost signs only (MUTCD D10).
  'DE': {'layers': ['https://enterprise.firstmap.delaware.gov/arcgis/rest/services/Transportation/DE_Assets/FeatureServer/6'], 'where': "MUTCD LIKE 'D10%'",
         'licence': 'DelDOT Milemarkers (FirstMap); ' + DISCLAIMER_ONLY,
         'row': lambda a: (named(field(a, 'ROUTE'), 'DE'), legend_mile(field(a, 'LEGEND_TEXT')), None, text(field(a, 'SIGN_FACING')))},
  # GDOT reference posts: state routes restart in each county, Interstates run statewide (each row carries its county either way).
  'GA': {'layers': ['https://rnhp.dot.ga.gov/hosting/rest/services/FCRS/MapServer/7'], 'where': 'LRS_RETIRE_DATE IS NULL',
         'licence': 'GDOT MilePost Markers; ' + DISCLAIMER_ONLY,
         'row': lambda a: (ga_route(field(a, 'MP_ID')), num(field(a, 'REFPOSTNUM')), text(re.sub(r'^\d+\s*-\s*', '', str(field(a, 'COUNTY') or ''))), None)},
  # IDOT's LiDAR sign faces (2021-22, MUTCD D10): ROUTE_NUMB "041_10057_000000" is county 041, system 1 (Interstate) route 0057. Other systems'
  # numbers are IDOT's own, so only Interstates are read.
  'IL': {'layers': ['https://services2.arcgis.com/aIrBD8yn1TDTEXoz/arcgis/rest/services/IL_MilePost/FeatureServer/0'], 'where': "ROUTE_NUMB LIKE '____1%'",
         'licence': 'IDOT MILEPOST (LiDAR sign faces); ' + DISCLAIMER_ONLY,
         'row': lambda a: (lambda p: (ref('I', p[1][1:], 'IL'), il_mile(field(a, 'SIGN_LEGEN')), None, text(field(a, 'DIRECTION')))
                           if len(p) >= 2 and len(p[1]) == 5 and p[1][0] == '1' else None)(str(field(a, 'ROUTE_NUMB') or '').split('_'))},
  'KS': {'layers': ['https://kanplan.ksdot.gov/arcgis_web_adaptor/rest/services/Layers/KDOT_reference_post_markers/FeatureServer/0'],
         'where': "ReferenceMarkerType='M'",
         'licence': 'KDOT Reference Post Markers; ' + DISCLAIMER_ONLY,
         'row': lambda a: (ks_route(field(a, 'RouteID')), num(field(a, 'ReferencePost')), None,
                           {'1': 'N', '3': 'E', '5': 'S', '7': 'W'}.get(str(field(a, 'ReferenceDirection') or '').strip()))},
  'MD': {'layers': ['https://mdgeodata.md.gov/imap/rest/services/Transportation/MD_RoadwayMileMarkers/FeatureServer/0'], 'where': "ID_PREFIX IN ('IS','US','MD')",
         'licence': 'MDOT SHA Roadway Mile Markers (Maryland iMAP); ' + DISCLAIMER_ONLY,
         'row': lambda a: (ref(field(a, 'ID_PREFIX'), f"{int(num(field(a, 'ID_RTE_NO')))}{str(field(a, 'MP_SUFFIX') or '').strip()}", 'MD'),
                           legend_mile(field(a, 'MP_INT_RTE_NAME')), text(field(a, 'COUNTY_NAME')), None)},
  # MaineDOT's sign locations: Interstates (the Turnpike included), US 201 and ME 9; ROUTE "0095X" is the number.
  'ME': {'layers': ['https://services1.arcgis.com/RbMX0mRVOFNTdLzd/ArcGIS/rest/services/Mileposts/FeatureServer/0'], 'where': '1=1',
         'licence': 'MaineDOT Mile Marker Signs; ' + DISCLAIMER_ONLY,
         'row': lambda a: (ref('I' if 'INTERSTATE' in str(field(a, 'RT_SYSTEM') or '').upper() else 'US' if 'US' in str(field(a, 'RT_SYSTEM') or '').upper() else 'ME',
                               (re.match(r'^0*(\d+)', str(field(a, 'ROUTE') or '')) or [None, None])[1], 'ME'),
                           num(field(a, 'MILEPOST')), text(field(a, 'COUNTY_NAME')), text(field(a, 'BOUND')))},
  # MDT reference markers sit on its corridors (ROUTE_ID "C000001A"); the signed routes come from MDT's own event layer by corridor and
  # measure, every one on a concurrent stretch. Business routes ("BR I-15") are left out.
  'MT': {'layers': ['https://gis.mtmdt.us/server/rest/services/MDTGIS/Reference_Marker/MapServer/0'], 'where': '1=1',
         'licence': 'Montana DOT Reference Markers; ' + DISCLAIMER_ONLY,
         'signed': {'layers': ['https://gis.mtmdt.us/server/rest/services/MDTGIS/Signed_Route_for_Markers/MapServer/0'],
                    'key': lambda a: a['ROUTE_ID'], 'span': lambda a: (num(a['FROM_MEASURE']), num(a['TO_MEASURE'])),
                    'refs': lambda a: [named(a['SIGNED_ROUTE_CODE'], 'MT')]},
         'at': lambda a: (field(a, 'ROUTE_ID'), num(field(a, 'MEASURE'))),
         'row': lambda a: (None, num(field(a, 'REFERENCE_MARKER')), None, None)},
  'NH': {'layers': ['https://maps.dot.nh.gov/arcgis_server/rest/services/Highways/NHDOT_HIGHWAYS_Routes/MapServer/1'], 'where': '1=1',
         'licence': 'NHDOT Mile Markers; ' + DISCLAIMER_ONLY,
         'row': lambda a: (nh_route(field(a, 'SRI')), num(field(a, 'MARKER_NUM')), text(field(a, 'COUNTY')), None)},
  # ODOT posts mileposts by its own highway (HWYNUMB "002" Columbia River), not by route: every route signed on that stretch shares them.
  'OR': {'layers': ['https://gis.odot.state.or.us/arcgis1006/rest/services/transgis/catalog/MapServer/161'], 'where': '1=1',
         'licence': 'ODOT Highway Mile Posts; open data, no use or access constraints, with ODOT\'s distribution liability notice '
                    '(https://www.arcgis.com/home/item.html?id=50385793f3e94578804adb35b8c162a8)',
         'signed': {'layers': ['https://gis.odot.state.or.us/arcgis1006/rest/services/transgis/catalog/MapServer/166'],
                    'key': lambda a: (a['HWYNUMB'], a['ST_HWY_SFX'], a['RDWY_ID'], a['MLGE_TYP']), 'span': lambda a: (num(a['BEGMP']), num(a['ENDMP'])),
                    'refs': lambda a: [named(r, 'OR') for r in str(a['ALL_RTE'] or '').split()]},
         'at': lambda a: ((field(a, 'HWYNUMB'), field(a, 'ST_HWY_SFX'), field(a, 'RDWY_ID'), field(a, 'MLGE_TYP')), num(field(a, 'MP'))),
         'row': lambda a: (None, legend_mile(field(a, 'MP_DESC')), None, None)},
  # Mileposts on DOT&PF's named highways, as posted; "Status 1" rows only would drop posts it lists as missing today, so all are kept.
  'AK': {'layers': ['https://services.arcgis.com/r4A0V7UzH9fcLVvv/arcgis/rest/services/Mileposts_AKDOT/FeatureServer/0'], 'where': '1=1',
         'licence': 'State of Alaska, Department of Transportation & Public Facilities, Mileposts AKDOT (changed here: read as route, value and place); open data, '
                    'redistribution and commercial use permitted with credit (https://www.arcgis.com/home/item.html?id=ffa29b2c5b3147a4bc6dcdcfabd9eabc)',
         'row': lambda a: (ak_routes(a), num(a['Milepost_Number']), None, None)},
  # CDOT's reference points: whole miles of each highway ("025A" I-25) by the measure its signs follow; the signs themselves can stand a little off.
  'CO': {'layers': ['https://dtdapps.codot.gov/server/rest/services/Webapps/open_data_sde/FeatureServer/19'], 'where': '1=1', 'exits': True,
         'licence': 'Colorado DOT Milepoints, CC BY-SA 4.0 (https://www.arcgis.com/home/item.html?id=b399253b14f446fab6cdde8226795296; changed here: read as route, '
                    'value and place); the "dot" markers in this file are shared under the same licence, https://creativecommons.org/licenses/by-sa/4.0/',
         'row': lambda a: (None if a['ROUTE'] in CO_SIDE else system_ref('CO', a['ROUTE'][:3], 'CO', CO_I, CO_US), num(a['REFPT']), None, None)},
  # FDOT's mile marker signs sit on its roadway ids; the signed route comes from its Interstate, US and state road layers, in that order.
  'FL': {'layers': ['https://services1.arcgis.com/O1JpcwDW8sjYuddV/arcgis/rest/services/Mile_Markers_TDA/FeatureServer/0'], 'where': '1=1',
         'licence': 'FDOT Mile Markers (Transportation Data and Analytics Office); ' + DISCLAIMER_ONLY,
         'signed': {'layers': [f'https://services1.arcgis.com/O1JpcwDW8sjYuddV/arcgis/rest/services/{n}/FeatureServer/0'
                               for n in ('Interstates_TDA', 'US_Routes_TDA', 'State_Roads_TDA', 'Toll_Roads_TDA')],
                    'key': lambda a: a['ROADWAY'], 'span': lambda a: (num(a['BEGIN_POST']), num(a['END_POST'])), 'refs': lambda a: [named(' '.join(str(a['ROUTE'] or '').split()), 'FL')]},
         'top': True, 'at': lambda a: (a['ROADWAY'], num(a['BEGIN_POST'])),
         'row': lambda a: (None, num(a['MILEPOINT']), text(a['COUNTY']), None)},
  # Nebraska's reference posts, one per mile ("080" I-80); links, spurs, recreation roads and one-way twins ("L55X", "S12A", "006R") are left out.
  'NE': {'layers': ['https://gis.ne.gov/Enterprise/rest/services/Highway_Mile_Markers/FeatureServer/0'], 'where': '1=1',
         'licence': 'Nebraska Highway Mile Markers (reference posts; State of Nebraska, OCIO GIS); ' + DISCLAIMER_ONLY,
         'row': lambda a: (system_ref('NE', a['RouteID'], 'NE', NE_I, NE_US) if not str(a['RouteID']).endswith('R') else None, num(a['RefPost']), None, None)},
  # NJDOT's mileposts by its standard route id ("00000287__" I-287; another suffix is the other roadway, an express lane or a spur), at the tenths
  # its logs carry. I-95 is left out: most of it is the Turnpike, whose posts count the Turnpike's own miles.
  'NJ': {'layers': ['https://services.arcgis.com/HggmsDF7UJsNN1FK/arcgis/rest/services/New_Jersey_Standard_Route_Id_And_Milepost/FeatureServer/0'],
         'where': "ROUTE_SUBT IN (1,2,3) AND SRI LIKE '________!_!_' ESCAPE '!' AND SRI <> '00000095__'", 'exits': True,
         'licence': 'NJDOT New Jersey Standard Route Id and Milepost; ' + DISCLAIMER_ONLY,
         'row': lambda a: (ref({1: 'I', 2: 'US', 3: 'NJ'}[int(a['ROUTE_SUBT'])], str(a['SRI'])[:8], 'NJ'), num(a['MP']), None, None)},
  # WisDOT's mile marker signs ("IH 39", "USH 51", "STH 29"): freeways and expressways.
  'WI': {'layers': ['https://dotmaps.wi.gov/arcgis/rest/services/agohub/MILE_MARKERS/MapServer/0'], 'where': '1=1',
         'licence': 'WisDOT Mile Markers; ' + DISCLAIMER_ONLY + ' (which adds "not intended to be used for navigation")',
         'row': lambda a: (named(a['SIGN_RTE'], 'WI'), num(a['MILE_MRKR_DSPL']), text(a['SIGN_CNTY']), text(a['SIGN_TRVL_DRCTN']))},
  # WYDOT's own mileposts (its linear reference system, whole miles) under every name a stretch is signed with, as Teton County's copy serves them:
  # WYDOT's download page (gis.wyoroad.info/data) refuses this build. Where US routes run along an Interstate they carry its posts.
  'WY': {'layers': ['https://services9.arcgis.com/6ukHJ1QHS9lvQoRO/arcgis/rest/services/WYDOT_Roadway_Names_Mileposts_SHP_view/FeatureServer/0'],
         'where': "MILEPOST = FLOOR(MILEPOST) AND LRS_ROUTE LIKE 'ML%' AND (FULL_NAME LIKE 'I %' OR FULL_NAME LIKE 'US %' OR FULL_NAME LIKE 'WY %')", 'exits': True,
         'licence': 'WYDOT mileposts (Enterprise Linear Referencing System), from Teton County Emergency Management\'s copy; ' + DISCLAIMER_ONLY,
         'row': lambda a: (named(a['FULL_NAME'], 'WY'), num(a['MILEPOST']), None, None)},
  # LaDOTD's mile points: its measure at whole miles, "not meant to be an accurate representation of mile marker sign locations". So only routes
  # whose measure agrees with their exit numbers are kept ('checked'); on I-10 and I-49 it runs a mile and more off the posts.
  'LA': {'layers': ['https://maps.dotd.la.gov/road/rest/services/MilePoints/FeatureServer/0'], 'where': '1=1', 'checked': True,
         'licence': 'Louisiana DOTD Mile Points; ' + DISCLAIMER_ONLY,
         'row': lambda a: (lambda m: (ref(m.group(1), m.group(2), 'LA'), round(num(a['POINT_M']), 2), None, None) if m else None)(
                           re.match(r'^999_(I|US|LA)[- ](\d+)_1_1_010$', str(a['RouteID'] or '')))},
  # Oklahoma DOT's 2021 sign inventory (MUTCD D10): ASSETCOMMENT is the number on the sign. BEG_MI is the control section's own mile, never the
  # posted one; it only finds the section, and ODOT's section table names the route signed there ("I044", "U412", "S375").
  'OK': {'layers': ['https://services6.arcgis.com/RBtoEUQ2lmN0K3GY/arcgis/rest/services/Signs__2021_Mile_Marker_View/FeatureServer/0'],
         'where': 'ASSETCOMMENT IS NOT NULL', 'inventory': True,
         'licence': 'Oklahoma DOT Mile Marker Signs (2021 inventory); ' + NO_TERMS,
         'signed': {'layers': ['https://services6.arcgis.com/RBtoEUQ2lmN0K3GY/arcgis/rest/services/OKRoads_LRS/FeatureServer/0'],
                    'key': lambda a: a['ROUTEID'], 'span': lambda a: (0, num(a['MLENGTH']) + 0.5), 'refs': lambda a: [ok_route(a['ODOTROUTE'])]},
         'at': lambda a: (a['ROUTEID'], num(a['BEG_MI'])),
         'row': lambda a: (None, sign_mile(a['ASSETCOMMENT']), None, None)},
  # TxDOT's reference markers on main lanes. On Interstates the number is the mile from the state line; on US and state highways it is the
  # reference marker sign's own number, which runs on a statewide grid and does not start at 0. Markers with a letter suffix are left out.
  # No exit check: Texas exit ramps leave for the frontage road up to 2 miles before the cross street its number counts to.
  'TX': {'layers': ['https://services.arcgis.com/KTcxiTD9dsQw4r7Z/arcgis/rest/services/TxDOT_Reference_Markers/FeatureServer/0'],
         'where': "RTE_PRFX IN ('IH','US','SH') AND RDBD_TYPE='KG' AND MRKR_SFX IS NULL",
         'licence': 'TxDOT Reference Markers (https://www.arcgis.com/home/item.html?id=fe58a88d6196446981017fe161f4b1fd), whose terms read: "GIS content '
                    'and data provided is the property of TxDOT and may not be used for commercial purposes or resold. Distribution of this content to '
                    'third parties without TxDOT\'s written consent is strictly prohibited." Published on the owner\'s decision of 2026-12-22, without that consent',
         'row': lambda a: (ref(a['RTE_PRFX'], f"{a['RTE_NBR']}{a['RTE_SFX'] or ''}", 'TX'), num(a['MRKR_NBR']), None, None)},
  'PA': {'layers': ['https://gis.penndot.pa.gov/gis/rest/services/opendata/interstatemilemarkers/MapServer/0',
                    'https://services.arcgis.com/FohZlMMG15EeWv3q/arcgis/rest/services/PTC_Mileposts/FeatureServer/0'],
         'where': '1=1', 'exits': True,
         'licence': 'PennDOT Interstate Mile Markers (PennShare, https://www.arcgis.com/home/item.html?id=9b89b370fe324ae2836dbc8b275b69a3: "provided for '
                    'informational and planning purposes only"); Pennsylvania Turnpike Commission Mileposts (https://www.arcgis.com/home/item.html?id='
                    'f7a61b8482104ec9ba2f23e3be8a6214), whose terms read: "The USER shall indemnify, save harmless, and, if requested, defend those parties '
                    'involved with the development and distribution of this data ... from and against any suits, claims, or actions for injury, death, or '
                    'property damage arising out of the use of or any defect in the FILES"; provided as is. Published on the owner\'s decision of 2026-12-22',
         'row': pa_row},
  # SCDOT's Interstate mile marker signs, as the state's Emergency Management Division serves them ("AIKEN I-20").
  'SC': {'layers': ['https://services1.arcgis.com/TXIoeSnCA2m7KVZj/arcgis/rest/services/SCDOT_Mile_Markers/FeatureServer/0'], 'where': '1=1', 'inventory': True,
         'licence': 'SCDOT Interstate Mile Markers, from the SC Emergency Management Division; ' + NO_TERMS,
         'row': lambda a: (lambda m: (ref('I', m.group(1), 'SC'), num(a['MilePoint']), text(a['Route'][:m.start()]), text(a['Road_Direc'])) if m else None)(
                           re.search(r'\bI-0*(\d+)$', str(a['Route'] or '').strip()))},
  # VTrans one-mile points. Vermont's US and state routes are measured town by town, so only the Interstates, which run statewide, are read.
  'VT': {'layers': ['https://maps.vtrans.vermont.gov/arcgis/rest/services/Master/General/FeatureServer/42'], 'where': "TWN_LR LIKE 'I%'",
         'licence': 'VTrans Mile Points, 1-mile, for reference use only (https://www.arcgis.com/home/item.html?id=442070a4cb8b44979ff4f213b839bc09); ' + DISCLAIMER_ONLY,
         'row': lambda a: (lambda m: (ref('I', m.group(1), 'VT'), num(a['TWN_MM']), None, None) if m else None)(re.match(r'^I0*(\d+)-', str(a['TWN_LR'] or '')))},
  # TDOT's Interstate mile posts ("I-40"). "SR840" is signed I-840 today; permits may still print the state number, so its posts carry both.
  'TN': {'layers': ['https://tnmap.tn.gov/ArcGIS/rest/services/TRANSPORTATION/TDOT_INTERSTATE_MILE_POSTS/MapServer/0'], 'where': '1=1',
         'licence': 'TDOT Interstate Mile Posts (TN GIS); ' + DISCLAIMER_ONLY,
         'row': lambda a: (lambda r: (['I 840', r] if r == 'TN 840' else r, num(field(a, 'MILEPOST')), None, None))(named(field(a, 'NBR_RTE'), 'TN'))},
  # VDOT's statewide sign inventory (late 2000s): Interstates and some primaries. Its notice says the files serve the Commonwealth's business
  # and VDOT divisions set allowable uses, without forbidding others.
  'VA': {'layers': ['https://services.arcgis.com/p5v98VHDX9Atv3l7/ArcGIS/rest/services/Mile_Marker_Signs/FeatureServer/0'], 'where': '1=1',
         'licence': 'VDOT Mile Marker Signs; ' + DISCLAIMER_ONLY,
         'row': lambda a: (va_route(field(a, 'HTRIS_DEF')), num(field(a, 'NUM_SG_VAL')), None, text(field(a, 'DIR')))},
  # WVDOT's Interstate and corridor signs (MUTCD D10; the Turnpike's are TOLL). Corridor letters (SYS "CO") are not signed numbers: left out.
  'WV': {'layers': ['https://services2.arcgis.com/xLpB90lOmCXYDAWo/arcgis/rest/services/WVDOT_Mile_Markers/FeatureServer/0'],
         'where': "MUTCDCODE LIKE 'D10%' AND SYS IN ('IS','US','WV') AND SUPP_CODE IN ('00NA','TOLL')",
         'licence': 'WVDOT Mile Markers; ' + DISCLAIMER_ONLY + ' (WVDOT asks to be the one that distributes its GIS data)',
         'row': lambda a: (ref({'IS': 'I', 'US': 'US'}.get(field(a, 'SYS'), 'WV'), field(a, 'ROUTE'), 'WV'),
                           legend_mile(field(a, 'TEXT_'), tenths='XX.X' in str(field(a, 'MUTCDNAME') or '')), text(field(a, 'CO_DESC')), text(field(a, 'DIRECTION')))},
}
# County mileposts from FHWA's ARNOLD road networks (public domain; geo.dot.gov Hosted/ARNOLD_<ST>_2019): each route's own measure (M) on its
# line, so a permit end printed as a county milepost on a road with no DOT marker layer ("WHISKEY BOTTOM RD MP HOWARD 1.93", "AR-255 AT MP
# SEBASTIAN 5.35") can be placed. One marker at each whole mile and at both ends of every section. MD 572720b9 / 36e6e86f and AR fba3d9f1 were
# held "end at a county milepost not placed" (2026-12-12).
#   AR: route ids "<county>x<number>x<section>x<dir>"; the county is ArDOT's alphabetical number (St. Francis after Sharp: Pulaski 60, Sebastian 65,
#       St. Francis 68, checked against places). Only numbered state highways ("AR 255"); I and US numbers are left out (ARNOLD does not say which
#       system a number is). Log miles restart by county AND by section, so one county can hold two places for one value: the app picks by place.
#   MD: county (CO) and municipal (MU) routes, inventory direction ("--1"), named from MDOT SHA's centerline by the same route id (ROAD_NAME,
#       COUNTY_NAME). State routes keep MD's own marker sources.
ARNOLD = 'https://geo.dot.gov/server/rest/services/Hosted/ARNOLD_{}_2019/FeatureServer/0'
ARNOLD_LICENCE = 'FHWA ARNOLD (All Road Network of Linear Referenced Data) 2019, public domain (US federal government work)'
AR_COUNTIES = ('ARKANSAS ASHLEY BAXTER BENTON BOONE BRADLEY CALHOUN CARROLL CHICOT CLARK CLAY CLEBURNE CLEVELAND COLUMBIA CONWAY CRAIGHEAD '
  'CRAWFORD CRITTENDEN CROSS DALLAS DESHA DREW FAULKNER FRANKLIN FULTON GARLAND GRANT GREENE HEMPSTEAD HOT_SPRING HOWARD INDEPENDENCE IZARD '
  'JACKSON JEFFERSON JOHNSON LAFAYETTE LAWRENCE LEE LINCOLN LITTLE_RIVER LOGAN LONOKE MADISON MARION MILLER MISSISSIPPI MONROE MONTGOMERY '
  'NEVADA NEWTON OUACHITA PERRY PHILLIPS PIKE POINSETT POLK POPE PRAIRIE PULASKI RANDOLPH SALINE SCOTT SEARCY SEBASTIAN SEVIER SHARP '
  'ST_FRANCIS STONE UNION VAN_BUREN WASHINGTON WHITE WOODRUFF YELL').split()
AR_COUNTIES = tuple(c.replace('_', ' ') for c in AR_COUNTIES)
AR_FEDERAL = {30, 40, 49, 55, 57, 62, 63, 64, 65, 67, 69, 70, 71, 79, 82, 130, 165, 167, 270, 278, 371, 412, 425, 430, 440, 530, 540, 555}
MD_CENTERLINE = 'https://services.arcgis.com/njFNhDsUCentVYJW/arcgis/rest/services/MDOT_SHA_Roadway_Centerline/FeatureServer/0'

def arnold_names(st):
    """route id -> (printed road, county) for the routes this state's ARNOLD layer is read for."""
    if st == 'MD':
        where = "ID_PREFIX IN ('CO','MU') AND ROUTEID_RH LIKE '%--1%'"
        info = arcgis(MD_CENTERLINE)
        out = {}
        for f in fetch(MD_CENTERLINE, where, {**info, 'fields': info.get('fields')}):
            a = f.get('attributes') or {}
            if a.get('ROUTEID_RH') and a.get('ROAD_NAME'): out[a['ROUTEID_RH']] = (a['ROAD_NAME'].strip(), text(a.get('COUNTY_NAME')))
        return out
    return None

def arnold_route(st, rid, names):
    if st == 'AR':
        m = re.match(r'^(\d+)x(\d+)x', rid)
        if not m or not (1 <= int(m.group(1)) <= len(AR_COUNTIES)) or int(m.group(2)) in AR_FEDERAL: return None
        return f'AR {int(m.group(2))}', AR_COUNTIES[int(m.group(1)) - 1]
    return names.get(rid) if names is not None else None

def arnold_rows(st):
    """Marker rows from the state's ARNOLD layer: whole miles and section ends, by the route's own measure."""
    url = ARNOLD.format(st)
    names = arnold_names(st)
    info = arcgis(url)
    out, offset, size = [], 0, int(info.get('maxRecordCount') or 1000)
    while True:
        d = arcgis(f'{url}/query', where='1=1', outFields='route_id', returnM='true', outSR=4326, geometryPrecision=6,
                   orderByFields='objectid', resultOffset=offset, resultRecordCount=size)
        feats = d.get('features') or []
        for f in feats:
            r = arnold_route(st, (f.get('attributes') or {}).get('route_id') or '', names)
            if not r: continue
            for path in (f.get('geometry') or {}).get('paths') or []:
                pts = [q for q in path if len(q) >= 3 and isinstance(q[2], (int, float))]
                if len(pts) < 2: continue
                def at(m):
                    for a, b in zip(pts, pts[1:]):
                        lo, hi = sorted((a[2], b[2]))
                        if lo - 1e-9 <= m <= hi + 1e-9:
                            t = 0 if b[2] == a[2] else (m - a[2]) / (b[2] - a[2])
                            return [round(a[1] + t * (b[1] - a[1]), 6), round(a[0] + t * (b[0] - a[0]), 6), r[0], round(m, 3), r[1], None, 'dot']
                    return None
                m0, m1 = sorted((pts[0][2], pts[-1][2]))
                for m in sorted({m0, m1, *range(math.ceil(m0), math.floor(m1) + 1)}):
                    row = at(m)
                    if row: out.append(row)
        offset += len(feats)
        if not feats or not (d.get('exceededTransferLimit') or len(feats) == size): return out

# Mile markers for every state from FHWA's HPMS 2024 road sections (data.transportation.gov 42um-tgh5; public domain), for the states no DOT
# marker layer covers. Each section gives its route's milepoint range (begin_point to end_point) and its line; a marker is placed at each whole
# mile by its share of the line's length. Only signed Interstates, US and state routes with no qualifier (route_signing 2 / 3 / 4,
# route_qualifier 1 or blank): a business loop, spur or bypass keeps its own ref elsewhere and is never read as the mainline.
# An HPMS milepoint is the state's own linear measure, which is not always the posted marker: some states restart it per county or per section,
# Texas posts reference markers, California county postmiles, and in one state it can be right on Interstates and wrong on the US routes. So HPMS
# is published route by route, only where the route's own markers or exit numbers (or its class's) say the measure is the post: hpms_good.
# Routes a published DOT layer carries stay with that layer; HPMS only carries its last post on to the state line (line_ends). Off unless main()
# is given --hpms; --compare prints the check for every state and writes nothing.
HPMS = 'https://data.transportation.gov/resource/42um-tgh5.json'
HPMS_VIEW = 'https://data.transportation.gov/api/views/42um-tgh5.json'
HPMS_LICENCE = 'FHWA HPMS 2024 spatial, all sections (https://data.transportation.gov/d/42um-tgh5), U.S. government work, public domain'
# Texas posts reference markers on its US and state routes, not their measure; its Interstate mile markers count from the state line, as the
# measure does, so only its Interstates are read (and the per-state check still decides).
HPMS_SIGNS = {'TX': (2,)}
HPMS_SKIP = {'CA': 'California posts county postmiles',
             'KY': 'Kentucky restarts its milepoints in each county', 'NV': 'Nevada restarts its milepoints in each county'}
HPMS_MIN_CHECKS, HPMS_NEAR_MI, HPMS_AGREE = 20, 0.3, 0.9  # a class: at least 20 places, 90% of them within 0.3 mi
HPMS_ROUTE_CHECKS, HPMS_CLASS_ROUTES = 5, 4                # a route: at least 5 places; a class: on at least 4 routes
EXIT_NEAR_MI, EXIT_AGREE = 1.0, 0.8                        # an exit number is its crossroad's milepost rounded, and its ramp leaves short of it
END_REACH_MI, END_AGREE_MI = 2.5, 0.1
HPMS_SPLIT_MI, HPMS_SPLIT_SHARE = 2.0, 0.05                # more than 5% of a route's miles at two places over 2 mi apart: the measure restarts
EXITS = 'https://tiles.routeall.app/exits/current.json'
# Arkansas permits print ArDOT's log miles ("US-412 AT MP GREENE 12.46(9)": county and section), and its HPMS route ids carry both, as ARNOLD's do:
# kept as they are, restarts and all, with the county's name.
HPMS_LOG = {'AR'}
END_SLACK = 0.05
# Classes checked by hand against the state's own posts, in layers whose terms are not settled and which are therefore not published.
HPMS_PROVEN = {'AL': ('I',)}  # every Alabama Interstate against ALDOT's tenth-mile markers: median 0.00 to 0.46 mi, worst 0.66
HPMS_PAGE = 50000
HPMS_COLUMNS = 'route_id,route_signing,route_number,route_qualifier,routename,begin_point,end_point,county_id,line'  # what hpms_section_rows reads: the other 80 only slow the download
FIPS = {'AL': 1, 'AK': 2, 'AZ': 4, 'AR': 5, 'CA': 6, 'CO': 8, 'CT': 9, 'DE': 10, 'DC': 11, 'FL': 12, 'GA': 13, 'HI': 15, 'ID': 16, 'IL': 17,
        'IN': 18, 'IA': 19, 'KS': 20, 'KY': 21, 'LA': 22, 'ME': 23, 'MD': 24, 'MA': 25, 'MI': 26, 'MN': 27, 'MS': 28, 'MO': 29, 'MT': 30,
        'NE': 31, 'NV': 32, 'NH': 33, 'NJ': 34, 'NM': 35, 'NY': 36, 'NC': 37, 'ND': 38, 'OH': 39, 'OK': 40, 'OR': 41, 'PA': 42, 'RI': 44,
        'SC': 45, 'SD': 46, 'TN': 47, 'TX': 48, 'UT': 49, 'VT': 50, 'VA': 51, 'WA': 53, 'WV': 54, 'WI': 55, 'WY': 56}

def miles(a, b):
    """Great-circle miles between two (lat, lng)."""
    la1, lo1, la2, lo2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 2 * 3958.8 * math.asin(min(1, math.sqrt(h)))

def hpms_route(a, st):
    """An HPMS section's route as our ref ("I 40", "US 64", "AR 367"), or None: unsigned, county and other systems, and any qualified route."""
    sign, q = num(a.get('route_signing')), num(a.get('route_qualifier'))
    # Arkansas: main sections in the direction the log counts ("60x40x33xA"); ramps and frontage roads (three digits), business sections ("8B"), B left out.
    if st == 'AR' and not re.match(r'^\d+x\d+x\d{1,2}xA$', str(a.get('route_id') or '')): return None
    if sign not in HPMS_SIGNS.get(st, (2, 3, 4)) or q not in (None, 1, 10): return None  # 10: "none of the above", how Mississippi codes every plain route
    n = num(a.get('route_number'))
    if n is None or n <= 0 or n != int(n): return None
    r = ref({2: 'I', 3: 'US', 4: st}[int(sign)], str(int(n)), st)
    # A letter the number cannot carry ("I-35E" is route 35): taken from the section's own name when it names this route and nothing more.
    by_name = named(a.get('routename'), st)
    # On an Interstate only where the sign has one (I-35E / W, I-69E / C / W): elsewhere it is the DOT's direction letter ("I-64E" in West Virginia).
    if by_name and by_name.startswith('I ') and n not in (35, 69): return r
    return by_name if by_name and re.fullmatch(re.escape(r) + '[A-Z]', by_name) else r

def hpms_line(a):
    """The section's line as one list of (lat, lng): a LineString, or a MultiLineString's parts in order."""
    g = next((v for v in a.values() if isinstance(v, dict) and v.get('type') in ('LineString', 'MultiLineString')), None)
    if not g: return []
    parts = [g['coordinates']] if g['type'] == 'LineString' else g['coordinates']
    return [[(q[1], q[0]) for q in part if len(q) >= 2] for part in parts]

def hpms_section_rows(a, st, at=None):
    """Marker rows at each whole mile of one section (or at the values `at`), placed by the share of its line's length; none where the line's length and its
    milepoint range disagree by more than a quarter (and 0.2 mi): that measure is no mile."""
    r = hpms_route(a, st)
    m0, m1 = num(a.get('begin_point')), num(a.get('end_point'))
    if not r or m0 is None or m1 is None or m1 <= m0 or m0 < 0: return []  # Oregon counts some realigned ends below 0: no permit prints that
    parts = [p for p in hpms_line(a) if len(p) >= 2]
    segs = [(p, q, miles(p, q)) for part in parts for p, q in zip(part, part[1:])]
    total = sum(d for _, _, d in segs)
    if not segs or (not total and at is None) or abs(total - (m1 - m0)) > max(0.2, 0.25 * (m1 - m0)): return []  # a run can end in a section of a few feet
    county = '%03d' % int(num(a.get('county_id'))) if num(a.get('county_id')) is not None else None
    if st == 'AR': county = AR_COUNTIES[int(a['route_id'].split('x')[0]) - 1]
    out, done, i = [], 0.0, 0
    for m in range(math.ceil(m0), math.floor(m1) + 1) if at is None else sorted(at):
        want = (m - m0) / (m1 - m0) * total
        while i < len(segs) - 1 and done + segs[i][2] < want: done += segs[i][2]; i += 1
        p, q, d = segs[i]
        t = 0 if not d else min(1, max(0, (want - done) / d))
        out.append([round(p[0] + t * (q[0] - p[0]), 6), round(p[1] + t * (q[1] - p[1]), 6), r, float(m), county, None, 'hpms'])
    return out

def hpms_get(url, tries=6):
    """data.transportation.gov's answer, tried again on its occasional 503 (as rail.py does)."""
    for n in range(tries):
        try:
            d = json.loads(get(url, timeout=300))
            if isinstance(d, dict) and (d.get('error') or d.get('errorCode')): raise RuntimeError(str(d.get('message') or d)[:200])
            return d
        except urllib.error.HTTPError as e:
            if e.code == 404: raise
            err = e
        except Exception as e:
            err = e
        if n + 1 < tries: time.sleep(min(15 * (n + 1), 90))
    raise RuntimeError(f'HPMS {err}')

def hpms_stamp():
    """The dataset's own last update and PARSER: an unchanged stamp reuses the live HPMS rows (the data is yearly)."""
    v = hpms_get(HPMS_VIEW)
    return {'url': HPMS, 'edited': v.get('rowsUpdatedAt'), 'count': None, 'parser': PARSER}

def hpms_fetch(st):
    """Every signed Interstate, US and state route section of one state (Interstates alone where HPMS_SIGNS says), paged in :id order, checked against the count the service gives."""
    where = f"stateid={FIPS[st]} AND route_signing in({','.join(map(str, HPMS_SIGNS.get(st, (2, 3, 4))))})"
    q = lambda **p: HPMS + '?' + urllib.parse.urlencode({'$where': where, **p})
    want = int(hpms_get(q(**{'$select': 'count(*)'}))[0]['count'])
    out = []
    while True:
        page = hpms_get(q(**{'$select': HPMS_COLUMNS, '$order': ':id', '$limit': HPMS_PAGE, '$offset': len(out)}))
        out += page
        if len(page) < HPMS_PAGE: break
    if len(out) != want: raise RuntimeError(f'HPMS gave {len(out)} sections for {st}, its count says {want}')
    return out

def hpms_rows(st, sections):
    """Every whole mile, and both ends of each run of sections: a permit prints the measure at the state line ("I-55 AT MP MISSISSIPPI 72.22")."""
    ends = {}
    for a in sections:
        m0, m1 = num(a.get('begin_point')), num(a.get('end_point'))
        if m0 is None or m1 is None or m1 <= m0: continue
        k = (a.get('route_id') if st in HPMS_LOG else hpms_route(a, st), a.get('county_id'))
        for m, side in ((m0, 0), (m1, 1)): ends.setdefault((k, round(m, 3)), [set(), []])[0].add(side); ends[(k, round(m, 3))][1].append((a, m))
    out = [row for a in sections for row in hpms_section_rows(a, st)]
    runs = [(a, m, 1 in sides) for sides, at in ends.values() if len(sides) == 1 for a, m in at]
    tops = [row for a, m, _ in runs for row in hpms_section_rows(a, st, [m])]
    if st not in HPMS_LOG: return out + tops
    # A county can hold one value on two sections (US-82 in Chicot: sections 10 and 11 both have a 7.1). The app weighs the tightest pair of
    # markers, so the odd values at one section's end stand on every section that has them: then the two places tie and neither is guessed.
    # Each section's last value is also given END_SLACK further on, for a permit a few hundredths past it ("CHICOT 7.19" where the log ends at 7.169).
    odd = {}
    for a, m, high in runs: odd.setdefault((hpms_route(a, st), a.get('county_id')), set()).update({m, round(m + END_SLACK, 3)} if high else {m})
    for a in sections:
        here = [v for v in odd.get((hpms_route(a, st), a.get('county_id')), ()) if num(a['begin_point']) <= v <= num(a['end_point'])]
        if here: out += hpms_section_rows(a, st, here)
    return out + tops + [[*r[:3], round(r[3] + END_SLACK, 3), *r[4:]] for a, m, high in runs if high for r in hpms_section_rows(a, st, [m])]

def line_ends(hpms, dot):
    """HPMS markers that carry a DOT layer's own posts on to the end of the road (the state line, where most permits start or stop): past the
    route's last post, or before its first, by under END_REACH_MI, as far from it on the ground as by value (within END_AGREE_MI), and on the
    outer side of it (farther from a post further in than the last post is)."""
    posts, out = {}, []
    for r in dot: posts.setdefault(r[2], []).append(r)
    for ps in posts.values(): ps.sort(key=lambda r: r[3])
    for h in hpms:
        ps = posts.get(h[2])
        if not ps or ps[0][3] <= h[3] <= ps[-1][3]: continue
        low = h[3] < ps[0][3]
        last = ps[0] if low else ps[-1]
        gap = abs(h[3] - last[3])
        inner = [p for p in ps if 1 <= abs(p[3] - last[3]) <= 5]
        if gap <= END_REACH_MI and inner and abs(miles(h, last) - gap) <= END_AGREE_MI:
            far = inner[-1] if low else inner[0]
            if miles(h, far) > miles(last, far) + gap / 2: out.append(h)
    return out

def hpms_check(hpms, evidence):
    """How HPMS markers agree with markers we already hold: for each held marker at a whole mile (within 0.05) on a route HPMS has (or naming no
    route), the distance to the nearest HPMS marker of that value on that route (any route for a milestone naming none). (checks, median mi,
    share within HPMS_NEAR_MI). A held marker with no HPMS marker of its value within 5 mi counts as a miss."""
    by = {}
    for r in hpms:
        if r[3] == int(r[3]): by.setdefault((r[2], int(r[3])), []).append(r); by.setdefault((None, int(r[3])), []).append(r)
    routes = {r[2] for r in hpms}
    ds = []
    for e in evidence:
        v = e[3]
        if v is None or abs(v - round(v)) > 0.05 or (e[2] is not None and e[2] not in routes): continue
        near = [miles((e[0], e[1]), (h[0], h[1])) for h in by.get((e[2], int(round(v))), [])]
        d = min(near) if near else math.inf
        ds.append(d if d <= 5 else math.inf)
    if not ds: return 0, None, 0.0
    ds.sort()
    return len(ds), ds[len(ds) // 2], sum(d <= HPMS_NEAR_MI for d in ds) / len(ds)

def exit_rows(st):
    """Freeway exits from our own live exits files, as marker rows: an exit numbered by mile stands within a mile of its milepost. They judge HPMS
    where no marker names the route, and are never published as markers."""
    ptr = json.loads(get(EXITS))
    b = get(f"https://tiles.routeall.app/{ptr['path']}/{st}.json.gz")
    out = []
    for x in json.loads(gzip.decompress(b) if b[:2] == b'\x1f\x8b' else b)['exits']:
        m = re.match(r'^(\d+)[A-Z]?$', str(x[2]))
        for r in {named(v, st) for v in str(x[6] or '').split(';')} - {None} if m else (): out.append([x[0], x[1], r, float(m.group(1)), None, None, 'exit'])
    return out

def hpms_good(st, hpms, held, exits):
    """The routes whose HPMS measure is the posted milepost. Route by route, because a state's Interstates can agree while its US and state routes
    do not (North Dakota: all of its Interstates' markers, under a third of the others'). A route passes on its own evidence: markers we hold
    (HPMS_AGREE of at least HPMS_ROUTE_CHECKS within HPMS_NEAR_MI), else its exit numbers (EXIT_AGREE within EXIT_NEAR_MI). A route with no evidence of
    its own passes only where its class does (Interstate, US, state: at least HPMS_MIN_CHECKS held markers on HPMS_CLASS_ROUTES routes agree, or
    HPMS_PROVEN says so). One whose measure starts again along the way (a mile value at two places) never passes: which place is not known."""
    if st in HPMS_LOG: return {r[2] for r in hpms}
    at = {}
    for r in hpms:
        if r[3] == int(r[3]): at.setdefault(r[2], {}).setdefault(int(r[3]), []).append(r)
    kind = lambda r: r.split(' ')[0] if r.split(' ')[0] in ('I', 'US') else 'ST'
    def agree(evidence, near_mi):
        by = {}
        for e in evidence:
            ps = at.get(e[2], {}).get(int(round(e[3]))) if e[3] is not None and abs(e[3] - round(e[3])) <= 0.05 else None
            if ps: by.setdefault(e[2], []).append(min(miles(e, p) for p in ps) <= near_mi)
        return by
    ours, theirs = agree(held, HPMS_NEAR_MI), agree(exits, EXIT_NEAR_MI)
    classes = {}
    for r, oks in ours.items(): classes.setdefault(kind(r), []).append(oks)
    proven = set(HPMS_PROVEN.get(st, ())) | {k for k, v in classes.items() if len(v) >= HPMS_CLASS_ROUTES and sum(map(len, v)) >= HPMS_MIN_CHECKS
                                           and sum(map(sum, v)) >= HPMS_AGREE * sum(map(len, v))}
    good = set()
    for r, marks in at.items():
        split = sum(any(miles(ps[0], p) > HPMS_SPLIT_MI for p in ps) for ps in marks.values())
        if split > HPMS_SPLIT_SHARE * len(marks): continue
        mine, ex = ours.get(r, []), theirs.get(r, [])
        if len(mine) >= HPMS_ROUTE_CHECKS: ok = sum(mine) >= HPMS_AGREE * len(mine)
        elif len(ex) >= HPMS_ROUTE_CHECKS: ok = sum(ex) >= EXIT_AGREE * len(ex)
        else: ok = kind(r) in proven and all(mine)
        if ok: good.add(r)
    return good

def hpms_note(st, check, good, routes):
    n, med, share = check
    return (f"{st}: HPMS {n} checks, median {'-' if med is None else 'inf' if med == math.inf else f'{med:.2f}'} mi, {share:.0%} within {HPMS_NEAR_MI} mi; "
            f"{len(good)} of {len(routes)} routes agree with their posts; {'published' if good else 'held'}")

def get(url, timeout=60):
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout) as r: return r.read()

def arcgis(url, **params):
    # A state's server now and then answers with a page that is no JSON, or drops one request of hundreds: asked again twice. A refusal (4xx) is not.
    for n in range(3):
        try: d = json.loads(get(f'{url}?{urllib.parse.urlencode({**params, "f": "json"})}')); break
        except (ValueError, OSError) as e:
            if n == 2 or getattr(e, 'code', 500) < 500: raise
            time.sleep(5 * (n + 1))
    if 'error' in d: raise RuntimeError(f"{url}: {d['error'].get('message')}")
    return d

def point(g):
    """A feature's (lat, lng): a point, or the first of a multipoint (Ohio)."""
    if not g: return None
    x, y = (g['x'], g['y']) if 'x' in g else (g['points'][0] if g.get('points') else (None, None))
    return (round(y, 6), round(x, 6)) if isinstance(x, (int, float)) and isinstance(y, (int, float)) else None

def stamp(url, where):
    """What says a layer changed: its data edit date where the server gives one, its row count, and how we read it (PARSER)."""
    info = arcgis(url)
    edit = (info.get('editingInfo') or {}).get('dataLastEditDate') or (info.get('editingInfo') or {}).get('lastEditDate')
    return {'url': url, 'edited': edit, 'count': arcgis(f'{url}/query', where=where, returnCountOnly='true')['count'], 'parser': PARSER}, info

def fetch(url, where, info, **more):
    """Every feature of one layer, page by page in object-id order."""
    oid = info.get('objectIdField') or next((f['name'] for f in info.get('fields', []) if f.get('type') == 'esriFieldTypeOID'), 'OBJECTID')
    size, offset, out = int(info.get('maxRecordCount') or 1000), 0, []
    while True:
        d = arcgis(f'{url}/query', where=where, outFields='*', outSR=4326, orderByFields=oid, resultOffset=offset, resultRecordCount=size, **more)
        feats = d.get('features') or []
        out += feats; offset += len(feats)
        if not feats or not (d.get('exceededTransferLimit') or len(feats) == size): return out

def rows(st, feats, signed=None):
    """DOT features -> marker rows, dropping any with no route, value or place. A source with a signed-route table ('signed') names its routes
    from it, by the feature's own route id and measure ('at'), one row for each route signed there; 'top': only the first, where the sign counts one
    route's miles (Florida). A row naming a list of routes gives one row for each (Alaska's highways go by name and by number)."""
    out, src = [], SOURCES[st]
    for f in feats:
        a = f.get('attributes') or {}
        try:
            r = src['row'](a)
            routes = signed_refs(signed or {}, *src['at'](a)) if 'signed' in src and r else r[0] if r and isinstance(r[0], list) else [r[0]] if r else []
            if src.get('top'): routes = routes[:1]
        except (KeyError, ValueError, TypeError): r, routes = None, []
        p = point(f.get('geometry'))
        if r and r[1] is not None and p and (r[2] or st not in RESTARTS_BY_COUNTY):
            out += [[p[0], p[1], route, round(r[1], 3), r[2], r[3], 'dot'] for route in routes if route]
    return out

# Posts that also stand for another number: where two routes share one road, the signs on the ground count one of them (Georgia's US 82 runs on
# SR 520's posts, North Carolina's US 220 on I-73's), and a permit can print either. shared-posts.json holds, by state, the route whose posts they
# are and the other number, with the county and the run of post values over which our own road map has both numbers on the piece of road at each
# post (three posts at least: a crossing road is never a run). It adds those posts again under the other number, but never for a number that has
# posts of its own in the state, nor for an Interstate, which counts its own miles on its own signs (I-285 runs on US 52 in North Carolina, and
# a layer that has no I-285 posts is missing them): then which set a permit means is not known.
SHARED = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'shared-posts.json')

def shared_posts(st, dot, table=None):
    """Copies of this state's DOT posts under the other number of a shared stretch (shared-posts.json)."""
    if table is None: table = json.load(open(SHARED)) if os.path.exists(SHARED) else {}
    own = {r[2] for r in dot if r[6] == 'dot'}
    out = []
    for r in dot:
        for other, county, lo, hi in (table.get(st) or {}).get(r[2] or '', []):
            if r[6] == 'dot' and other not in own and not other.startswith('I ') and (county is None or county == r[4]) and lo - 0.01 <= r[3] <= hi + 0.01: out.append([*r[:2], other, *r[3:]])
    return out

def exits_disagree(markers, exits):
    """Routes whose own mile-numbered exits say a DOT measure is not the posted milepost: at least HPMS_ROUTE_CHECKS exits meet a marker of their
    number, and fewer than EXIT_AGREE of them within EXIT_NEAR_MI of it (New Jersey's I-78 log runs a mile ahead of its exits). A route with too
    few exits to judge is left as it is."""
    at, res = {}, {}
    for r in markers:
        if r[3] == int(r[3]): at.setdefault((r[2], int(r[3])), []).append(r)
    for e in exits:
        ps = at.get((e[2], int(e[3])))
        if ps: res.setdefault(e[2], []).append(min(miles(e, p) for p in ps) <= EXIT_NEAR_MI)
    return {r for r, oks in res.items() if len(oks) >= HPMS_ROUTE_CHECKS and sum(oks) < EXIT_AGREE * len(oks)}

def fitting(markers):
    """A sign inventory's markers without the misread ones: a sign goes when most of its own route's other signs 0.4 to 5 miles from it by value lie
    farther off than those miles allow (a wrong number typed in, a turnpike's own count beside the route's). One with no such neighbour stays."""
    by = {}
    for r in markers: by.setdefault(r[2], []).append(r)
    def fits(r):
        near = [miles(r, q) <= 1.3 * abs(q[3] - r[3]) + 0.4 for q in by[r[2]] if 0.4 < abs(q[3] - r[3]) <= 5]
        return not near or 2 * sum(near) >= len(near)
    return [r for r in markers if fits(r)]

def milestone_value(tags):
    """An OSM milestone's mile value: distance=72, "72 mi" (miles, the US norm), else None (km markers, no number)."""
    for k in ('distance', 'pk'):
        m = re.match(r'^\s*(\d+(?:\.\d+)?)\s*(mi|mile|miles)?\s*$', str(tags.get(k, '')), re.I)
        if m: return float(m.group(1))
    return None

def osm_rows(work, st):
    """OSM highway=milestone nodes build.sh exported for this state (<work>/milestones/<geofabrik name>.geojsonseq). Route from the node's own ref."""
    name = next((n for n, a in ABBR.items() if a == st), None)
    path = os.path.join(work, 'milestones', f'{name}.geojsonseq')
    out = []
    if not name or not os.path.exists(path): return out
    for line in open(path, encoding='utf8'):
        try: f = json.loads(line.strip().lstrip('\x1e'))
        except ValueError: continue
        tags, g = f.get('properties') or {}, f.get('geometry') or {}
        mp = milestone_value(tags)
        if mp is None or g.get('type') != 'Point': continue
        r = tags.get('ref') or tags.get('highway:ref') or tags.get('route_ref')
        out.append([round(g['coordinates'][1], 6), round(g['coordinates'][0], 6), named(r.split(';')[0], st) if r else None, mp, None, None, 'osm'])
    return out

def one_per_marker(markers):
    # One row per marker: MnDOT lists an undivided road's post once per direction, at the same point.
    markers = list({(r[0], r[1], r[2], r[3], r[4]): r for r in sorted(markers, key=lambda r: (str(r[2]), r[3], r[0], r[1], str(r[5])), reverse=True)}.values())
    return sorted(markers, key=lambda r: (str(r[2]), r[3], r[0], r[1], str(r[5])))

def body(st, markers, licences):
    d = {'state': st, 'sources': licences, 'fields': FIELDS, **({'county_restarts': True} if st in RESTARTS_BY_COUNTY else {}), 'mileposts': one_per_marker(markers)}
    return gzip.compress(json.dumps(d, separators=(',', ':'), ensure_ascii=False).encode(), 9, mtime=0)

def live_build():
    """The live build.json, or None when none is live yet (a 404). Any other failure raises: without the live build the shrink guard cannot
    run, so the run writes nothing rather than risk publishing a state with no DOT rows."""
    try: ptr = json.loads(get(LIVE))
    except urllib.error.HTTPError as e:
        if e.code == 404: return None
        raise
    return {**json.loads(get(f"https://tiles.routeall.app/{ptr['path']}/build.json")), 'path': ptr['path']}

def live_gz(live, st):
    """The live build's file for one state (raises on any failure)."""
    return get(f"https://tiles.routeall.app/{live['path']}/{st}.json.gz")

def live_rows(live, st):
    """The live build's rows for one state, or None."""
    try: return json.loads(gzip.decompress(live_gz(live, st)))['mileposts']
    except Exception: return None

def same_layers(a, b):
    """A state's layers unchanged: every stamp carries an edit date and matches the live one (a count alone does not prove a layer unedited)."""
    return bool(a) and bool(b) and len(a) == len(b) and all(x.get('edited') and x == y for x, y in zip(a, b))

def hpms_wanted(st):
    """HPMS is read for every state but those whose measure is known not to be the posted marker. Where a DOT layer is published, HPMS fills only
    the routes that layer has no markers on this run (most DOT layers carry Interstates alone, or a few routes); the DOT's own markers win."""
    return st in FIPS and st not in HPMS_SKIP

def hpms_live(live, st):
    """The HPMS stamp the live build recorded for this state (published, or held: 'held': True), or None."""
    return next((x for x in ((live or {}).get('sources') or {}).get(st) or [] if x.get('url') == HPMS), None)

def hpms_state(st, live, stamp_, held):
    """This state's HPMS rows on the routes that pass the check against the markers already held (`held`), and a line for the log. A state held
    last run is not downloaded again while the dataset is unchanged. Routes the held DOT / ARNOLD rows already carry are left to
    them (after the check, which they help decide). An unchanged dataset reuses the live HPMS rows, so after the first run a normal day downloads no HPMS at all."""
    rows_, was = None, hpms_live(live, st)
    if was and stamp_.get('edited') and was == {**stamp_, 'held': True}: return [], f'{st}: HPMS held, dataset unchanged'
    if was and stamp_.get('edited') and was == stamp_:
        old = live_rows(live, st)
        if old is not None: rows_ = [r for r in old if r[6] == 'hpms']
    covered = {r[2] for r in held if r[6] == 'dot'}
    # Live HPMS rows passed when they were published; checked again without the DOT's routes beside them, a class could lose its evidence.
    if rows_ is not None: return [r for r in rows_ if r[2] not in covered] + line_ends(rows_, [r for r in held if r[6] == 'dot']), f'{st}: HPMS unchanged, live HPMS rows kept'
    rows_ = hpms_rows(st, hpms_fetch(st))
    # Checked on every route, so a DOT layer's own markers judge HPMS in that state too; then the DOT's routes are left to it.
    good = hpms_good(st, rows_, held, exit_rows(st))
    ends = line_ends(rows_, [r for r in held if r[6] == 'dot']) if st not in RESTARTS_BY_COUNTY | ARNOLD_STATES else []
    return [r for r in rows_ if r[2] in good - covered] + ends, hpms_note(st, hpms_check(rows_, held), good - covered, {r[2] for r in rows_} - covered)

def build(work, states, live, hpms=None):
    """{ST: gz bytes}, {ST: layer stamps}, notes. A layer that fails keeps the live rows for its state (or none), and the run carries on.
    hpms: the HPMS dataset's stamp (hpms_stamp()) to add HPMS markers where they pass their check; None leaves HPMS out."""
    files, stamps, notes = {}, {}, []
    for st in sorted(states):
        dot, licences = [], []
        if st in SOURCES:
            src, where = SOURCES[st], SOURCES[st]['where']
            if src['licence'] == UNVERIFIED:
                notes.append(f'{st}: licence unverified, not published'); src = None
        if st in SOURCES and src:
            try:
                pairs = [stamp(u, where) for u in src['layers']]
                stamps[st] = [s for s, _ in pairs]
                old = live and same_layers(stamps[st], (live.get('sources') or {}).get(st)) and live_rows(live, st)
                if old is not None and old is not False:
                    dot = [r for r in old if r[6] == 'dot']; notes.append(f'{st}: unchanged, live rows kept')
                else:
                    feats = []
                    for (s, info), u in zip(pairs, src['layers']):
                        got = fetch(u, where, info)
                        # A short answer (a page lost, a truncated transfer) would be pinned by the unchanged edit date: every row or none.
                        if len(got) != s['count']: raise RuntimeError(f'{u}: fetched {len(got)} of the {s["count"]} rows it counts')
                        feats += got
                    dot = rows(st, feats, signed_table(src['signed']) if 'signed' in src else None)
                    if src.get('inventory'): dot = fitting(dot)
                    if src.get('exits'):
                        off = exits_disagree(dot, exit_rows(st))
                        if off: dot = [r for r in dot if r[2] not in off]; notes.append(f"{st}: left out, its exits disagree: {', '.join(sorted(off))}")
                    dot += shared_posts(st, dot)
                    if src.get('checked'):
                        good = hpms_good(st, dot, osm_rows(work, st), exit_rows(st))
                        dot = [r for r in dot if r[2] in good]
                    # A layer that suddenly returns far fewer markers than it says it holds is a broken answer, not a smaller state.
                    if not src.get('checked') and len(dot) < 0.5 * sum(s['count'] for s in stamps[st]): raise RuntimeError(f'{len(dot)} usable of {sum(s["count"] for s in stamps[st])} rows')
                licences.append(src['licence'] + ' (' + ', '.join(src['layers']) + ')')
            except Exception as e:
                old = live and live_rows(live, st)
                dot = [r for r in (old or []) if r[6] == 'dot']
                if live and (live.get('sources') or {}).get(st): stamps[st] = live['sources'][st]
                else: stamps.pop(st, None)
                if dot: licences.append(src['licence'])
                notes.append(f'{st}: {e}; {"live rows kept" if dot else "no DOT markers this run"}')
        if st in ARNOLD_STATES:
            try:
                got = arnold_rows(st)
                if got: dot += got; licences.append(ARNOLD_LICENCE + f' ({ARNOLD.format(st)})' + ('; road names: MDOT SHA Roadway Centerline' if st == 'MD' else ''))
            except Exception as e: notes.append(f'{st}: ARNOLD {e}; no ARNOLD markers this run')
        osm = osm_rows(work, st)
        if osm: licences.append(OSM_LICENCE)
        want = hpms_wanted(st)
        if hpms and st in HPMS_SKIP: notes.append(f'{st}: HPMS not read ({HPMS_SKIP[st]})')
        elif hpms and want:
            try:
                got, note = hpms_state(st, live, hpms, dot + osm)
                notes.append(note)
                mark = hpms if got else {**hpms, 'held': True}
            except Exception as e:
                # A failed download keeps the live HPMS rows and their stamp, so a bad day neither drops markers nor forgets the check.
                old = live and live_rows(live, st)
                got, mark = [r for r in (old or []) if r[6] == 'hpms'], hpms_live(live, st)
                notes.append(f'{st}: HPMS {e}; {"live HPMS rows kept" if got else "no HPMS markers this run"}')
            if got: dot += got; licences.append(HPMS_LICENCE)
            if mark: stamps[st] = (stamps.get(st) or []) + [mark]
        # Never publish a state with far fewer markers than its live file (a failed layer with no live rows, a broken parse): keep the live file.
        prev = ((live or {}).get('states') or {}).get(st)
        if prev:
            n_prev = prev.get('count')
            if n_prev is None: n_prev = len(json.loads(gzip.decompress(live_gz(live, st)))['mileposts'])
            if hpms_live(live, st) and not want:
                # The state has left HPMS (a DOT layer covers it now; a day HPMS can't be reached is not this): weigh the new set against the live file's own DOT and OSM markers only.
                n_prev = sum(1 for r in live_rows(live, st) or [] if r[6] != 'hpms')
            n = len(one_per_marker(dot + osm))
            if n < SHRINK * n_prev:
                files[st] = live_gz(live, st)
                if (live.get('sources') or {}).get(st): stamps[st] = live['sources'][st]
                else: stamps.pop(st, None)
                notes.append(f'{st}: {n} markers against {n_prev} live; live file kept')
                continue
        if dot or osm: files[st] = body(st, dot + osm, licences)
    return files, stamps, notes

def write(work, files, stamps):
    d = os.path.join(work, 'mileposts'); os.makedirs(d, exist_ok=True)
    index = {}
    for st, gz in sorted(files.items()):
        with open(os.path.join(d, f'{st}.json.gz'), 'wb') as f: f.write(gz)
        index[st] = {'bytes': len(gz), 'sha256': hashlib.sha256(gz).hexdigest(), 'count': len(json.loads(gzip.decompress(gz))['mileposts'])}
    built = datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
    with open(os.path.join(work, 'mileposts.json'), 'w') as f:
        json.dump({'buildId': re.sub(r'[-:]', '', built), 'builtAt': built, 'states': index, 'sources': stamps}, f, indent=1); f.write('\n')
    return index

def compare(work, states):
    """--compare: HPMS against every marker we can read for each state (its DOT layer, even one not published; ARNOLD; OSM milestones), one line
    per state, routes the DOT layer and HPMS both carry included. Writes nothing: this is how a state is judged before its HPMS markers are
    trusted, and how the check is tuned on the DOT-layer states, where the posted markers are known."""
    for st in sorted(states):
        if st in HPMS_SKIP: print(f'mileposts: {st}: HPMS not read ({HPMS_SKIP[st]})'); continue
        if st not in FIPS: continue
        try:
            held = osm_rows(work, st)
            if st in SOURCES:
                src = SOURCES[st]
                for u in src['layers']:
                    s_, info = stamp(u, src['where']); held += rows(st, fetch(u, src['where'], info), signed_table(src['signed']) if 'signed' in src else None)
            if st in ARNOLD_STATES: held += arnold_rows(st)
            h = hpms_rows(st, hpms_fetch(st))
            good, covered = hpms_good(st, h, held, exit_rows(st)), {r[2] for r in held if r[6] == 'dot'}
            print('mileposts:', hpms_note(st, hpms_check(h, held), good, {r[2] for r in h}) + f'; {len(good - covered)} of them on no DOT marker:', ', '.join(sorted(good - covered))[:400])
        except Exception as e:
            print(f'mileposts: {st}: {e}')

def unchanged(files, live):
    """Every state's file is the live one, byte for byte, and no live state went missing: nothing to publish."""
    have = (live or {}).get('states') or {}
    return bool(have) and set(have) == set(files) and all(have[st].get('sha256') == hashlib.sha256(gz).hexdigest() for st, gz in files.items())

def main(argv):
    if len(argv) < 2: sys.exit('usage: python3 mileposts.py <work> [--states SD,MN] [--hpms | --compare]')
    work = argv[1]; os.makedirs(work, exist_ok=True)
    only = argv[argv.index('--states') + 1].upper().split(',') if '--states' in argv else None
    states = only or sorted(set(ABBR.values()))
    if '--compare' in argv: return compare(work, states)
    live = None if only else live_build()
    hpms = None
    if '--hpms' in argv:
        try: hpms = hpms_stamp()
        except Exception as e: print(f'mileposts: HPMS {e}; no HPMS this run')  # the DOT and OSM markers still build
    files, stamps, notes = build(work, states, live, hpms)
    for n in notes: print('mileposts:', n)
    if not files: sys.exit('mileposts: no state has any markers; not writing')
    # A held state's HPMS stamp is the only record that it was checked: a day that changes no file but those stamps still writes, so tomorrow
    # does not download the held states again.
    same_hpms = all(hpms_live({'sources': stamps}, st) == hpms_live(live, st) for st in set(stamps) | set((live or {}).get('sources') or {}))
    if unchanged(files, live) and same_hpms: print('mileposts: every state is the live build, byte for byte; nothing to build'); return
    index = write(work, files, stamps)
    n = {st: len(json.loads(gzip.decompress(gz))['mileposts']) for st, gz in files.items()}
    print(f"mileposts: {sum(n.values())} in {len(index)} states ({', '.join(f'{k} {v}' for k, v in n.items())}), "
          f"{sum(s['bytes'] for s in index.values()) / 1e6:.1f} MB gzip")

if __name__ == '__main__':
    main(sys.argv)
