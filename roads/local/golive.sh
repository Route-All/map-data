#!/usr/bin/env bash
# Local go-live of the roads build: roads.yml's steps, with the per-state build run in parallel (parbuild.sh, proven byte-equal by equiv.sh).
#   WORK=/scratch/roads roads/local/golive.sh build                  parallel build, INGEST=on (reads ingest/current.json from tiles.routeall.app)
#   WORK=/scratch/roads R2_ENV=~/r2.env roads/local/golive.sh publish  publish every kind in roads.yml's order, then check live
# R2_ENV: a file of R2_S3_ENDPOINT= / R2_ACCESS_KEY_ID= / R2_SECRET_ACCESS_KEY= lines. Sourced, never printed; only publish reads it.
# STATES (default build.sh's list), P (parallel states, default 3), PBF_CACHE as parbuild.sh.
# Build gate: build removes $WORK/golive-built first and writes it (state count, buildId) as its last step. Publish refuses without it,
# when build.json has another buildId, or with fewer than 51 states unless PARTIAL_OK=1.
# Bash 3.2 (macOS /bin/bash) safe: no apostrophes inside ${var:?...}, no $(...) inside case arms.
set -euo pipefail
L=$(cd "$(dirname "$0")" && pwd); ROADS=$(cd "$L/.." && pwd)
: "${WORK:?set WORK to the build output dir}"
mkdir -p "$WORK"; WORK=$(cd "$WORK" && pwd)
export WORK KEEP_PBF=1 INGEST=on PATH="$L/bin:$PATH"
STATES=${STATES:-$(awk '/^STATES=/{f=1} f{print} f&&/"}$/{exit}' "$ROADS/build.sh" | sed -e 's/^STATES=[$]{STATES:-"//' -e 's/"}$//' | xargs)}
P=${P:-3}
cd "$ROADS"

load_keys() {
  : "${R2_ENV:?set R2_ENV to the env file holding the R2 keys}"
  set -a; . "$R2_ENV"; set +a
  : "${R2_S3_ENDPOINT:?R2_ENV has no R2_S3_ENDPOINT}" "${R2_ACCESS_KEY_ID:?R2_ENV has no R2_ACCESS_KEY_ID}"
  : "${R2_SECRET_ACCESS_KEY:?R2_ENV has no R2_SECRET_ACCESS_KEY}"
}

# Publish gate (outside the case: bash 3.2 cannot parse $(...) inside a case arm).
gate() {
  [ -f "$MARK" ] || { echo "golive: no $MARK: run golive.sh build to the end first" >&2; exit 1; }
  local n id now
  read -r n id < "$MARK"
  now=$(node -p "require('$WORK/build.json').buildId")
  [ "$id" = "$now" ] || { echo "golive: $MARK is for build $id, build.json is $now: rebuild" >&2; exit 1; }
  if [ "$n" -lt 51 ] && [ "${PARTIAL_OK:-}" != 1 ]; then echo "golive: build has $n states, not 51 (PARTIAL_OK=1 to publish it anyway)" >&2; exit 1; fi
  echo "golive: publishing build $id ($n states)"
}
mark() { printf '%s %s\n' "$(echo $STATES | wc -w | tr -d ' ')" "$(node -p "require('$WORK/build.json').buildId")" > "$MARK"; }
MARK=$WORK/golive-built

case "${1:-}" in
build)
  rm -f "$MARK"
  time bash "$L/parbuild.sh" "$STATES" "$P"
  node boundaries.mjs "$WORK"
  node crossings.mjs "$WORK" || echo "WARN route crossings not built"
  mark
  ;;
publish)
  gate
  load_keys
  node publish.mjs && KIND=pois node publish.mjs
  KIND=roads2 node publish.mjs && KIND=boundaries node publish.mjs
  KIND=signals node publish.mjs
  KIND=names node publish.mjs
  [ -f "$WORK/exits.json" ] && KIND=exits node publish.mjs || echo "WARN exits publish skipped/failed"
  [ -f "$WORK/frontage.json" ] && KIND=frontage node publish.mjs || echo "WARN frontage publish skipped/failed"
  # Bridges and mileposts read the live boundaries pointer, so they are built here, after the boundaries publish (as roads.yml).
  rm -rf "$WORK/bridges" "$WORK/bridges.json"
  python3 bridges.py "$WORK" && [ -f "$WORK/bridges.json" ] && KIND=bridges node publish.mjs || echo "WARN bridges build/publish skipped/failed"
  rm -rf "$WORK/mileposts" "$WORK/mileposts.json"
  python3 mileposts.py "$WORK" && [ -f "$WORK/mileposts.json" ] && KIND=mileposts node publish.mjs || echo "WARN mileposts build/publish skipped/failed"
  node "$L/verify.mjs" "$WORK"
  ;;
*) echo "usage: golive.sh build|publish"; exit 2;;
esac
