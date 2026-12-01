// National Address Database state files for the Ingest workflow: nad.py's <dir>/<ST>.csv.gz (gzip CSV, header `lat,lon,street`, the
// street as nad.py key() writes it) to nad/<release>/<ST>.csv.gz in the tiles bucket (https://tiles.routeall.app/nad/r24/<ST>.csv.gz),
// which ingest.yml downloads for each state (NAD_DIR). Run by hand once per NAD release, after
//   unzip -p TXT.zip TXT/NAD_r24.txt | python3 nad.py extract <dir>
//   node nad-upload.mjs <dir> [ST ...]          R2_S3_ENDPOINT / R2_ACCESS_KEY_ID / R2_SECRET_ACCESS_KEY as publish.mjs; STORE_DIR=<folder> to try it
// Every file is checked (gzip, the header, at least one row) before anything is uploaded.
import fs from 'node:fs';
import path from 'node:path';
import readline from 'node:readline';
import zlib from 'node:zlib';
import { openStore, pool, withLock } from './store.mjs';

const RELEASE = process.env.NAD_RELEASE ?? 'r24';
const [dir, ...want] = process.argv.slice(2);
if (!dir) {
  console.error('usage: node nad-upload.mjs <dir of <ST>.csv.gz> [ST ...]');
  process.exit(2);
}
const files = fs.readdirSync(dir).filter((f) => /^[A-Z]{2}\.csv\.gz$/.test(f)).filter((f) => !want.length || want.includes(f.slice(0, 2)));
if (!files.length) throw new Error(`no <ST>.csv.gz in ${dir}`);

async function firstLines(file, n) {
  const lines = [];
  const rl = readline.createInterface({ input: fs.createReadStream(file).pipe(zlib.createGunzip()) });
  for await (const line of rl) {
    lines.push(line);
    if (lines.length >= n) break;
  }
  rl.close();
  return lines;
}
for (const f of files) {
  const [head, row] = await firstLines(path.join(dir, f), 2);
  if (head !== 'lat,lon,street' || !/^-?\d+\.\d+,-?\d+\.\d+,./.test(row ?? '')) throw new Error(`${f}: not a nad.py state file`);
}

const store = await openStore(process.env.STORE_DIR);
await withLock(store, 'nad', 3_600_000, async () => {
  await pool(files, 4, async (f) => {
    const bytes = fs.readFileSync(path.join(dir, f));
    await store.put(`nad/${RELEASE}/${f}`, bytes, { type: 'application/gzip', cache: 'public, max-age=86400' });
    console.log(`nad/${RELEASE}/${f} ${bytes.length} bytes`);
  });
});
