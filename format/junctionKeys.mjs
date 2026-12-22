// The junction index's key rules (junctions/v1): how a road name or ref becomes a key, and which bucket a pair of keys
// is filed in. No imports at all, so the app's edge function can load it as is; format/junctions.mjs re-exports it
// with the gzip JSON codec.
export const SCHEMA = 1;
export const BUCKETS = 64;

const NUMBERED = /^(I|IH|US|SR|SH|STH|ST|RT|ROUTE|STATE ROUTE|K|[A-Z]{2})[ -]?0*(\d+[A-Z]?)\b/;
const STATE_ROUTE = new Set(['SR', 'SH', 'STH', 'ST', 'RT', 'ROUTE', 'STATE ROUTE', 'K']);
const WORDS = [[/\bNORTH\b/g, 'N'], [/\bSOUTH\b/g, 'S'], [/\bEAST\b/g, 'E'], [/\bWEST\b/g, 'W'], [/\bROAD\b/g, 'RD'],
  [/\bSTREET\b/g, 'ST'], [/\bAVENUE\b/g, 'AVE'], [/\bHIGHWAY\b/g, 'HWY'], [/\bDRIVE\b/g, 'DR'], [/\bBOULEVARD\b/g, 'BLVD'], [/\bLANE\b/g, 'LN']];

/**
 * One road name or ref → its canonical key, or null. Numbered: I-n (I, IH), US-n, the state's own routes as
 * `${state}-n` (SR SH STH ST RT ROUTE "STATE ROUTE" K), any other two-letter prefix as XX-n (CR-19, OH-2).
 * Otherwise a name key: "West 21st Street" → "W 21 ST".
 */
export function roadKey(raw, state) {
  const s = String(raw ?? '').toUpperCase().trim();
  const m = s.match(NUMBERED);
  if (m) {
    const prefix = m[1] === 'IH' ? 'I' : STATE_ROUTE.has(m[1]) ? state : m[1];
    return `${prefix}-${m[2]}`;
  }
  let k = s.replace(/[^A-Z0-9 ]/g, '').replace(/\b(\d+)(?:ST|ND|RD|TH)\b/g, '$1');
  for (const [re, to] of WORDS) k = k.replace(re, to);
  k = k.replace(/\s+/g, ' ').trim();
  return k || null;
}

/** An OSM ref ("US 20;MA 9") → its keys, one per `;` token. */
export const refKeys = (ref, state) => String(ref ?? '').split(';').map((t) => roadKey(t, state)).filter(Boolean);
export const isNumbered = (key) => /^[A-Z]+-\d/.test(key);
export const pairKey = (a, b) => (a < b ? `${a}|${b}` : `${b}|${a}`);

const UTF8 = new TextEncoder();
/** FNV-1a 32-bit of the UTF-8 string, mod BUCKETS. */
export function bucketOf(pair) {
  let h = 0x811c9dc5;
  for (const b of UTF8.encode(pair)) h = Math.imul(h ^ b, 0x01000193) >>> 0;
  return h % BUCKETS;
}
