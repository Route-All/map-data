# RouteAll map data

The jobs that build the public map data used by the RouteAll app: road geometry, truck-relevant
places, live road work and weekly fuel prices. Everything here is built from open data and
published, unchanged in meaning, at `https://tiles.routeall.app`.

This repository holds builder code and scheduled workflows only. It holds no app code, no user or
driver data, and no credentials.

## What is published

| Data | Paths | Built from | Schedule |
| --- | --- | --- | --- |
| Road tiles | `roads/current.json` → `roads/<buildId>/tiles/<row>_<col>.bin` | OpenStreetMap (Geofabrik US state extracts) | Daily check; rebuilt within 24 h of a newer extract |
| Places (truck stops, fuel, rest areas, weigh stations) | `pois/current.json` → `pois/<buildId>/…` | OpenStreetMap, All The Places (CC0), US DOT NTAD Truck Stop Parking | With the roads |
| Traffic signals | `signals/current.json` → `signals/v1/<buildId>/<row>_<col>.json` (format: `format/signals.md`) | OpenStreetMap (Geofabrik US state extracts) | With the roads |
| Road work and closures | `events/v2/current.json` → `events/v2/manifests/…` → `events/v2/objects/<sha256>.json` (and the older `events/current.json` + `events/t/…`) | USDOT WZDx feed registry (US feeds only; a feed outside the US, such as Quebec City, is skipped and reported), state WZDx feeds, Caltrans Lane Closure System, PennDOT's RCRS | Hourly |
| Fuel prices | `fuel/current.json` | U.S. Energy Information Administration | Weekly |
| Road tiles v2 (class, one-way, restrictions) | `roads/v2/current.json` → `roads/v2/<buildId>/manifest.json` (one entry per 2° block) → `roads/v2/blocks/<sha256>.json` (each tile's place, size and SHA-256) → byte ranges of `roads/v2/packs/<sha256>.bin` (road tile v3, `format/roadTile.mjs`). Builds before schema 3 list `roads/v2/objects/<sha256>.bin` directly | OpenStreetMap (Geofabrik US state extracts) | With the roads |
| Ingest (every road and every name and number TIGER/Line and the state DOTs give it) | `ingest/current.json` → `ingest/<TIGER year>/<ST>.json.gz` (format: `roads/ingest.py`) | U.S. Census Bureau TIGER/Line roads, each state DOT's route network (`roads/dot-recipes/`), matched to OpenStreetMap | By hand (`ingest.yml`), once a year when TIGER/Line publishes; the daily road build reads it |
| Junction index (where two roads meet, numbered roads' state-line crossings; read by the permit reader) | `junctions/v1/current.json` → `junctions/v1/<buildId>/manifest.json` → `junctions/v1/objects/<sha256>.json.gz` (per state: one crossings object and up to 64 buckets of road pairs; keys: `format/junctionKeys.mjs`, builder: `roads/junctions.mjs`) | The published road tiles v2 and state boundaries (OpenStreetMap, TIGER/Line) | By hand: `node junctions.mjs <work>`, then `KIND=junctions WORK=<work> node publish.mjs` |
| State boundaries | `boundaries/v1/current.json` → `boundaries/v1/<buildId>/manifest.json` → `boundaries/v1/objects/<sha256>.json.gz` | U.S. Census Bureau TIGER/Line states | With the roads |
| Bridges (clearances, width, load rating, posting, status) | `bridges/current.json` → `bridges/v1/<buildId>/<ST>.json.gz` (fields: `roads/bridges.py`) | FHWA National Bridge Inventory, highway bridges (yearly file) | Checked with the roads; rebuilt when FHWA publishes a new file |
| Mileposts (mile markers / reference posts) | `mileposts/current.json` → `mileposts/v1/<buildId>/<ST>.json.gz` (fields and sources: `roads/mileposts.py`) | State DOT milepost layers (44 states: open terms in CA, HI, IA, ID, IN, KY, MA, MI, MN, NM, OH, OR, SD, UT, WA; CC BY-SA 4.0 in CO, its markers shared under the same licence; a disclaimer only in AZ, DE, GA, IL, KS, LA, MD, ME, MO, MT, NC, ND, NH, NJ, NV, TN, VA, VT, WI, WV, WY, published on the owner's decision of 2026-12-18; no terms stated in OK and SC, published on the owner's decision of 2026-12-21; TX and PA), FHWA HPMS 2024 on every route a DOT layer has no markers on (Interstates only in Texas; checked per route against known markers and exits), OpenStreetMap milestones; posts of a shared stretch also carry the other number (`roads/shared-posts.json`) | Checked with the roads; a layer with an edit date (KY) is downloaded again only when it changes, the others every run |
| Railroad crossings (warning devices, low ground clearance signs, trains a day, storage distance, emergency number) | `rail/current.json` → `rail/v1/<buildId>/<ST>.json.gz` (fields: `roads/rail.py`) | FRA Highway-Rail Crossing Inventory (open public highway crossings at grade), OpenStreetMap level crossings | Monthly (`rail.yml`, 10 parallel jobs like the bridges) |

Publication order is always content first, then the version's manifest, then the `current.json`
pointer last, so a reader never sees a pointer to data that is not there yet. Content objects
under `events/v2/objects/` are named by their SHA-256 and never change. Manifests are kept for at
least 35 days. Each road-work manifest says, per feed and per tile, whether the data is
`complete`, `partial` or `unavailable`: an empty `complete` area means nothing was reported, an
`unavailable` one means it could not be checked.

## Attribution and licences

- **OpenStreetMap.** Road, place and traffic-signal data © OpenStreetMap contributors, available under the
  [Open Database License (ODbL) 1.0](https://opendatacommons.org/licenses/odbl/). The road, place
  and signal tiles are a derived database and are published under the same licence. Any display of
  this data must credit "© OpenStreetMap contributors".
- **Extra places.** [All The Places](https://www.alltheplaces.xyz/) (CC0) and the U.S. DOT NTAD
  Truck Stop Parking dataset (public domain).
- **Road work.** From the public feeds of the U.S. Department of Transportation's
  [WZDx registry](https://data.transportation.gov/) and the state agencies listed in each
  manifest's `feeds`, and from Caltrans. Shown as the agencies report it; not a routing or
  clearance guarantee.
- **Fuel prices.** U.S. Energy Information Administration (public domain).
- **Bridges.** FHWA National Bridge Inventory, https://www.fhwa.dot.gov/bridge/nbi.cfm (U.S. government work,
  public domain). NBI coordinates can be hundreds of metres off, and a bridge missing from the file is not proof
  that none is there; not a clearance guarantee.
- **Mileposts.** From each state DOT's open milepost or reference-post layer, credited in every state file's `sources`
  (`roads/mileposts.py` SOURCES names the layer and its terms page: CC0 Kentucky, CC BY 4.0 Iowa, public domain Massachusetts and Ohio,
  no restrictions Michigan, Minnesota with MnDOT's disclaimer carried in every file as its terms require, Colorado CC BY-SA 4.0 (the Colorado file's DOT markers are shared under the
  same licence), the others open with the agency's disclaimer and credit; a layer whose terms could not be found is not published), and OpenStreetMap `highway=milestone` nodes (ODbL 1.0; a state file
  holding any, `src` "osm", is a derived database under the same licence). Markers can be missing or moved; not a survey.
- **Ingest.** U.S. Census Bureau TIGER/Line roads (public domain; source: U.S. Census Bureau, TIGER/Line Shapefiles) and each state
  DOT's own route layer (`roads/dot-recipes/<ST>.json` names it; the owner approved every state's, restricted and disclaimer-only ones
  included, 2026-11-30), matched to OpenStreetMap (ODbL 1.0). Their names and numbers appear in the road tiles (v2) and road names.
- **State boundaries.** Derived from U.S. Census Bureau TIGER/Line Shapefiles (public domain);
  source: U.S. Census Bureau, TIGER/Line Shapefiles.

## Layout

- `roads/` — the builders (`build.sh`, `tile.mjs`, `pois.mjs`, `signals.mjs`, `events.mjs`, `fuel.mjs`), the one
  publisher (`publish.mjs`, `events.mjs`), the storage adapter (`store.mjs`), the Geofabrik check
  (`source-check.mjs`), the freshness check (`freshness.mjs`) and tests.
- `.github/workflows/` — `roads.yml` (daily), `road-work.yml` (hourly at :17), `fuel.yml` (weekly),
  `freshness.yml` (every 3 h), `keepalive.yml` (monthly), `test.yml` (unit tests on every pull request).

## Running by hand

Node 22. Every publisher writes to a folder when given one, and never needs credentials for that:

```bash
cd roads && npm ci
node events.mjs /tmp/out                  # road work into /tmp/out/events/...
STATES=delaware ./build.sh                # one state's road and place tiles into .build (needs osmium)
STORE_DIR=/tmp/out node publish.mjs       # publish that build into /tmp/out
node freshness.mjs                        # check the published data's age; exits 1 with ALERT lines
npm test
```

## Ingest everything

Owner, 2026-11-30: every road a car can drive, in every state, with every name and number any source gives it. OSM way 12640110 near
Ville Platte, LA is "Whiteville Road", LA 29; LaDOTD and the Census call it Cabot Rd, LA 3247, and a permit printing "LA-3247 > Cabot Rd"
could not be built.

- `roads/ingest.py <ST>` reads the state's OSM highways, every county's TIGER/Line roads (all classes a vehicle can use, named or not:
  S1100 S1200 S1400 S1500 S1630 S1640 S1730 S1740 S1750 S1780) and the DOT's route network, matches them line to line (a way takes a
  source's name or number where at least half its length lies within 25 m of that source's line, running the same way; a name also
  where it runs 200 m of it), and writes `<ST>.json.gz`: per OSM way the names and numbers its own `name` / `ref` lack, and the roads no
  OSM way covers as new ways (negative ids, joined to OSM at their ends and to each other at TIGER's shared nodes). A TIGER line drawn
  up to 60 m off an OSM way (60-150 m beside a way no TIGER line follows) is that way, and gives it its names. An Interstate or parkway
  never numbers a local street beside it. Since 2026-12-01 (a Google check found 19 of 76 additions wrong) a number needs its line along
  80% of the way and never contradicts OSM's own; a named way takes only its own name spelled another way, or another name when a DOT
  number agrees; an unnamed way takes a street name only from a TIGER road line along 80% of it, and never a service road, track or median
  crossing. A county number needs two sources, and every TIGER name two National Address Database addresses on it nearest the way
  (`NAD_DIR/<ST>.csv.gz` from `roads/nad.py extract`; no file, no TIGER names). Thresholds and rules: the file's docstring. It works in 0.25-degree blocks spooled to disk
  (Louisiana: 8 minutes, 0.5 GB), so every state fits a 7 GB runner.
- `.github/workflows/ingest.yml` (by hand: a state list or "all", the TIGER year, and `publish`; off is a dry run) runs it one job per
  state, 20 at a time, each with its coverage (`<ST>.coverage.json`: the audit's road-missing / name-missing points and how many are now
  routed or named), prints one table of every state, and with `publish` on publishes with (or, with `from_run`, publishes an earlier
  run's per-state files, built from the same commit, in minutes)
  `KIND=ingest node publish.mjs`: `ingest/<year>/<ST>-<sha256>.json.gz` (named by content, never overwritten), then
  `ingest/current.json` (each state's path, size, SHA-256 and counts) last. A state whose counts fall more than a fifth below the live
  file's is refused (`INGEST_SHRINK_OK=1` overrides). Then it starts the Roads build with `force`, so the tiles carry it the same hour.
- New ways are stored in the ingest file (TIGER-only ones `"unverified"`, with the reason) but none reaches the tiles for now (owner,
  2026-11-30: the DOT-backed ones checked were DOT lines drawn 40-100 m off roads OSM has). `tile.mjs` ROUTE_NEW_WAYS turns them back on
  once a "same ref within 100 m" duplicate check exists. Only names and numbers on OSM's own ways are routed.
- The daily build reads the ingest only while the repository variable `INGEST` is `on`.
  TIGER is ~6 GB of county zips a year, so the daily build never downloads it.
- The daily build (`build.sh`) fetches each state's file (`node ingest.mjs fetch`, checked against the pointer, three tries; from
  `STORE_DIR` when set). A missing pointer, an unlisted state or a mismatched file FAILS the build; `INGEST=off` builds from OSM alone
  (needed until the first Ingest publish).
  and `tile.mjs` lists each matched way in one more group per added name (same id and geometry, OSM's own group first) and adds the new
  ways to the v2 tiles, dropping one today's OSM now runs along; `names.py` indexes the same names and numbers. An entry whose way no longer lies inside the box it had is ignored, so re-run the Ingest after large OSM edits as well as
  once a year.
- v2 tiles also keep every drivable class, named or not (tracks, driveways, parking aisles, private roads), with its class, and index
  OSM's own `alt_name`, `old_name`, `official_name`, `loc_name`, `short_name`, `name_1`, `name_2`, `reg_ref`, `nat_ref` and `unsigned_ref`
  as extra groups. Not `old_ref`: a retired number is read only where no way carries it today. v1 tiles stay as they were.

```bash
cd roads
osmium tags-filter louisiana.osm.pbf w/highway w/waterway w/railway -o hw.pbf && osmium add-locations-to-ways hw.pbf -f opl -o - | python3 ingest.py LA - .build/ingest-out
STORE_DIR=/tmp/out KIND=ingest node publish.mjs   # .build/ingest-out/*.json.gz into /tmp/out/ingest/
```

## Export public DOT route evidence

Use the existing DOT recipes to inspect road identifiers before approving a label mapping. The exporter keeps the raw source fields, the recipe's formatted label, and the source geometry. Each output file records the layer URL, query scope, and record counts. A feature the recipe cannot format has `printed: null`.

```bash
python3 roads/dot-evidence.py PA --bbox -76.545 40.017 -76.515 40.039 --out /tmp/dot-bridge
python3 roads/dot-evidence.py all --sample 1 --out /tmp/dot-source-samples
python3 roads/dot-evidence.py PA HI --out /tmp/dot-state-evidence
```

`--sample` limits the export per layer. Omit it to export the entire configured scope. `--bbox` limits a single jurisdiction by west, south, east, and north in WGS84. In the gzip JSONL results, a `layer` entry identifies the source for the following `feature` entries. Each feature carries its source object ID and geometry in `[longitude, latitude]` order. Verify the selected pavement and check the source's terms before using exported data in a map build.

## What an update lost

Each build compares its roads with the live build's and says what went (`roads/road-diff.mjs`, inside `tile.mjs finish`). It covers every
class a car can drive, by road and place and never by way id, so a split, merged or redrawn way is not a loss:

| Kind | Meaning | Reported from |
| --- | --- | --- |
| `road_lost` | a numbered road gone, with as much pavement gone within ~2.5 km | 300 m |
| `number_lost` / `renumbered` | the pavement stands, its number is gone / is another one | 300 m |
| `ramp_lost` | a `*_link` way gone | 150 m |
| `ramp_unjoined` | a ramp end that now touches no other way | 1 end |
| `main_road_unnamed` | motorway, trunk or primary that now has no number and no name | 300 m |
| `street_lost` | roads of any class, motorway to residential, gone (or now a track or service way), to ~2.5 km | 500 m |
| `service_lost` | service ways, by the 0.25 degree tile's total | 3 km and 3% |

The counts per state and the worst places with coordinates are on the run's summary page and at `roads/v2/road-diff.json`. The live build is
never downloaded for this: each build publishes `roads/v2/summary.jsonl.gz` (~17 MB) beside itself and the next one reads that. The first
build with this writes the summary and compares nothing. It never stops a publish. A state that loses 1% and 20 km of its numbered road, net,
raises a warning on the run.

## Freshness alert

`freshness.yml` runs `freshness.mjs` every 3 hours against the live public files, separately from
the publishers, so it still notices when a publisher has stopped. It fails when road work has not
been published for 3 h, a road-work feed has not been checked for 24 h, a feed's rows fall by more
than half, the road build is 35 days old or fuel prices are 15 days old. **A failed run is the
alert:** GitHub emails it to the person who last changed that workflow's schedule, so the owner
should be the last to edit its `cron` line and keep Actions failure emails on (Settings →
Notifications → Actions). Each problem appears as an error line in the run and the email. It needs
no secrets. If GitHub ever disables this repository's schedules (60 days without activity), the
check stops with them; `keepalive.yml` prevents that.

Production runs only through the scheduled workflows. See [SECURITY.md](SECURITY.md) for the
credential model.
