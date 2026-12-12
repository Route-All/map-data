// One-off, read-only: for each keyed road work feed, print what its response says about paging (never a key).
// Run by .github/workflows/feed-paging-probe.yml on the feed-paging branch; publishes nothing.
import { wzdxSources, arcadisSources } from './events.mjs';
const json = (n) => { try { return JSON.parse(process.env[n] || '{}'); } catch { return {}; } };
const keys = { ...json('WZDX_KEYS'), ...json('ROADWORK_KEYS') };
const secrets = Object.values(keys).filter((k) => typeof k === 'string' && k.length > 3).flatMap((k) => [k, encodeURIComponent(k)]);
const mask = (s) => secrets.reduce((m, k) => m.split(k).join('***'), String(s));
const registry = await (await fetch('https://data.transportation.gov/resource/69qe-yiui.json?$limit=500', { headers: { 'user-agent': 'RouteAll road events' } })).json();
const keyed = wzdxSources(registry, keys).filter((s) => registry.find((r) => r.feedname === s.id)?.needapikey);
const sources = keyed.filter((s) => /^cdot/.test(s.id));
console.log(`keyed sources with a key: ${sources.map((s) => s.id).join(' ')}`);
for (const s of sources) {
  try {
    const res = await fetch(s.url, { headers: { 'user-agent': 'RouteAll road events', accept: 'application/json', ...s.headers }, signal: AbortSignal.timeout(60_000) });
    const headers = [...res.headers].map(([k, v]) => `${k}=${/continu|link|total|next|page|cursor|count/i.test(k) ? v.slice(0, 80) : '…'}`);
    const text = await res.text();
    let j = null; try { j = JSON.parse(text); } catch {}
    if (Array.isArray(j) && j.length === 1 && Array.isArray(j[0]?.features)) j = j[0];
    const list = Array.isArray(j) ? j : j?.features ?? j?.data ?? null;
    const top = j && !Array.isArray(j) ? Object.keys(j) : [];
    const meta = top.filter((k) => !/^(features|data|type)$/.test(k)).map((k) => `${k}=${JSON.stringify(j[k]).slice(0, 160)}`);
    console.log(mask(`\n== ${s.id}: HTTP ${res.status}, ${text.length} bytes, ${list?.length ?? '?'} items\n   headers: ${headers.join(' ')}\n   json: ${meta.join(' | ')}`));
  } catch (e) { console.log(mask(`\n== ${s.id}: ERROR ${e.message}`)); }
}

// Colorado: follow next-offset as ?offset= and report what each page adds.
for (const s of sources) {
  let url = s.url, ids = new Set(), page = 0, offset = null;
  do {
    const u = offset ? `${s.url}&offset=${encodeURIComponent(offset)}` : s.url;
    const res = await fetch(u, { headers: { 'user-agent': 'RouteAll road events', accept: 'application/json' } });
    const j = await res.json().catch(() => null);
    const f = j?.features ?? [];
    const before = ids.size; f.forEach((x) => ids.add(x.id ?? x.properties?.core_details?.description));
    offset = res.headers.get('next-offset');
    console.log(mask(`${s.id} page ${++page}: HTTP ${res.status} ${f.length} items, ${ids.size - before} new, next-offset ${offset ? 'yes' : 'none'}`));
  } while (offset && page < 10);
}
