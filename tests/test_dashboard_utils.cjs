const assert = require('node:assert/strict');
const {filterEventsByLabel} = require('../web/dashboard_utils.js');

const events = [
  {event_id: 'upright-1', label: 'upright'},
  {event_id: 'slouching-1', label: 'slouching'},
  {event_id: 'leaning-1', label: 'leaning'},
  {event_id: 'unknown-1', label: 'unknown'},
  {event_id: 'missing-label'},
  {event_id: 'invalid-label', label: 'sitting'},
  null,
];

assert.deepEqual(filterEventsByLabel(events, '').map(event => event.event_id), [
  'upright-1', 'slouching-1', 'leaning-1', 'unknown-1',
]);

for (const label of ['upright', 'slouching', 'leaning', 'unknown']) {
  assert.deepEqual(filterEventsByLabel(events, label).map(event => event.label), [label]);
}

assert.deepEqual(filterEventsByLabel([], 'leaning'), []);
assert.deepEqual(filterEventsByLabel(events, 'invalid'), []);
assert.deepEqual(filterEventsByLabel(null, ''), []);
process.stdout.write('dashboard history filter checks passed\n');
