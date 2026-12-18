import assert from 'node:assert/strict';
import { test } from 'node:test';
import { loadTs } from './ts-load.mjs';

const { popVertical } = await loadTs('surfaces/view-compass-pop.ts');
const card = { areaTop: 56, areaBottom: 720 };

test('R1: legend near the window bottom opens upward with the space above', () => {
  const v = popVertical({ ...card, btnTop: 673, btnBottom: 701, need: 300, gap: 8 });
  assert.equal(v.up, true);
  assert.equal(v.edge, 667);
  assert.equal(v.max, 667 - 64);
  assert.ok(v.max > 0);
});

test('R1: never 0 px or negative, even with the button past the area', () => {
  for (const btnTop of [700, 720, 760]) {
    const v = popVertical({ ...card, btnTop, btnBottom: btnTop + 28, need: 300 });
    assert.ok(v.max >= 1, `${btnTop}: ${v.max}`);
  }
  const tiny = popVertical({ areaTop: 0, areaBottom: 10, btnTop: 0, btnBottom: 10, need: 50 });
  assert.ok(tiny.max >= 1);
});

test('R3: a popover with room below keeps opening below at button bottom + 6', () => {
  const v = popVertical({ ...card, btnTop: 70, btnBottom: 98, need: 300, gap: 8 });
  assert.deepEqual(v, { up: false, edge: 104, max: 720 - 8 - 104 });
});

test('R3: stays below when it fits below even if above is larger', () => {
  const v = popVertical({ ...card, btnTop: 500, btnBottom: 528, need: 100 });
  assert.equal(v.up, false);
});

test('stays below when below is short but above is shorter still', () => {
  const v = popVertical({ areaTop: 0, areaBottom: 400, btnTop: 100, btnBottom: 128, need: 500 });
  assert.equal(v.up, false);
});
