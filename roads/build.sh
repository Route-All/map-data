#!/usr/bin/env bash
# Builds the road tiles for every US state + DC from Geofabrik's OpenStreetMap extracts.
#   roads/build.sh                      all states, into roads/.build
#   STATES="delaware maryland" roads/build.sh
#   WORK=/somewhere KEEP_PBF=1 ...      keep the downloads and reuse them on re-runs
#   STATES="..." NO_FINISH=1 roads/build.sh   one shard of the Roads workflow: the per-state work only (merge-shards.sh joins them)
#   FINISH_ONLY=1 roads/build.sh               the finish steps alone, over a work folder merge-shards.sh assembled
# Output: $WORK/tiles/<row>_<col>.bin and $WORK/build.json (and places, signals, road names). publish.mjs uploads them.
# One state at a time, deleting each download when done, so it fits a GitHub runner's disk.
set -euo pipefail
cd "$(dirname "$0")"

STATES=${STATES:-"alabama alaska arizona arkansas california colorado connecticut delaware district-of-columbia florida
  georgia hawaii idaho illinois indiana iowa kansas kentucky louisiana maine maryland massachusetts michigan minnesota
  mississippi missouri montana nebraska nevada new-hampshire new-jersey new-mexico new-york north-carolina north-dakota
  ohio oklahoma oregon pennsylvania rhode-island south-carolina south-dakota tennessee texas utah vermont virginia
  washington west-virginia wisconsin wyoming"}
WORK=${WORK:-.build}
[ -n "${FINISH_ONLY:-}" ] || rm -rf "$WORK/routed.jsonl" "$WORK/raw" "$WORK/raw2" "$WORK/tiles" "$WORK/tiles2" "$WORK/manifest2.json" "$WORK/sources.txt" "$WORK/build.json" "$WORK/pois-raw" "$WORK/pois" "$WORK/pois.json" "$WORK/extras.jsonl" "$WORK/signs.jsonl" "$WORK/weigh-station-gaps.geojson" "$WORK/signals-raw.csv" "$WORK/signals" "$WORK/signals.json" "$WORK/names" "$WORK/names.json" "$WORK/exits" "$WORK/frontage" "$WORK/frontage.json" "$WORK/milestones" "$WORK/mileposts" "$WORK/mileposts.json" "$WORK/ingest"
mkdir -p "$WORK/pbf"
# The tags the app reads plus v2's raw evidence (format/roadTile.mjs TAGS), and OSM's other names and numbers (tile.mjs OTHER_NAMES /
# OTHER_REFS, indexed in v2). area_tags=false keeps closed ways
# (roundabouts) as lines.
echo '{"attributes":{"id":true},"linear_tags":true,"area_tags":false,"include_tags":["highway","ref","name","oneway","junction","service","layer","bridge","tunnel","access","hgv","maxheight","maxwidth","maxweight","old_ref","alt_name","old_name","official_name","loc_name","short_name","name_1","name_2","reg_ref","nat_ref","unsigned_ref"]}' > "$WORK/export.json"
echo '{"attributes":{"id":true},"linear_tags":true,"area_tags":false,"include_tags":["highway","ref","destination","destination:lanes","destination:street","exit_to"]}' > "$WORK/signs.json"
# Traffic signals (signals.mjs): the node, its id and what kind of signal it is.
echo '{"attributes":{"id":true},"linear_tags":false,"area_tags":false,"include_tags":["highway","traffic_signals"]}' > "$WORK/signal-tags.json"
# OSM milestones (mileposts.py): the value, and the road where the node names one.
echo '{"attributes":{"id":true},"linear_tags":false,"area_tags":false,"include_tags":["highway","distance","pk","ref","highway:ref","route_ref"]}' > "$WORK/milestone-tags.json"
mkdir -p "$WORK/milestones"
# Places (pois.mjs): the tags that say what a place is and what it offers a truck.
echo '{"attributes":{"id":true},"linear_tags":false,"area_tags":true,"include_tags":["amenity","highway","name","brand","hgv","fuel","fuel:diesel","fuel:HGV_diesel","shower","showers","food","restaurant","opening_hours","phone","contact:phone","capacity:hgv","truck_wash","addr:housenumber","addr:street","addr:city"]}' > "$WORK/places.json"

for state in $([ -n "${FINISH_ONLY:-}" ] || echo $STATES); do
  start=$SECONDS
  pbf="$WORK/pbf/$state.osm.pbf"
  echo "== $state"
  # A stalled transfer (under 100 KB/s for a minute) is abandoned and retried rather than
  # left to hang the job until GitHub kills it hours later.
  # Geofabrik refuses some runners outright (curl 7 in under a second, 2026-12-02 shard 6): keep trying for up to 15 min, as ingest's fetch-state.sh.
  # Still refused after that (2026-12-07 shard 8, Georgia): OpenStreetMap France's mirror of the whole extract, as fetch-state.sh, taken only
  # when its data is at most 3 days old. The ingest's cached copy is cut to highways (no relations or places), so it cannot stand in here.
  if ! { [ -n "${KEEP_PBF:-}" ] && [ -s "$pbf" ]; } && ! curl -fsSL --retry 30 --retry-delay 30 --retry-max-time 900 --retry-all-errors --connect-timeout 30 \
    --speed-limit 100000 --speed-time 60 -A "RouteAll roads build" -o "$pbf" \
    "https://download.geofabrik.de/north-america/us/$state/$state-latest.osm.pbf"; then
    echo "::warning::Geofabrik refused $state; trying the OpenStreetMap France mirror"
    got=
    for region in us-northeast us-south us-midwest us-west; do
      if curl -fsSL --retry 3 --retry-delay 20 --retry-all-errors --connect-timeout 30 --speed-limit 100000 --speed-time 60 -A "RouteAll roads build" \
        -o "$pbf" "https://download.openstreetmap.fr/extracts/north-america/$region/$state-latest.osm.pbf"; then got=$region; break; fi
    done
    [ -n "$got" ] || { rm -f "$pbf"; echo "::error::no extract for $state from Geofabrik or the mirror"; exit 1; }
    stamp=$(osmium fileinfo -g header.option.osmosis_replication_timestamp "$pbf")
    # An extract without a timestamp is never taken as fresh (an empty stamp would read as today), and a refused file is removed so a
    # KEEP_PBF rerun cannot reuse it unchecked.
    { [ -n "$stamp" ] && [ $(( $(date -u +%s) - $(date -u -d "$stamp" +%s 2>/dev/null || echo 0) )) -le $((3 * 86400)) ]; } \
      || { rm -f "$pbf"; echo "::error::the mirror's $state extract is from '$stamp', not within 3 days"; exit 1; }
    echo "  $state from the mirror ($got), data of $stamp"
  fi
  echo "$state $(osmium fileinfo -g header.option.osmosis_replication_timestamp "$pbf")" >> "$WORK/sources.txt"
  # Road route relations: the routes each way carries and its role in each (routes.mjs), kept as the way's `routes` tag by tile.mjs.
  osmium tags-filter "$pbf" r/route=road -R -o "$WORK/routes.pbf" --overwrite
  osmium cat "$WORK/routes.pbf" -f opl -o - | node routes.mjs > "$WORK/routes.tsv"
  rm -f "$WORK/routes.pbf"
  # TIGER/Line's and the state DOT's names and numbers for this state's ways, and the roads only they have (ingest.py, regenerated by the
  # Ingest workflow and published under ingest/): read by tile.mjs and names.py below. A missing pointer or a file that does not match it
  # stops the build; a state the pointer does not list builds from OSM alone with a warning; INGEST=off skips it (ingest.mjs).
  node ingest.mjs fetch "$WORK" "$state"
  osmium tags-filter "$pbf" w/highway -o "$WORK/highways.pbf" --overwrite
  # Every highway way: tile.mjs keeps named ones for v1 and adds the unnamed truck classes for v2.
  osmium export "$WORK/highways.pbf" -c "$WORK/export.json" -f geojsonseq -x print_record_separator=false \
    --geometry-types=linestring -o - | node tile.mjs add "$WORK" "$state"
  # Frontage roads (frontage.py): every surface way alongside a freeway's main lanes, whatever its name. publish.mjs KIND=frontage uploads them.
  # Never fatal, as the exits: frontage.mjs finish then refuses the short set and the roads and names carry on.
  timeout 20m python3 frontage.py "$state" "$WORK/frontage" "$WORK/highways.pbf" || echo "  frontage: $state failed, skipped (roads and names carry on)" >&2
  rm -f "$WORK/highways.pbf"
  osmium tags-filter "$pbf" nwr/amenity=fuel,weighbridge,parking,car_wash nwr/highway=rest_area,services \
    -o "$WORK/places-full.pbf" --overwrite
  # Freeways, trunk roads and ramps: an unnamed scale beside one is a weigh station, elsewhere a private scale.
  osmium tags-filter "$pbf" w/highway=motorway,motorway_link,trunk,trunk_link -o "$WORK/freeways.pbf" --overwrite
  osmium export "$WORK/freeways.pbf" -c "$WORK/signs.json" -f geojsonseq -x print_record_separator=false \
    --geometry-types=linestring -o "$WORK/freeways.geojsonseq" --overwrite
  osmium export "$WORK/places-full.pbf" -c "$WORK/places.json" -f geojsonseq -x print_record_separator=false \
    --geometry-types=point,polygon -o - | node pois.mjs add "$WORK" "$state" "$WORK/freeways.geojsonseq"
  rm -f "$WORK/places-full.pbf" "$WORK/freeways.pbf" "$WORK/freeways.geojsonseq"
  # Roads signposted to a weigh station, for the stations no one has mapped as a place (pois.mjs signs).
  osmium tags-filter "$pbf" w/destination w/destination:lanes w/destination:street w/exit_to -o "$WORK/signed.pbf" --overwrite
  osmium export "$WORK/signed.pbf" -c "$WORK/signs.json" -f geojsonseq -x print_record_separator=false \
    --geometry-types=linestring -o - | node pois.mjs signs "$WORK" "$state"
  rm -f "$WORK/signed.pbf"
  # Traffic lights for "at the second light" (signals.mjs). highway=crossing pedestrian signals are not matched;
  # signals.mjs drops the crossing-only ones.
  osmium tags-filter "$pbf" n/highway=traffic_signals -o "$WORK/signals.pbf" --overwrite
  osmium export "$WORK/signals.pbf" -c "$WORK/signal-tags.json" -f geojsonseq -x print_record_separator=false \
    --geometry-types=point -o - | node signals.mjs add "$WORK"
  rm -f "$WORK/signals.pbf"
  # Road names (names.py): every name a numbered road goes by, so a permit's printed numbers read on named pavement.
  # ...and a way of any class that carries a state DOT's own number (names.py STATE_DOT_REF): PennDOT's quadrant routes are often mapped
  # residential. Mount Pleasant Road in Mount Joy Township is SR 4010 (ref:penndot, way 11949186) and residential, so the permit that starts on
  # "SR 4010" (a PA trip) found no name for it. Pennsylvania 2026-11-15: 237 more names, 11 more unsigned numbers; New York none.
  # ...and a way of any class whose other name is a county's number (names.py COUNTY_NAME): Wallahatchie Road, Montgomery County, AL is
  # residential with name_1 "County Road 83", and ALDOT prints "CO RD 83".
  osmium tags-filter "$pbf" w/highway=motorway,motorway_link,trunk,trunk_link,primary,primary_link,secondary,secondary_link,tertiary,unclassified \
    w/ref:penndot w/nysdot_ref 'w/alt_name=County*' 'w/name_1=County*' 'w/name_2=County*' r/route=road -o "$WORK/names.pbf" --overwrite
  osmium add-locations-to-ways "$WORK/names.pbf" -f opl -o - | INGEST_DIR="$WORK/ingest" python3 names.py "$state" "$WORK/names"
  # Freeway exits (exits.py): each motorway_junction node's exit number, from the same input. publish.mjs KIND=exits uploads them.
  # Never fatal: an exits failure must not stop the roads and names publish (exits.mjs finish then refuses the short set).
  osmium add-locations-to-ways "$WORK/names.pbf" -f opl -o - | python3 exits.py "$state" "$WORK/exits" \
    || echo "  exits: $state failed, skipped (roads and names carry on)" >&2
  # OSM milestones for mileposts.py (run by roads.yml after the publish), the fallback where a state's DOT publishes no mile markers. Never fatal.
  { osmium tags-filter "$pbf" n/highway=milestone -o "$WORK/milestones.pbf" --overwrite \
    && osmium export "$WORK/milestones.pbf" -c "$WORK/milestone-tags.json" -f geojsonseq -x print_record_separator=false --geometry-types=point \
      -o "$WORK/milestones/$state.geojsonseq" --overwrite; } || echo "  milestones: $state failed, skipped (roads and names carry on)" >&2
  rm -f "$WORK/milestones.pbf"
  rm -f "$WORK/names.pbf"
  [ -n "${KEEP_PBF:-}" ] || rm -f "$pbf"
  echo "  $((SECONDS - start)) s"
done

[ -z "${NO_FINISH:-}" ] || exit 0
node tile.mjs finish "$WORK"
# Truck-stop chains, CAT Scales, truck washes and the DOT parking survey (extras.mjs), merged in by finish.
node extras.mjs "$WORK"
node pois.mjs finish "$WORK"
node signals.mjs finish "$WORK"
node names.mjs finish "$WORK" "$(echo $STATES | wc -w)"
node exits.mjs finish "$WORK" "$(echo $STATES | wc -w)" || echo "exits: finish failed, no exits index this run (roads and names carry on)" >&2
node frontage.mjs finish "$WORK" "$(echo $STATES | wc -w)" || echo "frontage: finish failed, no frontage index this run (roads and names carry on)" >&2
