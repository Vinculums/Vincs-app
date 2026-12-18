import assert from 'node:assert/strict';
import { test } from 'node:test';
import { installDom, El } from './mini-dom.mjs';
import { tsUrl, copyStub, COMPONENTS_STUB, srcText } from './ts-load.mjs';
import { dialUrls } from './helpers/dial-fixture.mjs';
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

const u = await dialUrls();
const V = await import(u.visit), M = await import(u.model), W = await import(u.wing), T = await import(u.time), S = await import(u.seed);
const E = await import(await tsUrl('surfaces/view-dial-empty.ts', { '../copy': copyStub('{}'), '../components': COMPONENTS_STUB }));
const { mountDial } = await loadDialMount();

const DAY = 86400000;
const t = T.initialTime('2026-12-10');
const memStore = (init = {}) => { const m = new Map(Object.entries(init)); return { getItem: (k) => (m.has(k) ? m.get(k) : null), setItem: (k, v) => m.set(k, String(v)), map: m }; };
const withEdges = (extra, nodes = DIAL_DATA.nodes) => ({ nodes, edges: [...DIAL_DATA.edges, ...extra] });
const visitAt = (ms, over = {}) => ({ at: new Date(ms).toISOString(), open: [], top: '', all: false, sel: null, hops: 1, infer: false, ...over });

test('visits are kept per device store and per space under a new key, and old view prefs are untouched', () => {
  const s = memStore({ 'vinc.view.prefs': '{"railW":40,"layer":"work","pv":6}' });
  V.writeVisit(s, 'me|a', visitAt(Date.parse('2026-12-09'), { sel: 'x6', hops: 2, infer: true }));
  assert.equal(V.readVisit(s, 'me|a').sel, 'x6');
  assert.equal(V.readVisit(s, 'me|a').hops, 2);
  assert.equal(V.readVisit(s, 'me|b'), null, 'another space does not see the first space visit');
  assert.equal(s.getItem('vinc.view.prefs'), '{"railW":40,"layer":"work","pv":6}');
  assert.ok(V.visitKey('me|a').startsWith('vinc.dial.visit:'));
  s.setItem(V.visitKey('me|c'), '{broken'); assert.equal(V.readVisit(s, 'me|c'), null);
  s.setItem(V.visitKey('me|d'), JSON.stringify({ at: '2026-12-09', hops: 9 })); assert.equal(V.readVisit(s, 'me|d').hops, 2, 'a bad hop count falls back to 2');
});

test('a visit within 7 days restores, the 8th day does not', () => {
  const now = Date.parse('2026-12-10T09:00:00Z');
  assert.ok(V.isFresh(visitAt(now - 7 * DAY), now));
  assert.ok(!V.isFresh(visitAt(now - 8 * DAY), now));
  assert.ok(!V.isFresh(null, now));
});

test('restore brings back open wings, top, selection without motion', () => {
  const m = M.dialModel(DIAL_DATA), base = W.initialDial(m, t);
  const v = visitAt(0, { open: ['L:record', 'D:concept:type.model'], top: 'concept:type.software', sel: 'bge-m3' });
  const r = V.restoreVisit(base, m, v, t);
  assert.equal(r.seed, false);
  const s = r.state;
  assert.equal(s.sel, 'bge-m3'); assert.equal(s.top, 'concept:type.software');
  assert.ok(s.wings['L:record'].open && s.wings['D:concept:type.model'].open);
  assert.equal(W.frame(s, m, false).moving, false, 'the restored state is already settled');
  for (const w of Object.values(s.wings)) assert.equal(w.pos, w.target);
});

test('an ended selection moves to its replacement; with none only its group opens; a deleted one asks for the seed', () => {
  const m = M.dialModel(withEdges([['x6', 'x5', 'SUPERSEDES']])), base = W.initialDial(m, t);
  assert.equal(V.restoreVisit(base, m, visitAt(0, { sel: 'x5' }), t).state.sel, 'x6');
  const m2 = M.dialModel(DIAL_DATA), r2 = V.restoreVisit(W.initialDial(m2, t), m2, visitAt(0, { sel: 'x5' }), t);
  assert.equal(r2.state.sel, null); assert.ok(r2.state.wings['L:decision'].open);
  assert.deepEqual(V.restoreVisit(base, m, visitAt(0, { sel: 'gone' }), t), { state: null, seed: true });
});

test('new since the last visit counts recorded_at only; ended counts decisions that ended in between', () => {
  const nodes = DIAL_DATA.nodes.map((n) => (n.id === 'x6' ? { ...n, ra: '2026-12-08T10:00:00Z' } : n.id === 'q2' ? { ...n, ra: '2026-12-05T00:00:00Z' } : n.id === 'x1' ? { ...n, ra: '2026-11-01T00:00:00Z' } : n));
  const m = M.dialModel({ nodes, edges: DIAL_DATA.edges });
  const since = V.sinceVisit(m, visitAt(Date.parse('2026-11-25T00:00:00Z')), t);
  assert.equal(since.day, '2026-11-25');
  assert.deepEqual(since.fresh.sort(), ['q2', 'x6'], 'x2 with no recorded time is unknown and not counted');
  assert.deepEqual(since.ended, ['x5']);
  assert.equal(since.newest, 'x6');
  assert.equal(S.seedOf(m, t, new Set(['x1'])).id, 'x1', 'the seed is picked from new decisions');
  assert.equal(S.seedOf(m, t, new Set(['q2'])), null, 'no new decision: the caller falls back to the usual seed');
});

test('the news button target opens the decision wing at that decision and selects it', () => {
  const m = M.dialModel(DIAL_DATA), s = W.initialDial(m, t), r = V.revealWork(s, m, 'x2');
  assert.equal(r.sel, 'x2'); assert.ok(r.wings['L:decision'].open);
  assert.equal(r.wings['L:decision'].items[r.wings['L:decision'].target], 'x2');
});

test('empty space: no nodes and no documents shows the connect panel, documents show the invite', () => {
  assert.equal(E.emptyKind(false, 0), 'connect');
  assert.equal(E.emptyKind(false, 3), 'invite');
  assert.equal(E.emptyKind(true, 0), 'scoped');
  assert.ok(!E.hasNodes([{ topic_description: true }])); assert.ok(E.hasNodes([{ id: 'a' }]));
  assert.match(E.arrivedHTML(), /nodesArrived[\s\S]*data-view-arrived-go[\s\S]*viewGraph/);
});

test('the view draws the connect panel for an empty space, keeps it on sync and tells new nodes arrived, and hands the dial its space', async () => {
  const src = await srcText('surfaces/view.ts');
  assert.ok(src.includes('setMsg(connectPanelHtml())'));
  assert.ok(src.includes('wireConnectPanel(msg)'));
  assert.match(src, /if \(spaceEmpty\) \{[\s\S]*hasNodes\(res\.nodes\)\) showArrived\(\);/);
  assert.ok(src.includes('visit: { space: spaceKey() }'));
  assert.ok(!src.includes('vinc.view.prefs'), 'the view does not clear old prefs');
});

const wait = (ms = 40) => new Promise((r) => setTimeout(r, ms));
const inData = (data) => ({ nodes: data.nodes.map((n) => ({ d: '', g: 0, ...n })), edges: data.edges });

test('mount: a second visit within 7 days restores hops, inference and selection, and the news button counts new and ended', async () => {
  const store = memStore(), now = Date.now();
  const nodes = DIAL_DATA.nodes.map((n) => (n.id === 'x1' ? { ...n, ra: new Date(now + 1000).toISOString() } : n));
  const host = document.createElement('div'); document.body.append(host);
  const h1 = mountDial(host, inData(DIAL_DATA), { visit: { space: 'me|a', store, now: () => now - 2 * DAY } });
  await wait();
  h1.focus('acme'); await wait();
  h1.destroy();
  const saved = V.readVisit(store, 'me|a'); assert.equal(saved.sel, 'acme');
  V.writeVisit(store, 'me|a', { ...saved, hops: 3, infer: true });
  const h2 = mountDial(host, inData({ nodes, edges: DIAL_DATA.edges }), { visit: { space: 'me|a', store, now: () => now } });
  assert.equal(h2.centre(), 'acme', 'the selected node comes back at once');
  const bar2 = host.querySelector('.dial-bar').innerHTML;
  assert.ok(host.querySelector('[data-hop]').innerHTML.includes('COPY.ui.dial.hop(3)'));
  assert.ok(bar2.includes('data-infer aria-pressed="true"'));
  assert.ok(!h2.side.innerHTML.includes('COPY.ui.dial.seed'), 'no seed chip on a restore');
  assert.match(bar2, /data-news[^>]*>[^<]*since\(\d+,\d+,1,0\)/, 'new 1 (x1), ended 0 in two days');
  assert.equal(V.readVisit(store, 'me|b'), null);
  h2.destroy();
});

test('mount: after 8 days the entry is normal, seeded from new decisions, and the new dot clears once picked', async () => {
  const store = memStore(), now = Date.now();
  V.writeVisit(store, 'me|a', visitAt(now - 8 * DAY, { sel: 'acme', hops: 3 }));
  const nodes = DIAL_DATA.nodes.map((n) => (n.id === 'x2' ? { ...n, ra: new Date(now - DAY).toISOString() } : n));
  const host = document.createElement('div'); document.body.append(host);
  const h = mountDial(host, inData({ nodes, edges: DIAL_DATA.edges }), { visit: { space: 'me|a', store, now: () => now } });
  assert.ok(host.querySelector('[data-hop]').innerHTML.includes('COPY.ui.dial.hop(2)'), 'hops are not restored after 7 days');
  assert.ok(host.querySelector('.dial-bar').innerHTML.includes('data-news'));
  await wait(60);
  assert.equal(h.centre(), 'x2', 'the seed is the new decision');
  h.focus('acme'); await wait();
  h.focus('x2'); await wait();
  const dot = host.querySelector('.dial-nodes [data-id="x2"] .dial-new');
  assert.ok(!dot || dot.getAttribute('visibility') === 'hidden', 'the dot is gone after a pick');
  h.destroy();
});
