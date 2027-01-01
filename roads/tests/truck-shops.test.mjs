import test from 'node:test';
import assert from 'node:assert/strict';
import { placeShops, shopKind, toShop } from '../truck-shops.mjs';

const kind = (p) => shopKind(p)?.kind ?? null;

test('a shop is kept only when its tag or its name says trucks', () => {
  assert.equal(kind({ shop: 'truck_repair', name: "Jerry's Truck Repair" }), 'truck_repair');
  assert.equal(kind({ shop: 'car_repair', name: 'Rush Truck Centers' }), 'truck_repair');
  assert.equal(kind({ shop: 'tyres', name: 'Southern Tire Mart' }), 'tire_shop');
  assert.equal(kind({ shop: 'tyres', name: 'Discount Tire' }), null);
  assert.equal(kind({ shop: 'car_repair', name: 'Midas' }), null);
  assert.equal(kind({ shop: 'truck_repair', name: "Bob's Auto Body" }), null);
});

test('a car dealer tagged for truck repair is not a truck shop, and an unnamed garage counts only at a truck stop', () => {
  const tag = { shop: 'car_repair', 'service:vehicle:truck_repair': 'yes' };
  assert.equal(kind({ ...tag, name: 'Honda of Dayton' }), null);
  assert.equal(shopKind(tag).atStop, true);
  const garage = toShop({ ...tag, '@id': 1 }, [-90, 40], () => null);
  const stop = () => ({ id: '2', kind: 'truck_stop', cat: 'truck_stop', name: 'Pilot', lat: 40.001, lon: -90 });
  assert.deepEqual(placeShops([], [garage]), []);
  const [row, ...rest] = placeShops([stop()], [garage]);
  assert.equal(rest.length, 0);
  assert.equal(row.shops[0].kind, 'truck_repair');
});

test("a truck stop's own shop goes on its row; an independent at the same exit keeps its pin", () => {
  const stop = { id: '1', kind: 'truck_stop', cat: 'truck_stop', name: "Love's Travel Stop", lat: 40, lon: -90 };
  const shop = (id, name) => toShop({ '@id': id, shop: 'truck_repair', name, phone: '+1 555-0100' }, [-90.001, 40.001], () => null);
  const out = placeShops([stop], [shop(2, "Love's Truck Care"), shop(3, "Jerry's Truck Repair")]);
  assert.deepEqual(out.map((r) => r.name), ["Love's Travel Stop", "Jerry's Truck Repair"]);
  assert.deepEqual(out[0].shops.map((s) => [s.name, s.phone]), [["Love's Truck Care", '+1 555-0100']]);
});
