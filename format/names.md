# Road names (`names/`)

Every name a numbered road goes by, per state, so the app can tell that "Lyndon B Johnson Freeway" is the permit's
"IH-635" and that "North Service Road" is its "SL-8 NFR". Built daily with the road tiles (roads/names.py, roads/names.mjs),
published by `KIND=names node publish.mjs`. © OpenStreetMap contributors, ODbL 1.0.

## Pointer: `names/current.json` (max-age 300)

```json
{ "version": "20261108T190000Z", "path": "names/v1/20261108T190000Z",
  "states": { "TX": { "bytes": 239724, "sha256": "…" }, … } }
```

## State file: `{path}/{ST}.json.gz` (immutable)

Gzip of `{ state, source, grid, names, frontage, unsigned, aliases }` (`aliases` from v3; a reader treats it as optional). The app downloads only the states a route needs and refuses a
file whose size or SHA-256 differs from the pointer.

- `grid`: grid squares per degree (100, about 1.1 km). A name counts as a route only in a square (or its 8 neighbours) where
  OSM pavement carries both.
- `names[NAME][ref]`: squares where the UPPERCASE name carries the ref ("I 635", "TX 161", "Loop 8", "SR 1002").
  Names come from a way's `name`, `alt_name`, `official_name`, `old_name`, `loc_name`, `reg_name`, `nat_name`, `short_name`,
  `int_name`, `name:en`, `name_1`, `name_2`, and from a road route relation's own names over every member way ("Pennsylvania
  Turnpike" → "I 76", "Bob Bullock Loop" → "Loop 20"). From v3 a name also carries its way's or relation's `old_ref`, `fut_ref`,
  `official_ref` and `unsigned_ref` ("Clayton Bypass Scenic Byway" → "I 42" and its old "US 70"). Keys are exact UPPERCASE names; the app normalizes on lookup. A name that
  is only a designation ("LOOP 335", and from the tags added in v2 also "STATE ROUTE 103", "I 95 (MA)") is not a key: the app
  parses those itself.
- `frontage[ref][NAME]`: squares where a non-freeway road beside that ref's main lanes has that name.
- `unsigned[ref]`: names of refs that exist only as `unsigned_ref`, or as a state DOT's own number: `nysdot_ref` ("953B" read as "NY 953B")
  and `ref:penndot` ("SR0230" read as "SR 230"), which permits print and no sign carries.
- A retired state number on a road that carries no number now, at least 50 squares (~35 mi) from any road carrying that number today, is
  read as an unsigned number too (`names` and `unsigned`): a state route handed to a city that the state's permits still print (Clovis, NM:
  Brady Avenue is old_ref "NM 270"). Nearer than that it is the old alignment beside the new road, and stays out.
- A numbered street's name in another name tag (`alt_name` "111th Street" on part of Hassert Boulevard, CH 66) is carried by every way of
  that name and ref joined to it end to end: a grid street keeps its number for its length. Only numbered streets.
- A county's number kept only as another name (`alt_name` / `name_1` / `name_2` "County Road 83" on Wallahatchie Road, Montgomery County,
  AL) on a way with no ref is read as an unsigned number too ("CR 83"; `names` and `unsigned`). Ways of any class: build.sh keeps them.
- A way whose TIGER name is its number's bypass (`tiger:name_base` "State Highway 59 (Bypass)" on ref "WY 59", Douglas, WY) gets
  "<ref> Bypass" as an alias: the route now runs on its old bypass and the state's permits still print "WY-59 BY PASS".
- Hand-kept ties (`roads/names-extra.json`): a number a state's permits print that no OSM tag ties to the pavement, each checked against the
  state DOT's own data and read only inside its box. `on` refs get the printed ref as an alias and their names carry it (South Dakota's
  "US 16B" is OSM's US 16 Truck; PennDOT's "SR 3160" is I 376 BUS; TDOT's "US 45E Business" runs 1.95 mi of US 45E north of the Martin
  bypass); `names` are streets with no ref that are the number (`unsigned`).
  DOT-matched ties (`roads/names-dot/<ST>.json`, same entry shape, written by the app's scripts/road-audit/to_map_data.py): a state DOT's
  own route line laid over the OSM ways, a way tied only where 60% of its length lies within 30 m of that route; read with the hand-kept ones,
  except that a `names` tie skips ways that carry a ref (a numbered way of that name is its own number's) and `on` aliases pass add_alias's
  shape guard. Written only for states whose DOT data is openly licensed (AK IA KY LA MA MI MS UT VA RI OH MN TN NE; CO's is share-alike).
  An entry with `name` instead of `ref` gives the `on` ways of its `highway` class a NAME the permits print (IDOT's "I-80 OVERFLOW LANE"
  is the unnamed US 6 ramp chain from Torrence Avenue to I-80 at Lansing): `names[NAME][map ref]`.
- Hand-kept tags by way id (`roads/ways-extra.json`): a name or number a state DOT's open data gives an OSM way that carries none, for
  pavement no tie above can reach because the way has no name (NC's SR-1544 "N Halifax Rd" at I-95 exit 145 is unnamed trunk in OSM).
  Applied by both the road tiles (tile.mjs) and this index (names.py), only where the way has the entry's `when` tags, lacks every key
  it sets that `when` does not pin, and lies wholly inside the entry's `box`: never over OSM's own value save the one `when` names (IL's
  "IL 64" that IDOT's inventory shows is IL 26 and IL 64), a no-op once OSM has it or changes it,
  and dropped if a merge stretches the id onto other pavement.
- Ingest (`ingest/<year>/<ST>.json.gz`, roads/ingest.py): the names and numbers TIGER/Line and the state DOT give a way join its own (refs
  as refs, names as another name tag, a bare designation such as "State Rte 363" left to the app), only while the way lies inside the
  entry's box; a road only those sources have, with a number, counts as a way of its own. The road tiles (v2) carry the same names and
  numbers, so the two agree: "CABOT RD" is "LA 3247" at Ville Platte, LA.
- `aliases[printed ref][map ref]`: squares where pavement the map refs as `map ref` is also `printed ref`, so a permit that prints
  one is read on pavement labelled the other. Sources: a way's or route relation's `old_ref` / `fut_ref` / `official_ref` /
  `unsigned_ref` against its `ref` (NC's Clayton Bypass: `"US 70": { "I 42": … }`; I-69 at Cleveland, TX: `"I 69": { "US 59": … }`),
  and a route relation's ref against a member way's own refs when the way's `ref` lacks it (a concurrency mapped only on the
  relation, named or unnamed: a way whose ref has the relation's number under another spelling, "SR 121" for "OH 121", carries it).
  An `old_ref` counts only for the way's refs of no lower a network (Interstate, US, state, then the rest, where a lettered business or
  spur route such as "US 412B" is the rest): "AR 367" with old_ref "US 67" is the old alignment, not US 67; "I 42" with old_ref "US 70"
  is US 70 renumbered. And never in a square within one of pavement that carries the old number today (a way's ref, or a route
  relation's over its member ways): there the number moved onto a parallel road (NC's I 795, old US 117, beside today's US 117), so
  that square gets neither the alias nor the name. Both sides must be one ref of a network the app reads ("I 42", "US 70", "Loop 8",
  "I 75 Business", "SR 1002", "CR 12", "FM 157"), written "US 412" whatever OSM's spelling ("US-412"): a bare number ("70"), bare
  letters ("A"), a network id, another word ("Hwy 14", "Exit 1A", "Old 50", "Road 17"), or a side that is the other without its
  prefix ("CTH A" / "A") is left out. The app reads the pairs both ways (services/roadNames.ts `refAliases`),
  only in a square (or its 8 neighbours) listed here.

Squares are one string per entry, sorted, as small steps: the first square `lat,lng`, then `dlat,dlng`, or `dlng` alone on
the same row (`"3292,-9680 1 1 1,-2"` = 3292:-9680, 3292:-9679, 3292:-9678, 3293:-9680).

- `hidden[printed ref][map ref]` (optional): the `aliases` squares from names-dot entries marked `"hidden": true`, a state number the DOT keeps unsigned under a US or Interstate ref (FDOT's SR 5 on US 1), confirmed on FHWA HPMS. OSM's own `unsigned_ref` (way or route relation) beside a current ref goes here too; `old_ref` never does (a former number). The router reads these, and only these, on that US / Interstate pavement apart from the number's own signed pieces.
- `inventory[printed designation][signed ref]` (optional) contains records `[osmWayId, south, west, north, east]`.
  The DOT recipe must provide the complete inventory designation and the signed ref on the same source line.
  Matching keeps the prefix and suffix and ignores case, separator and zero padding before the route number.
  Ingest requires the DOT line to run along every sampled part of an existing way with that signed ref.
  The app checks the way ID, the current signed ref and the bounds before using the alias.
  The aliases do not create new drivable ways or apply in reverse.

The ordinary DOT route ingest runs for all 50 states and DC. The inventory field has separate coverage.
Illinois, Montana, Pennsylvania and Wyoming have initial explicit inventory extraction in their DOT recipes.
An empty inventory field means this build has no verified inventory pairs for that state.
Source records for other states can be inspected with `roads/dot-evidence.py`.
Use the standard Ingest workflow followed by a forced Roads workflow to generate and publish new inventory aliases.
