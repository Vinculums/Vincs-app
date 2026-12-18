import assert from 'node:assert/strict';
import { test } from 'node:test';
import { installDom, El } from './mini-dom.mjs';
import { loadDialMount } from './helpers/dial-load.mjs';
import { DIAL_DATA, loadDial } from './helpers/dial-fixture.mjs';

const bus = new EventTarget();
globalThis.addEventListener = bus.addEventListener.bind(bus);
globalThis.removeEventListener = bus.removeEventListener.bind(bus);
installDom({ hash: '' });
Object.defineProperty(El.prototype, 'isConnected', { get: () => true });
globalThis.ResizeObserver ??= class { observe() {} unobserve() {} disconnect() {} };
globalThis.matchMedia = () => ({ matches: true, addEventListener() {}, removeEventListener() {} });
globalThis.requestAnimationFrame = (f) => setTimeout(() => f(0), 0);
globalThis.cancelAnimationFrame = clearTimeout;

const { T, M, W } = await loadDial();
const { mountDial, sinceHTML } = await loadDialMount();
const data = { nodes: DIAL_DATA.nodes.map((n) => ({ d: n.dl ? '' : 'billing', g: 0, ...n })), edges: DIAL_DATA.edges };
const wait = (ms = 40) => new Promise((r) => setTimeout(r, ms));
const mount = (ctx = {}) => {
  const host = document.createElement('div');
  document.body.append(host);
  return { host, h: mountDial(host, data, ctx) };
};
const click = (root, sel) => {
  const b = root.querySelector(sel);
  assert.ok(b, sel);
  b.click();
};

test('UIUX-09 & UIUX-10: expand mode switches All -> Folded -> Single without lingering Open text or stale Data layer Folded', async () => {
  const deselected = [];
  const selected = [];
  const { host, h } = mount({
    onSelect: (id) => selected.push(id),
    onDeselect: () => deselected.push(true),
  });
  try {
    await wait(90);
    assert.ok(h.centre(), 'mounted seed is selected');
    click(host, '[data-expand="folded"]');
    await wait(60);
    assert.equal(host.querySelector('[data-expand="folded"]').getAttribute('aria-checked'), 'true');
    assert.equal(h.centre(), '', 'folding all clears selection');
    assert.equal(deselected.length, 1, 'folding all triggers onDeselect');
    const svgHtml = host.querySelector('.dial-g').innerHTML;
    assert.ok(!svgHtml.includes('COPY.ui.dial.unfold'), 'no lingering SVG Open label when folded');

    click(host, '[data-expand="single"]');
    await wait(60);
    assert.equal(host.querySelector('[data-expand="single"]').getAttribute('aria-checked'), 'true');
    assert.ok(h.centre(), 'returning to single mode picks a valid node');
    assert.ok(selected.length >= 1, 'returning to single syncs selection back to host');
    assert.ok(!h.side.innerHTML.includes('COPY.ui.dial.folded'), 'card headers never stay stuck on Folded after switching back to Single');

    h.focus(null);
    assert.equal(h.centre(), '', 'programmatic focus(null) clears dial selection without loop');
  } finally {
    h.destroy();
  }
});

test('UIUX-09: wing state applyPending opens data wing in single mode on boundary turn and visitScope isolates topics', async () => {
  const t = T.initialTime('2026-12-10');
  const m = M.dialModel(DIAL_DATA);
  let s = W.setExpandMode(W.initialDial(m, t), m, 'single');
  assert.equal(W.expandModeOf(s), 'single');
  assert.ok(W.openWork(s), 'work wing open');
  assert.ok(W.openData(s), 'data wing open');

  const settle = (st) => {
    for (let i = 0; i < 400; i++) {
      const r = W.frame(st, m, true);
      st = r.state;
      if (!r.moving) return st;
    }
    throw new Error('never settled');
  };
  s = settle(W.want(s, 'concept:type.software', null, null));
  assert.equal(s.top, 'concept:type.software');
  assert.ok(W.openData(s), 'switching boundary top in single mode opens first non-empty data wing');

  const mem = new Map();
  const store = { getItem: (k) => mem.get(k) ?? null, setItem: (k, v) => mem.set(k, v) };
  const now = () => Date.parse('2026-12-10T12:00:00Z');
  const m1 = mount({ visit: { space: 'sp1', store, now }, visitScope: 'topic-a' });
  try {
    await wait(80);
    m1.h.focus('acme');
    await wait(40);
    assert.equal(m1.h.centre(), 'acme');
  } finally {
    m1.h.destroy();
  }

  const m2 = mount({ visit: { space: 'sp1', store, now }, visitScope: 'topic-b' });
  try {
    await wait(80);
    assert.notEqual(m2.h.centre(), 'acme', 'different topic does not restore previous topic visit selection');
  } finally {
    m2.h.destroy();
  }
});

test('UIUX-10: wheel on folded zone opens nearest wing automatically without lock', async () => {
  const { host, h } = mount();
  try {
    await wait(80);
    click(host, '[data-expand="folded"]');
    await wait(60);
    const svg = host.querySelector('.dial-g');
    svg.getBoundingClientRect = () => ({ left: 0, top: 0, width: 1520, height: 700 });
    const ev = { type: 'wheel', clientX: 250, clientY: 180, deltaY: 100, deltaMode: 0, preventDefault() {} };
    svg.dispatchEvent(ev);
    await wait(60);
    assert.equal(host.querySelector('[data-expand="folded"]').getAttribute('aria-checked'), 'false', 'wheel opens folded wing back to single');
  } finally {
    h.destroy();
  }
});

test('UIUX-11: time presets, kind filters, hops, infer active indicator, reset, and disabled Since when empty', async () => {
  const seenFilters = [];
  const { host, h } = mount({
    onFilter: (ids, total) => seenFilters.push({ count: ids.size, total }),
  });
  try {
    await wait(80);
    assert.equal(host.querySelector('[data-dial-filters]').hidden, true);
    assert.ok(seenFilters.length >= 1);
    const baseTotal = seenFilters[seenFilters.length - 1].total;

    click(host, '[data-pop="time"]');
    const pop = document.body.querySelector('.cmp-pop');
    click(pop, '[data-cmp-r="7"]');
    await wait(40);
    assert.ok(pop.querySelector('[data-cmp-r="7"]').classList.contains('on'));
    assert.equal(pop.querySelector('[data-cmp-r="7"]').getAttribute('aria-pressed'), 'true');
    assert.equal(host.querySelector('[data-pop="time"]').getAttribute('aria-pressed'), 'true');
    assert.equal(host.querySelector('[data-dial-filters]').hidden, false);
    assert.ok(host.querySelector('[data-clear-filter="time"]'));
    assert.ok(seenFilters[seenFilters.length - 1].count < baseTotal, '7d time filter narrows visible canvas set');

    click(host, '[data-hop]');
    globalThis.__choice.choose('3');
    await wait(40);
    assert.ok(host.querySelector('[data-clear-filter="hops"]'));

    click(host, '[data-infer]');
    await wait(40);
    assert.ok(host.querySelector('[data-clear-filter="infer"]'));

    click(host, '[data-clear-filter="all"]');
    await wait(40);
    assert.equal(host.querySelector('[data-dial-filters]').hidden, true);
    assert.equal(seenFilters[seenFilters.length - 1].count, baseTotal, 'reset restores full node count');

    const disabledSince = sinceHTML({ day: '2026-12-10', fresh: [], ended: [], newest: null });
    assert.match(disabledSince, /disabled aria-disabled="true"/);
    const activeSince = sinceHTML({ day: '2026-12-10', fresh: ['x1'], ended: [], newest: 'x1' });
    assert.ok(!activeSince.includes('disabled'));
  } finally {
    h.destroy();
  }
});

test('UIUX-09 regression: programmatic focus snaps synchronously without trailing rAF after restored sel=null visit and focus(null) cancels pending open timer', async () => {
  const origRaf = globalThis.requestAnimationFrame;
  const origMatch = globalThis.matchMedia;
  const mem = new Map();
  const store = { getItem: (k) => mem.get(k) ?? null, setItem: (k, v) => mem.set(k, v) };
  const now = () => Date.parse('2026-12-10T12:00:00Z');
  globalThis.matchMedia = () => ({ matches: false, addEventListener() {}, removeEventListener() {} });

  const m0 = mount({ visit: { space: 'sp-smoke', store, now }, visitScope: null });
  try {
    m0.h.focus('x6');
    m0.h.focus(null);
  } finally {
    m0.h.destroy();
  }

  let rafScheduled = 0;
  globalThis.requestAnimationFrame = (f) => { rafScheduled += 1; return origRaf(f); };
  const m1 = mount({ visit: { space: 'sp-smoke', store, now }, visitScope: null });
  try {
    m1.h.focus('x1');
    assert.equal(m1.h.centre(), 'x1');
    assert.equal(rafScheduled, 0, 'programmatic focus on restored visit snaps with zero trailing rAF');
    assert.match(m1.host.querySelector('.dial-lines').innerHTML, /<polygon /, 'lines are drawn synchronously on focus');
    assert.ok(m1.host.querySelector('.dial-nodes [data-id="x1"]').classList.contains('on'), 'focused node class applied immediately');
    await wait(20);
    assert.equal(rafScheduled, 0, 'no delayed rAF mutates canvas while typing');
  } finally {
    globalThis.requestAnimationFrame = origRaf;
    globalThis.matchMedia = origMatch;
    m1.h.destroy();
  }

  globalThis.matchMedia = () => ({ matches: false, addEventListener() {}, removeEventListener() {} });
  const m2 = mount();
  try {
    m2.h.focus(null);
    await wait(450);
    assert.equal(m2.h.centre(), '', 'focus(null) cancelled OPEN_DELAY timer without expanding seed');
    assert.equal(m2.host.querySelector('.dial-lines').innerHTML, '', 'timer cancellation did not expand seed lines');
  } finally {
    globalThis.matchMedia = origMatch;
    m2.h.destroy();
  }
});

test('UIUX-09 regression: onHit open-wing click and expand=folded update SVG .sel/.on classes synchronously before rAF runs', async () => {
  const origRaf = globalThis.requestAnimationFrame;
  const selected = [];
  const deselected = [];
  const { host, h } = mount({
    onSelect: (id) => selected.push(id),
    onDeselect: () => deselected.push(true),
  });
  try {
    await wait(90);
    assert.equal(h.centre(), 'x6');
    const queued = [];
    globalThis.requestAnimationFrame = (f) => { queued.push(f); return queued.length; };

    const x1 = host.querySelector('.dial-nodes [data-id="x1"]');
    const x6 = host.querySelector('.dial-nodes [data-id="x6"]');
    assert.ok(x1 && x6);
    assert.ok(x6.classList.contains('sel') && x6.classList.contains('on'));
    x1.fire('pointerdown', { pointerId: 1, clientX: 250, clientY: 210 });
    x1.fire('pointerup', { pointerId: 1, clientX: 250, clientY: 210 });

    assert.deepEqual(selected, ['x1'], 'onSelect invoked synchronously');
    assert.equal(h.centre(), 'x1');
    assert.ok(x1.classList.contains('sel') && x1.classList.contains('on'), 'clicked node gets .sel and .on synchronously before any rAF');
    assert.ok(!x6.classList.contains('sel') && !x6.classList.contains('on'), 'previous node loses .sel and .on synchronously before any rAF');
    assert.ok(queued.length >= 1, 'follow-up rAF was queued without being needed for initial DOM class sync');

    click(host, '[data-expand="folded"]');
    assert.equal(deselected.length, 1, 'onDeselect invoked synchronously on fold');
    assert.equal(h.centre(), '');
    assert.ok(!x1.classList.contains('sel') && !x1.classList.contains('on'), 'expand=folded clears .sel and .on synchronously before any rAF');
  } finally {
    globalThis.requestAnimationFrame = origRaf;
    h.destroy();
  }
});


