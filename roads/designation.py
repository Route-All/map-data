"""The designation test names.py and ingest.py share: whether a road name only restates a route number ("STATE ROUTE 103", "NH RT 140",
"I 95 (MA)", "COUNTY ROAD HH"), which the app parses itself and which is never a street's own name. And Geofabrik's state names."""
import re

ABBR = {'alabama': 'AL', 'alaska': 'AK', 'arizona': 'AZ', 'arkansas': 'AR', 'california': 'CA', 'colorado': 'CO', 'connecticut': 'CT',
  'delaware': 'DE', 'district-of-columbia': 'DC', 'florida': 'FL', 'georgia': 'GA', 'hawaii': 'HI', 'idaho': 'ID', 'illinois': 'IL',
  'indiana': 'IN', 'iowa': 'IA', 'kansas': 'KS', 'kentucky': 'KY', 'louisiana': 'LA', 'maine': 'ME', 'maryland': 'MD', 'massachusetts': 'MA',
  'michigan': 'MI', 'minnesota': 'MN', 'mississippi': 'MS', 'missouri': 'MO', 'montana': 'MT', 'nebraska': 'NE', 'nevada': 'NV',
  'new-hampshire': 'NH', 'new-jersey': 'NJ', 'new-mexico': 'NM', 'new-york': 'NY', 'north-carolina': 'NC', 'north-dakota': 'ND', 'ohio': 'OH',
  'oklahoma': 'OK', 'oregon': 'OR', 'pennsylvania': 'PA', 'rhode-island': 'RI', 'south-carolina': 'SC', 'south-dakota': 'SD',
  'tennessee': 'TN', 'texas': 'TX', 'utah': 'UT', 'vermont': 'VT', 'virginia': 'VA', 'washington': 'WA', 'west-virginia': 'WV',
  'wisconsin': 'WI', 'wyoming': 'WY'}
_ST = '|'.join(sorted({k.replace('-', ' ').upper() for k in ABBR} | set(ABBR.values()), key=len, reverse=True))
_DIR = r'NORTH|SOUTH|EAST|WEST|NORTHBOUND|SOUTHBOUND|EASTBOUND|WESTBOUND|[NSEW]B?'
# A designation starts with a network's word (the app's national audit uses the same words) and has a number in it ...
# (Fable review, PR #23: a single-digit route ("I-5 (BUS)", "AR-5") and "U.S. ROUTE 9" passed; the number is a lookahead and U.S. sits outside \b.)
_DESIG = re.compile(rf'(?=.*\d)(?:(?:{_DIR}|OLD) )?(?:(?:{_ST}) )?(?:(?:{_ST})[ -]?\d|I[ -]?\d|U\.\s?S\.|S\.\s?R\.|(?:INTERSTATE|IH|US|UNITED STATES|STATE|COUNTY|CNTY|PARISH'
                    rf'|HIGHWAY|HWY|ROUTE|RTE|RT|FM|RM|FARM|RANCH|URBAN|LOOP|SPUR|BUSINESS|FOREST|NATIONAL FOREST|TOWNSHIP|TWP|BIA|BUREAU|INDIAN'
                    rf'|PARK ROAD|TRUNK|CR|SR|SH|STH|CTH|FR|FSR|NF|CO RD|ST RT|M|K)\b)')
# A lettered route is a designation too ("COUNTY ROAD HH", "COUNTY TRUNK HIGHWAY K", "CTH F", "ROUTE AA"): TIGER's name_1 naming ANOTHER lettered route
# on the same pavement was tied to the way's ref (WI "COUNTY ROAD F" -> WI 21, ~636 such pairs). Fable review, PR #23.
_LETTERED = re.compile(r'(?:(?:COUNTY|CNTY|CO|STATE|TOWNSHIP) (?:TRUNK )?(?:ROAD|RD|HIGHWAY|HWY|ROUTE|RTE)|CTH|STH|ROUTE|RTE|HIGHWAY|HWY) [A-Z]{1,3}$')
# ... and any parenthetical only says where / which one ("(MA)", "(B - PECOS, TX)", "(CLOCKWISE)"). "LOOP 1 (MOPAC)" names the road: kept.
_WHERE = re.compile(rf'(?:{_DIR})|[A-Z] - .*|(?:.*, )?(?:{_ST})|.*\b(?:CLOCKWISE|COUNTERCLOCKWISE|FORMER|OLD|BUS|BUSINESS|TRUCK|ALT|SCENIC)\b.*')
def is_designation(n):
    return bool(_LETTERED.fullmatch(n.strip())) or (bool(_DESIG.match(n)) and all(_WHERE.fullmatch(p.strip()) for p in re.findall(r'\(([^)]*)\)?', n)))


def inventory_label_key(label):
    """Normalize padding and the first separator while preserving the source series and suffix."""
    label = ' '.join(label.upper().split())
    return re.sub(r'^([A-Z]+(?: [A-Z]+)*?)[ -]*0*(\d+)', r'\1 \2', label)


def is_inventory_label(label):
    return re.fullmatch(r'[A-Z]+(?: [A-Z]+)* \d+[A-Z]?(?: [A-Z]+)*', label) is not None
