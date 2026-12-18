import assert from 'node:assert/strict';
import { test } from 'node:test';
import { tsUrl } from './ts-load.mjs';

const fit = await import(await tsUrl('gnb-fit.ts', {}));

test('the fit is the anchor offset from the GNB and the anchor width', () => {
  assert.deepEqual(fit.fitGnb({ left: 260, right: 1432 }, { left: 384.4, right: 1056.2 }, 1440), { pl: 124, w: 672 });
});

test('the fit stays inside the GNB when the anchor is wider', () => {
  assert.deepEqual(fit.fitGnb({ left: 260, right: 1000 }, { left: 240, right: 1200 }, 1100), { pl: 0, w: 740 });
});

test('the fit is off at 900 px and narrower, and with no anchor', () => {
  assert.equal(fit.fitGnb({ left: 0, right: 900 }, { left: 20, right: 880 }, 900), null);
  assert.equal(fit.fitGnb({ left: 0, right: 600 }, { left: 20, right: 580 }, 390), null);
  assert.equal(fit.fitGnb({ left: 0, right: 1400 }, null, 1440), null);
  assert.ok(fit.fitGnb({ left: 0, right: 901 }, { left: 20, right: 880 }, 901));
});

test('an anchor too narrow for a search box is not fitted', () => {
  assert.equal(fit.fitGnb({ left: 0, right: 1400 }, { left: 100, right: 200 }, 1440), null);
});
