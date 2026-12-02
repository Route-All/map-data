#!/usr/bin/env bash
# The road-name index alone (names.py) for every state, without the tiles: the names step of build.sh, same inputs and output,
# in well under an hour instead of the full build's ~3.5 h. For a names.py fix that should not wait for the next roads build
# (2026-12-02, map-data#57). Then: KIND=names node publish.mjs (the Names workflow).
#   STATES="texas new-york" NO_FINISH=1 ./names-only.sh   one shard of the Names workflow: those states' files only, no names.json
set -euo pipefail
cd "$(dirname "$0")"
# build.sh's own state list: only its STATES=... block, refused unless that block is a few lines ending in "} (never the rest of build.sh).
states_block=$(sed -n '/^STATES=/,/"}$/p' build.sh)
[ "$(printf '%s\n' "$states_block" | wc -l)" -le 8 ] && [[ "$states_block" == *'"}' ]] || { echo "names-only: cannot read STATES from build.sh" >&2; exit 1; }
eval "$states_block"
WORK=${WORK:-.build}
rm -rf "$WORK/names" "$WORK/names.json" "$WORK/ingest"
mkdir -p "$WORK/pbf"
for state in $STATES; do
  start=$SECONDS
  pbf="$WORK/pbf/$state.osm.pbf"
  echo "== $state"
  [ -n "${KEEP_PBF:-}" ] && [ -s "$pbf" ] || curl -fsSL --retry 5 --retry-all-errors --connect-timeout 30 \
    --speed-limit 100000 --speed-time 60 -A "RouteAll roads build" -o "$pbf" \
    "https://download.geofabrik.de/north-america/us/$state/$state-latest.osm.pbf"
  node ingest.mjs fetch "$WORK" "$state"
  # As build.sh: the classes names.py reads, state DOT numbers, county numbers kept as other names, and road relations.
  osmium tags-filter "$pbf" w/highway=motorway,motorway_link,trunk,trunk_link,primary,primary_link,secondary,secondary_link,tertiary,unclassified \
    w/ref:penndot w/nysdot_ref 'w/alt_name=County*' 'w/name_1=County*' 'w/name_2=County*' r/route=road -o "$WORK/names.pbf" --overwrite
  osmium add-locations-to-ways "$WORK/names.pbf" -f opl -o - | INGEST_DIR="$WORK/ingest" python3 names.py "$state" "$WORK/names"
  [ -n "${KEEP_PBF:-}" ] || rm -f "$pbf"
  rm -f "$WORK/names.pbf"
  echo "   $state $((SECONDS - start)) s"
done
[ -n "${NO_FINISH:-}" ] || node names.mjs finish "$WORK" "$(echo $STATES | wc -w)"
