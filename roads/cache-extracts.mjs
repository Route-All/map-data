// Each state's filtered OSM extract (fetch-state.sh's .build/hw.pbf, from the fetch jobs' pbf-<ST> artifacts) to osm-cache/<ST>-hw.pbf
// in the tiles bucket (https://tiles.routeall.app/osm-cache/<ST>-hw.pbf). fetch-state.sh falls back to it when Geofabrik refuses a
// runner's address, if the copy is at most 3 days old. Geofabrik refuses some GitHub runners outright, a different handful of states
// each night (12-04: LA MD NV NJ OK PA SD); the rest download fine, so the copy refreshes itself. OSM data is ODbL and public anyway.
//   node cache-extracts.mjs <dir holding pbf-<ST>/hw.pbf>      R2_S3_ENDPOINT / R2_ACCESS_KEY_ID / R2_SECRET_ACCESS_KEY as publish.mjs
import fs from 'node:fs';
import path from 'node:path';
import { openStore, pool } from './store.mjs';

const [dir] = process.argv.slice(2);
if (!dir) { console.error('usage: node cache-extracts.mjs <dir>'); process.exit(2); }
const states = fs.readdirSync(dir).map((d) => /^pbf-([A-Z]{2})$/.exec(d)?.[1]).filter((st) => st && fs.existsSync(path.join(dir, `pbf-${st}`, 'hw.pbf')));
if (!states.length) { console.log('no extracts to cache'); process.exit(0); }
const store = await openStore(process.env.STORE_DIR);
await pool(states, 4, async (st) => {
  const bytes = fs.readFileSync(path.join(dir, `pbf-${st}`, 'hw.pbf'));
  // A truncated or empty extract is never cached: an OSM PBF starts with a 4-byte header length and the "OSMHeader" blob type.
  if (bytes.length < 1024 || !bytes.subarray(4, 32).includes(Buffer.from('OSMHeader'))) { console.log(`::warning::${st}: not a PBF, not cached`); return; }
  await store.put(`osm-cache/${st}-hw.pbf`, bytes, { type: 'application/octet-stream', cache: 'no-cache' });
  console.log(`cached ${st} (${(bytes.length / 1e6).toFixed(1)} MB)`);
});
