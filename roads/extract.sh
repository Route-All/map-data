#!/usr/bin/env bash
# One state's whole OpenStreetMap extract, for build.sh, names-only.sh, rail.py and bridges_validate.py.   ./extract.sh <geofabrik-name> <out.pbf>
# A stalled transfer (under 100 KB/s for a minute) is abandoned and retried rather than left to hang the job until GitHub kills it.
# Geofabrik refuses some runners outright: curl 7 in under a second, for every state on that runner (2026-12-02 shard 6; 2026-12-14 rail
# run 49402222399 shards 6 and 7). Retrying that runner never helped, and the shard's other states were refused too, ~18 min each. So the
# connection is probed first, 6 tries over ~75 s: refused every time means this runner is refused. Then OpenStreetMap France's mirror when
# it lists the state (10 states, 2026-12-14), else exit 75 at once, so the caller stops the whole shard and the workflow's *-again job
# takes a fresh runner. A connection that opens goes on to the 15-min retry below, for real network hiccups (2026-12-07 shard 8, Georgia).
# The mirror's copy is taken only when its data is at most 3 days old. The ingest's cached copy is cut to highways (no relations or
# places), so it cannot stand in here.
#   GEOFABRIK=<base url> overrides download.geofabrik.de (a closed port, to try the refused path).
set -euo pipefail
state=$1 pbf=$2
REFUSED=75 # EX_TEMPFAIL: this runner, not the state; rail.py and the build scripts stop the shard on it
base=${GEOFABRIK:-https://download.geofabrik.de}
url="$base/north-america/us/$state/$state-latest.osm.pbf"
mirror=https://download.openstreetmap.fr/extracts/north-america

refused=1
for try in 1 2 3 4 5 6; do
  rc=0; curl -sSI -o /dev/null --connect-timeout 30 -A "RouteAll roads build" "$url" || rc=$?
  [ "$rc" = 7 ] || { refused=; break; }
  [ "$try" = 6 ] || sleep 15
done

if [ -z "$refused" ]; then
  curl -fsSL --retry 30 --retry-delay 30 --retry-max-time 900 --retry-all-errors --connect-timeout 30 \
    --speed-limit 100000 --speed-time 60 -A "RouteAll roads build" -o "$pbf" "$url" && exit 0
  echo "::warning::Geofabrik's $state download failed for 15 min; trying the OpenStreetMap France mirror"
else
  echo "::warning::Geofabrik refuses this runner (curl 7 on 6 tries over ~75 s)"
fi

# The mirror carries a few states by region: read its listings rather than ask for files it does not have.
fail=1; [ -z "$refused" ] || fail=$REFUSED # refused: another runner may reach Geofabrik, so the shard stops for one
got=
for region in us-northeast us-south us-midwest us-west; do
  listing=$(curl -fsS --retry 2 --retry-delay 10 --connect-timeout 30 -A "RouteAll roads build" "$mirror/$region/" || true)
  [[ "$listing" == *"\"$state-latest.osm.pbf\""* ]] && { got=$region; break; }
done
if [ -z "$got" ]; then
  rm -f "$pbf"
  echo "::error::no extract for $state from Geofabrik, and the mirror has none (exit $fail)"; exit $fail
fi
curl -fsSL --retry 3 --retry-delay 20 --retry-all-errors --connect-timeout 30 --speed-limit 100000 --speed-time 60 -A "RouteAll roads build" \
  -o "$pbf" "$mirror/$got/$state-latest.osm.pbf" || { rm -f "$pbf"; echo "::error::the mirror's $state download failed"; exit $fail; }
stamp=$(osmium fileinfo -g header.option.osmosis_replication_timestamp "$pbf")
# An extract without a timestamp is never taken as fresh (an empty stamp would read as today), and a refused file is removed so a
# KEEP_PBF rerun cannot reuse it unchecked.
{ [ -n "$stamp" ] && [ $(( $(date -u +%s) - $(date -u -d "$stamp" +%s 2>/dev/null || echo 0) )) -le $((3 * 86400)) ]; } \
  || { rm -f "$pbf"; echo "::error::the mirror's $state extract is from '$stamp', not within 3 days"; exit $fail; }
echo "  $state from the mirror ($got), data of $stamp"
