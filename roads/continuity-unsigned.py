#!/usr/bin/env python3
"""Unsigned secondary-road numbers (NC SR 1000+, VA SR 600+) the road-name index misses where the route-continuity audit found a hole:
the number is in no `unsigned` entry for that street (live names index, 2026-12-02: 127 of 236 holes). Adds ways-extra.json entries that
set OSM's own key for them, `unsigned_ref` ("SR 1778"), which names.py (UNSIGNED_KEYS) and the tiles (OTHER_REFS) both read. Only where
OSM has no unsigned_ref, and each way lies on the DOT's own line for that number (continuity-fill.py's per-way test). No sign exists to
check on Google: the DOT's inventory is the source for these numbers.

  python3 continuity-unsigned.py <continuity out dir> <live names dir with NC.json.gz, VA.json.gz> [ways-extra.json]
"""
import gzip, importlib.util, json, os, re, sys, time, urllib.request
from collections import defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location('cf', os.path.join(HERE, 'continuity-fill.py'))
cf = importlib.util.module_from_spec(spec); spec.loader.exec_module(cf)
SECONDARY = {'NC': 1000, 'VA': 600}


def main():
    src, live = sys.argv[1], sys.argv[2]
    target = sys.argv[3] if len(sys.argv) > 3 else os.path.join(HERE, 'ways-extra.json')
    extra = json.load(open(target))
    taken = {int(w) for e in extra['entries'] for w in e['ways']}
    want = {}
    for st, low in SECONDARY.items():
        unsigned = json.load(gzip.open(os.path.join(live, f'{st}.json.gz')))['unsigned']
        grid = cf.dot_index(os.path.join(src, f'{st}-dot.jsonl'), st)
        for i, g in enumerate(json.load(open(os.path.join(src, f'{st}.json')))['gaps']):
            pre, num = g['route'].split()
            if not g.get('confirmed') or pre != st or not num.isdigit() or int(num) < low:
                continue
            for w in g['ways']:
                wid = int(w['id'])
                # Never a second SR number: the map already gives some of these another one through the ingest (Fable review 12-02).
                if any(re.match(r'(SR|NC|VA)\s*\d{3,}', r) for r in w.get('refs', [])):
                    continue
                if w['hw'].endswith('_link') or wid in taken or cf.share(grid, g['route'], w['coords']) < cf.SHARE:
                    continue
                want[wid] = {'st': st, 'hw': w['hw'], 'coords': w['coords'], 'num': num, 'gap': f'{st}{i}',
                             'listed': {n for k, v in unsigned.items() if k.split()[-1] == num for n in v}}
    tags = cf.osm_tags(want)
    groups = defaultdict(list)
    for wid, e in want.items():
        t = tags.get(wid)
        if t is None or t.get('highway') != e['hw'] or t.get('unsigned_ref') or t.get('ref'):
            continue
        if (t.get('name') or '').upper() in e['listed']:
            continue  # the index already reads this street under the number
        groups[(e['st'], e['gap'], e['hw'], f"SR {e['num']}")].append((wid, e['coords']))
    made = defaultdict(int)
    for (st, _gap, hw, ref), ws in sorted(groups.items()):
        xs = [x for _, c in ws for x, _ in c]; ys = [y for _, c in ws for _, y in c]
        extra['entries'].append({'state': st, 'set': {'unsigned_ref': ref}, 'when': {'highway': hw},
                                 'box': [round(min(ys) - 5e-4, 5), round(min(xs) - 5e-4, 5), round(max(ys) + 5e-4, 5), round(max(xs) + 5e-4, 5)],
                                 'ways': sorted(w for w, _ in ws),
                                 'source': f"{st} DOT route network (dot-recipes/{st}.json): its line for {ref} lies within {cf.DOT_M} m of at least "
                                           f"{int(cf.SHARE * 100)}% of every listed way; OSM gives them no unsigned_ref and the road-name index lists {ref} "
                                           f"for other streets only (route-continuity audit, 2026-12-02)"})
        made[st] += len(ws)
    with open(target, 'w') as out:
        out.write('{\n  "about": ' + json.dumps(extra['about']) + ',\n  "entries": [\n')
        out.write(',\n'.join('    ' + json.dumps(e) for e in extra['entries']) + '\n  ]\n}\n')
    print(dict(made), 'total', sum(made.values()), 'ways in', len(groups), 'entries')


if __name__ == '__main__':
    main()
