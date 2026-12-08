#!/usr/bin/env bash
# One state's inputs for ingest.py (the Ingest workflow's fetch jobs): Geofabrik's extract cut to highways, waterways and railways
# (.build/hw.pbf) and the Census's county zips (.build/tiger/).  ./fetch-state.sh <ST> <minutes to keep trying Geofabrik>
set -euo pipefail
cd "$(dirname "$0")"
ST=$1 WAIT=${2:-10}
name=$(grep -o "'[a-z-]*': '$ST'" designation.py | head -1 | cut -d"'" -f2)  # Geofabrik's name for the state (designation.py ABBR)
[ -n "$name" ] || { echo "::error::no Geofabrik extract for $ST"; exit 1; }
mkdir -p .build/pbf
rm -f .build/hw.from-cache
echo "$ST" > .build/state  # names the extract for cache-extracts.mjs, whatever folder the artifact lands in
get() { curl -fsSL --retry-all-errors --connect-timeout 30 --speed-limit 100000 --speed-time 60 -A "RouteAll roads build" "$@"; }
if ! get --retry 30 --retry-delay 60 --retry-max-time $((WAIT * 60)) -o .build/pbf/state.osm.pbf "https://download.geofabrik.de/north-america/us/$name-latest.osm.pbf"; then
  # Geofabrik refuses some runners' addresses outright (curl 7 in under a second). OpenStreetMap France mirrors some states by region
  # (2026-11-30: CA CO FL GA IL MI NY NC TX VA): taken only if its data is at most 3 days old. Else this job fails and fetch-again tries
  # Geofabrik from another runner.
  # Our own copy first (cache-extracts.mjs, refreshed by each Ingest run's successful downloads): the filtered extract, at most 3 days
  # old. Ingest runs monthly, so this helps a re-dispatch within 3 days of a run; older than that, the mirror below.
  cached=https://tiles.routeall.app/osm-cache/$ST-hw.pbf
  modified=$(curl -fsSI -A "RouteAll roads build" "$cached" 2>/dev/null | tr -d '\r' | sed -n 's/^[Ll]ast-[Mm]odified: //p' || true)
  if [ -n "$modified" ] && [ $(( $(date -u +%s) - $(date -u -d "$modified" +%s 2>/dev/null || echo 0) )) -le $((3 * 86400)) ] \
     && get --retry 3 --retry-delay 20 -o .build/hw.pbf "$cached" && osmium fileinfo .build/hw.pbf >/dev/null; then
    echo "::warning::Geofabrik refused $ST; using our cached extract of $modified"
    touch .build/hw.from-cache  # cache-extracts.mjs never re-uploads it: that would reset Last-Modified and keep a stale copy alive
    python3 tiger.py "$ST" .build/tiger
    exit 0
  fi
  echo "::warning::Geofabrik refused $ST and no fresh cached extract; trying the OpenStreetMap France mirror"
  got=
  for region in us-northeast us-south us-midwest us-west; do
    if get --retry 3 --retry-delay 20 -o .build/pbf/state.osm.pbf "https://download.openstreetmap.fr/extracts/north-america/$region/$name-latest.osm.pbf"; then got=$region; break; fi
  done
  [ -n "$got" ] || { echo "::error::no extract for $ST from Geofabrik or the mirror"; exit 1; }
  stamp=$(osmium fileinfo -g header.option.osmosis_replication_timestamp .build/pbf/state.osm.pbf)
  age=$(( $(date -u +%s) - $(date -u -d "$stamp" +%s 2>/dev/null || echo 0) ))
  { [ -n "$stamp" ] && [ "$age" -le $((3 * 86400)) ]; } \
    || { rm -f .build/pbf/state.osm.pbf; echo "::error::the mirror's $ST extract is from '$stamp', not within 3 days"; exit 1; }
  echo "  $ST from the mirror ($got), data of $stamp"
fi
osmium tags-filter .build/pbf/state.osm.pbf w/highway w/waterway w/railway -o .build/hw.pbf --overwrite  # water and rail: no link crosses them
rm -f .build/pbf/state.osm.pbf
python3 tiger.py "$ST" .build/tiger
