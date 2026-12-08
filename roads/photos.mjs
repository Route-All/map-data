// One real photo per place, shown on the app's place card and the web console instead of the
// satellite view. photos.json (committed, reviewed like code) lists every approved photo; the image
// files live in R2 under photos/, never in git. pois.mjs finish attaches them to the place rows as
// `img` (key without size) and `credit`, so a photo reaches phones with the next places build.
//
//   node photos.mjs add <image> --place <id> --credit "<who>, <licence>" --source <url> [--lat --lon --cat]
//       resizes to <key>-800.jpg (800x400, cards) and <key>-160.jpg (160x160, lists) in PHOTOS_DIR (default .photos) and appends photos.json.
//       --lat/--lon/--cat default to the place's row in the live build (looked up by id).
//   node photos.mjs upload        every staged file to R2 (same R2_* env as publish.mjs); STORE_DIR=<folder> copies instead
//
// Only freely licensed photos (CC0, CC BY, CC BY-SA, public domain) or our own, with the credit the
// licence asks for. Mac-only for `add` (ImageMagick); the build itself needs nothing but this file.
import crypto from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';
import { execFileSync } from 'node:child_process';

const HERE = new URL('.', import.meta.url).pathname;
export const PHOTOS_FILE = path.join(HERE, 'photos.json');
const PHOTOS_DIR = process.env.PHOTOS_DIR ?? path.join(HERE, '.photos');
const SIZES = [800, 160];
const TILES = 'https://tiles.routeall.app';

const metres = (a, b) => Math.hypot((b.lat - a.lat) * 111_320, (b.lon - a.lon) * 111_320 * Math.cos((a.lat * Math.PI) / 180));
export const readPhotos = (file = PHOTOS_FILE) => (fs.existsSync(file) ? JSON.parse(fs.readFileSync(file, 'utf8')) : []);

/*
  Place ids mostly survive rebuilds (OSM ids, chain store numbers) but can change: an atp: stop
  becomes an OSM id once someone maps it, and a merge keeps the OSM pin's id. So a photo carries
  where it was taken for and what kind of place it is: it attaches by id when that place is still
  within 300 m, else to the nearest place of the same pin within 100 m, else to nothing (counted,
  never guessed). Two photos for one place: the later entry wins.
*/
export function attachPhotos(rows, photos) {
  const byId = new Map(rows.map((r) => [r.id, r]));
  const grid = new Map();
  const cell = (lat, lon) => `${Math.floor(lat * 100)}_${Math.floor(lon * 100)}`;
  for (const r of rows) {
    const k = cell(r.lat, r.lon);
    if (!grid.has(k)) grid.set(k, []);
    grid.get(k).push(r);
  }
  let byIdCount = 0, moved = 0;
  const lost = [];
  for (const p of photos) {
    let row = byId.get(p.place);
    if (row && metres(row, p) <= 300) byIdCount++;
    else {
      row = null;
      let best = 100;
      const r0 = Math.floor(p.lat * 100), c0 = Math.floor(p.lon * 100);
      for (let r = r0 - 1; r <= r0 + 1; r++) for (let c = c0 - 1; c <= c0 + 1; c++) for (const x of grid.get(`${r}_${c}`) ?? []) {
        const d = metres(x, p);
        if ((x.cat ?? x.kind) === p.cat && d <= best) { best = d; row = x; }
      }
      if (row) moved++; else { lost.push(p.place); continue; }
    }
    row.img = p.key;
    row.credit = p.credit;
  }
  console.log(`photos: ${byIdCount} by id, ${moved} by place after an id change, ${lost.length} with no place${lost.length ? ` (${lost.slice(0, 5).join(', ')})` : ''}`);
  return rows;
}

const arg = (name) => { const i = process.argv.indexOf(`--${name}`); return i > 0 ? process.argv[i + 1] : undefined; };

async function liveRow(id) {
  const ptr = await (await fetch(`${TILES}/pois/current.json`, { headers: { origin: 'https://routeall.app' } })).json();
  // The id alone does not say which tile; the caller passes --lat/--lon when it knows them.
  const lat = Number(arg('lat')), lon = Number(arg('lon'));
  if (!Number.isFinite(lat) || !Number.isFinite(lon)) throw new Error('pass --lat and --lon of the place');
  const key = `${Math.floor(lat * ptr.perDegree)}_${Math.floor(lon * ptr.perDegree)}`;
  const res = await fetch(`${TILES}/pois/${ptr.buildId}/${key}.bin`, { headers: { origin: 'https://routeall.app' } });
  const rows = JSON.parse((await import('node:zlib')).gunzipSync(Buffer.from(await res.arrayBuffer())));
  return rows.find((r) => r.id === id) ?? null;
}

async function add(image) {
  const place = arg('place'), credit = arg('credit'), source = arg('source');
  if (!image || !place || !credit || !source) throw new Error('usage: node photos.mjs add <image> --place <id> --lat <lat> --lon <lon> --credit "<who>, <licence>" --source <url> [--cat <pin>]');
  const row = await liveRow(place);
  if (!row && !arg('cat')) throw new Error(`place ${place} is not in the live build near --lat/--lon; pass --cat to add it anyway`);
  const hash = crypto.createHash('sha256').update(fs.readFileSync(image)).digest('hex').slice(0, 8);
  // Ids hold ':' (atp:pilot:123); keys keep only characters that are safe in a URL path.
  const key = `photos/${place.replace(/[^A-Za-z0-9_-]/g, '_')}/${hash}`;
  for (const w of SIZES) {
    const out = path.join(PHOTOS_DIR, `${key}-${w}.jpg`);
    fs.mkdirSync(path.dirname(out), { recursive: true });
    // Strip EXIF (a phone's GPS and serial), centre-crop: 2:1 for the card, square for list thumbnails.
    const h = w === 800 ? 400 : w;
    execFileSync('magick', [image, '-auto-orient', '-strip', '-resize', `${w}x${h}^`, '-gravity', 'center', '-extent', `${w}x${h}`,
      '-quality', '82', '-interlace', 'Plane', out]);
  }
  const photos = readPhotos().filter((p) => p.place !== place);
  photos.push({ place, lat: row?.lat ?? Number(arg('lat')), lon: row?.lon ?? Number(arg('lon')), cat: row?.cat ?? row?.kind ?? arg('cat'),
    name: row?.name ?? null, key, credit, source, added: new Date().toISOString().slice(0, 10) });
  fs.writeFileSync(PHOTOS_FILE, JSON.stringify(photos, null, 1) + '\n');
  console.log(`added ${key} for ${row?.name ?? place}`);
}

async function upload() {
  const files = readPhotos().flatMap((p) => SIZES.map((w) => `${p.key}-${w}.jpg`));
  if (process.env.STORE_DIR) {
    for (const f of files) {
      const to = path.join(process.env.STORE_DIR, f);
      fs.mkdirSync(path.dirname(to), { recursive: true });
      fs.copyFileSync(path.join(PHOTOS_DIR, f), to);
    }
    return console.log(`${files.length} photo files copied to ${process.env.STORE_DIR}`);
  }
  const { S3Client, HeadObjectCommand, PutObjectCommand } = await import('@aws-sdk/client-s3');
  const s3 = new S3Client({ region: 'auto', endpoint: process.env.R2_S3_ENDPOINT,
    credentials: { accessKeyId: process.env.R2_ACCESS_KEY_ID, secretAccessKey: process.env.R2_SECRET_ACCESS_KEY } });
  const Bucket = process.env.R2_BUCKET ?? 'routeall-roads';
  let sent = 0;
  for (const f of files) {
    // A key holds its content hash, so one already there is the same bytes.
    if (await s3.send(new HeadObjectCommand({ Bucket, Key: f })).then(() => true, () => false)) continue;
    const local = path.join(PHOTOS_DIR, f);
    if (!fs.existsSync(local)) throw new Error(`${f} is in photos.json but not staged in ${PHOTOS_DIR}`);
    await s3.send(new PutObjectCommand({ Bucket, Key: f, Body: fs.readFileSync(local), ContentType: 'image/jpeg',
      CacheControl: 'public, max-age=31536000, immutable' }));
    sent++;
  }
  console.log(`${sent} photo files uploaded, ${files.length - sent} already there`);
}

const [cmd, file] = process.argv[1]?.endsWith('photos.mjs') ? process.argv.slice(2) : [];
if (cmd === 'add') await add(file);
else if (cmd === 'upload') await upload();
else if (cmd) throw new Error('usage: node photos.mjs add|upload');
