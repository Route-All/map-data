// Truck repair shops, truck tire shops and heavy towing for the place tiles. pois.mjs calls toShop on each OSM feature it has no kind
// for, extras.mjs adds the chains' own locators, and placeShops joins both onto the finished places.
// A heavy rig must never be sent to a car shop, so a shop is kept only when its tag or its name says trucks:
//   - shop=truck_repair is taken as tagged, less the car, body, parts and city garages.
//   - service:vehicle:truck_repair=yes is NOT enough alone: in the US it mostly means pickups (Honda, Buick and Ford dealers carry it,
//     2026-12-31). It counts only beside a name that says trucks, or on an unnamed garage that stands at a truck stop.
//   - shop=tyres carries no truck tag in the US (2 of 7,683), so a tire shop is known by a commercial chain or a name that says truck tires.
//   - a tow company needs the words: heavy, semi, tractor-trailer or hgv=yes. 1,416 tow companies are mapped and nearly none says so.
const yes = (v) => v === 'yes' || v === 'designated' || v === 'only';
const r5 = (x) => Math.round(x * 1e5) / 1e5;
export const SHOP_KINDS = ['truck_repair', 'tire_shop', 'towing'];
export const isShop = (row) => SHOP_KINDS.includes(row.kind);

// Chains that repair heavy trucks and sell them tires.
const REPAIR_CHAIN = /\bspeedco\b|\blove'?s (truck|tire)\b.*\bcare\b|\bboss (truck )?shops?\b|\bta (truck )?service\b|\bta truck\b|\btravel ?(centers?|america)\b.*\btruck service\b|\bpetro\b.*\bservice\b|\bsapp bro.*\bservice center\b|\bwingfoot truck care\b/i;
// Class 8 dealers and dealer groups: the shop side takes any make. Their sales, leasing, parts, light and body-shop sites are not repair.
const DEALER = /\b(peterbilt|pete store|kenworth|freightliner|western star|mack trucks?|volvo trucks?|international trucks?|navistar|rush truck centers?|fleetpride service center)\b/i;
const DEALER_NOT = /\bsales\b(?!.*service)|\bused\b|leasing|rental|\btrp\b|\bparts\b(?!.*(service|repair))|light-|medium-duty|collision/i;
const TIRE_CHAIN = /\bsouthern tire mart\b|\bbauer built\b|\bsnider (tire|fleet)|\bgcr (tire|commercial)|\bservice tire truck center|\bwingfoot\b|\bgoodyear commercial\b|\bbestdrive commercial\b/i;
const TIRE_NAME = /\b(trucks?|trailers?) tires?\b|\bcommercial (truck )?tires?\b|\btire\b.*\bcommercial\b|\bsemi tires?\b/i;
// "Commercial Tire" is an Idaho chain of mostly car stores, not a description.
const TIRE_NOT = /^commercial tire$/i;
const TRUCK_WORK = /\btrucks?\b.*\b(repairs?|services?)\b|\bbig rig\b.*\b(repairs?|services?)\b|\btractor[- ]trailer repair\b/i;
// Weaker names, good only beside a truck_repair tag.
const TRUCK_HINT = /\btrucks?\b|\bfleet\b|\btrailer\b|\binternational\b|\bfuso\b/i;
// Cars, pickups and things that are not a repair shop.
const NOT_TRUCKS = /\bauto(s|motive|body|works)?\b|\bcars?\b|collision|\bsuv\b|\bjeep\b|\brv\b|camper|motorcycle|\b(ford|chevrolet|chevy|gmc|dodge|ram|toyota|honda|nissan|buick|cadillac|kia|subaru)\b|light ?truck|pick-?ups?\b|inspection|lift ?trucks?|tow trucks?|accessor|outfitter|toppers?\b|\btops\b|salvage|paint|graphics|letter|refinish|bed ?liner|truck bod|association|driving|wash\b|\b(crane|refuse|towing) systems\b/i;
// Yards that work only on their owner's trucks.
const PRIVATE_YARD = /\btransit\b|\bschool\b|\bcity of\b|fleet maintenance|public works|\byrc\b|\bryder\b|\bpenske\b|darigold/i;
const TOW = /\btow(ing)?\b|\bwreckers?\b|\brecovery\b/i;
const HEAVY = /\bheavy\b|\bsemi([- ]?trucks?|s)?\b|\bbig (rig|truck)s?\b|\btractor[- ]trailers?\b/i;
const SPEEDCO = /\bspeedco\b/i;
const GARAGE = new Set(['car_repair', 'repair', 'truck', 'truck_repair', 'tyres', 'yes']);

export const isSpeedco = (p) => p.highway === 'services' && !p.amenity && SPEEDCO.test(`${p.brand ?? ''} ${p.name ?? ''}`);

/** What a tagged feature is: { kind, also? }, { atStop: true } for a garage that counts only at a truck stop, or null. */
export function shopKind(p) {
  const name = (p.name || p.brand || '').replace(/[’`]/g, "'"), label = `${p.brand ?? ''} ${name}`;
  if (p.access === 'private' || p.access === 'no' || PRIVATE_YARD.test(name)) return null;
  const tires = yes(p['service:vehicle:tyres']) || /\btires?\b/i.test(name);
  const repairs = TRUCK_WORK.test(name) && !NOT_TRUCKS.test(name);
  const business = p.shop || p.amenity || p.office || p.craft || p.emergency || p.building;
  if (business && TOW.test(`${name} ${p.shop ?? ''} ${p.office ?? ''} ${p.amenity ?? ''}`) && (HEAVY.test(`${name} ${p.description ?? ''}`) || yes(p.hgv))
    && !/systems\b/i.test(name)) return { kind: 'towing', ...(repairs ? { also: ['truck_repair'] } : {}) };
  // Speedco sells no fuel; some of its shops are drawn as highway=services.
  const garage = GARAGE.has(p.shop) || isSpeedco(p) || p.craft === 'truck_repair' || p.amenity === 'truck_repair';
  if (!garage) return null;
  if (TIRE_CHAIN.test(label) && !REPAIR_CHAIN.test(label)) return { kind: 'tire_shop' };
  if (REPAIR_CHAIN.test(label)) return { kind: 'truck_repair', also: ['tire_shop'] };
  const also = tires ? { also: ['tire_shop'] } : {};
  if (DEALER.test(label) && !DEALER_NOT.test(name) && !NOT_TRUCKS.test(name)) return { kind: 'truck_repair', ...also };
  if (p.shop === 'tyres') {
    if (TIRE_NOT.test(name) || NOT_TRUCKS.test(name)) return null;
    return TIRE_NAME.test(name) || yes(p.hgv) || yes(p['truck:tyres']) ? { kind: 'tire_shop', ...(repairs && /repair/i.test(name) ? { also: ['truck_repair'] } : {}) } : null;
  }
  const tagged = p.shop === 'truck_repair' || p.craft === 'truck_repair' || p.amenity === 'truck_repair';
  if (NOT_TRUCKS.test(name)) return null;
  if (tagged || repairs) return { kind: 'truck_repair', ...also };
  if (TIRE_NAME.test(name)) return { kind: 'tire_shop' };
  if (yes(p['service:vehicle:truck_repair'])) {
    if (name) return TRUCK_HINT.test(name) && !DEALER_NOT.test(name) ? { kind: 'truck_repair', ...also } : null;
    if (!yes(p['service:vehicle:car_repair'])) return { kind: 'truck_repair', atStop: true, ...also };
  }
  return null;
}

/** An OSM feature's tags at [lon, lat] → a place row with the same fields as every other, plus `website` and, when it does more, `also`. */
export function toShop(p, at, hoursOf) {
  const what = shopKind(p);
  if (!what) return null;
  const name = p.name || p.brand || '';
  return {
    id: String(p['@id'] ?? ''), kind: what.kind, cat: what.kind, name, lat: r5(at[1]), lon: r5(at[0]),
    fuel: 0, diesel: 0, showers: 0, food: 0, scales: 0, hours: hoursOf(p.opening_hours),
    phone: firstOf(p.phone || p['contact:phone'] || p['contact:mobile']), parking: null,
    addr: [[p['addr:housenumber'], p['addr:street']].filter(Boolean).join(' '), p['addr:city']].filter(Boolean).join(', ') || null,
    website: webOf(p.website || p['contact:website'] || p.url),
    ...(what.also ? { also: what.also } : {}), ...(p.brand && p.brand !== name ? { brand: p.brand } : {}), ...(what.atStop ? { atStop: true } : {}),
  };
}
const firstOf = (v) => (v ? String(v).split(';')[0].trim() || null : null);
/** Only a web address the phone can open; "www.x.com" gets its https. */
export const webOf = (v) => {
  const w = firstOf(v);
  if (!w || /\s/.test(w)) return null;
  return /^https?:\/\//i.test(w) ? w : /^[\w-]+(\.[\w-]+)+(\/|$)/.test(w) ? `https://${w}` : null;
};

const metres = (a, b) => Math.hypot((b.lat - a.lat) * 111_320, (b.lon - a.lon) * 111_320 * Math.cos((a.lat * Math.PI) / 180));
// One company's names. A shop and a truck stop of the same line are one site.
const COMPANY = [/\blove'?s\b|speedco/i, /\bta\b|\bpetro\b|travel ?centers? of america|travelamerica/i, /\bpilot\b|flying j|\bone9\b|southern tire mart/i,
  /\bsapp bro/i, /bosselman|\bboss (truck )?shop/i, /jubitz/i];
const text = (r) => `${r.brand ?? ''} ${r.name}`.replace(/[’`]/g, "'");
const sameCompany = (a, b) => COMPANY.some((re) => re.test(text(a)) && re.test(text(b)));
const plain = (r) => r.name.toLowerCase().replace(/[^a-z0-9]/g, '');
export const SAME_SHOP_M = 250, AT_STOP_M = 300, UNNAMED_AT_STOP_M = 200;

/**
 * Joins shops onto the finished places. The same shop from two sources (or drawn as a node and a building) becomes one row: the chain
 * locator's words on the OSM pin. A shop that belongs to a truck stop already on the map goes onto that row as `shops`, with its own
 * phone and hours, instead of a second pin on top of it; an independent at the same exit keeps its pin.
 */
export function placeShops(rows, found) {
  const kept = [];
  let merged = 0, atStops = 0, dropped = 0;
  // Locator rows first: they carry the phone and hours.
  for (const s of [...found].sort((a, b) => (b.src === 'atp') - (a.src === 'atp'))) {
    const twin = kept.find((k) => metres(k, s) <= SAME_SHOP_M && (s.name ? plain(k) === plain(s) || sameCompany(k, s) : !s.name && !k.name));
    if (!twin) { kept.push({ ...s }); continue; }
    if (twin.src === 'atp' && s.src !== 'atp') Object.assign(twin, { id: s.id, lat: s.lat, lon: s.lon });
    for (const f of ['phone', 'website', 'hours', 'addr']) twin[f] ??= s[f];
    const does = new Set([...(twin.also ?? []), ...(s.also ?? []), s.kind].filter((k) => k !== twin.kind));
    if (does.size) twin.also = [...does];
    if (!s.atStop) delete twin.atStop;
    merged++;
  }
  const stops = new Map(), cell = (r, dr = 0, dc = 0) => `${Math.floor(r.lat * 100) + dr}_${Math.floor(r.lon * 100) + dc}`;
  for (const r of rows) if (r.cat === 'truck_stop') stops.set(cell(r), [...(stops.get(cell(r)) ?? []), r]);
  const out = [];
  for (const s of kept) {
    const near = [-1, 0, 1].flatMap((dr) => [-1, 0, 1].flatMap((dc) => stops.get(cell(s, dr, dc)) ?? []))
      .map((stop) => ({ stop, d: metres(s, stop) })).filter(({ d }) => d <= AT_STOP_M).sort((a, b) => a.d - b.d);
    const home = near.find(({ stop, d }) => (s.name ? sameCompany(s, stop) : d <= UNNAMED_AT_STOP_M));
    const label = s.name || (s.kind === 'tire_shop' ? 'Truck Tires' : s.kind === 'towing' ? 'Heavy Towing' : 'Truck Repair');
    if (home) {
      const { kind, also, phone, website, hours } = s;
      (home.stop.shops ??= []).push({ kind, ...(also ? { also } : {}), name: label, phone, website, hours });
      atStops++;
    } else if (s.atStop) dropped++;
    else out.push({ ...s, name: label });
  }
  console.log(`truck shops: ${out.length} pins, ${atStops} put on their truck stop, ${merged} duplicates joined, ${dropped} unnamed garages away from a truck stop left out`);
  return [...rows, ...out];
}
