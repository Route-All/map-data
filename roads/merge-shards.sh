#!/usr/bin/env bash
# Joins the Roads workflow's shard work folders (build.sh NO_FINISH=1, one per runner) into one work folder for
# FINISH_ONLY=1 build.sh. Every per-state output is appended (tile.mjs raw/raw2 and routed.jsonl, pois-raw, signs.jsonl,
# signals-raw.csv, sources.txt) or one file per state (names, exits, frontage, milestones, ingest), so a file two shards both
# wrote is concatenated, unless both copies are the same bytes (build.sh's tag lists, the ingest pointer): then it is kept once.
#   roads/merge-shards.sh <work> <shard.tar.zst> ...      each archive is deleted once unpacked (disk)
set -euo pipefail
work=$1; shift
mkdir -p "$work"
for archive in "$@"; do
  tmp=$(mktemp -d "$work/.shard.XXXXXX")
  tar --zstd -xf "$archive" -C "$tmp"
  rm -f "$archive"
  (cd "$tmp" && find . -type f) | while IFS= read -r f; do
    if [ ! -e "$work/$f" ]; then
      mkdir -p "$(dirname "$work/$f")"; mv "$tmp/$f" "$work/$f"
    elif ! cmp -s "$tmp/$f" "$work/$f"; then
      cat "$tmp/$f" >> "$work/$f"
    fi
  done
  rm -rf "$tmp"
  echo "merged $(basename "$archive")"
done
