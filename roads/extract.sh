#!/usr/bin/env bash
# One state's whole OpenStreetMap extract, for build.sh and names-only.sh.   ./extract.sh <geofabrik-name> <out.pbf>
# A stalled transfer (under 100 KB/s for a minute) is abandoned and retried rather than left to hang the job until GitHub kills it.
# Geofabrik refuses some runners outright (curl 7 in under a second, 2026-12-02 shard 6): keep trying for up to 15 min, as ingest's
# fetch-state.sh. Still refused after that (2026-12-07 shard 8, Georgia): OpenStreetMap France's mirror of the whole extract, taken only
# when its data is at most 3 days old. The ingest's cached copy is cut to highways (no relations or places), so it cannot stand in here.
set -euo pipefail
state=$1 pbf=$2
curl -fsSL --retry 30 --retry-delay 30 --retry-max-time 900 --retry-all-errors --connect-timeout 30 \
  --speed-limit 100000 --speed-time 60 -A "RouteAll roads build" -o "$pbf" \
  "https://download.geofabrik.de/north-america/us/$state/$state-latest.osm.pbf" && exit 0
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
