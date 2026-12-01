#!/usr/bin/env bash
# Local go-live of the roads build: roads.yml's steps, with the per-state build run in parallel (parbuild.sh, proven byte-equal by equiv.sh).
#   WORK=/scratch/roads roads/local/golive.sh build                  parallel build, INGEST=on (reads ingest/current.json from tiles.routeall.app)
#   WORK=/scratch/roads R2_ENV=~/r2.env roads/local/golive.sh publish  publish every kind in roads.yml's order, then check live
# R2_ENV: a file of R2_S3_ENDPOINT= / R2_ACCESS_KEY_ID= / R2_SECRET_ACCESS_KEY= lines. Sourced, never printed; only publish reads it.
# STATES (default build.sh's list), P (parallel states, default 3), PBF_CACHE as parbuild.sh.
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

case "${1:-}" in
build)
  time bash "$L/parbuild.sh" "$STATES" "$P"
  node boundaries.mjs "$WORK"
  node crossings.mjs "$WORK" || echo "WARN route crossings not built"
  rm -rf "$WORK/bridges" "$WORK/bridges.json"; python3 bridges.py "$WORK" || echo "WARN bridges build failed"
  rm -rf "$WORK/mileposts" "$WORK/mileposts.json"; python3 mileposts.py "$WORK" || echo "WARN mileposts build failed"
  ;;
publish)
  load_keys
  node publish.mjs && KIND=pois node publish.mjs
  KIND=roads2 node publish.mjs && KIND=boundaries node publish.mjs
  KIND=signals node publish.mjs
  KIND=names node publish.mjs
  [ -f "$WORK/exits.json" ] && KIND=exits node publish.mjs || echo "WARN exits publish skipped/failed"
  [ -f "$WORK/frontage.json" ] && KIND=frontage node publish.mjs || echo "WARN frontage publish skipped/failed"
  [ -f "$WORK/bridges.json" ] && KIND=bridges node publish.mjs || echo "WARN bridges publish skipped/failed"
  [ -f "$WORK/mileposts.json" ] && KIND=mileposts node publish.mjs || echo "WARN mileposts publish skipped/failed"
  node "$L/verify.mjs" "$WORK"
  ;;
*) echo "usage: golive.sh build|publish"; exit 2;;
esac
