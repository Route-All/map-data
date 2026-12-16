import { test } from 'node:test';
import assert from 'node:assert/strict';
import { normalizePenndot, penndotSources, inWindow } from '../events.mjs';

// PennDOT's documented plannedEvents example, with the key names its service really sends (camelCase, not the documentation's
// PascalCase; seen 2026-12-16), less the fields not read.
const PA = { id: 'penndot-planned', name: 'PennDOT' };
const event = (over = {}) => ({
  eventID: 276684, eventType: 'special event', facility: 'PA - 093', direction: 'both directions',
  fromLocLatLong: '41.0523311193851,-76.215080887329', toLocLatLong: '41.0521299646895,-76.224771669308', incidentLocLatLong: '',
  dateTimeEventOccurs: '2016-08-25 08:00', estDateTimeToOpen: '2016-09-04 16:00', lastUpdate: '2016-07-28 08:02:33', countyName: 'LUZERNE', laneStatus: 'closed',
  vehicleRestrictText: '', description: 'Special event on PA 93.', incidentMuniName: 'NESCOPECK [BORO]', noPermitTravel: 'F',
  maxLengthRestriction: 0, maxWidthRestriction: 0, maxHeightRestriction: 0, maxWeightRestriction: 0,
  eventRepetitionDetails: { repetitionID: '276684', occurs: 'Weekdays', startDate: '2016-25-08', endDate: '2016-04-09', dailyStartTime: '08:00', dailyEndTime: '16:00' },
  ...over,
});
const ONCE = { repetitionID: 'One Time Event', occurs: 'N/A', startDate: 'N/A', endDate: 'N/A', dailyStartTime: 'N/A', dailyEndTime: 'N/A' };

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

test('an event ends at its estimate, but a live one past its estimate keeps showing', () => {
  const e = event({ eventRepetitionDetails: ONCE, dateTimeEventOccurs: '2026-12-16 15:00', estDateTimeToOpen: '2026-12-16 18:00' });
  const LIVE = { id: 'penndot-live', name: 'PennDOT' }, end = Date.parse('2026-12-16T18:00:00-05:00');
  assert.equal(normalizePenndot(e, LIVE, end - 1).from, Date.parse('2026-12-16T15:00:00-05:00'));
  assert.equal(normalizePenndot(e, LIVE, end - 1).to, end);
  const late = normalizePenndot(e, LIVE, end + 1);
  assert.equal(late.to, null);
  assert.equal(inWindow(late, end + 1), true);
  assert.equal(normalizePenndot(e, PA, end + 1).to, end);
});

test('what stops an oversize load comes first and survives clipping', () => {
  const r = normalizePenndot(event({ eventRepetitionDetails: ONCE, noPermitTravel: 'T', maxWidthRestriction: 138, maxHeightRestriction: 162,
    maxWeightRestriction: 80000, description: 'word '.repeat(200) }), PA);
  assert.match(r.desc, /^No permit loads\. Maximum width 11 ft 6 in, height 13 ft 6 in, weight 80,000 lb\. word/);
});

test('crashes are left out unless they limit permit loads; reopened roads and events with no place are dropped', () => {
  assert.equal(normalizePenndot(event({ eventType: 'crash' }), PA), null);
  assert.equal(normalizePenndot(event({ eventType: 'downed tree', facility: '(2018) GREEN HILL RD' }), PA).road, 'GREEN HILL RD');
  assert.match(normalizePenndot(event({ eventType: 'winter weather', vehicleRestrictText: 'MOTORCYCLES, PERMITTED LOADS' }), PA).desc, /^Permit loads restricted\./);
  assert.equal(normalizePenndot(event({ actualDateTimeOpened: '2016-08-26 09:00:00' }), PA), null);
  assert.equal(normalizePenndot(event({ laneStatus: 'open' }), PA), null);
  assert.equal(normalizePenndot(event({ fromLocLatLong: '', toLocLatLong: '' }), PA), null);
  assert.equal(normalizePenndot(event({ fromLocLatLong: '', toLocLatLong: '', incidentLocLatLong: '41.05,-76.2' }), PA).line, null);
});

test('both methods are read with Basic auth only when the login is there, and an error body is not an empty feed', () => {
  assert.deepEqual(penndotSources({}), []);
  const [live, planned] = penndotSources({ penndot: 'user:pass' });
  assert.equal(live.url, 'https://eventsdata.dot.pa.gov/liveEvents');
  assert.equal(planned.url, 'https://eventsdata.dot.pa.gov/plannedEvents');
  assert.equal(live.headers.authorization, 'Basic dXNlcjpwYXNz');
  assert.equal(planned.parse({ values: [event()] }).length, 1);
  assert.throws(() => live.parse({ error: 'x' }), /not a list/);
});
