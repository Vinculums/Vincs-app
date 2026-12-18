import assert from 'node:assert/strict';
import { test } from 'node:test';
import { installDom, El } from './mini-dom.mjs';
import { loadDialMount } from './helpers/dial-load.mjs';
import { DIAL_DATA } from './helpers/dial-fixture.mjs';

const bus = new EventTarget();
globalThis.addEventListener = bus.addEventListener.bind(bus);
globalThis.removeEventListener = bus.removeEventListener.bind(bus);
installDom({ hash: '' });
Object.defineProperty(El.prototype, 'isConnected', { get: () => true });
globalThis.ResizeObserver ??= class { observe() {} unobserve() {} disconnect() {} };
globalThis.matchMedia = () => ({ matches: true, addEventListener() {}, removeEventListener() {} });
globalThis.requestAnimationFrame = (f) => setTimeout(() => f(0), 0);
globalThis.cancelAnimationFrame = clearTimeout;

const { mountDial } = await loadDialMount();
const data = { nodes: DIAL_DATA.nodes.map((n) => ({ d: '', g: 0, ...n })), edges: DIAL_DATA.edges };
const wait = (ms = 30) => new Promise((r) => setTimeout(r, ms));

import { readFile } from 'node:fs/promises';
const ACME = JSON.parse((await readFile(new URL('./helpers/dial-acme-brief.json', import.meta.url), 'utf8')).replaceAll('"org:acme"', '"acme"'));
const NOW = { decisions_in_force: ACME.as_of['2026-12-10'] };

function mount() {
  const calls = [], host = document.createElement('div'); document.body.append(host);
  const h = mountDial(host, data, { brief: async (id, asOf) => { calls.push([id, asOf]); return NOW; } });
  return { h, host, calls };
}
const click = (root, sel) => { const b = root.querySelector(sel); assert.ok(b, sel); b.click(); };

test('selecting an entity loads its brief for the day and the card shows the server verdict as it came', async () => {
  const { h, calls } = mount(); await wait(80);
  const before = calls.length;
  h.focus('acme'); await wait(60);
  assert.equal(calls.length, before + 1);
  assert.equal(calls.at(-1)[0], 'acme');
  assert.match(calls.at(-1)[1], /^\d{4}-\d{2}-\d{2}$/);
  const side = h.side.innerHTML;
  assert.ok(side.includes('COPY.ui.dial.field.force'), side);
  assert.ok(side.includes('decision:customer-terms'));
  assert.ok(side.includes('COPY.ui.dial.field.overridden') && side.includes('<s>decision:party-terms</s>'));
  assert.ok(side.includes('COPY.ui.dial.field.conflict') && side.includes('decision:acme-dollars') && side.includes('decision:acme-pounds'));
  h.destroy();
});

test('the inference toggle adds dotted lines: inherited decisions and the top class', async () => {
  const { h, host } = mount(); await wait(80); h.focus('acme'); await wait(60);
  const dashes = () => (host.querySelector('.dial-lines').innerHTML.match(/stroke-dasharray="4 3"/g) || []).length;
  assert.equal(dashes(), 0, 'no dotted line before the inference view');
  click(host, '[data-infer]'); await wait(40);
  assert.ok(host.querySelector('[data-infer]').getAttribute('aria-pressed') === 'true');
  assert.ok(dashes() >= 1, 'the inference view draws dotted lines');
  h.destroy();
});

test('a class or work node never asks for a brief, and the same entity on the same day asks once', async () => {
  const { h, host, calls } = mount(); await wait(80);
  assert.ok(calls.every(([id]) => id === 'acme'), 'the seed decision did not load a brief');
  h.focus('x2'); await wait(40);
  h.focus('concept:type.customer'); await wait(40);
  assert.ok(!calls.some(([id]) => id !== 'acme'));
  h.focus('acme'); await wait(40); const n = calls.length;
  click(host, '[data-hop]'); globalThis.__choice.choose('2'); await wait(40);
  assert.equal(calls.length, n);
  h.destroy();
});
