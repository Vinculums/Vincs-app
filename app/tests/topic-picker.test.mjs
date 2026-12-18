import assert from 'node:assert/strict';
import { test } from 'node:test';
import { installDom, El } from './mini-dom.mjs';
import { tsUrl } from './ts-load.mjs';

installDom({ hash: '#home' });
const tp = await import(await tsUrl('topic-picker.ts'));

test('topic-picker keeps only placePopover, and it places a popover below its anchor inside the window', () => {
  assert.deepEqual(Object.keys(tp), ['placePopover']);
  globalThis.innerWidth = 1000; globalThis.innerHeight = 800;
  const anchor = new El('button');
  anchor.getBoundingClientRect = () => ({ left: 900, top: 100, bottom: 130, width: 80, height: 30 });
  const pop = new El('div');
  tp.placePopover(pop, anchor);
  const px = (v) => Number(String(v).replace('px', ''));
  assert.ok(px(pop.style.left) + px(pop.style.width) <= 1000, 'stays inside the window');
  assert.equal(pop.style.top, '134px');
  assert.equal(pop.style.bottom, '');
});
