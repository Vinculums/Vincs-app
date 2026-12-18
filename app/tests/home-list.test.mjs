import assert from 'node:assert/strict';
import { test } from 'node:test';
import { installDom, settle, El } from './mini-dom.mjs';
import { loadTs, tsUrl, srcText, COPY_STUB, COMPONENTS_STUB } from './ts-load.mjs';
import { loadReader, loadDocEditor, loadDocMidWrite, watchTimers, MID_WRITE, FAILED, GOOD } from './helpers/doc-reader-load.mjs';

const { body } = installDom({ hash: '#home' });

const TOPICS = ['vinc/design', 'vinc/engineering', 'vinc/engineering/store', 'research'];
const DOCS = Array.from({ length: 100 }, (_, i) => ({
  doc_id: `doc-${String(i).padStart(3, '0')}`,
  title: `Doc ${String(i).padStart(3, '0')}`,
  topic: TOPICS[i % TOPICS.length],
  updated_at: `2026-10-${String(1 + (i % 28)).padStart(2, '0')}T00:00:${String(i % 60).padStart(2, '0')}Z`,
}));
const calls = { docList: 0, mounted: [] };
globalThis.__home = {
  docList: async () => { calls.docList++; return { executed: true, docs: DOCS }; },
  mount: (host, o) => { calls.mounted.push(o); host.innerHTML = '<div class="ed">body</div>';
    return { getText: () => '# A\n\n# B\n', dispose: async () => {}, scrollToOffset() {}, pauseSaving: async () => {} }; },
};

globalThis.__bound = [];
globalThis.__lead = [];
const recorder = (names) => names.map((n) =>
  `export const ${n} = (v) => { (globalThis.__fns ||= {})['${n}'] = v; globalThis.__bound.push(['${n}', v === null ? null : typeof v]); };`).join('\n');
const BIND_URL = await tsUrl('surface-binding.ts', {
  './view-hooks': recorder(['setViewHooks', 'setGraphTools']),
  './lnb': 'export {};',
  './live': recorder(['setLiveRefresher']),
  './nav-state': recorder(['setNavHost']),
});

const HOME_API = `export const api = { docList: (...a) => globalThis.__home.docList(...a),
      docContext: (...a) => (globalThis.__home.docContext || (async () => ({ executed: false })))(...a),
      nodeContext: (...a) => (globalThis.__home.nodeContext || (async () => ({ executed: false })))(...a),
      docHighlights: async () => ({ executed: true, ranges: [] }),
      navTree: (...a) => (globalThis.__home.navTree || (async () => ({ executed: true, domains: [] })))(...a),
      ingestFragment: async () => ({ executed: false }) };
    export const cfg = { owner: 'u', get team() { return globalThis.__team || ''; } }; export const logError = () => {};
    export const canWriteHere = async () => true;
    export const isCommunitySpace = (t) => !!t && t.startsWith('community:');`;
const NAV_URL = await tsUrl('nav-state.ts', { './view-url': await tsUrl('view-url.ts') });
const stubs = {
  '../nav-state': NAV_URL,
  '../api': HOME_API,
  '../doc-node-card': await tsUrl('doc-node-card.ts', {
    './api': HOME_API,
    './copy': COPY_STUB,
    './components': COMPONENTS_STUB,
    './doc-graph': `export const docMirrorId = (id) => 'concept:doc.' + id;`,
    './node-basics': `export const drawBasics = async (box, id, src, onSaved, canEdit) => {
      (globalThis.__basics ||= []).push({ id, src, canEdit });
      box.innerHTML = '<section class="node-basics">basics of ' + id + '</section>'; };`,
  }),
  '../copy': COPY_STUB,
  '../doc-title': `export const docTitle = (t) => (t || '').trim() || 'Untitled';
    export { splitTitle } from ${JSON.stringify(await tsUrl('doc-title.ts', { './copy': COPY_STUB }))};`,
  '../components': COMPONENTS_STUB + `\nexport const confirmDestructive = async () => false;`,
  '../icons': `export const icon = () => '';`,
  '../view-prefs': `export const dayOf = (ts) => ts.slice(0, 10);`,
  '../page-top': `export const pageTop = (el, html) => { globalThis.__lead.push(html); return null; };`,
  '../lnb': `export const lnbTopicTint = () => ''; export const refreshLnb = async () => {};`,
  '../agent-roster': `export const agentRoleCount = () => 0;`,
  '../doc-graph': `export const namedDecisions = () => []; export const docMirrorId = (id) => 'concept:doc.' + id;`,
  '../live': `export const setLiveRefresher = () => {};`,
  '../surface-binding': BIND_URL,
  '../vinc-loaders.js': `export const loaderRows = () => '';`,
  '../doc-editor': `export const mountDocEditor = (...a) => globalThis.__home.mount(...a);`,
  '../authoring': `export const fillTopicList = async () => {}; export const forgetTopics = () => {};`,
  './settings': `export const openSettings = () => {};`,
  '../agent-create': `export const openAgentCreate = (t = '') => { (globalThis.__created ||= []).push(t); }; export const renderAgentCreate = async () => {};`,
  '../agent-editor': `export const openAgentEditor = () => {}; export const renderAgentPage = async () => {};`,
  './agents-board': `export const renderAgentsBoard = async () => {};`,
  './types-screen': `export const renderTypesScreen = async () => {};`,
  './node-page': await tsUrl('surfaces/node-page.ts', {
    '../api': HOME_API, '../copy': COPY_STUB, '../components': COMPONENTS_STUB,
    '../nav-state': NAV_URL,
    '../doc-node-card': await tsUrl('doc-node-card.ts', {
      './api': HOME_API, './copy': COPY_STUB, './components': COMPONENTS_STUB,
      './doc-graph': `export const docMirrorId = (id) => 'concept:doc.' + id;`,
      './node-basics': `export const drawBasics = async (box, id) => { box.innerHTML = '<section class="node-basics">basics of ' + id + '</section>'; };`,
    }),
  }),
  '../doc-delete': `export const deleteDocument = async () => 'unknown';`,
  '../view-tint': `export const topicRingIcon = () => '<svg></svg>';`,
  '../agent-knowledge': await tsUrl('agent-knowledge.ts', {
    './agent-ids': await tsUrl('agent-ids.ts'),
    './agent-roster': `export const AGENT_TOPICS = ['agent', 'vinc/agent'];`,
  }),
  '../connect-panel': `export const connectPanelHtml = () => '<section class="home-empty connect-panel" data-connect-panel></section>'; export const wireConnectPanel = () => {};`,
  '../choice-menu': await tsUrl('choice-menu.ts', {
    './components': COMPONENTS_STUB + `\nexport const wireOutsideDismiss = () => () => {};`,
    './keys': await tsUrl('keys.ts'),
    './topic-picker': `export const placePopover = () => {};`,
  }),
};

async function mountHome() {
  const home = await loadTs('surfaces/home.ts', stubs);
  const el = new El('div');
  body.innerHTML = '';
  body.append(el);
  location.hash = '#home';
  await home.renderHome(el);
  await settle();
  globalThis.__mounted = { home, el };
  return { home, el };
}
const rows = (el) => el.querySelectorAll('.home-row');
const act = (el, a) => el.querySelector(`[data-act="${a}"]`);

test('the list shows 40 rows and Show more adds 40 at a time', async () => {
  const { el } = await mountHome();
  assert.equal(rows(el).length, 40);
  assert.match(act(el, 'more').textContent, /more\(40\)/);
  act(el, 'more').click(); await settle();
  assert.equal(rows(el).length, 80);
  assert.match(act(el, 'more').textContent, /more\(20\)/);
  act(el, 'more').click(); await settle();
  assert.equal(rows(el).length, 100);
  assert.equal(act(el, 'more'), null);
  assert.equal(calls.docList, 1);
});

test('the default sort is recently updated, newest first', async () => {
  localStorage.removeItem('vinc.home.sort');
  const { el } = await mountHome();
  const first = rows(el)[0].querySelector('.home-rtitle').textContent;
  const newest = [...DOCS].sort((a, b) => b.updated_at.localeCompare(a.updated_at)
    || a.title.localeCompare(b.title))[0].title;
  assert.equal(first, newest);
});

test('a list on the documents home holds only list items, in every sort', async () => {
  for (const sort of ['recent', 'name', 'topic']) {
    localStorage.setItem('vinc.home.sort', sort);
    const { el } = await mountHome();
    assert.ok(rows(el).length > 0);
    for (const list of el.querySelectorAll('[role="list"]')) {
      for (const child of list.children) assert.equal(child.getAttribute('role'), 'listitem', sort);
    }
  }
  localStorage.removeItem('vinc.home.sort');
});

const sortBtn = (el) => el.querySelector('#home-sort');
const sortShown = (el) => sortBtn(el).querySelector('.home-tseg').textContent;
const openSort = (el) => { sortBtn(el).click(); return body.querySelector('.choice-menu'); };

test('the sort control is a toolbar button that names the current sort and opens a menu', async () => {
  localStorage.removeItem('vinc.home.sort');
  const { el } = await mountHome();
  const b = sortBtn(el);
  assert.equal(b.tagName, 'BUTTON');
  assert.ok(b.matches('.home-tbtn'), 'it wears the toolbar button look');
  assert.equal(b.getAttribute('aria-haspopup'), 'menu');
  assert.equal(el.querySelector('.home-toolbar select'), null, 'no native select is left in the toolbar');
  assert.equal(sortShown(el), 'COPY.ui.home.sort.recent');
  const menu = openSort(el);
  assert.equal(menu.getAttribute('role'), 'menu');
  assert.equal(b.getAttribute('aria-expanded'), 'true');
  assert.deepEqual(menu.querySelectorAll('[role="menuitemradio"]').map((r) => [r.dataset.value, r.getAttribute('aria-checked')]),
    [['recent', 'true'], ['name', 'false'], ['topic', 'false']]);
  menu.fire('keydown', { key: 'Escape', preventDefault() {}, stopPropagation() {} });
  assert.equal(body.querySelector('.choice-menu'), null);
  assert.equal(b.getAttribute('aria-expanded'), 'false');
  assert.equal(localStorage.getItem('vinc.home.sort'), null, 'Escape changes nothing');
});

test('a picked sort is kept in vinc.home.sort and used on the next launch', async () => {
  localStorage.removeItem('vinc.home.sort');
  const { el } = await mountHome();
  openSort(el).querySelector('[data-value="name"]').click();
  await settle();
  assert.equal(body.querySelector('.choice-menu'), null, 'choosing closes the menu');
  assert.equal(localStorage.getItem('vinc.home.sort'), 'name');
  assert.equal(rows(el)[0].querySelector('.home-rtitle').textContent, 'Doc 000');
  assert.equal(sortShown(el), 'COPY.ui.home.sort.name');
  const again = await mountHome();
  assert.equal(sortShown(again.el), 'COPY.ui.home.sort.name');
  assert.equal(openSort(again.el).querySelector('[aria-checked="true"]').dataset.value, 'name');
  assert.equal(rows(again.el)[0].querySelector('.home-rtitle').textContent, 'Doc 000');
  localStorage.setItem('vinc.home.sort', 'topic');
  const grouped = await mountHome();
  assert.equal(body.querySelector('.choice-menu'), null, 'a repaint closes an open menu');
  assert.ok(grouped.el.querySelectorAll('.home-group').length >= 2, 'the topic sort groups rows under topic headings');
  openSort(grouped.el).querySelector('[data-value="recent"]').click();
  await settle();
  assert.equal(grouped.el.querySelectorAll('.home-group').length, 0);
  assert.equal(localStorage.getItem('vinc.home.sort'), 'recent');
  localStorage.setItem('vinc.home.sort', 'bogus');
  const fallback = await mountHome();
  assert.equal(sortShown(fallback.el), 'COPY.ui.home.sort.recent');
  localStorage.removeItem('vinc.home.sort');
});

const toTopic = async (t) => { location.hash = t ? `#home/topic/${encodeURIComponent(t)}` : '#home'; await globalThis.__mounted.home.renderHome(globalThis.__mounted.el); await settle(); };
const NAV_NODES = (n) => Array.from({ length: n }, (_, i) => ({
  id: `concept:n-${String(i).padStart(2, '0')}`, title: `Node ${String(i).padStart(2, '0')}`, kind: 'concept', depth: n - i }));

test('R3 a topic page shows breadcrumbs, subtopic chips, the sorted 40 row list and the first 8 nodes by depth with more', async () => {
  const navCalls = [];
  globalThis.__home.navTree = async (owner, o) => { navCalls.push(o); return { executed: true, domains: [
    { domain: 'vinc', concepts: 0, docs: [], nodes: NAV_NODES(6) },
    { domain: 'vinc/engineering', concepts: 0, docs: [], nodes: [...NAV_NODES(10).slice(6),
      { id: 'concept:agent-maker', title: 'Maker', kind: 'concept', depth: 0 },
      { id: 'concept:procedure-build', title: 'Build', kind: 'concept', depth: 0 },
      { id: 'decision:policy-x', title: 'Policy', kind: 'decision', depth: 0 },
      { id: 'record:eval-card-x', title: 'Card', kind: 'record', depth: 0 },
      { id: 'episode:run-1', title: 'Run', kind: 'episode', depth: 0 }] },
    { domain: 'research', concepts: 0, docs: [], nodes: [{ id: 'concept:elsewhere', title: 'Elsewhere', kind: 'concept', depth: 0 }] },
  ] }; };
  const { el } = await mountHome();
  assert.equal(el.querySelector('.home-nodes'), null, 'the bare list has no node section');
  await toTopic('vinc');
  assert.equal(location.hash, '#home/topic/vinc');
  assert.deepEqual(navCalls.at(-1), { nodes: true, domain: 'vinc' });
  assert.deepEqual(el.querySelectorAll('.home-tcrumbs .home-crumb').map((b) => [b.dataset.topic, b.textContent]),
    [['', 'COPY.ui.home.allTopics'], ['vinc', 'vinc']]);
  assert.deepEqual(el.querySelectorAll('.home-subtopic').map((b) => b.dataset.topic), ['vinc/design', 'vinc/engineering']);
  assert.match(el.querySelector('.home-count').textContent, /count\(75\)/);
  assert.equal(rows(el).filter((r) => !r.classList.contains('home-node-row')).length, 40);
  const box = el.querySelector('.home-nodes');
  assert.equal(box.hidden, false);
  const ids = () => box.querySelectorAll('.home-node-row').map((a) => a.getAttribute('href'));
  assert.equal(ids().length, 8);
  assert.equal(ids()[0], '#home/node/concept%3An-05', 'the shallowest node comes first, ties by title');
  assert.ok(!ids().some((h) => /agent-|procedure-|policy-|eval-card-|run-/.test(h)), 'R4 no agent knowledge');
  assert.ok(!ids().some((h) => h.includes('elsewhere')), 'only this topic and its subtopics');
  assert.match(box.querySelector('#home-nodes-h').textContent, /nodesTitle\(10\)/);
  box.querySelector('[data-nodes-more]').click(); await settle();
  assert.equal(el.querySelector('.home-nodes').querySelectorAll('.home-node-row').length, 10);
  assert.equal(el.querySelector('[data-nodes-more]'), null);
  el.querySelector('.home-subtopic[data-topic="vinc/engineering"]').click(); await settle();
  assert.equal(location.hash, '#home/topic/vinc%2Fengineering');
  assert.match(el.querySelector('.home-count').textContent, /count\(50\)/);
  el.querySelector('.home-tcrumbs [data-topic=""]').click(); await settle();
  assert.equal(location.hash, '#home');
  delete globalThis.__home.navTree;
});

test('R4 the topic node filter drops every agent prefix and keeps depth order', async () => {
  const home = await loadTs('surfaces/home.ts', stubs);
  const out = home.topicNodes([
    { domain: 'a', nodes: [{ id: 'concept:agent-x', depth: 0 }, { id: 'concept:b', title: 'B', depth: 2 }, { id: 'concept:a', title: 'A', depth: 1 }] },
    { domain: 'a/b', nodes: [{ id: 'episode:run-9', depth: 0 }, { id: 'concept:a', title: 'A', depth: 1 }] },
    { domain: 'ab', nodes: [{ id: 'concept:c', depth: 0 }] },
  ], 'a');
  assert.deepEqual(out.map((n) => n.id), ['concept:a', 'concept:b']);
  assert.deepEqual(home.subtopicsOf(['vinc/agent/roles', 'vinc/x/y', 'vinc', 'vincent'], 'vinc'), ['vinc/x']);
});

test('R6 an empty topic shows the empty message instead of an empty list', async () => {
  const { el } = await mountHome();
  await toTopic('a/b/c/d');
  assert.equal(el.querySelector('.home-list'), null);
  assert.match(el.querySelector('.home-empty').textContent, /topicEmpty/);
  await toTopic('a/b/c/d');
});

test('R7 a read only community space shows no new document or import button, on the list and on an empty topic', async () => {
  globalThis.__team = 'community:x';
  try {
    const { el } = await mountHome();
    assert.equal(act(el, 'new'), null);
    assert.equal(act(el, 'import'), null);
    await toTopic('a/b/c/d');
    assert.equal(act(el, 'new'), null);
    assert.equal(act(el, 'import'), null);
    await toTopic('a/b/c/d');
  } finally { delete globalThis.__team; }
  const { el } = await mountHome();
  assert.ok(act(el, 'new') && act(el, 'import'), 'a writable space keeps both');
});

test('R4 leaving #home/topic/A for the graph and returning to bare #home shows the unfiltered list', async () => {
  const nav = await import(NAV_URL);
  const home = await loadTs('surfaces/home.ts', stubs);
  const el = new El('div');
  body.innerHTML = ''; body.append(el);
  location.hash = '#home/topic/vinc';
  await home.renderHome(el); await settle();
  assert.match(el.querySelector('.home-count').textContent, /count\(75\)/);
  assert.equal(nav.navState().scope, 'vinc');
  location.hash = '#view/vinc';
  home.leaveHome();
  nav.seedNav(nav.stateOf('#view/vinc'));
  el.innerHTML = '';
  location.hash = '#home';
  await home.renderHome(el); await settle();
  assert.match(el.querySelector('.home-count').textContent, /count\(100\)/);
  assert.equal(nav.navState().scope, null);
});

test('R2 an open document keeps the selected topic and its node for the switch to the graph', async () => {
  const nav = await import(NAV_URL);
  const home = await loadTs('surfaces/home.ts', stubs);
  const el = new El('div');
  body.innerHTML = ''; body.append(el);
  DOCS[1].primary_concept_id = 'concept:n1';
  try {
    location.hash = '#home/topic/vinc';
    await home.renderHome(el); await settle();
    location.hash = '#home/doc/doc-001';
    await home.renderHome(el); await settle();
    assert.equal(nav.switchHash('graph'), `#view/vinc/trace/${encodeURIComponent('concept:n1')}`);
  } finally { delete DOCS[1].primary_concept_id; location.hash = '#home'; }
});

test('breadcrumbs sit at the top of the page body: the list has none beside its title, the reading page has the way back', async () => {
  globalThis.__lead.length = 0;
  const { el } = await mountHome();
  assert.equal(globalThis.__lead.length, 0, 'the list title names the place');
  globalThis.__lead.length = 0;
  location.hash = '#home/doc/doc-001';
  const home = await loadTs('surfaces/home.ts', stubs);
  await home.renderHome(el);
  await settle();
  assert.match(globalThis.__lead.join(''), /class="home-back" href="#home">‹ COPY\.ui\.home\.back</, 'the reading page names the way back');
  location.hash = '#home';
});

test('the home shows no unverified badge and never reads verified (AC-APP-14, home side)', async () => {
  const { el } = await mountHome();
  location.hash = '#home/doc/doc-001';
  const home = await loadTs('surfaces/home.ts', stubs);
  await home.renderHome(el);
  await settle();
  assert.equal(calls.mounted.at(-1).docId, 'doc-001');
  assert.ok(el.querySelector('#home-ed'));
  assert.doesNotMatch(el.innerHTML, /readerUnverified|not verified/i);
  for (const f of ['surfaces/home.ts', 'doc-editor.ts']) {
    const src = (await srcText(f)).replace(/\/\/.*$|\/\*[\s\S]*?\*\//gm, '');
    assert.doesNotMatch(src, /\.verified\b|readerUnverified/, f);
  }
});

test('the documents home binds its shell hooks through one door, and a route change clears each of them', async () => {
  const bind = await import(BIND_URL);
  bind.unbindSurface(); globalThis.__bound.length = 0;
  await mountHome();
  assert.deepEqual(globalThis.__bound.map(([n, v]) => `${n}:${v}`),
    ['setViewHooks:object', 'setLiveRefresher:function']);
  assert.deepEqual(bind.boundSurfaceKeys(), ['viewHooks', 'liveRefresher']);
  globalThis.__bound.length = 0;
  bind.unbindSurface();
  assert.deepEqual(globalThis.__bound,
    [['setViewHooks', null], ['setLiveRefresher', null]]);
  assert.deepEqual(bind.boundSurfaceKeys(), []);
});

test('a route change clears every hook the graph binds', async () => {
  const bind = await import(BIND_URL);
  bind.unbindSurface(); globalThis.__bound.length = 0;
  bind.bindSurface({ viewHooks: {} });
  bind.bindSurface({ liveRefresher: async () => {} });
  bind.bindSurface({ graphTools: new El('span') });
  globalThis.__bound.length = 0;
  bind.unbindSurface();
  assert.deepEqual(globalThis.__bound.map(([n]) => n), ['setViewHooks', 'setLiveRefresher', 'setGraphTools']);
  assert.ok(globalThis.__bound.every(([, v]) => v === null));
  assert.deepEqual(bind.boundSurfaceKeys(), []);
  globalThis.__bound.length = 0;
  bind.unbindSurface();
  assert.deepEqual(globalThis.__bound, [], 'nothing bound, nothing cleared');
});

test('a part unbinds only what it bound and leaves a newer binding of the same hook', async () => {
  const bind = await import(BIND_URL);
  bind.unbindSurface(); globalThis.__bound.length = 0;
  const offGraph = bind.bindSurface({ graphTools: new El('span') });
  const offA = bind.bindSurface({ liveRefresher: async () => 'a' });
  offGraph();
  assert.deepEqual(globalThis.__bound.slice(-1), [['setGraphTools', null]]);
  const offB = bind.bindSurface({ liveRefresher: async () => 'b' });
  globalThis.__bound.length = 0;
  offA();
  assert.deepEqual(globalThis.__bound, [], 'the newer refresher stays');
  assert.deepEqual(bind.boundSurfaceKeys(), ['liveRefresher']);
  offB(); offB();
  assert.deepEqual(globalThis.__bound, [['setLiveRefresher', null]]);
  assert.deepEqual(bind.boundSurfaceKeys(), []);
});

globalThis.ResizeObserver ??= class { observe() {} disconnect() {} };
globalThis.__doc = {};

function fakeDocs(...replies) {
  const calls = [];
  globalThis.__doc.docGet = (...a) => {
    calls.push(a);
    const r = replies[Math.min(calls.length - 1, replies.length - 1)];
    return typeof r === 'function' ? r() : Promise.resolve(r);
  };
  return calls;
}
function fakeReaderMount() {
  const seen = { mounted: 0 };
  globalThis.__doc.mountEditor = async () => {
    seen.mounted++;
    return { dispose: async () => {}, getText: () => '', scrollToOffset() {}, pauseSaving: async () => {} };
  };
  return seen;
}
function fakeCm() {
  const seen = { mounted: 0, destroyed: 0, scrolled: [] };
  globalThis.__doc.mountCm = (_host, o) => {
    seen.mounted++;
    return { getValue: () => o.initial, setValue() {}, focus() {}, destroy: () => { seen.destroyed++; },
      setHighlights() {}, scrollToHighlight() {}, scrollToOffset: (p) => seen.scrolled.push(p), lineTop: () => 0, openInsert() {} };
  };
  return seen;
}
const deferred = () => { let resolve; const promise = new Promise((r) => { resolve = r; }); return { promise, resolve }; };
const hintOf = (root) => root.querySelector('p.hint')?.textContent;
const openReaderOn = async () => {
  body.innerHTML = '';
  const r = await loadReader(body);
  return { ...r, open: (id = 'd1') => r.reader.openReader(id) };
};

test('docMidWrite splits a half-written document from a failed read by the chunk count, never by the message', async () => {
  const mid = await loadDocMidWrite();
  assert.equal(mid(MID_WRITE), true);
  assert.equal(mid({ executed: false, chunk_count: 0 }), true, 'a count of zero is still a count');
  assert.equal(mid(FAILED), false, 'an unknown id carries an error and no count');
  assert.equal(mid({ executed: false, error: 'document is incomplete: 1 of 3 chunks are present' }), false,
    'the message alone must not read as a write in progress');
  assert.equal(mid({ executed: true, chunk_count: 27 }), false, 'a read that worked is never "being written"');
});

test('the graph reader says "being written" for a half-written document, offers a retry and a way out, and builds no editor', async () => {
  const calls = fakeDocs(MID_WRITE);
  const seen = fakeReaderMount();
  const { open, detail } = await openReaderOn();
  const timers = watchTimers();
  await open();
  const armed = timers.stop();
  await settle(30);
  assert.equal(hintOf(detail), 'COPY.ui.viewx.readerMidWrite', 'the half-written wording, not the failed one');
  assert.equal(detail.querySelector('#rdr-retry').textContent, 'COPY.ui.viewx.readerRetry');
  assert.ok(detail.querySelector('#rail-close'), 'the rail head stays, so the mouse has a way out besides Esc');
  assert.equal(seen.mounted, 0, 'no editor over a half-written document');
  assert.deepEqual(armed, [], 'no timer is armed by this state');
  assert.equal(calls.length, 1, 'nothing reads again on its own');
});

test('the graph reader says "could not open" for a failed read, with no retry button', async () => {
  fakeDocs(FAILED);
  const seen = fakeReaderMount();
  const { open, detail } = await openReaderOn();
  await open();
  assert.equal(hintOf(detail), 'COPY.ui.viewx.readerFail');
  assert.equal(detail.querySelector('#rdr-retry'), null);
  assert.ok(detail.querySelector('#rail-close'));
  assert.equal(seen.mounted, 0);
});

test('the graph reader reads again only when the person presses retry, and then opens the document', async () => {
  const calls = fakeDocs(MID_WRITE, GOOD);
  const seen = fakeReaderMount();
  const { open, detail } = await openReaderOn();
  await open();
  assert.equal(calls.length, 1);
  detail.querySelector('#rdr-retry').click();
  await settle(30);
  assert.equal(calls.length, 2);
  assert.equal(seen.mounted, 1, 'the second read worked, so the editor is built now');
  assert.equal(detail.querySelector('#rdr-retry'), null);
  assert.ok(detail.querySelector('#rdr-host'));
});

test('the rail close button works while the reader shows a half-written document', async () => {
  fakeDocs(MID_WRITE);
  fakeReaderMount();
  const { open, detail } = await openReaderOn();
  await open();
  detail.querySelector('#rail-close').click();
  assert.equal(detail.hidden, true);
  assert.equal(detail.innerHTML, '');
});

test('the document editor says "being written", offers a retry, and builds no editor over a half-written document', async () => {
  const calls = fakeDocs(MID_WRITE);
  const cm = fakeCm();
  const ed = await loadDocEditor();
  const host = new El('div'); body.append(host);
  const timers = watchTimers();
  await ed.mountDocEditor(host, { owner: 'u', docId: 'd1' });
  const armed = timers.stop();
  await settle(30);
  assert.equal(hintOf(host), 'COPY.ui.viewx.readerMidWrite');
  assert.equal(host.querySelector('#ed-retry').textContent, 'COPY.ui.viewx.readerRetry');
  assert.equal(host.querySelector('#ed-src'), null, 'no textarea to type into');
  assert.equal(cm.mounted, 0);
  assert.deepEqual(armed, [], 'no timer is armed by this state');
  assert.equal(calls.length, 1);
});

test('the document editor says "could not open" for a failed read, with no retry button', async () => {
  fakeDocs(FAILED);
  const cm = fakeCm();
  const ed = await loadDocEditor();
  const host = new El('div'); body.append(host);
  await ed.mountDocEditor(host, { owner: 'u', docId: 'd1' });
  assert.equal(hintOf(host), 'COPY.ui.viewx.readerFail');
  assert.equal(host.querySelector('#ed-retry'), null);
  assert.equal(cm.mounted, 0);
});

test('after a retry the stub the caller holds drives the editor the retry built', async () => {
  const calls = fakeDocs(MID_WRITE, GOOD);
  const cm = fakeCm();
  const ed = await loadDocEditor();
  const host = new El('div'); body.append(host);
  const stub = await ed.mountDocEditor(host, { owner: 'u', docId: 'd1' });
  assert.equal(stub.getText(), '', 'nothing to copy while the document is unread');
  host.querySelector('#ed-retry').click();
  await settle(30);
  assert.equal(calls.length, 2);
  assert.equal(cm.mounted, 1);
  assert.equal(stub.getText(), GOOD.text);
  stub.scrollToOffset(7, 'start');
  assert.deepEqual(cm.scrolled, [7]);
  await stub.dispose();
  assert.equal(cm.destroyed, 1, 'closing the stub closes the editor behind it');
});

test('closing during the retry round trip throws away the editor that arrives', async () => {
  const late = deferred();
  fakeDocs(MID_WRITE, () => late.promise);
  const cm = fakeCm();
  const ed = await loadDocEditor();
  const host = new El('div'); body.append(host);
  const stub = await ed.mountDocEditor(host, { owner: 'u', docId: 'd1' });
  host.querySelector('#ed-retry').click();
  await stub.dispose();
  late.resolve(GOOD);
  await settle(30);
  assert.equal(cm.mounted, 1, 'the read finished and built an editor');
  assert.equal(cm.destroyed, 1, 'it is dropped at once: nobody holds it any more');
});

const NODES = {
  'concept:doc.doc-001': { executed: true, found: true, title: 'Doc 001', node_kind: 'concept', one_liner: '',
    links: { executed: true, items: [{ id: 'decision:keep-it-small', title: 'Keep it small' }] } },
  'concept:lattice': { executed: true, found: true, title: 'Lattice', node_kind: 'concept', one_liner: 'A partially ordered set.' },
  'decision:keep-it-small': { executed: true, found: true, title: 'Keep it small', node_kind: 'decision', one_liner: 'Small parts.' },
};
async function openDocPage(docs = DOCS) {
  globalThis.__basics = [];
  globalThis.__home.docList = async () => ({ executed: true, docs });
  globalThis.__home.nodeContext = async (_o, id) => NODES[id] || { executed: true, found: false };
  globalThis.__home.docContext = async () => ({ executed: true,
    concepts: [{ id: 'concept:lattice', title: 'Lattice', domain: 'math/order', count: 3 }] });
  const home = await loadTs('surfaces/home.ts', stubs);
  const el = new El('div');
  body.innerHTML = ''; body.append(el);
  location.hash = '#home/doc/doc-001';
  await home.renderHome(el); await settle(30);
  return el;
}
const card = (el) => el.querySelector('#ha-node');

test('the document page shows its title once: not in the outline, the concept chips or the graph row', async () => {
  const mount = globalThis.__home.mount;
  const ctxOf = globalThis.__home.docContext;
  globalThis.__home.mount = (host, o) => { const h = mount(host, o);
    return { ...h, getText: () => '# Doc 001\n\n## Scope\n\nx\n\n## Steps\n\ny\n' }; };
  try {
    const docs = DOCS.map((d) => d.doc_id === 'doc-001'
      ? { ...d, primary_concept_id: 'concept:doc.doc-001', primary_concept_title: 'Doc 001' } : d);
    const home = await loadTs('surfaces/home.ts', stubs);
    globalThis.__home.docList = async () => ({ executed: true, docs });
    globalThis.__home.nodeContext = async (_o, id) => NODES[id] || { executed: true, found: false };
    globalThis.__home.docContext = async () => ({ executed: true, concepts: [
      { id: 'concept:doc.doc-001', title: 'Doc 001', domain: '', count: 1 },
      { id: 'concept:lattice', title: 'Lattice', domain: 'math/order', count: 3 }] });
    const el = new El('div');
    body.innerHTML = ''; body.append(el);
    location.hash = '#home/doc/doc-001';
    await home.renderHome(el); await settle(30);
    assert.deepEqual(el.querySelectorAll('.ha-toc-i').map((b) => b.textContent), ['Scope', 'Steps']);
    assert.deepEqual(el.querySelectorAll('.ha-chip').map((b) => b.dataset.cid), ['concept:lattice']);
    assert.equal(el.querySelector('.ha-meta').textContent.includes('Doc 001'), false);
  } finally {
    globalThis.__home.mount = mount; globalThis.__home.docContext = ctxOf; location.hash = '#home';
  }
});

test('a concept chip on the document home opens a node card with title, kind, one_liner, basics and a link to the full detail', async () => {
  const el = await openDocPage();
  assert.equal(card(el).hidden, true, 'no card before a click');
  el.querySelector('.ha-chip[data-cid="concept:lattice"]').click(); await settle(30);
  const c = card(el);
  assert.equal(c.hidden, false);
  assert.equal(c.querySelector('.ha-node-title').textContent, 'Lattice');
  assert.equal(c.querySelector('.ha-node-kind').textContent, 'COPY.author.kinds.concept');
  assert.equal(c.querySelector('.ha-node-line').textContent, 'A partially ordered set.');
  assert.match(c.querySelector('.ha-node-basics').innerHTML, /basics of concept:lattice/);
  assert.deepEqual(globalThis.__basics.map((b) => [b.id, b.src.domain, b.canEdit]), [['concept:lattice', 'math/order', true]]);
  assert.equal(c.querySelector('.ha-node-full').getAttribute('href'), '#view/trace/concept%3Alattice');
  assert.equal(location.hash, '#home/doc/doc-001', 'the page stays on the document');
  location.hash = '#home';
});

test('a row in From the graph opens the node card instead of leaving for the graph', async () => {
  const el = await openDocPage();
  const row = el.querySelector('#ha-graph [data-node="decision:keep-it-small"]');
  assert.ok(row, 'the decision row is listed');
  row.click(); await settle(30);
  assert.equal(location.hash, '#home/doc/doc-001');
  const c = card(el);
  assert.equal(c.querySelector('.ha-node-title').textContent, 'Keep it small');
  assert.equal(c.querySelector('.ha-node-kind').textContent, 'COPY.author.kinds.decision');
  assert.equal(c.querySelector('.ha-node-full').getAttribute('href'), '#view/trace/decision%3Akeep-it-small');
  c.querySelector('[data-node-close]').click();
  assert.equal(c.hidden, true, 'the card closes');
  location.hash = '#home';
});

test('a node that cannot be read says so in the card and still links to the graph', async () => {
  const el = await openDocPage();
  globalThis.__home.nodeContext = async () => ({ executed: false });
  el.querySelector('.ha-chip[data-cid="concept:lattice"]').click(); await settle(30);
  assert.equal(card(el).querySelector('p.hint').textContent, 'COPY.ui.home.nodeCardFail');
  assert.ok(card(el).querySelector('.ha-node-full'));
  location.hash = '#home';
});

test('Show in graph is offered for every document and opens its mirror when it has no primary concept', async () => {
  const el = await openDocPage();
  const btn = act(el, 'graph');
  assert.ok(btn, 'the button is there without primary_concept_id');
  btn.click();
  assert.equal(location.hash, '#view/trace/concept%3Adoc.doc-001');
  const withPrimary = DOCS.map((d) => d.doc_id === 'doc-001' ? { ...d, primary_concept_id: 'concept:lattice' } : d);
  const el2 = await openDocPage(withPrimary);
  act(el2, 'graph').click();
  assert.equal(location.hash, '#view/read/concept%3Alattice/doc-001');
  location.hash = '#home';
  globalThis.__home.docList = async () => { calls.docList++; return { executed: true, docs: DOCS }; };
});

test('the reader concept chips open the full node detail, not only move the map', async () => {
  fakeDocs(GOOD);
  fakeReaderMount();
  globalThis.__doc.panes = [];
  globalThis.__doc.docContext = async () => ({ executed: true,
    concepts: [{ id: 'concept:lattice', title: 'Lattice', domain: 'math/order', count: 3 }] });
  const { open, detail } = await openReaderOn();
  await open(); await settle(30);
  detail.querySelector('.rdr-chips [data-go="concept:lattice"]').click(); await settle();
  assert.deepEqual(globalThis.__doc.panes, [['reader-chip', 'concept:lattice', 'math/order', true]]);
  delete globalThis.__doc.docContext;
});

test('the graph reader shows a document title once: from the body heading, or above a body with none', async () => {
  fakeReaderMount();
  fakeDocs({ ...GOOD, text: '# Renamed in the body\n\nbody\n', title: 'T' });
  let r = await openReaderOn();
  await r.open(); await settle(30);
  assert.equal(r.detail.querySelector('#rdr-title'), null, 'the heading is the title, so no second one');
  fakeDocs({ ...GOOD, text: 'plain body\n', title: 'Stored title' });
  r = await openReaderOn();
  await r.open(); await settle(30);
  assert.equal(r.detail.querySelector('#rdr-title').textContent, 'Stored title');
  fakeDocs({ ...GOOD, text: '# T\r\n\r\nbody\r\n', title: 'T' });
  r = await openReaderOn();
  await r.open(); await settle(30);
  assert.equal(r.detail.querySelector('#rdr-title'), null, 'a CRLF heading is still the title');
});

test('a document mirror in the graph offers Open document, and other nodes do not', async () => {
  const m = await loadTs('doc-node-card.ts', { './api': HOME_API, './copy': COPY_STUB, './components': COMPONENTS_STUB,
    './doc-graph': `export const docMirrorId = (id) => 'concept:doc.' + id;`, './node-basics': 'export const drawBasics = async () => {};' });
  const host = new El('div');
  host.innerHTML = m.openDocActHTML('concept:doc.vinc.plan.a');
  const b = host.querySelector('#nd-open-doc');
  assert.equal(b.dataset.openDoc, 'vinc.plan.a');
  assert.equal(b.textContent, 'COPY.ui.viewx.openDocument');
  assert.equal(m.openDocActHTML('concept:lattice'), '');
  const view = await srcText('surfaces/view.ts');
  assert.match(view, /\$\{openDocActHTML\(nd\.id\)\}/, 'the node rail renders the action');
  assert.match(view, /#nd-open-doc[\s\S]{0,160}host\.openDoc\(\(ev\.currentTarget as HTMLElement\)\.dataset\.openDoc!, nd\.id\)/,
    'the action opens the reader on that document');
  const cards = await srcText('surfaces/view-cards.ts');
  assert.match(cards, /docOfMirror\(nd\.id\) \? `<button type="button" class="card-row" id="c-open-doc">/, 'the map card offers it too');
  assert.match(cards, /#c-open-doc"\)\?\.addEventListener\("click", \(\) => host\.openDoc\(docOfMirror\(nd\.id\)\)\)/);
  assert.match(view, /openDoc: \(docId, nodeId\) => void go\(\{ via: "reader", doc: docId, node: nodeId \}\)/);
});

test('the reader says a deleted document is gone, in plain words, with no retry', async () => {
  fakeDocs({ executed: false, error: 'unknown doc_id', error_code: 'document_not_found' });
  const seen = fakeReaderMount();
  const { open, detail } = await openReaderOn();
  await open('gone-doc'); await settle(30);
  assert.equal(hintOf(detail), 'COPY.ui.viewx.readerGone');
  assert.equal(detail.querySelector('#rdr-retry'), null);
  assert.equal(seen.mounted, 0);
});

test('the editor head row sits in the side column, so the document column starts with the body', async () => {
  const mount = globalThis.__home.mount;
  globalThis.__home.mount = (host, o) => { const h = mount(host, o);
    host.innerHTML = '<div class="doc-ed-bar" style="display:flex"><input id="ed-ctime" value="2026"><span id="ed-status">saved</span></div><div class="doc-cm-box"># Doc 001</div>';
    return h; };
  try {
    const el = await openDocPage();
    const ed = el.querySelector('#home-ed');
    assert.equal(ed.querySelector('.doc-ed-bar'), null, 'no box above the body');
    assert.equal(ed.children[0].className, 'doc-cm-box', 'the body is the first thing in the document column');
    const side = el.querySelector('.home-aside #ha-ed');
    assert.equal(side.hidden, false);
    const bar = side.querySelector('.doc-ed-bar');
    assert.ok(bar.querySelector('#ed-ctime'), 'the content time moved with its row');
    assert.equal(el.querySelector('#ed-title'), null, 'no title field anywhere on the page');
    assert.equal(bar.getAttribute('style'), null, 'the side column lays the row out');
  } finally { globalThis.__home.mount = mount; location.hash = '#home'; }
});
