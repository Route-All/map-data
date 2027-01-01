import test from 'node:test';
import assert from 'node:assert/strict';
import zlib from 'node:zlib';
import { toPlace, packPlaces, placeKey, applyWeighHours } from '../pois.mjs';

const at = (tags, geometry = { type: 'Point', coordinates: [-117.16, 32.71] }) => ({ type: 'Feature', geometry, properties: { '@id': 'n1', ...tags } });

test('classifies what a trucker searches for', () => {
  assert.equal(toPlace(at({ highway: 'services', name: 'TA' })).kind, 'truck_stop');
  assert.equal(toPlace(at({ amenity: 'fuel', brand: "Love's" })).kind, 'truck_stop');
  assert.equal(toPlace(at({ amenity: 'fuel', name: 'Corner Gas', 'fuel:HGV_diesel': 'yes' })).kind, 'truck_stop');
  assert.equal(toPlace(at({ amenity: 'parking', hgv: 'designated' })).name, 'Truck Parking');
  assert.equal(toPlace(at({ amenity: 'fuel', brand: 'Chevron' })).kind, 'fuel');
  assert.equal(toPlace(at({ amenity: 'weighbridge', name: 'CAT Scale' })).scales, 1);
  assert.equal(toPlace(at({ highway: 'rest_area' })).kind, 'rest_area');
  assert.equal(toPlace(at({ amenity: 'parking' })), null); // a car park is not a stop
  // Truck-stop audit, 2026-10-24.
  assert.equal(toPlace(at({ amenity: 'fuel', name: "Buc-ee's" })).kind, 'fuel'); // cars only
  assert.equal(toPlace(at({ highway: 'services', name: "Buc-ee's" })).kind, 'fuel');
  assert.equal(toPlace(at({ amenity: 'fuel', name: 'Big Bear Truck Stop' })).kind, 'truck_stop');
  assert.equal(toPlace(at({ amenity: 'fuel', name: 'Sunrise Travel Center' })).kind, 'truck_stop');
  assert.equal(toPlace(at({ amenity: 'fuel', brand: 'Road Ranger' })).kind, 'truck_stop');
  assert.equal(toPlace(at({ amenity: 'fuel', brand: 'Kwik Star' })).kind, 'fuel'); // no showers
  assert.equal(toPlace(at({ amenity: 'fuel', brand: 'Kwik Trip', shower: 'yes' })).kind, 'truck_stop');
  assert.equal(toPlace(at({ amenity: 'restaurant' })), null);
});

test('a place keeps its brand for the map label, only when the name says something else', () => {
  assert.equal(toPlace(at({ amenity: 'fuel', name: 'Base Express Valero', brand: 'Valero' })).brand, 'Valero');
  assert.equal('brand' in toPlace(at({ amenity: 'fuel', name: 'Shell', brand: 'Shell' })), false);
  assert.equal('brand' in toPlace(at({ amenity: 'fuel', brand: 'Chevron' })), false); // the brand IS the name
  assert.equal('brand' in toPlace(at({ amenity: 'fuel', name: 'Corner Gas' })), false);
});

test('a building outline becomes one pin at its middle', () => {
  const ring = [[-117.2, 32.7], [-117.1, 32.7], [-117.1, 32.8], [-117.2, 32.8]];
  const p = toPlace(at({ amenity: 'fuel' }, { type: 'Polygon', coordinates: [ring] }));
  assert.deepEqual([p.lon, p.lat], [-117.15, 32.75]);
});

test('a place on a state border is kept once', () => {
  const line = JSON.stringify(toPlace(at({ amenity: 'fuel' })));
  const rows = JSON.parse(zlib.gunzipSync(packPlaces([line, line, ''])));
  assert.equal(rows.length, 1);
  assert.equal(placeKey(32.71, -117.16), '65_-235');
});

test('an unnamed truck stop takes its site\'s name, or says what it is', async () => {
  const { nameUnnamedStops } = await import('../pois.mjs');
  const row = (o) => ({ kind: 'truck_stop', cat: 'truck_stop', name: '', fuel: 1, diesel: 1, showers: 0, food: 0, scales: 0,
    hours: null, phone: null, addr: null, ...o });
  const shell = row({ id: 'shell', kind: 'fuel', cat: 'fuel', name: 'Shell', diesel: 0, addr: '1 Main St', lat: 40, lon: -100 });
  const island = row({ id: 'island', lat: 40.0005, lon: -100 }); // ~56 m away
  const island2 = row({ id: 'island2', lat: 40.0007, lon: -100 });
  const pilot = row({ id: 'pilot', name: 'Pilot', lat: 41, lon: -100 });
  const lot = row({ id: 'lot', lat: 41.0005, lon: -100, showers: 1 });
  const plaza = row({ id: 'plaza', diesel: 0, food: 1, lat: 42, lon: -100 });
  const lone = row({ id: 'lone', lat: 43, lon: -100 });
  const out = nameUnnamedStops([shell, island, island2, pilot, lot, plaza, lone]);
  assert.deepEqual(out.map((r) => [r.id, r.name]), [['island', 'Shell'], ['pilot', 'Pilot'], ['plaza', 'Service Area'], ['lone', 'Truck Fuel']]);
  assert.equal(out[0].addr, '1 Main St');
  assert.equal(out[1].showers, 1);
});

test('an unnamed service area away from any freeway is left out', async () => {
  const { isStrayServices, roadGrid } = await import('../pois.mjs');
  const grid = roadGrid([Array.from({ length: 21 }, (_, i) => [-117.2 + i * 0.01, 32.786])]); // a freeway, mapped in short segments
  const services = (lat, extra = {}) => ({ cat: 'truck_stop', name: '', diesel: 0, lat, lon: -117.1, ...extra });
  assert.equal(isStrayServices(services(32.7865), grid), false); // ~55 m from the freeway
  assert.equal(isStrayServices(services(32.80), grid), true); // ~1.5 km
  assert.equal(isStrayServices(services(32.80, { name: 'TA' }), grid), false);
  assert.equal(isStrayServices(services(32.80, { diesel: 1 }), grid), false); // truck diesel says it is a stop
});

test('weigh stations take the hours their state publishes; a pin that is not a state station goes', () => {
  const ws = (id, lat, more) => ({ id, kind: 'weigh_station', cat: 'weigh_station', name: '', lat, lon: -100, hours: null, phone: null, ...more });
  const rows = applyWeighHours([ws('1', 40), ws('2', 40.0009), ws('3', 41), ws('4', 42), ws('5', 43),
    { id: '6', kind: 'weigh_station', cat: 'scale', name: 'CAT Scale', lat: 44, lon: -100, hours: null }], [
    { id: '1', lat: 40, lon: -100, hours: '24/7', name: 'I-80 East', phone: '555' },
    { id: 'redrawn', lat: 41.0005, lon: -100, hours: 'Mo-Fr 06:00-22:00' },
    { id: '4', lat: 42, lon: -100, drop: true },
    { id: 'far', st: 'NE', lat: 43.01, lon: -100, hours: '24/7' },
    { id: 'rta:new', st: 'CA', lat: 45, lon: -100, add: true, hours: '24/7', name: 'Grapevine', road: 'I-5 South' }]);
  const by = Object.fromEntries(rows.map((r) => [r.id, r]));
  assert.deepEqual([by[1].hours, by[1].name, by[1].phone], ['24hr', 'I-80 East', '555']); // the app's word for all day
  assert.equal(by[2].hours, null); // the station across the road is not given its neighbour's
  assert.equal(by[3].hours, 'Mo-Fr 06:00-22:00');
  assert.equal('4' in by, false);
  assert.equal(by[5].hours, null);
  assert.deepEqual([by.far.hours, by.far.name], ['24hr', 'Weigh Station']); // gone from the sources: our data stays, with its own pin
  assert.equal(by[6].hours, null);
  assert.deepEqual([by['rta:new'].hours, by['rta:new'].cat, by['rta:new'].st], ['24hr', 'weigh_station', 'CA']); // not in OSM: added
});

test('a station closed for good stays off the map when a later download brings it back', () => {
  const ws = (id, lat) => ({ id, kind: 'weigh_station', cat: 'weigh_station', name: '', lat, lon: -100, hours: null, phone: null });
  const entries = [{ id: 'old', lat: 40, lon: -100, closed: true, why: 'shut' }, { id: 'open', lat: 40.001, lon: -100, hours: '24/7' }];
  const ids = (rows) => applyWeighHours(rows, entries).map((r) => r.id);
  assert.deepEqual(ids([ws('old', 40), ws('open', 40.001)]), ['open']);
  assert.deepEqual(ids([ws('redrawn', 40.0002), ws('twice', 40.0004), ws('open', 40.001)]), ['open']); // new id, mapped twice
  assert.deepEqual(ids([ws('open', 40.001)]), ['open']); // gone from the sources: never put back
  assert.deepEqual(ids([ws('other', 41)]), ['other', 'open']); // a station elsewhere is untouched
});

test('every weigh station entry has a source and is inside the US', async () => {
  const { stations } = JSON.parse((await import('node:fs')).readFileSync(new URL('../weigh-hours.json', import.meta.url), 'utf8'));
  assert.equal(new Set(stations.map((e) => e.id)).size, stations.length);
  for (const e of stations) {
    assert.ok(e.drop || e.closed ? e.why : (e.hours || e.name) && e.url.startsWith('https://') && e.quote, e.id);
    assert.ok(e.lat > 24 && e.lat < 72 && e.lon > -180 && e.lon < -66 && /^[A-Z]{2}$/.test(e.st), e.id);
  }
});

test('a Speedco repair shop is never a truck stop, and leaves the pin beside it alone', async () => {
  const { fromAtp } = await import('../extras.mjs');
  const { mergeExtras } = await import('../pois.mjs');
  const { placeShops } = await import('../truck-shops.mjs');
  // Love's own list, as it was on 2026-12-26: the shop and the truck stop differ only in `shop`.
  const site = (props) => ({ geometry: { type: 'Point', coordinates: [-88.5687, 39.1355] }, properties: { ref: '9', 'addr:state': 'IL', 'addr:country': 'US', ...props } });
  const shop = fromAtp('loves_us', site({ brand: 'Speedco', name: 'Speedco', shop: 'truck_repair' }));
  const stop = fromAtp('loves_us', site({ brand: "Love's", name: "Love's Travel Stop" }));
  assert.deepEqual([shop.kind, shop.cat, shop.fuel, shop.diesel, shop.also], ['truck_repair', 'truck_repair', 0, 0, ['tire_shop']]);
  assert.equal(stop.kind, 'truck_stop');
  const petro = toPlace(at({ highway: 'services', name: 'Petro Stopping Centers' }, { type: 'Point', coordinates: [-88.5690, 39.1356] }));
  assert.deepEqual(placeShops(mergeExtras([petro], []), [shop]).map((r) => [r.kind, r.name]), [['truck_stop', 'Petro Stopping Centers'], ['truck_repair', 'Speedco']]);
  // Some mappers draw one as a service area.
  assert.equal(toPlace(at({ highway: 'services', name: 'Speedco Indianapolis' })).kind, 'truck_repair');
  assert.equal(toPlace(at({ highway: 'services', brand: "Love's", name: "Love's Travel Stop" })).kind, 'truck_stop');
});
