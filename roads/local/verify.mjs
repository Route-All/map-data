// node verify.mjs <work>: this build is live on tiles.routeall.app, as roads.yml's "Both builds are live" step checks it: each pointer names
// the built id, names' TX file and roads v2's manifest, one block and one tile head read back and match their hashes.
import fs from 'node:fs';
const work = process.argv[2], bust = `v=${Date.now()}`;
const built = (file) => JSON.parse(fs.readFileSync(`${work}/${file}`, 'utf8')).buildId;
const get = async (p, init) => { const r = await fetch(`https://tiles.routeall.app/${p}`, init); if (!r.ok) throw new Error(`${r.status} ${p}`); return new Uint8Array(await r.arrayBuffer()); };
const ptr = async (prefix) => JSON.parse(Buffer.from(await get(`${prefix}/current.json?${bust}`)));
const hex = async (b) => Buffer.from(await crypto.subtle.digest('SHA-256', b)).toString('hex');

const checks = {
  roads: async () => same(built('build.json'), (await ptr('roads')).buildId),
  pois: async () => same(built('pois.json'), (await ptr('pois')).buildId),
  'roads/v2': async () => same(built('manifest2.json'), (await ptr('roads/v2')).buildId),
  'boundaries/v1': async () => same(built('boundaries/manifest.json'), (await ptr('boundaries/v1')).buildId),
  signals: async () => same(built('signals.json'), (await ptr('signals')).version),
  names: async () => {
    const p = await ptr('names');
    same(built('names.json'), p.version);
    const b = await get(`${p.path}/TX.json.gz`);
    if (b.length !== p.states.TX.bytes || (await hex(b)) !== p.states.TX.sha256) throw new Error('TX.json.gz does not match its pointer');
    return `${p.version}, ${Object.keys(p.states).length} states, TX reads back and matches`;
  },
  'roads/v2 hashes': async () => {
    const p = await ptr('roads/v2'), m = await get(p.manifest);
    if (p.schema !== 3 || (await hex(m)) !== p.sha256) throw new Error('manifest does not match its pointer');
    const ref = Object.values(JSON.parse(Buffer.from(m)).blocks)[0], block = await get(ref.key);
    if ((await hex(block)) !== ref.sha256) throw new Error(`${ref.key} does not match its hash`);
    const [key, t] = Object.entries(JSON.parse(Buffer.from(block)).tiles)[0];
    const head = await get(t.key, { headers: { range: `bytes=${t.offset}-${t.offset + t.head - 1}` } });
    if (head.length !== t.head || (await hex(head)) !== t.headSha256) throw new Error(`tile ${key} head read by range does not match`);
    return `manifest, block ${ref.key} and the head of tile ${key} read back and match`;
  },
};
function same(want, live) { if (want !== live) throw new Error(`built ${want}, live ${live}`); return `built ${want} is live`; }

let bad = 0;
for (const [name, check] of Object.entries(checks)) {
  try { console.log(`${name}: ${await check()}`); } catch (e) { console.log(`${name}: MISMATCH ${e.message}`); bad++; }
}
process.exit(bad ? 1 : 0);
