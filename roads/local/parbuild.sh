#!/usr/bin/env bash
# Parallel roads build: build.sh's per-state loop body, P states at a time, each in its own WORK, then merged in build.sh's state order
# and build.sh's finish steps run once. Output equals a sequential `roads/build.sh` (diffed by equiv.sh).
#   WORK=/abs/out roads/local/parbuild.sh "delaware rhode-island" 3
#   roads/local/parbuild.sh --order "delaware texas"     print the build order and stop (tests/parbuild-order.test.mjs)
# env: WORK (merged output, required)  ROADS (roads/ dir, default this checkout's)  PAR (per-state dirs, default $WORK.par)
#      PBF_CACHE (default $PAR/pbf)  KEEP_PBF, INGEST=off as build.sh;  INGEST_LOCAL=<dir of ST.json.gz> reads ingest files from disk
#      (mkstore.mjs -> STORE_DIR)
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)

# Biggest first, so the long ones do not start last (merge order is still $STATES). Each state once: the dedupe covers both lists.
order_states() {
  { for s in texas california florida new-york pennsylvania georgia north-carolina ohio michigan illinois virginia; do
      case " $1 " in *" $s "*) echo "$s";; esac
    done
    for s in $1; do echo "$s"; done
  } | awk '!seen[$0]++'
}
if [ "${1:-}" = --order ]; then order_states "$(echo ${2:?states} | xargs)"; exit 0; fi

command -v timeout >/dev/null || export PATH="$HERE/bin:$PATH"  # macOS has no timeout: frontage.py would fail every state
ROADS=${ROADS:-$(cd "$HERE/.." && pwd)}
STATES=$(echo ${1:?states} | xargs) P=${2:-3}
: "${WORK:?set WORK}"; mkdir -p "$WORK"; WORK=$(cd "$WORK" && pwd)
# WORK is emptied (all but pbf/) before the merge: only an empty dir or an earlier build's output (sources.txt) may be used.
if [ -n "$(ls -A "$WORK" | grep -vx pbf || true)" ] && [ ! -f "$WORK/sources.txt" ]; then
  echo "parbuild: $WORK is not empty and holds no earlier build (sources.txt): refusing to wipe it" >&2; exit 1
fi
PAR=${PAR:-$WORK.par}; PBF_CACHE=${PBF_CACHE:-$PAR/pbf}
mkdir -p "$PAR" "$PBF_CACHE"; PBF_CACHE=$(cd "$PBF_CACHE" && pwd)

# Cut build.sh (unchanged commands): setup + loop = perstate.sh (run with one state), the lines after the loop = finish.sh.
CD='cd "$(dirname "$0")"'
grep -qxF "$CD" "$ROADS/build.sh" && grep -qx 'for state in $STATES; do' "$ROADS/build.sh" && grep -qx 'done' "$ROADS/build.sh" \
  || { echo "parbuild: build.sh no longer has the lines it is cut at" >&2; exit 1; }
awk -v cd="$CD" -v r="cd \"$ROADS\"" '$0==cd{print r; next} {print} /^done$/{exit}' "$ROADS/build.sh" > "$PAR/perstate.sh"
awk -v cd="$CD" -v r="cd \"$ROADS\"" 'NR==1||/^set -euo pipefail$/{print} $0==cd{print r} f{print} /^done$/{f=1}' "$ROADS/build.sh" > "$PAR/finish.sh"

if [ -n "${INGEST_LOCAL:-}" ]; then export STORE_DIR="$PAR/store"; node "$HERE/mkstore.mjs" "$INGEST_LOCAL" "$STORE_DIR"; fi

order_states "$STATES" > "$PAR/order"
export PAR PBF_CACHE
start=$SECONDS
# xargs runs as its own process group (set -m): a failing state kills that group, so its siblings stop at once instead of running on
# for hours; Ctrl-C or parbuild exiting early kills it too.
set -m
xargs -P "$P" -n1 bash -c '
  s=$1; d="$PAR/$s"; rm -rf "$d"; mkdir -p "$d"; ln -s "$PBF_CACHE" "$d/pbf"
  t=$SECONDS; if STATES=$s WORK="$d" bash "$PAR/perstate.sh" > "$PAR/$s.log" 2>&1; then echo "  $s $((SECONDS - t)) s"
  else echo "parbuild: $s FAILED (tail $PAR/$s.log):" >&2; tail -20 "$PAR/$s.log" >&2; kill -TERM 0; exit 255; fi' _ < "$PAR/order" &
xpid=$!
trap 'kill -TERM -$xpid 2>/dev/null || true' INT TERM EXIT
wait $xpid || { echo "parbuild: a state failed; the other state builds were stopped" >&2; exit 1; }
trap - INT TERM EXIT; set +m
echo "per-state: $((SECONDS - start)) s"

# Empty WORK except a pbf cache, then merge (moves files out of $PAR) and finish once.
find "$WORK" -mindepth 1 -maxdepth 1 ! -name pbf -exec rm -rf {} +
python3 -I "$HERE/merge.py" "$WORK" "$PAR" $STATES
STATES="$STATES" WORK="$WORK" bash "$PAR/finish.sh"
echo "total: $((SECONDS - start)) s"
