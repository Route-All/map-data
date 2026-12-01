// Compares each built manifest's buildId with the live pointer on tiles.routeall.app.
import fs from 'node:fs';
const work = process.argv[2];
const pairs = [['roads', 'build.json'], ['pois', 'pois.json'], ['roads/v2', 'manifest2.json'], ['boundaries/v1', 'boundaries/manifest.json']];
let bad = 0;
for (const [prefix, file] of pairs) {
  const want = JSON.parse(fs.readFileSync(`${work}/${file}`, 'utf8')).buildId;
  const live = (await (await fetch(`https://tiles.routeall.app/${prefix}/current.json?v=${Date.now()}`)).json()).buildId;
  console.log(`${prefix}: built ${want}, live ${live}${want === live ? '' : '  MISMATCH'}`);
  if (want !== live) bad++;
}
process.exit(bad ? 1 : 0);
