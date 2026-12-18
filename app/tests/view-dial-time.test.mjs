import assert from 'node:assert/strict';
import { test } from 'node:test';
import { loadTs, tsUrl } from './ts-load.mjs';

const T = await loadTs('surfaces/view-dial-time.ts', { '../view-time-state': await tsUrl('view-time-state.ts') });
const base = () => T.initialTime('2026-12-10');

test('a range keeps undated nodes and holds both ends', () => {
  assert.equal(T.inRange('2026-03-01', ['2026-02-01', '2026-03-01']), true); assert.equal(T.inRange('2026-03-02', ['2026-02-01', '2026-03-01']), false);
  assert.equal(T.inRange('', ['2026-02-01', '2026-03-01']), true); assert.equal(T.inRange('2020-01-01', null), true);
  assert.equal(T.inRange('2026-02-01', ['2026-02-01', '2026-03-01']), true);
});

test('the time bars: the first column is everything before, a drag spans both ends, a preset counts back from the last day', () => {
  const days = ['before', '2026-01-01', '2026-01-02', '2026-01-03', '2026-01-04'];
  let s = T.barStart(base(), days, 3); assert.deepEqual(s.tsel, ['2026-01-03', '2026-01-03']);
  s = T.barMove(s, days, 1); assert.deepEqual(s.tsel, ['2026-01-01', '2026-01-03']);
  s = T.barMove(s, days, 0); assert.deepEqual(s.tsel, ['0000-01-01', '2026-01-03']);
  s = T.barEnd(s); assert.equal(s.bar, null); assert.equal(T.barMove(s, days, 4), s, 'no drag, no change');
  assert.deepEqual(T.rangeOf(days, '2'), ['2026-01-03', '2026-01-04']); assert.deepEqual(T.rangeOf(days, '30'), ['2026-01-01', '2026-01-04']);
  assert.equal(T.rangeOf(days, 'all'), null);
  assert.equal(T.setRange(s, ['a', 'b']).asOf, '2026-12-10', 'the range keeps the rest of the state');
});

const nodes = [
  { id: 'old', k: 'decision', ct: '2026-11-01' },
  { id: 'in', k: 'record', ct: '2026-12-05' },
  { id: 'late', k: 'decision', ct: '2026-12-20', vf: '2026-12-20' },
  { id: 'nodate', k: 'concept' },
  { id: 'ended', k: 'decision', ct: '2026-12-01', vu: '2026-12-02' },
];

test('the as-of day removes nodes after it from lists, counts and bars, whatever the range', () => {
  const t = T.setRange(base(), ['2026-12-01', '2026-12-31']);
  assert.deepEqual(nodes.filter((n) => T.listed(n, t)).map((n) => n.id), ['old', 'in', 'nodate', 'ended']);
  const days = T.timeDays(nodes, t, 'before');
  assert.deepEqual(days, ['before', '2026-11-01', '2026-12-01', '2026-12-05']);
  const bars = T.barCounts(nodes, t, days, (n) => n.k);
  assert.equal(bars.reduce((a, b) => a + Object.values(b).reduce((x, y) => x + y, 0), 0), 3);
  assert.deepEqual(T.barCounts(nodes, t, days, (n) => n.k, ['record'])[3], {}, 'a kind turned off is not counted');
  assert.equal(T.ended(nodes[4], t), true); assert.equal(T.listed(nodes[4], t), true, 'ended stays listed');
});

test('outside the range a node stays and only dims; undated nodes and hubs never dim', () => {
  const t = T.setRange(base(), ['2026-12-01', '2026-12-31']);
  assert.equal(T.dimmed(nodes[0], t), true); assert.equal(T.listed(nodes[0], t), true);
  assert.equal(T.dimmed(nodes[1], t), false);
  assert.equal(T.dimmed(nodes[3], t), false);
  assert.equal(T.dimmed(nodes[0], t, true), false);
  assert.equal(T.dimmed(nodes[0], base()), false, 'no range, nothing dims');
});

test('a range end after the as-of day is cut to it, a range start after it drops the range', () => {
  assert.deepEqual(T.clipRange(['2026-12-01', '2026-12-31'], '2026-12-10'), ['2026-12-01', '2026-12-10']);
  assert.equal(T.clipRange(['2026-12-11', '2026-12-31'], '2026-12-10'), null);
  assert.deepEqual(T.clipRange(['2026-12-01', '2026-12-05'], '2026-12-10'), ['2026-12-01', '2026-12-05']);
  let t = T.setRange(base(), ['2026-12-01', '2026-12-31']);
  t = T.setAsOf(t, '2026-12-03'); assert.deepEqual(t.tsel, ['2026-12-01', '2026-12-03']);
  t = T.setAsOf(t, '2026-11-15'); assert.equal(t.tsel, null);
});

test('presets count only dated days up to the as-of day', () => {
  const t = T.setAsOf(base(), '2026-12-03');
  assert.deepEqual(T.presetRange(nodes, t, '1'), ['2026-12-01', '2026-12-01']);
  assert.deepEqual(T.presetRange(nodes, t, '7'), ['2026-11-01', '2026-12-01']);
  assert.equal(T.presetRange(nodes, t, 'all'), null);
});
