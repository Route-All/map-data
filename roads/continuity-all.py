#!/usr/bin/env python3
"""Route-number continuity for every state (continuity.mjs), one at a time: the state DOT's lines (dot.py, the state's recipe;
Texas with its connector roadbeds, which carry detours such as US 59 at Nacogdoches), the box they span, then the walk over the live
tiles. Writes <out>/<ST>.json, <ST>-dot.jsonl and summary.json; prints one line per state.

  python3 continuity-all.py <out dir> [ST ...]      all 51 by default; a state whose DOT layer fails is listed, the rest carry on
"""
import json, os, subprocess, sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import dot  # noqa: E402

# Texas: TxDOT files detours and grade-separated connectors as RDBD_TYPE 'Connector' (US 59 at Nacogdoches, 2026-12-02).
WHERE = {'TX': "RTE_PRFX IN ('IH','US','SH','FM','RM','SL','SS','PR') AND RDBD_TYPE NOT IN ('Ramp','Turnaround','Left Frontage','Right Frontage')"}


def dot_lines(st, path):
    if os.path.exists(path) and os.path.getsize(path):
        return
    r = dot.recipe(st)
    if st in WHERE:
        r['where'] = WHERE[st]
    tmp = path + '.part'
    with open(tmp, 'w') as out:
        for part in r.get('parts') or [r]:
            for f in dot.fetch({**r, **part}):
                out.write(json.dumps(f) + '\n')
    os.replace(tmp, path)


def box(path):
    lat = lon = None
    for line in open(path):
        for y, x in json.loads(line)['pts']:
            lat = [min(lat[0], y), max(lat[1], y)] if lat else [y, y]
            lon = [min(lon[0], x), max(lon[1], x)] if lon else [x, x]
    return f'{lon[0] - 0.05:.3f},{lat[0] - 0.05:.3f},{lon[1] + 0.05:.3f},{lat[1] + 0.05:.3f}'


def main():
    out = sys.argv[1]
    states = sys.argv[2:] or sorted(f[:2] for f in os.listdir(os.path.join(HERE, 'dot-recipes')) if f.endswith('.json'))
    os.makedirs(out, exist_ok=True)
    summary = {}
    if os.path.exists(os.path.join(out, 'summary.json')):
        summary = json.load(open(os.path.join(out, 'summary.json')))
    for st in states:
        try:
            d = os.path.join(out, f'{st}-dot.jsonl')
            dot_lines(st, d)
            b = box(d)
            subprocess.run(['node', '--max-old-space-size=10000', os.path.join(HERE, 'continuity.mjs'), st, b,
                            os.path.join(out, f'{st}.json'), d], check=True, stdout=subprocess.DEVNULL)
            gaps = json.load(open(os.path.join(out, f'{st}.json')))['gaps']
            real = [g for g in gaps if g.get('confirmed')]
            summary[st] = {'box': b, 'candidates': len(gaps), 'confirmed': len(real),
                           'confirmedKm': round(sum(g['unnumberedM'] for g in real) / 1000, 1),
                           'byType': {t: sum(1 for g in real if g['route'].split()[0] == (st if t == 'state' else t)) for t in ('I', 'US', 'state', 'FM', 'RM', 'Loop', 'Spur', 'PR')}}
        except Exception as e:  # one state's DOT layer down must not stop the other 50
            summary[st] = {'error': str(e)[:300]}
        json.dump(summary, open(os.path.join(out, 'summary.json'), 'w'), indent=1)
        print(st, json.dumps(summary[st]), flush=True)


if __name__ == '__main__':
    main()
