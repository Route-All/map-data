import test from 'node:test';
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';

const order = (states) =>
  execFileSync('bash', [new URL('../local/parbuild.sh', import.meta.url).pathname, '--order', states], { encoding: 'utf8' }).trim().split('\n');

test('parbuild builds every state exactly once, biggest first', () => {
  const got = order('delaware texas ohio rhode-island california');
  assert.deepEqual(got, ['texas', 'california', 'ohio', 'delaware', 'rhode-island']);
  assert.equal(new Set(got).size, got.length);
});

test('parbuild drops a state listed twice', () => {
  assert.deepEqual(order('texas delaware texas  delaware'), ['texas', 'delaware']);
});
