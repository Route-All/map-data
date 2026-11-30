#!/usr/bin/env bash
# One state's inputs for ingest.py (the Ingest workflow's fetch jobs): Geofabrik's extract cut to highways, waterways and railways
# (.build/hw.pbf) and the Census's county zips (.build/tiger/).  ./fetch-state.sh <ST> <minutes to keep trying Geofabrik>
set -euo pipefail
cd "$(dirname "$0")"
ST=$1 WAIT=${2:-10}
name=$(grep -o "'[a-z-]*': '$ST'" designation.py | head -1 | cut -d"'" -f2)  # Geofabrik's name for the state (designation.py ABBR)
[ -n "$name" ] || { echo "::error::no Geofabrik extract for $ST"; exit 1; }
mkdir -p .build/pbf
curl -fsSL --retry 30 --retry-all-errors --retry-delay 60 --retry-max-time $((WAIT * 60)) --connect-timeout 30 --speed-limit 100000 --speed-time 60 \
  -A "RouteAll roads build" -o .build/pbf/state.osm.pbf "https://download.geofabrik.de/north-america/us/$name-latest.osm.pbf"
osmium tags-filter .build/pbf/state.osm.pbf w/highway w/waterway w/railway -o .build/hw.pbf --overwrite  # water and rail: no link crosses them
rm -f .build/pbf/state.osm.pbf
python3 tiger.py "$ST" .build/tiger
