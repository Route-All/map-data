// Has Geofabrik published a newer extract than the live road build? The daily Roads job asks
// first and builds only when one has, so a new extract goes live within a day.
//   node source-check.mjs [--force]     prints newer=true|false (for $GITHUB_OUTPUT); reasons go to stderr
// Compares each state's replication time on Geofabrik (<state>/updates/state.txt; Geofabrik moved each state into its own folder on 2026-11-19) with the time the
// live build recorded for it (roads/current.json sourceDates, from the same header).
const ORIGIN = 'https://tiles.routeall.app';
const GEOFABRIK = 'https://download.geofabrik.de/north-america/us';

const say = (newer, why) => { console.error(why); console.log(`newer=${newer}`); };
const live = await fetch(`${ORIGIN}/roads/current.json?t=${Date.now()}`).then((r) => (r.ok ? r.json() : null));
if (process.argv.includes('--force')) say(true, 'forced');
else if (!live?.sourceDates) say(true, 'no live build with source dates');
else {
  // Geofabrik's server sometimes stalls a request or answers 502 for a few minutes: 20 s each, five
  // tries with 30 s, 60 s, 90 s, 120 s between them (about 7 minutes in all). If a state's stamp still
  // cannot be read, build anyway: until 2026-12-31 the job failed here instead (alaska on 12-19, 12-23 and
  // 12-25), so a day of road updates was lost to one unreadable stamp. A build when nothing is newer only
  // re-publishes the same roads; build.sh downloads the extracts itself and fails loudly if it cannot.
  const stateTxt = async (state) => {
    for (let attempt = 1; ; attempt++) {
      try {
        const res = await fetch(`${GEOFABRIK}/${state}/updates/state.txt`, { headers: { 'user-agent': 'RouteAll roads build' }, signal: AbortSignal.timeout(20_000) });
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        return await res.text();
      } catch (e) {
        if (attempt === 5) throw new Error(`${state}: Geofabrik state.txt ${e.message}`);
        console.error(`${state}: Geofabrik state.txt ${e.message}, retrying`);
        await new Promise((r) => setTimeout(r, attempt * 30_000));
      }
    }
  };
  let newer = null;
  // One newer state is enough: the build downloads every state's latest extract anyway.
  for (const [state, built] of Object.entries(live.sourceDates)) {
    let text;
    try { text = await stateTxt(state); } catch (e) { newer = `${e.message}; building anyway`; break; }
    const at = text.match(/^timestamp=(.+)$/m)?.[1].replaceAll('\\:', ':');
    if (!Date.parse(at)) { newer = `${state}: no timestamp in Geofabrik state.txt; building anyway`; break; }
    if (Date.parse(at) > Date.parse(built)) { newer = `${state}: built from ${built}, Geofabrik has ${at}`; break; }
  }
  say(Boolean(newer), newer ?? `live build ${live.buildId} is current with Geofabrik`);
}
