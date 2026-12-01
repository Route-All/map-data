#!/usr/bin/env python3
"""merge.py <work> <par> <states...>: per-state WORKs ($PAR/<state>) -> one WORK, byte-identical to build.sh's sequential appends.
Files are MOVED out of $PAR. Every path a per-state run leaves must be classed below; an unknown one stops the merge."""
import os, sys, shutil

work, par, states = sys.argv[1], sys.argv[2], sys.argv[3:]
APPEND = {'sources.txt', 'routed.jsonl', 'signs.jsonl', 'signals-raw.csv'}   # appended by every state, in state order
APPEND_DIRS = {'raw', 'raw2', 'pois-raw'}                                    # <dir>/<tile key>, appended by every state
OWN_DIRS = {'names', 'exits', 'frontage', 'milestones'}                      # one file per state, never shared
LAST = {'routes.tsv', 'ingest/current.json', 'export.json', 'signs.json',    # overwritten each state: the last one is left
        'signal-tags.json', 'milestone-tags.json', 'places.json'}

for s in states:
    d = os.path.join(par, s)
    if not os.path.isdir(d):
        sys.exit(f'merge: no per-state dir for {s}')
    for root, dirs, files in os.walk(d):
        rel = os.path.relpath(root, d)
        if rel == '.':
            dirs[:] = [x for x in dirs if x != 'pbf']                        # the shared download cache
        else:
            os.makedirs(os.path.join(work, rel), exist_ok=True)
        for name in files:
            f = os.path.normpath(os.path.join(rel, name))
            src, dst, top = os.path.join(root, name), os.path.join(work, f), f.split('/')[0]
            if f in APPEND or (top in APPEND_DIRS and '/' in f):
                if os.path.exists(dst):
                    with open(dst, 'ab') as out, open(src, 'rb') as inp:
                        shutil.copyfileobj(inp, out, 1 << 22)
                    os.remove(src)
                else:
                    os.rename(src, dst)
            elif (top in OWN_DIRS and '/' in f) or (top == 'ingest' and f.endswith('.json.gz')):
                if os.path.exists(dst):
                    sys.exit(f'merge: {f} written by two states ({s})')
                os.rename(src, dst)
            elif f in LAST:
                os.replace(src, dst)
            else:
                sys.exit(f'merge: {s} left {f}, which build.sh does not append or own: class it in merge.py')
