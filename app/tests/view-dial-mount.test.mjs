import assert from 'node:assert/strict';
import { test } from 'node:test';
import { installDom, El } from './mini-dom.mjs';
import { loadDialMount } from './helpers/dial-load.mjs';
import { DIAL_DATA } from './helpers/dial-fixture.mjs';
import { srcText } from './ts-load.mjs';

const bus = new EventTarget();
globalThis.addEventListener = bus.addEventListener.bind(bus);
globalThis.removeEventListener = bus.removeEventListener.bind(bus);
installDom({ hash: '' });
Object.defineProperty(El.prototype, 'isConnected', { get: () => true });
globalThis.ResizeObserver ??= class { observe() {} unobserve() {} disconnect() {} };
globalThis.matchMedia = () => ({ matches: true, addEventListener() {}, removeEventListener() {} });
globalThis.requestAnimationFrame = (f) => setTimeout(() => f(0), 0);
globalThis.cancelAnimationFrame = clearTimeout;

const { mountDial, seedText, familyVar } = await loadDialMount();
const data = { nodes: DIAL_DATA.nodes.map((n) => ({ d: n.dl ? '' : 'billing', g: 0, ...n })), edges: DIAL_DATA.edges };
const wait = (ms = 30) => new Promise((r) => setTimeout(r, ms));
const mount = (ctx = {}) => { const host = document.createElement('div'); document.body.append(host); return { host, h: mountDial(host, data, ctx) }; };
const click = (root, sel) => { const b = root.querySelector(sel); assert.ok(b, sel); b.click(); };
const it = (host, id) => host.querySelector(`.dial-nodes [data-id="${id}"]`);

test('the toolbar above the graph: a hop menu, inference, segmented expand mode, then time, filter and legend; no as-of slider', async () => {
  const { host, h } = mount();
  const bar = host.querySelector('.dial-bar').innerHTML;
  assert.match(bar, /data-hop aria-haspopup="menu"/);
  assert.ok(bar.includes('data-infer aria-pressed="false"'));
  assert.ok(bar.includes('data-expand="single"') && bar.includes('data-expand="all"') && bar.includes('data-expand="folded"'));
  assert.ok(bar.includes('data-expand="all" aria-checked="true"'));
  assert.ok(bar.includes('data-pop="time"') && bar.includes('data-pop="filter"') && bar.includes('data-pop="legend"'), 'time, filter and legend sit in the graph toolbar');
  for (const gone of ['data-asof', 'data-whole', 'data-rels', 'data-layer', 'pin']) assert.ok(!bar.includes(gone), `no ${gone}`);
  h.destroy();
});

test('the hop menu offers 1, 2 and 3 hops and the choice shows on the button', async () => {
  const { host, h } = mount();
  click(host, '[data-hop]');
  assert.deepEqual(globalThis.__choice.choices.map((c) => c.value), ['1', '2', '3']);
  assert.equal(globalThis.__choice.current, '2');
  globalThis.__choice.choose('3'); await wait(10);
  assert.ok(host.querySelector('[data-hop]').innerHTML.includes('COPY.ui.dial.hop(3)'));
  h.destroy();
});

test('three areas with the shapes of the prototype: kind groups, top classes on the boundary, entities as rounded squares in a family colour', async () => {
  const { host, h } = mount(); await wait(60);
  for (const g of ['decision', 'record', 'episode', 'concept']) assert.ok(it(host, `G:${g}`), `group ${g}`);
  assert.match(it(host, 'G:decision').innerHTML, /<path d="M0 -[\d.]+L[\d.]+ 0L0 [\d.]+L-[\d.]+ 0Z"/, 'a decision is a diamond');
  for (const top of ['concept:type.party', 'concept:type.software', 'concept:type.place']) assert.ok(it(host, top), top);
  const acme = it(host, 'acme').innerHTML;
  assert.match(acme, /<rect [^>]*rx="2\.5"[^>]*style="fill:hsl\(var\(--family-\d\)\)"/, 'an entity is a borderless rounded square');
  assert.ok(it(host, 'initech').innerHTML.includes('width="6" height="6"'), 'a second type adds a small square');
  h.destroy();
});

test('at rest no line is drawn; after the seed opens, its one-hop rays and the seed chip appear', async () => {
  const { host, h } = mount();
  assert.equal(host.querySelector('.dial-lines').innerHTML, '', 'rest frame draws no line');
  await wait(80);
  assert.equal(h.centre(), 'x6');
  assert.match(host.querySelector('.dial-lines').innerHTML, /<polygon /, 'the seed draws tapered rays');
  assert.ok(h.side.innerHTML.includes('COPY.ui.dial.seed('), 'the card names why this is the first view');
  h.focus('acme'); await wait(60);
  assert.equal(h.centre(), 'acme');
  assert.ok(!h.side.innerHTML.includes('COPY.ui.dial.seed('), 'picking another node clears the seed chip');
  h.destroy();
});

test('the card is beside the graph and always there: three lines, then the picked node', async () => {
  const { host, h } = mount(); await wait(80);
  assert.ok(host.querySelector('.dial-body .dial-card'), 'the card is part of the dial, not a floating summary');
  assert.ok(h.side.innerHTML.includes('class="line3"'));
  assert.ok(h.side.innerHTML.includes('COPY.ui.dial.hopsReach('));
  h.destroy();
});

test('filter popover holds kind filter chips while legend popover stays read-only', async () => {
  const { host, h } = mount(); await wait(60);
  click(host, '[data-pop="legend"]');
  let pop = document.body.querySelector('.cmp-pop');
  assert.equal(pop.hidden, false);
  assert.equal(pop.querySelector('[data-cmp-k]'), null, 'legend has no interactive filter toggles');
  assert.ok(pop.querySelector('.cmp-lshapes'));
  assert.ok(pop.innerHTML.includes('COPY.ui.compass.legendRows.meaning'));
  click(host, '[data-pop="filter"]');
  pop = document.body.querySelector('.cmp-pop');
  assert.equal(pop.hidden, false);
  for (const k of ['concept', 'doc', 'decision', 'record', 'episode', 'bridge', 'entity']) assert.ok(pop.querySelector(`[data-cmp-k="${k}"]`), k);
  const entChip = pop.querySelector('[data-cmp-k="entity"]');
  assert.ok(entChip.innerHTML.includes('<rect class="shape"'), 'entity chip uses rounded square mark');
  assert.ok(Number(entChip.querySelector('em').textContent) > 0, 'entity chip counts entities separately');
  click(pop, '[data-cmp-k="decision"]'); await wait(40);
  assert.ok(pop.querySelector('[data-cmp-k="decision"]').classList.contains('off'));
  assert.equal(it(host, 'G:decision').querySelector('.cnt').textContent, '0', 'turning a kind off empties its group');
  click(pop, '[data-cmp-k="concept"]'); await wait(40);
  assert.ok(it(host, 'acme'), 'turning concepts off does not hide entities');
  click(pop, '[data-cmp-k="entity"]'); await wait(40);
  assert.equal(it(host, 'acme'), null, 'turning entities off hides entities');
  h.destroy();
});

test('the time popover keeps the earlier design: 7 days, 30 days, all and the day bars', async () => {
  const { host, h } = mount(); await wait(60);
  click(host, '[data-pop="time"]');
  const pop = document.body.querySelector('.cmp-pop');
  for (const r of ['7', '30', 'all']) assert.ok(pop.querySelector(`[data-cmp-r="${r}"]`), r);
  assert.ok(pop.querySelector('[data-bars]'));
  assert.ok(!pop.innerHTML.includes('data-asof'), 'no as-of field');
  h.destroy();
});

test('family colours come from tokens only, never a hex', async () => {
  for (const f of ['surfaces/view-dial.ts', 'surfaces/view-dial-draw.ts', 'surfaces/view-dial-scene.ts']) {
    const src = await srcText(f);
    assert.ok(!/#[0-9a-fA-F]{6}\b/.test(src.replace(/\$\{[^}]*\}/g, '')), `no hex in ${f}`);
  }
  assert.equal(familyVar({ tops: ['a', 'b'], topOf: (c) => c }, 'b'), 'hsl(var(--family-2))');
  assert.equal(familyVar({ tops: ['a'], topOf: (c) => c }, 'type:none'), 'hsl(var(--family-none))');
  assert.equal(seedText(null), '');
});

test('the view focusing a node right after mount keeps that node and never reports it as a click', async () => {
  const picked = [];
  const { h } = mount({ onSelect: (id) => picked.push(id) });
  h.focus('acme');
  await wait(80);
  assert.equal(h.centre(), 'acme', 'the delayed seed opening does not replace the focused node');
  assert.deepEqual(picked, [], 'a focus from the view is not a click, so it starts no second navigation');
  h.destroy();
});

test('large graphs virtualize SVG nodes to the visible window', async () => {
  const nodes = [
    { id: 'concept:type.item', k: 'concept', t: 'Item', dl: true },
    ...Array.from({ length: 500 }, (_, i) => ({ id: `decision:d${i}`, k: 'decision', t: `Decision ${i}`, d: 'core', g: 0 })),
    ...Array.from({ length: 2000 }, (_, i) => ({ id: `entity:e${i}`, k: 'entity', t: `Entity ${i}`, ty: ['item'], dl: true })),
  ];
  const big = { nodes, edges: [['decision:d0', 'entity:e0', 'ABOUT']] };
  const host = document.createElement('div');
  document.body.append(host);
  const h = mountDial(host, big, {});
  await wait(80);
  const rendered = host.querySelectorAll('.dial-nodes .node').length;
  assert.ok(rendered < 40, `expected < 40 SVG nodes for 2500 items, got ${rendered}`);
  h.destroy();
});

test('English dial copy has every key from Korean and no Hangul characters', async () => {
  const src = await srcText('copy.ts');
  const enStart = src.indexOf('const EN = {');
  const koStart = src.indexOf('const KO: Deck = {');
  assert.ok(enStart >= 0 && koStart > enStart);
  const enDialStart = src.indexOf('dial: {', enStart);
  const enDialEnd = src.indexOf('legend: "Legend"', enDialStart);
  assert.ok(enDialStart > enStart && enDialEnd > enDialStart);
  assert.ok(!/[가-힣]/.test(src.slice(enDialStart, enDialEnd)), 'EN dial copy has no Hangul');
});

test('dial view does not render redundant mobile zone switcher buttons', () => {
  const { host, h } = mount();
  assert.equal(host.querySelector('.dial-zones'), null);
  h.destroy();
});

test('opening the detail or document pane hides the dial summary card to prevent overlap', async () => {
  const css = await srcText('css/compass.css');
  assert.match(css, /#shell\[data-doc="open"\]\s+\.dial-card\s*\{\s*visibility:\s*hidden;\s*pointer-events:\s*none;\s*\}/);
  assert.match(css, /#shell\[data-doc="open"\]\s+\.dial-narrow\s+\.dial-card\s*\{\s*display:\s*none;\s*\}/);
});

test('mobile uses an overlay sheet with a close button, desktop fixes card height, and inline detail swaps the card body', async () => {
  const css = await srcText('css/compass.css');
  assert.match(css, /\.dial-card\s*\{[^}]*height:\s*100%;[^}]*align-self:\s*stretch;/);
  assert.match(css, /\.dial-narrow\s+\.dial-body\s*\{[^}]*grid-template-rows:\s*minmax\(0,\s*1fr\);/);
  assert.match(css, /\.dial-narrow\s+\.dial-card\s*\{[^}]*position:\s*absolute;[^}]*max-height:\s*45vh;/);
  assert.match(css, /\.dial-narrow\s+\.dial-card\[data-sheet="closed"\]\s*\{\s*display:\s*none;\s*\}/);
  let deselected = 0;
  const { host, h } = mount({ onDeselect: () => { deselected++; } });
  assert.equal(h.side.dataset.sheet, 'closed');
  await wait(80);
  assert.equal(h.side.dataset.sheet, 'open');
  h.setDetailOpen(true);
  assert.equal(h.side.dataset.mode, 'detail');
  assert.equal(h.detailSlot.hidden, false);
  assert.equal(host.querySelector('.dial-summary').hidden, true);
  h.setDetailOpen(false);
  assert.equal(h.side.dataset.mode, 'summary');
  assert.equal(h.detailSlot.hidden, true);
  assert.equal(host.querySelector('.dial-summary').hidden, false);
  click(h.side, '[data-sheet-close]');
  assert.equal(h.centre(), '');
  assert.equal(h.side.dataset.sheet, 'closed');
  assert.equal(deselected, 1);
  h.destroy();
});

test('graph uses logo mark loader and unified agent scrollbar styling across dial and base CSS', async () => {
  const viewSrc = await srcText('surfaces/view.ts');
  assert.ok(viewSrc.includes('loaderBlock("mark"'));
  assert.ok(!viewSrc.includes('loaderBlock("branch"'));
  const baseCss = await srcText('css/base.css');
  assert.match(baseCss, /--side-scroll-thumb/);
  assert.match(baseCss, /--side-scroll-thumb-hover/);
  const compassCss = await srcText('css/compass.css');
  assert.match(compassCss, /\.dial-scroll\s*\{[^}]*scrollbar-gutter:\s*stable;/);
  assert.match(compassCss, /\.dial-card\s*\{[^}]*scrollbar-gutter:\s*stable;/);
});
