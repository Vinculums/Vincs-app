import assert from 'node:assert/strict';
import { test } from 'node:test';
import { installDom, El } from './mini-dom.mjs';
import { loadDialMount, tintModules } from './helpers/dial-load.mjs';
import { loadTs, tsUrl, COPY_STUB, COMPONENTS_STUB } from './ts-load.mjs';

const bus = new EventTarget();
globalThis.addEventListener = bus.addEventListener.bind(bus);
globalThis.removeEventListener = bus.removeEventListener.bind(bus);
globalThis.dispatchEvent = bus.dispatchEvent.bind(bus);
installDom({ hash: '' });
document.getElementById = (id) => document.body.querySelector(`#${id}`);
Object.defineProperty(El.prototype, 'isConnected', { get: () => true });
globalThis.cancelAnimationFrame ??= clearTimeout;
globalThis.ResizeObserver ??= class { observe() {} unobserve() {} disconnect() {} };
globalThis.matchMedia ??= () => ({ matches: false, addEventListener() {}, removeEventListener() {} });
globalThis.CSS ??= { escape: (s) => String(s) };

const { tint: tintUrl, table: tableUrl } = await tintModules();
const table = await import(tableUrl);
const { tintPlan } = await import(tintUrl);

const { mountDial, dialDataFrom } = await loadDialMount();

const hub = { space: 'me|', docTopics: [] };
const none = 'export {};';
const apiStub = `export const cfg = { get owner() { return 'me'; }, get team() { return globalThis.__hub.space.split('|')[1]; } };
    export const spaceKey = () => globalThis.__hub.space;
    export const isCommunitySpace = () => false; export const remote = () => true;
    export const api = { navTree: async () => ({ executed: true, unfiled: [],
      domains: globalThis.__hub.docTopics.map((d) => ({ domain: d, concepts: 0, docs: [{ doc_id: 'doc:' + d, title: d, updated_at: '2026-11-01' }] })) }) };`;
const treeUrl = await tsUrl('lnb-tree.ts');
const idsUrl = await tsUrl('agent-ids.ts');
const valUrl = await tsUrl('node-validity.ts');
const rosterUrl = await tsUrl('agent-roster.ts', { './agent-ids': idsUrl, './node-validity': valUrl });
const navUrl = await tsUrl('nav-state.ts', { './view-url': await tsUrl('view-url.ts') });
const stateUrl = await tsUrl('lnb-state.ts', { './topic-tint-table': tableUrl, './nav-state': navUrl });
const knowUrl = await tsUrl('agent-knowledge.ts', { './agent-ids': idsUrl, './agent-roster': rosterUrl });
const modelUrl = await tsUrl('nav-model.ts', { './agent-knowledge': knowUrl });
const viewUrl = await tsUrl('lnb-tree-view.ts', {
  './components': COMPONENTS_STUB, './copy': COPY_STUB, './doc-title': `export const docTitle = (t) => t || '';`,
  './lnb-tree': treeUrl, './nav-state': navUrl,
});
const lnb = await loadTs('lnb.ts', {
  './api': apiStub,
  './nav-state': navUrl,
  './copy': COPY_STUB,
  './icons': `export const icon = () => '';`,
  './lnb-tree': treeUrl,
  './topic-tint-table': tableUrl,
  './components': COMPONENTS_STUB,
  './vinc-loaders.js': `export const loaderRows = () => '';`,
  './nav-model': modelUrl, './lnb-tree-view': viewUrl,
  './types-model': `export const hasTypes = () => false;`,
  './type-review': `export const proposedTypes = async () => ({ types: [] });`,
  './view-tint': tintUrl, './lnb-state': stateUrl, './view-switch': `export const mountViewSwitch = () => {};`,
  './bottom-bar': `export const BAR_NARROW = '(max-width: 900px)'; export const drawerLayer = () => () => {}; export const mountBottomBar = () => {};`,
  './conventions': none, './authoring': none, './surfaces/settings': none,
});
globalThis.__hub = hub;
document.body.innerHTML = '<div id="lnb-head"></div><div id="lnb-body"></div>';

const DOC_TOPICS = ['vinc/design/tokens', 'vinc/eng/app', 'vinc/eng/docs-only'];
const GRAPH_TOPICS = ['vinc/design/tokens', 'vinc/eng/app', 'vinc/eng/api', 'vinc/research'];
const withAncestors = (ds) => [...new Set(ds.flatMap((d) => d.split('/').map((_, i, s) => s.slice(0, i + 1).join('/'))))];
const ALL = withAncestors([...DOC_TOPICS, ...GRAPH_TOPICS]);

async function paintTree(topics) { hub.docTopics = topics; await lnb.refreshLnb({ quiet: true }); }
function mountGraph(topics) {
  const nodes = topics.map((d, i) => ({ id: `concept:n${i}`, kind: 'concept', title: `n${i}`, label: `n${i}`, domain: d, ts: '2026-11-01', degree: 1 }));
  const host = document.createElement('div');
  document.body.append(host);
  return { h: mountDial(host, dialDataFrom(nodes, []), { store: hub.space }), host };
}
function treeRows() {
  const out = new Map();
  for (const b of document.body.querySelectorAll('.lnb-group[data-group]')) {
    const m = /--tint:(#[0-9a-f]{6})/.exec(b.attrs.get('style') || '');
    out.set(b.dataset.group, m ? m[1] : '');
  }
  return out;
}
function agree(h) {
  const rows = treeRows();
  assert.ok(rows.size >= 3, `the tree drew topic rows (${rows.size})`);
  for (const [t, c] of rows) assert.equal(c, h.colour(t), `tree row and graph disagree on ${t}`);
  const seen = {};
  for (const t of ALL) { assert.equal(lnb.lnbTopicTint(t), h.colour(t), `tree and graph disagree on ${t}`); seen[t] = h.colour(t); }
  return seen;
}

let docsFirst;
test('documents known first, then the graph: the tree and the graph give every topic one colour', async () => {
  hub.space = 'me|order-a';
  await paintTree(DOC_TOPICS);
  const { h } = mountGraph(GRAPH_TOPICS);
  docsFirst = agree(h);
  const union = tintPlan(ALL, 'light').topics;
  for (const t of ALL.filter((x) => x !== 'vinc')) assert.equal(docsFirst[t], union.get(t), `${t} wears the all-topics colour`);
  assert.equal(docsFirst['vinc'], '', 'the single top-level topic is the root and wears no colour');
  assert.notEqual(docsFirst['vinc/eng/docs-only'], '', 'a documents-only topic has a colour in the graph too');
  assert.notEqual(lnb.lnbTopicTint('vinc/eng/api'), '', 'a graph-only topic has a colour in the tree too');
});

test('the graph known first, then documents: the same colours as the other order', async () => {
  hub.space = 'me|order-b';
  const { h } = mountGraph(GRAPH_TOPICS);
  await paintTree(DOC_TOPICS);
  assert.deepEqual(agree(h), docsFirst);
});

test('a topic added later: both surfaces repaint from the grown table and still agree', async () => {
  hub.space = 'me|later';
  await paintTree(DOC_TOPICS);
  const { h } = mountGraph(GRAPH_TOPICS);
  const before = agree(h);
  let told = 0;
  addEventListener(table.TOPIC_TINTS_EVENT, () => told++);
  await paintTree([...DOC_TOPICS, 'vinc/eng/added']);
  assert.ok(told >= 1, 'the table said it changed');
  const after = agree(h);
  assert.notEqual(after['vinc/eng/added'], '');
  const moved = Object.keys(before).filter((t) => before[t] !== after[t]).sort();
  assert.deepEqual(moved, ['vinc/eng/api', 'vinc/eng/app', 'vinc/eng/docs-only'], 'only the topics sorted after the new one in its area moved');
  await paintTree([...DOC_TOPICS, 'vinc/eng/added', 'vinc/arch']);
  const third = agree(h);
  assert.notEqual(third['vinc/design'], after['vinc/design'], 'a new area sorted first moves the next areas');
});

test('a space switch starts a new table: one space\'s topics do not reach another\'s colours', async () => {
  hub.space = 'me|';
  await paintTree(DOC_TOPICS);
  mountGraph(GRAPH_TOPICS);
  assert.notEqual(lnb.lnbTopicTint('vinc/eng/app'), '');
  hub.space = 'me|team-1';
  const { h } = mountGraph(['work/alpha', 'work/zebra', 'research']);
  await paintTree(['work/alpha']);
  assert.equal(lnb.lnbTopicTint('vinc/eng/app'), '', 'the personal graph\'s topic is gone from the team\'s table');
  const own = tintPlan(withAncestors(['work/alpha', 'work/zebra', 'research']), 'light').topics;
  for (const t of ['work', 'work/alpha', 'work/zebra', 'research']) {
    assert.equal(h.colour(t), own.get(t), `${t} is coloured from the team's topics alone`);
    assert.equal(lnb.lnbTopicTint(t), own.get(t));
  }
  assert.equal(h.colour(''), '', 'several top-level topics: the nameless root wears nothing');
});

test('the root rule is one function: one top-level topic is the root, otherwise a nameless root', () => {
  assert.equal(table.rootTopicOf(['vinc/a', 'vinc/b/c', '']), 'vinc');
  assert.equal(table.rootTopicOf(['vinc/a', 'agent/maker']), '');
  assert.equal(table.rootTopicOf([]), '');
});
