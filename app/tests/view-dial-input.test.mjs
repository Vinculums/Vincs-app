import assert from 'node:assert/strict';
import { test } from 'node:test';
import { loadTs } from './ts-load.mjs';

const I = await loadTs('surfaces/view-dial-input.ts');
const run = (events, key = 'L:decision') => { let gates = {}, steps = 0; for (const [dy, t, mode = 0] of events) { const r = I.wheelStep(gates, key, dy, mode, t); gates = r.gates; steps += r.step; } return { steps, gates }; };

test('one mouse wheel event of 100 is one step; four trackpad events of 12 at 60ms are one step, three are none', () => {
  assert.equal(run([[100, 0]]).steps, 1);
  assert.equal(run([[-100, 0]]).steps, -1);
  assert.equal(run([[12, 0], [12, 60], [12, 120], [12, 180]]).steps, 1);
  assert.equal(run([[12, 0], [12, 60], [12, 120]]).steps, 0);
});

test('mouse events are not held by the 45ms gap; the trackpad sum waits inside it and is kept for the next event', () => {
  assert.equal(run([[100, 0], [100, 10]]).steps, 2);
  const r = run([[100, 0], [30, 10], [30, 20]]);
  assert.equal(r.steps, 1, 'inside 45ms the sum of 60 does not step');
  assert.equal(r.gates['L:decision'].acc, 60, 'the sum is kept, not dropped');
  assert.equal(run([[100, 0], [30, 10], [30, 20], [1, 50]]).steps, 2, 'the next event after the gap steps');
});

test('line and page delta modes are turned into pixels, wings keep their own sums', () => {
  assert.equal(I.wheelPx(3, 1), 99); assert.equal(I.wheelPx(1, 2), 400); assert.equal(I.wheelPx(7, 0), 7);
  assert.equal(run([[2, 0, 1]]).steps, 1);
  let g = {}; g = I.wheelStep(g, 'a', 30, 0, 0).gates; const r = I.wheelStep(g, 'b', 30, 0, 100);
  assert.equal(r.step, 0); assert.equal(r.gates.a.acc, 30); assert.equal(r.gates.b.acc, 30);
});

test('a boundary drag is one step per 64px, the other way round to the finger', () => {
  let d = 0, steps = 0; for (const dy of [10, 63, 64, 100, 128, 200]) { const r = I.boundaryDrag(dy, d); d = r.done; steps += r.step; }
  assert.equal(steps, -3); assert.equal(d, 3);
  assert.deepEqual(I.boundaryDrag(-64, 0), { done: -1, step: 1 });
  assert.equal(I.DRAG_BOUNDARY, 64);
});

test('a wing drag follows the finger by row height and stays inside the list', () => {
  assert.equal(I.wingDrag(3, 56, 10, false), 1); assert.equal(I.wingDrag(3, -52, 10, true), 5);
  assert.equal(I.wingDrag(0, 999, 10, false), 0); assert.equal(I.wingDrag(0, -999, 10, false), 9); assert.equal(I.wingDrag(0, -999, 0, false), 0);
});

test('arrow keys step by one, Home and End go to the ends, other keys do nothing', () => {
  assert.deepEqual(I.keyMove('ArrowUp'), { by: -1 }); assert.deepEqual(I.keyMove('ArrowDown'), { by: 1 });
  assert.deepEqual(I.keyMove('Home'), { to: 'first' }); assert.deepEqual(I.keyMove('End'), { to: 'last' }); assert.equal(I.keyMove('Enter'), null);
});

test('pinchZoom scales proportionally and clamps within bounds', () => {
  assert.equal(I.pinchZoom(1, 100, 150), 1.5);
  assert.equal(I.pinchZoom(1, 100, 50), 1);
  assert.equal(I.pinchZoom(2, 100, 200), 2.5);
  assert.equal(I.pinchZoom(1.5, 0, 100), 1.5);
});

test('swipeAxis locks horizontal vs vertical movement and zone helpers map scroll positions', () => {
  assert.equal(I.swipeAxis(3, 3), null);
  assert.equal(I.swipeAxis(24, 6), 'x');
  assert.equal(I.swipeAxis(6, 24), 'y');
  assert.equal(I.zoneScrollLeft('L', 900, 300), 0);
  assert.equal(I.zoneScrollLeft('B', 900, 300), 300);
  assert.equal(I.zoneScrollLeft('D', 900, 300), 600);
  assert.equal(I.nearestZone(50, 900, 300), 'L');
  assert.equal(I.nearestZone(300, 900, 300), 'B');
  assert.equal(I.nearestZone(560, 900, 300), 'D');
});

test('inBand and wheelCanScrollWing let vertical container scroll pass through on overflow', () => {
  assert.equal(I.inBand(200, 180, 40), true);
  assert.equal(I.inBand(260, 180, 40), false);
  assert.equal(I.wheelCanScrollWing('L:decision', 0, 4, 100, true, true, 7), false);
  assert.equal(I.wheelCanScrollWing('L:decision', 0, 12, -100, true, true, 7), false);
  assert.equal(I.wheelCanScrollWing('L:decision', 0, 12, 100, true, true, 7), true);
  assert.equal(I.wheelCanScrollWing('L:decision', 11, 12, 100, true, true, 7), false);
  assert.equal(I.wheelCanScrollWing('L:decision', 11, 12, -100, true, true, 7), true);
  assert.equal(I.wheelCanScrollWing('L:decision', 0, 4, 100, false, true, 7), true);
  assert.equal(I.wheelCanScrollWing('B', 0, 4, 100, true, true, 7), true);
});
