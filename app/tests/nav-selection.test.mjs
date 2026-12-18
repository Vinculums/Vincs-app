import assert from 'node:assert/strict';
import { test, beforeEach } from 'node:test';
import { loadTs, tsUrl } from './ts-load.mjs';

globalThis.localStorage = { getItem: () => null, setItem() {}, removeItem() {} };
const NAV_URL = await tsUrl('nav-state.ts', { './view-url': await tsUrl('view-url.ts') });
const nav = await import(NAV_URL);
const lnbState = await loadTs('lnb-state.ts', {
  './nav-state': NAV_URL,
  './topic-tint-table': `export const topicTint = () => '';`,
});
const enc = encodeURIComponent;

let loc;
beforeEach(() => {
  loc = { hash: '#home' };
  globalThis.location = loc;
  globalThis.history = {
    state: null,
    pushState(s, _t, u) { this.state = s; loc.hash = u; },
    replaceState(s, _t, u) { this.state = s; loc.hash = u; },
    back() {},
  };
  nav.setNavHost(null);
  nav.seedNav(nav.HOME);
});

const TOPICS = ['vinc', 'vinc/engineering/store', '한국어/주제', 'a b/c&d'];

test('R1 docs addresses round trip all four selections', () => {
  const hashes = ['#home'];
  for (const t of TOPICS) hashes.push(`#home/topic/${enc(t)}`);
  hashes.push(`#home/node/${enc('concept:한글-x')}`, `#home/doc/${enc('doc/with slash')}`);
  for (const h of hashes) assert.equal(nav.hashFor('docs', nav.selFromHash(h)), h, h);
  assert.deepEqual(nav.selFromHash(`#home/topic/${enc('한국어/주제')}`), { kind: 'topic', topic: '한국어/주제' });
  assert.deepEqual(nav.selFromHash(`#home/node/${enc('concept:x')}`), { kind: 'node', id: 'concept:x' });
  assert.deepEqual(nav.selFromHash(`#home/doc/${enc('note-1')}`), { kind: 'doc', doc: 'note-1' });
  assert.deepEqual(nav.selFromHash('#home'), { kind: 'all' });
  assert.deepEqual(nav.selFromHash(''), { kind: 'all' });
});

test('R1 graph addresses round trip all four selections, with slashes and non ASCII topics', () => {
  for (const t of TOPICS) {
    const sels = [
      { kind: 'topic', topic: t },
      { kind: 'node', id: 'concept:노드', topic: t },
      { kind: 'doc', doc: 'note/1', node: 'concept:n', topic: t },
      { kind: 'doc', doc: 'note-2', topic: t },
    ];
    for (const s of sels) {
      const h = nav.hashFor('graph', s);
      assert.ok(h.startsWith(`#view/${enc(t)}`), h);
      assert.deepEqual(nav.selFromHash(h), s, h);
      assert.equal(nav.hashFor('graph', nav.selFromHash(h)), h);
    }
  }
  for (const s of [{ kind: 'all' }, { kind: 'node', id: 'concept:n' }, { kind: 'doc', doc: 'd', node: 'concept:n' }]) {
    assert.deepEqual(nav.selFromHash(nav.hashFor('graph', s)), s);
  }
  assert.equal(nav.hashFor('graph', { kind: 'all' }), '#view');
});

test('R1 docs selections round trip through their addresses', () => {
  for (const s of [{ kind: 'all' }, ...TOPICS.map((topic) => ({ kind: 'topic', topic })),
    { kind: 'node', id: 'concept:x' }, { kind: 'doc', doc: '문서' }]) {
    assert.deepEqual(nav.selFromHash(nav.hashFor('docs', s)), s);
  }
});

test('R2 a selected topic is carried to the graph and back', () => {
  nav.enterDocs({ ...nav.HOME, scope: 'vinc/design' });
  assert.equal(nav.switchHash('graph'), `#view/${enc('vinc/design')}`);
  nav.seedNav(nav.stateOf(`#view/${enc('vinc/design')}`));
  assert.equal(nav.switchHash('docs'), `#home/topic/${enc('vinc/design')}`);
});

test('R2 an open document in docs switches to focusing its node in the graph without opening the floating reader', () => {
  nav.enterDocs({ scope: 'vinc', focus: 'concept:n', panel: { doc: 'note-1' } });
  assert.equal(nav.switchHash('graph'), `#view/vinc/trace/${enc('concept:n')}`);
  nav.enterDocs({ scope: 'vinc', focus: null, panel: { doc: 'note-1' } });
  assert.equal(nav.switchHash('graph'), `#view/vinc/trace/${enc('concept:doc.note-1')}`);
  nav.seedNav(nav.stateOf(`#view/vinc/trace/${enc('concept:doc.note-1')}`));
  assert.equal(nav.switchHash('docs'), '#home/doc/note-1');
  nav.seedNav(nav.stateOf(`#view/vinc/read/${enc('concept:n')}/note-1`));
  assert.equal(nav.switchHash('docs'), '#home/doc/note-1');
});

test('VIN-1372 R2 a focused node switched to documents opens its node page, never its topic page', () => {
  nav.setNavHost({ domainOf: (id) => ({ 'concept:a': 'vinc/design' })[id] });
  nav.seedNav({ scope: 'vinc', focus: 'concept:a', panel: 'none' });
  assert.equal(nav.switchHash('docs'), `#home/node/${enc('concept:a')}`);
  nav.seedNav({ scope: null, focus: 'concept:unknown', panel: 'none' });
  assert.equal(nav.switchHash('docs'), `#home/node/${enc('concept:unknown')}`);
  nav.setNavHost(null);
});

test('R4 a bare #home has no topic even after a topic was selected', () => {
  nav.enterDocs({ ...nav.HOME, scope: 'A' });
  loc.hash = '#view/A';
  nav.seedNav(nav.stateOf('#view/A'));
  assert.deepEqual(nav.selFromHash('#home'), { kind: 'all' });
});

test('R6 #view/a,b keeps both topics in the state and the sidebar highlights no row', () => {
  const s = nav.stateOf('#view/a,b');
  assert.equal(s.scope, 'a,b');
  assert.equal(nav.urlOf(s), '#view/a,b');
  loc.hash = '#view/a,b';
  nav.seedNav(s);
  assert.equal(lnbState.lnbTopic(), '');
  assert.equal(lnbState.lnbScopeSize(), 2);
  assert.equal(nav.hashFor('docs', nav.selOf(s)), '#home', 'documents never write a multi topic address');
  nav.seedNav({ ...nav.HOME, scope: 'a' });
  assert.equal(lnbState.lnbTopic(), 'a');
  loc.hash = '#home/agents';
  assert.equal(lnbState.lnbTopic(), '', 'the agents page highlights no topic');
});

test('R9 mode follows the surface and last keeps the latest non agent selection', () => {
  nav.noteSurface('#view');
  assert.equal(nav.navMode(), 'graph');
  nav.noteSurface('#home/agents');
  assert.equal(nav.navMode(), 'graph', 'the agents page keeps the remembered mode');
  nav.noteSurface('#search/x');
  assert.equal(nav.navMode(), 'graph');
  nav.noteSurface('#home/topic/x');
  assert.equal(nav.navMode(), 'docs');
  loc.hash = '#home/topic/x';
  nav.commitDocs({ ...nav.HOME, scope: 'x' });
  assert.equal(loc.hash, '#home/topic/x');
  assert.deepEqual(nav.lastSel(), { kind: 'topic', topic: 'x' });
  loc.hash = '#home/agents';
  nav.enterDocs({ ...nav.HOME, scope: 'agent' });
  assert.deepEqual(nav.lastSel(), { kind: 'topic', topic: 'x' }, 'a selection on the agents page is not remembered');
  assert.equal(nav.navMode(), 'docs');
  loc.hash = '#view/y';
  nav.enterDocs({ ...nav.HOME, scope: 'y' });
  assert.equal(nav.navMode(), 'graph');
  assert.deepEqual(nav.lastSel(), { kind: 'topic', topic: 'y' });
});

test('R9 a graph commit records the mode and the selection', async () => {
  loc.hash = '#view';
  const calls = [];
  nav.setNavHost({ domainOf: () => undefined, fetchDomain: async () => undefined, cardOpen: () => false, pick: () => false,
    load: async () => 'ok', cancelLoad() {}, centre() {}, chip() {}, row() {}, panel() {}, title: () => calls.push('t') });
  nav.seedNav(nav.HOME);
  await nav.commit({ scope: 'z', focus: 'concept:q', panel: 'none' }, { push: true });
  assert.equal(nav.navMode(), 'graph');
  assert.deepEqual(nav.lastSel(), { kind: 'node', id: 'concept:q', topic: 'z' });
});
