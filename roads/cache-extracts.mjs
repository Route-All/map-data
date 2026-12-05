// Each state's filtered OSM extract (fetch-state.sh's .build/hw.pbf, from the fetch jobs' pbf-<ST> artifacts) to osm-cache/<ST>-hw.pbf
// in the tiles bucket (https://tiles.routeall.app/osm-cache/<ST>-hw.pbf). fetch-state.sh falls back to it when Geofabrik refuses a
// runner's address, if the copy is at most 3 days old. Geofabrik refuses some GitHub runners outright, a different handful of states
// each run (12-04: LA MD NV NJ OK PA SD). Ingest runs monthly, so the copy helps a re-dispatch within 3 days of a run. OSM data is ODbL
// and public anyway.
// An extract fetch-state.sh took from this cache (hw.from-cache beside it) is never uploaded again: that would reset Last-Modified and
// keep a stale copy looking fresh forever. The state comes from the `state` file beside hw.pbf, so the artifact may land in pbf-<ST>/
// or, as download-artifact does for a single match, straight in <dir>.
//   node cache-extracts.mjs <dir holding the pbf-<ST> artifacts>      R2_S3_ENDPOINT / R2_ACCESS_KEY_ID / R2_SECRET_ACCESS_KEY as publish.mjs
import fs from 'node:fs';
import path from 'node:path';
import { openStore, pool } from './store.mjs';

const [dir] = process.argv.slice(2);
if (!dir) { console.error('usage: node cache-extracts.mjs <dir>'); process.exit(2); }
const found = [dir, ...fs.readdirSync(dir).map((d) => path.join(dir, d))].filter((d) => fs.existsSync(path.join(d, 'hw.pbf')));
const extracts = [];
for (const d of found) {
  const named = fs.existsSync(path.join(d, 'state')) ? fs.readFileSync(path.join(d, 'state'), 'utf8').trim() : /^pbf-([A-Z]{2})$/.exec(path.basename(d))?.[1];
  if (!/^[A-Z]{2}$/.test(named || '')) { console.log(`::warning::${d}: no state named, not cached`); continue; }
  if (fs.existsSync(path.join(d, 'hw.from-cache'))) { console.log(`${named}: came from the cache, left as it is`); continue; }
  extracts.push({ st: named, file: path.join(d, 'hw.pbf') });
}
if (!extracts.length) { console.log('no extracts to cache'); process.exit(0); }
const store = await openStore(process.env.STORE_DIR);
await pool(extracts, 4, async ({ st, file }) => {
  const bytes = fs.readFileSync(file);
  // A truncated or empty extract is never cached: an OSM PBF starts with a 4-byte header length and the "OSMHeader" blob type.
  if (bytes.length < 1024 || !bytes.subarray(4, 32).includes(Buffer.from('OSMHeader'))) { console.log(`::warning::${st}: not a PBF, not cached`); return; }
  await store.put(`osm-cache/${st}-hw.pbf`, bytes, { type: 'application/octet-stream', cache: 'no-cache' });
  console.log(`cached ${st} (${(bytes.length / 1e6).toFixed(1)} MB)`);
});
