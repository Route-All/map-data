# Local fast roads build

The daily path is GitHub `roads.yml`. Use this only in an emergency (the workflow is down or too slow for a fix that must go out) or to
catch up after missed runs. It runs `build.sh`'s per-state loop 3 states at a time on this Mac, then the same finish and publish steps.

| File | What |
|---|---|
| `parbuild.sh` | Cuts `build.sh` into a per-state part and a finish part, runs P states in parallel (biggest first, each once), merges, finishes once |
| `merge.py` | Merges the per-state outputs in `build.sh`'s state order, byte for byte; stops on any file it does not know |
| `equiv.sh` | Builds the same states with `build.sh` and with `parbuild.sh` and diffs every output |
| `mkstore.mjs` | Makes a `STORE_DIR` from downloaded Ingest artifacts (`INGEST_LOCAL=<dir of ST.json.gz>`) |
| `golive.sh` | `build`, then `publish` in `roads.yml`'s order, then `verify.mjs` (built buildId = live buildId) |
| `bin/timeout` | GNU `timeout` stand-in (macOS has none; without it frontage fails every state) |

## Commands

```bash
# 1. Prove parallel = sequential on a few small states (INGEST=off). Must print IDENTICAL.
T=/scratch/equiv roads/local/equiv.sh "delaware district-of-columbia rhode-island" 3

# 2. Build all states (INGEST=on, reads the live ingest pointer).
WORK=/scratch/roads roads/local/golive.sh build

# 3. Publish (writes live tiles; only with the owner's go-ahead).
WORK=/scratch/roads R2_ENV=/path/to/r2.env roads/local/golive.sh publish
```

`R2_ENV` is a file with `R2_S3_ENDPOINT=`, `R2_ACCESS_KEY_ID=` and `R2_SECRET_ACCESS_KEY=` lines (mode 600, outside the repo).

## Traps

- **Bash 3.2.** macOS `/bin/bash` is 3.2: an apostrophe inside `${var:?...}` or a `$(...)` inside a `case` arm breaks the parse. Run
  `/bin/bash -n` on any edit.
- **One heavy job at a time.** A full build is hours of osmium and Python at 3 states wide. Nothing else heavy (another build, Xcode,
  Gradle, the simulator or emulator) runs beside it. Claim it in `~/.dev-claims/` and stop it when done.
- **R2 keys are never printed.** No `set -x`, no `env`, no echo of the env file; `golive.sh` only sources it.
- **build.sh changed?** `parbuild.sh` refuses to run if the lines it cuts at moved, and `merge.py` refuses an output file it has not
  classed. Rerun `equiv.sh` after either is updated.
