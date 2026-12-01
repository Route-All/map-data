#!/usr/bin/env bash
# equiv.sh [states] [P]: build.sh sequentially into $T/A, parbuild.sh into $T/B, same downloads, INGEST=off; diff every output.
#   T=/scratch/equiv roads/local/equiv.sh "delaware district-of-columbia rhode-island" 3      REUSE_A=1 keeps the last sequential build
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
command -v timeout >/dev/null || export PATH="$HERE/bin:$PATH"  # macOS has no timeout: frontage.py would fail every state
ROADS=${ROADS:-$(cd "$HERE/.." && pwd)}
STATES=${1:-"delaware district-of-columbia rhode-island"} P=${2:-3}
: "${T:?set T to a scratch dir outside the repo}"
export INGEST=off KEEP_PBF=1
mkdir -p "$T/pbf"; T=$(cd "$T" && pwd); rm -rf "$T/B" "$T/B.par"
if [ -z "${REUSE_A:-}" ]; then
  rm -rf "$T/A"; mkdir -p "$T/A"; ln -s "$T/pbf" "$T/A/pbf"
  s=$SECONDS; STATES="$STATES" WORK="$T/A" bash "$ROADS/build.sh" > "$T/A.log" 2>&1; echo "A sequential: $((SECONDS - s)) s"
fi
s=$SECONDS; ROADS="$ROADS" PBF_CACHE="$T/pbf" WORK="$T/B" "$HERE/parbuild.sh" "$STATES" "$P" > "$T/B.log" 2>&1; echo "B parallel:   $((SECONDS - s)) s"
# Build ids and times are the only thing allowed to differ: blank them in the JSON pointers, then diff the trees byte for byte.
norm() { sed -E 's/"(buildId|builtAt)": ?"[^"]*"/"\1":"X"/g' "$1"; }
fail=0
diff -rq -x pbf -x '*.json' "$T/A" "$T/B" || fail=1
for f in $(cd "$T/A" && find . -name '*.json' -not -path './pbf/*' | sort) $(cd "$T/B" && find . -name '*.json' -not -path './pbf/*' | sort); do
  [ -e "$T/A/$f" ] && [ -e "$T/B/$f" ] || { echo "only in one: $f"; fail=1; continue; }
  cmp -s <(norm "$T/A/$f") <(norm "$T/B/$f") || { echo "differs: $f"; diff <(norm "$T/A/$f") <(norm "$T/B/$f") | head -5; fail=1; }
done
echo "files: A $(cd "$T/A" && find . -type f -not -path './pbf/*' | wc -l), B $(cd "$T/B" && find . -type f -not -path './pbf/*' | wc -l)"
[ $fail = 0 ] && echo "IDENTICAL (except buildId/builtAt)" || { echo "DIFFERENT"; exit 1; }
