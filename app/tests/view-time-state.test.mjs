import assert from 'node:assert/strict';
import { test } from 'node:test';
import { tsUrl } from './ts-load.mjs';

const T = await import(await tsUrl('view-time-state.ts'));

const AS_OF = '2026-12-10';
test('timeState counts from the as-of day: not yet, alive, ending, ended', () => {
  assert.equal(T.timeState({ vf: '2026-11-01', vu: '2026-12-31' }, AS_OF), 'ending', 'valid_until after the as-of day is ending, not ended');
  assert.equal(T.timeState({ vf: '2026-09-01', vu: '2026-12-01' }, AS_OF), 'ended');
  assert.equal(T.timeState({ vu: '2026-12-10' }, AS_OF), 'ended', 'ends on the as-of day');
  assert.equal(T.timeState({ vf: '2026-12-20' }, AS_OF), 'notyet');
  assert.equal(T.timeState({ vf: '2026-10-01' }, AS_OF), 'alive');
  assert.equal(T.timeState({}, AS_OF), 'alive');
  assert.match(T.localDay(), /^\d{4}-\d\d-\d\d$/);
  assert.equal(T.localDay(new Date(2026, 11, 10, 23, 30)), '2026-12-10', 'the device local date');
});
