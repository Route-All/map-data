import { test } from 'node:test';
import assert from 'node:assert/strict';
import { normalizePenndot, penndotSources, inWindow } from '../events.mjs';

// PennDOT's own documented plannedEvents example, less the fields not read.
const PA = { id: 'penndot-planned', name: 'PennDOT' };
const event = (over = {}) => ({
  EventID: 276684, EventType: 'special event', Facility: 'PA - 093', Direction: 'both directions',
  FromLocLatLong: '41.0523311193851,-76.215080887329', ToLocLatLong: '41.0521299646895,-76.224771669308', IncidentLocLatLong: '',
  DateTimeEventOccurs: '2016-08-20 15:00', LastUpdate: '2016-07-28 08:02:33', CountyName: 'LUZERNE', LaneStatus: 'closed',
  VehicleRestrictText: '', Description: 'Special event on PA 93.', IncidentMuniName: 'NESCOPECK [BORO]', NoPermitTravel: 'F',
  MaxLengthRestriction: 0, MaxWidthRestriction: 0, MaxHeightRestriction: 0, MaxWeightRestriction: 0,
  EventRepetitionDetails: { RepetitionID: '276684', Occurs: 'Weekdays', StartDate: '2016-08-25', EndDate: '2016-09-04', DailyStartTime: '08:00', DailyEndTime: '16:00' },
  ...over,
});
const ONCE = { RepetitionID: 'One Time Event', Occurs: 'N/A', StartDate: 'N/A', EndDate: 'N/A', DailyStartTime: 'N/A', DailyEndTime: 'N/A' };

test('a repeating PennDOT closure keeps its dates, hours, road and place', () => {
  const r = normalizePenndot(event(), PA);
  assert.equal(r.id, 'penndot-planned:276684');
  assert.equal(r.type, 'closure');
  assert.equal(r.impact, 'all-lanes-closed');
  assert.equal(r.road, 'PA-93');
  assert.equal(r.dir, null);
  assert.equal(r.place, 'Nescopeck, Luzerne County');
  assert.equal(r.from, Date.parse('2016-08-25T08:00:00-04:00'));
  assert.equal(r.to, Date.parse('2016-09-04T16:00:00-04:00'));
  assert.equal(r.desc, 'Weekdays, 08:00 to 16:00. Special event on PA 93.');
  assert.deepEqual(r.line, [[-76.21508, 41.05233], [-76.22477, 41.05213]]);
});

test('a one-time event starts at its own time, in winter too, and has no end', () => {
  const r = normalizePenndot(event({ EventRepetitionDetails: ONCE, DateTimeEventOccurs: '2026-12-16 15:00' }), PA);
  assert.equal(r.from, Date.parse('2026-12-16T15:00:00-05:00'));
  assert.equal(r.to, null);
  assert.equal(inWindow(r, r.from), true);
});

test('what stops an oversize load comes first and survives clipping', () => {
  const r = normalizePenndot(event({ EventRepetitionDetails: ONCE, NoPermitTravel: 'T', MaxWidthRestriction: 138, MaxHeightRestriction: 162,
    MaxWeightRestriction: 80000, Description: 'word '.repeat(200) }), PA);
  assert.match(r.desc, /^No permit loads\. Maximum width 11 ft 6 in, height 13 ft 6 in, weight 80,000 lb\. word/);
});

test('crashes are left out unless they limit permit loads; reopened roads and events with no place are dropped', () => {
  assert.equal(normalizePenndot(event({ EventType: 'crash' }), PA), null);
  assert.match(normalizePenndot(event({ EventType: 'winter weather', VehicleRestrictText: 'MOTORCYCLES, PERMITTED LOADS' }), PA).desc, /^Permit loads restricted\./);
  assert.equal(normalizePenndot(event({ ActualDateTimeOpened: '2016-08-26 09:00:00' }), PA), null);
  assert.equal(normalizePenndot(event({ LaneStatus: 'open' }), PA), null);
  assert.equal(normalizePenndot(event({ FromLocLatLong: '', ToLocLatLong: '' }), PA), null);
  assert.equal(normalizePenndot(event({ FromLocLatLong: '', ToLocLatLong: '', IncidentLocLatLong: '41.05,-76.2' }), PA).line, null);
});

test('both methods are read with Basic auth only when the login is there, and an error body is not an empty feed', () => {
  assert.deepEqual(penndotSources({}), []);
  const [live, planned] = penndotSources({ penndot: 'user:pass' });
  assert.equal(live.url, 'https://eventsdata.dot.pa.gov/liveEvents');
  assert.equal(planned.url, 'https://eventsdata.dot.pa.gov/plannedEvents');
  assert.equal(live.headers.authorization, 'Basic dXNlcjpwYXNz');
  assert.equal(planned.parse({ Values: [event()] }).length, 1);
  assert.throws(() => live.parse({ error: 'x' }), /not a list/);
});
