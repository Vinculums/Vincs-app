import assert from 'node:assert/strict';
import { test, beforeEach } from 'node:test';
import { loadTs, tsUrl, copyStub, COMPONENTS_STUB } from './ts-load.mjs';

const viewUrl = await tsUrl('view-url.ts');
const nav = await loadTs('nav-state.ts', { './view-url': viewUrl });
const titleMod = await loadTs('page-title.ts');
const n3Mod = await loadTs('view-n3.ts', {
  './copy': copyStub("{ ui: { viewx: { gateway: ' · gateway', statKind: 'Kind', statTopic: 'Topic', statLinks: 'Links', statDirection: 'Direction', statAttached: 'Attached', statsFrom: 'from', statDir: (a, b) => a + '/' + b }, common: { none: 'none' } }, author: { kinds: { concept: 'Concept' } } }"),
  './components': COMPONENTS_STUB,
  './node-validity': await tsUrl('node-validity.ts'),
  './nav-state': await tsUrl('nav-state.ts', { './view-url': viewUrl }),
});

let calls, pushes, replaces, loc;
const gates = new Map();
const failing = new Set();
let known, remote;

function host(over = {}) {
  return {
    domainOf: (id) => known[id],
    fetchDomain: async (id) => { calls.push(['fetchDomain', id]); return remote[id]; },
    cardOpen: () => false,
    pick: () => false,
    load: async (scope, current) => {
      calls.push(['load', scope]);
      if (gates.has(scope)) await gates.get(scope);
      return current() ? (failing.has(scope) ? 'failed' : 'ok') : 'stale';
    },
    cancelLoad: () => calls.push(['cancel']),
    centre: (n, p, fresh) => calls.push(['centre', n.scope, n.focus, fresh]),
    chip: (n) => calls.push(['chip', n.scope, n.focus]),
    row: (n) => calls.push(['row', n.scope, n.focus]),
    panel: (n, p, m) => calls.push(['panel', n.scope, n.focus, nav.panelKey(n.panel), m.card]),
    title: (n) => calls.push(['title', n.scope, n.focus]),
    ...over,
  };
}

beforeEach(() => {
  calls = []; pushes = []; replaces = []; gates.clear(); failing.clear();
  known = { 'concept:a': 'vinc/design', 'concept:b': 'vinc/dev', 'concept:root': '' };
  remote = {};
  loc = { hash: '#view' };
  globalThis.location = loc;
  globalThis.history = {
    state: null,
    pushState(s, _t, u) { this.state = s; loc.hash = u; pushes.push(u); },
    replaceState(s, _t, u) { this.state = s; loc.hash = u; replaces.push(u); },
    back() { calls.push(['back']); },
  };
});

const mount = (state, loaded = state.scope, over = {}) => {
  nav.setNavHost(host(over));
  nav.seedNav(state);
  nav.markLoaded(loaded);
};
const st = (scope, focus = null, panel = 'none') => ({ scope, focus, panel });
const loads = () => calls.filter((c) => c[0] === 'load').map((c) => c[1]);
const enc = encodeURIComponent;

const ENTRIES = [
  ['canvas node, same topic', st('vinc/design'), { via: 'canvas-node', id: 'concept:a', domain: 'vinc/design' }, st('vinc/design', 'concept:a'), true, `#view/${enc('vinc/design')}/trace/${enc('concept:a')}`],
  ['canvas node, other topic', st('vinc/design'), { via: 'canvas-node', id: 'concept:b', domain: 'vinc/dev' }, st('vinc/dev', 'concept:b'), true, `#view/${enc('vinc/dev')}/trace/${enc('concept:b')}`],
  ['canvas node, whole map', st(null), { via: 'canvas-node', id: 'concept:b', domain: 'vinc/dev' }, st(null, 'concept:b'), true, `#view/trace/${enc('concept:b')}`],
  ['canvas hub inside the scope', st('vinc/design'), { via: 'canvas-hub', topic: 'vinc/design/ui' }, st('vinc/design'), false, `#view/${enc('vinc/design')}`],
  ['canvas hub of a gateway topic', st('vinc/design'), { via: 'canvas-hub', topic: 'vinc/dev' }, st('vinc/dev'), true, `#view/${enc('vinc/dev')}`],
  ['canvas press again', st('vinc/design', 'concept:a'), { via: 'canvas-open', id: 'concept:a', domain: 'vinc/design' }, st('vinc/design', 'concept:a', 'detail'), false, `#view/${enc('vinc/design')}/trace/${enc('concept:a')}`],
  ['side panel link', st('vinc/design', 'concept:a', 'detail'), { via: 'side-link', id: 'concept:b', domain: 'vinc/dev' }, st('vinc/dev', 'concept:b', 'detail'), true, `#view/${enc('vinc/dev')}/trace/${enc('concept:b')}`],
  ['floating card link', st('vinc/design', 'concept:a'), { via: 'card-link', id: 'concept:b', domain: 'vinc/dev' }, st('vinc/dev', 'concept:b'), true, `#view/${enc('vinc/dev')}/trace/${enc('concept:b')}`],
  ['node item link', st('vinc/design', 'concept:a', 'detail'), { via: 'node-item', id: 'concept:b', domain: 'vinc/dev' }, st('vinc/dev', 'concept:b', 'detail'), true, `#view/${enc('vinc/dev')}/trace/${enc('concept:b')}`],
  ['reader chip', st('vinc/design', 'concept:a', { doc: 'notes' }), { via: 'reader-chip', id: 'concept:b', domain: 'vinc/dev', open: true }, st('vinc/dev', 'concept:b', 'detail'), true, `#view/${enc('vinc/dev')}/trace/${enc('concept:b')}`],
  ['edge detail', st('vinc/design', 'concept:a'), { via: 'edge' }, st('vinc/design', 'concept:a', 'edge'), false, `#view/${enc('vinc/design')}/trace/${enc('concept:a')}`],
  ['search result', st('vinc/design'), { via: 'search', id: 'concept:b', domain: 'vinc/dev' }, st('vinc/dev', 'concept:b'), true, `#view/${enc('vinc/dev')}/trace/${enc('concept:b')}`],
  ['LNB node row', st(null), { via: 'lnb-node', id: 'concept:a', domain: 'vinc/design' }, st(null, 'concept:a'), true, `#view/trace/${enc('concept:a')}`],
  ['LNB topic row', st('vinc/design', 'concept:a', 'detail'), { via: 'lnb-topic', topic: 'vinc/dev' }, st('vinc/dev'), true, `#view/${enc('vinc/dev')}`],
  ['address', st('vinc/design'), { via: 'address', hash: `#view/${enc('vinc/dev')}/trace/${enc('concept:b')}` }, st('vinc/dev', 'concept:b'), false, `#view/${enc('vinc/dev')}/trace/${enc('concept:b')}`],
];

for (const [name, prev, entry, want, push, url] of ENTRIES) {
  test(`entry point: ${name} commits the modelled state, push flag and address`, async () => {
    mount(prev);
    loc.hash = nav.urlOf(prev);
    await nav.go(entry);
    assert.deepEqual(nav.navState(), want);
    const same = nav.sameState(prev, want) && !pushes.length && !replaces.length;
    if (!same) assert.equal(loc.hash, url);
    assert.equal(pushes.length, push && url !== nav.urlOf(prev) ? 1 : 0, 'pushState count');
    assert.equal(nav.urlOf(nav.navState()), url);
  });
}

test('every commit tells the subscribers the same scope and focus in the fixed order', async () => {
  mount(st('vinc/design'), 'vinc/design');
  await nav.go({ via: 'canvas-node', id: 'concept:b', domain: 'vinc/dev' });
  const order = calls.map((c) => c[0]);
  assert.deepEqual(order, ['load', 'centre', 'chip', 'row', 'panel', 'title']);
  for (const c of calls.slice(1)) assert.deepEqual(c.slice(1, 3), ['vinc/dev', 'concept:b'], c[0]);
  assert.equal(loc.hash, `#view/${enc('vinc/dev')}/trace/${enc('concept:b')}`);
});

test('a click on another topic from a scope loads exactly that topic once and centres the target', async () => {
  mount(st('vinc/design'));
  await nav.go({ via: 'canvas-node', id: 'concept:b', domain: 'vinc/dev' });
  assert.deepEqual(loads(), ['vinc/dev']);
  assert.deepEqual(calls.find((c) => c[0] === 'centre'), ['centre', 'vinc/dev', 'concept:b', true]);
});

test('from the whole map a node click issues no request and keeps the scope null', async () => {
  mount(st(null));
  await nav.go({ via: 'canvas-node', id: 'concept:b', domain: 'vinc/dev' });
  assert.deepEqual(loads(), []);
  assert.equal(nav.navState().scope, null);
  assert.equal(nav.navState().focus, 'concept:b');
});

test('a same-topic target through the card link or the node item link never re-fetches', async () => {
  for (const via of ['card-link', 'node-item', 'side-link']) {
    calls = [];
    mount(st('vinc/design', 'concept:x'));
    await nav.go({ via, id: 'concept:a', domain: 'vinc/design/ui' });
    assert.deepEqual(loads(), [], via);
    assert.equal(nav.navState().scope, 'vinc/design');
  }
});

test('an entry point without a domain resolves it from the loaded nodes, else from the node context call', async () => {
  mount(st('vinc/design'));
  await nav.go({ via: 'search', id: 'concept:b' });
  assert.deepEqual(calls.filter((c) => c[0] === 'fetchDomain'), [], 'the loaded node answered');
  assert.equal(nav.navState().scope, 'vinc/dev');
  calls = [];
  remote['concept:far'] = 'research/papers';
  mount(st('vinc/design'));
  await nav.go({ via: 'node-item', id: 'concept:far' });
  assert.deepEqual(calls.filter((c) => c[0] === 'fetchDomain'), [['fetchDomain', 'concept:far']]);
  assert.equal(nav.navState().scope, 'research/papers');
  calls = [];
  mount(st('vinc/design'));
  await nav.go({ via: 'node-item', id: 'concept:missing' });
  assert.equal(nav.navState().scope, 'vinc/design', 'an unknown domain keeps the scope');
  assert.equal(nav.navState().focus, 'concept:missing');
});

test('a newer commit cancels an older pending fetch', async () => {
  mount(st('vinc/design'));
  let open;
  gates.set('vinc/dev', new Promise((r) => { open = r; }));
  const first = nav.commit(st('vinc/dev', 'concept:b'), { push: true });
  const second = await nav.commit(st('research', 'concept:r'), { push: true });
  assert.equal(second, true);
  open();
  assert.equal(await first, false);
  assert.deepEqual(loads(), ['vinc/dev', 'research']);
  const panels = calls.filter((c) => c[0] === 'panel');
  assert.equal(panels.length, 1);
  assert.equal(panels[0][1], 'research');
  assert.deepEqual(pushes, [`#view/research/trace/${enc('concept:r')}`]);
});

test('going back to the loaded scope while another is still loading cancels that load', async () => {
  mount(st('vinc/design'), 'vinc/design');
  let open;
  gates.set('vinc/dev', new Promise((r) => { open = r; }));
  const first = nav.commit(st('vinc/dev'), { push: true });
  await nav.commit(st('vinc/design', 'concept:a'), { push: true });
  open();
  assert.equal(await first, false);
  assert.ok(calls.some((c) => c[0] === 'cancel'));
  calls = [];
  await nav.go({ via: 'canvas-node', id: 'concept:a', domain: 'vinc/design' });
  assert.deepEqual(loads(), [], 'the displayed scope is still loaded after a cancelled load');
});

test('a single canvas click on a node moves the focus and the open panel and the address to that node', async () => {
  mount(st('vinc/design', 'concept:a', 'detail'));
  await nav.go({ via: 'canvas-node', id: 'concept:c', domain: 'vinc/design' });
  const panel = calls.find((c) => c[0] === 'panel');
  assert.deepEqual(panel.slice(1, 4), ['vinc/design', 'concept:c', 'detail']);
  assert.equal(loc.hash, `#view/${enc('vinc/design')}/trace/${enc('concept:c')}`);
  mount(st('vinc/design', 'concept:a', 'edge'));
  await nav.go({ via: 'canvas-node', id: 'concept:c', domain: 'vinc/design' });
  assert.equal(nav.navState().panel, 'detail', 'an edge panel does not keep showing the old link');
  mount(st('vinc/design', 'concept:a', { doc: 'notes' }));
  await nav.go({ via: 'canvas-node', id: 'concept:c', domain: 'vinc/design' });
  assert.equal(nav.navState().panel, 'detail');
});

test('addresses: scope plus node, document and read are written and read back; legacy forms land as before', () => {
  const table = [
    [st('vinc/design', 'concept:a'), `#view/${enc('vinc/design')}/trace/${enc('concept:a')}`],
    [st('vinc/design', null, { doc: 'notes' }), `#view/${enc('vinc/design')}/doc/notes`],
    [st('vinc/design', 'concept:a', { doc: 'notes' }), `#view/${enc('vinc/design')}/read/${enc('concept:a')}/notes`],
    [st(null, 'concept:a'), `#view/trace/${enc('concept:a')}`],
    [st(null, null, { doc: 'notes' }), '#view/doc/notes'],
    [st(null, 'concept:a', { doc: 'notes' }), `#view/read/${enc('concept:a')}/notes`],
    [st('vinc/design'), `#view/${enc('vinc/design')}`],
    [st(null), '#view'],
    [st('한글/주제', 'concept:가'), `#view/${enc('한글/주제')}/trace/${enc('concept:가')}`],
  ];
  for (const [state, url] of table) {
    assert.equal(nav.urlOf(state), url);
    assert.deepEqual(nav.stateOf(url), state, url);
  }
  const legacy = [
    ['#view', st(null)],
    ['#view/a,b', st('a,b')],
    ['#view/trace/x', st(null, 'x')],
    ['#view/read/n', st(null, 'n', 'detail')],
    ['#view/read/n/d', st(null, 'n', { doc: 'd' })],
    ['#view/doc/d', st(null, null, { doc: 'd' })],
    ['#view/ids/a,b', st(null)],
    ['#view/vinc/engineering', st('vinc/engineering')],
    [`#view/trace/${enc('domain:vinc/design')}`, st('vinc/design')],
    ['#view/compare', st(null)],
  ];
  for (const [url, state] of legacy) assert.deepEqual(nav.stateOf(url), state, url);
  assert.deepEqual(nav.stateOf('#view', ['x/y']), st('x/y'), 'the saved scope applies to a bare #view');
  assert.ok(!nav.urlOf(st('vinc/design', 'concept:a')).includes('domain:'));
  assert.ok(!nav.urlOf(st('a,b', 'n')).includes('trace/domain'));
});

test('scope, focus and opening a document push; panel toggles, the whole map and an address do not', async () => {
  mount(st('vinc/design'));
  await nav.go({ via: 'canvas-node', id: 'concept:a', domain: 'vinc/design' });
  assert.equal(pushes.length, 1);
  await nav.go({ via: 'panel-open' });
  await nav.go({ via: 'panel-close' });
  await nav.go({ via: 'edge' });
  await nav.go({ via: 'canvas-hub', topic: 'vinc/design/ui' });
  assert.equal(pushes.length, 1, 'panel and hub moves add no history entry');
  await nav.go({ via: 'reader', doc: 'notes', node: 'concept:a', domain: 'vinc/design' });
  assert.equal(pushes.length, 2);
  assert.equal(loc.hash, `#view/${enc('vinc/design')}/read/${enc('concept:a')}/notes`);
  await nav.go({ via: 'lnb-topic', topic: 'vinc/dev' });
  assert.equal(pushes.length, 3);
  await nav.go({ via: 'address', hash: '#view/vinc%2Fdesign' });
  assert.equal(pushes.length, 3, 'Back and Forward restore without a new entry');
  assert.equal(history.state.vinc, 3);
  assert.equal(nav.canGoBack(), true);
  assert.equal(nav.goBack(), true);
  assert.deepEqual(calls.at(-1), ['back']);
});

test('a hashchange to a view address is applied in place and a change of surface still remounts', () => {
  const seen = [];
  const apply = (h) => { seen.push(h); return true; };
  assert.equal(nav.appliedInPlace('view', 'view', '#view/vinc%2Fdesign', apply), true);
  assert.equal(nav.appliedInPlace('view', 'view', '#view', apply), true);
  assert.equal(nav.appliedInPlace('home', 'view', '#home', apply), false);
  assert.equal(nav.appliedInPlace('view', 'search', '#view', apply), false);
  assert.equal(nav.appliedInPlace('view', 'view', '#view/x', undefined), false);
  assert.equal(nav.appliedInPlace('view', 'view', '#view/x', () => false), false);
  assert.deepEqual(seen, ['#view/vinc%2Fdesign', '#view']);
});

test('Escape closes the panel, then the card, then clears the selection, and never changes the scope', () => {
  const open = st('vinc/design', 'concept:a', 'detail');
  const one = nav.escapeStep(open, true);
  assert.deepEqual(one, { next: st('vinc/design', 'concept:a'), push: false });
  const two = nav.escapeStep(one.next, true);
  assert.deepEqual(two, { card: true });
  const three = nav.escapeStep(one.next, false);
  assert.deepEqual(three, { next: st('vinc/design'), push: true });
  assert.equal(nav.escapeStep(three.next, false), null);
  for (const s of [open, one.next, three.next, st(null, 'x', { doc: 'd' })]) {
    const step = nav.escapeStep(s, false);
    if (step && step.next) assert.equal(step.next.scope, s.scope);
  }
});

test('a hub click inside the loaded scope moves the canvas only', async () => {
  mount(st('vinc/design', 'concept:a'));
  await nav.go({ via: 'canvas-hub', topic: 'vinc' });
  await nav.go({ via: 'canvas-hub', topic: '' });
  await nav.go({ via: 'canvas-hub', topic: 'vinc/design/ui' });
  assert.deepEqual(calls, []);
  assert.deepEqual(pushes, []);
  assert.deepEqual(replaces, []);
  assert.deepEqual(nav.plan(st('vinc/design'), { via: 'canvas-hub', topic: 'vinc/design' }), { local: true });
  assert.deepEqual(nav.plan(st(null), { via: 'canvas-hub', topic: 'anything' }), { local: true });
});

test('topic detail links commit a scope and never write a node address for a topic', async () => {
  mount(st('vinc/design/ui', null, 'detail'));
  await nav.go({ via: 'topic-link', topic: 'vinc' });
  assert.deepEqual(nav.navState(), st('vinc', null, 'detail'));
  assert.equal(loc.hash, `#view/vinc`);
  await nav.go({ via: 'topic-open', topic: 'vinc/design' });
  assert.equal(nav.navState().scope, 'vinc/design');
  assert.ok(!loc.hash.includes('trace'));
});

test('the document title shows the focus, else the scope path, else the graph label, then the product, and resets', () => {
  globalThis.document = { title: '' };
  titleMod.setBaseTitle('Vinc · tagline');
  assert.equal(titleMod.pageTitleOf({ focus: 'Alpha', scope: 'vinc/design', graph: 'Graph' }), 'Alpha · Vinc');
  assert.equal(titleMod.pageTitleOf({ focus: null, scope: 'vinc/design', graph: 'Graph' }), 'vinc / design · Vinc');
  assert.equal(titleMod.pageTitleOf({ focus: null, scope: 'a,b/c', graph: 'Graph' }), 'a, b / c · Vinc');
  assert.equal(titleMod.pageTitleOf({ focus: null, scope: null, graph: 'Graph' }), 'Graph · Vinc');
  titleMod.setPageTitle(titleMod.pageTitleOf({ focus: 'Alpha', scope: null, graph: 'Graph' }));
  assert.equal(document.title, 'Alpha · Vinc');
  titleMod.setPageTitle(null);
  assert.equal(document.title, 'Vinc · tagline');
});

test('toN3 takes the scope: a node outside it is a gateway and the side panel says so', () => {
  const nodes = [{ id: 'concept:in', label: 'In', domain: 'vinc/design/ui' }, { id: 'concept:out', label: 'Out', domain: 'vinc/dev' },
    { id: 'bridge:x', label: 'X', domain: '', kind: 'bridge' }];
  const inside = n3Mod.toN3(nodes, 'vinc/design');
  assert.deepEqual(inside.map((n) => n.gateway), [false, true, false]);
  assert.deepEqual(n3Mod.toN3(nodes, null).map((n) => n.gateway), [false, false, false], 'the whole map has no gateways');
  assert.deepEqual(n3Mod.toN3(nodes, 'vinc/design,vinc/dev').map((n) => n.gateway), [false, false, false]);
  const links = { executed: true, out: 1, in: 0, attached: 0, degree: 1, items: [] };
  assert.ok(n3Mod.nodeStatsHTML(inside[1], links, 'concept').includes('gateway'), 'the outside node carries the gateway note');
  assert.ok(!n3Mod.nodeStatsHTML(inside[0], links, 'concept').includes('gateway'));
});

test('after a failed load the previously loaded scope is loaded again when it is committed back', async () => {
  mount(st('vinc/design'), 'vinc/design');
  failing.add('empty/topic');
  await nav.commit(st('empty/topic'), { push: true });
  await nav.go({ via: 'crumb', topic: 'vinc/design' });
  assert.deepEqual(loads(), ['empty/topic', 'vinc/design']);
  await nav.go({ via: 'crumb', topic: null });
  assert.deepEqual(loads(), ['empty/topic', 'vinc/design', null], 'the empty state show-all button loads the whole map');
});

test('pressing the focused node again recentres the canvas, a panel toggle does not', async () => {
  mount(st('vinc/design', 'concept:a'));
  await nav.go({ via: 'canvas-open', id: 'concept:a', domain: 'vinc/design' });
  assert.deepEqual(calls.find((c) => c[0] === 'centre'), ['centre', 'vinc/design', 'concept:a', true]);
  calls = [];
  await nav.go({ via: 'canvas-node', id: 'concept:a', domain: 'vinc/design' });
  assert.equal(calls.find((c) => c[0] === 'centre')[3], true, 'selecting the focused node again moves the canvas back to it');
  calls = [];
  await nav.go({ via: 'panel-close' });
  await nav.go({ via: 'panel-open' });
  assert.deepEqual(calls.filter((c) => c[0] === 'centre').map((c) => c[3]), [false, false]);
});

test('the navigator says it is loading while a commit waits for a scope, so a background refresh stays out', async () => {
  mount(st('vinc/design'));
  let open;
  gates.set('vinc/dev', new Promise((r) => { open = r; }));
  const pending = nav.commit(st('vinc/dev'), { push: true });
  assert.equal(nav.navLoading(), true);
  open();
  await pending;
  assert.equal(nav.navLoading(), false);
});
