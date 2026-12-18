import assert from 'node:assert/strict';
import { test } from 'node:test';
import { loadTs, tsUrl, COPY_STUB, COMPONENTS_STUB } from './ts-load.mjs';

const navUrl = await tsUrl('nav-state.ts', { './view-url': await tsUrl('view-url.ts') });
const idsUrl = await tsUrl('agent-ids.ts');
const valUrl = await tsUrl('node-validity.ts');
const rosterUrl = await tsUrl('agent-roster.ts', { './agent-ids': idsUrl, './node-validity': valUrl });
const knowUrl = await tsUrl('agent-knowledge.ts', { './agent-ids': idsUrl, './agent-roster': rosterUrl });
const model = await loadTs('nav-model.ts', { './agent-knowledge': knowUrl });
const know = await import(knowUrl);
const v = await loadTs('lnb-tree-view.ts', {
  './components': COMPONENTS_STUB, './copy': COPY_STUB, './doc-title': 'export const docTitle = (t) => t || "";',
  './lnb-tree': await tsUrl('lnb-tree.ts'), './nav-state': navUrl,
});

const doc = (id, t) => ({ doc_id: id, title: t || id, updated_at: '2026-11-01' });
const res = {
  executed: true,
  unfiled: [doc('doc:u')],
  domains: [
    { domain: 'eng', concepts: 0, docs: [doc('doc:e')], nodes: [{ id: 'concept:e1', title: 'E1', kind: 'concept', depth: 0 }] },
    { domain: 'eng/app', concepts: 0, docs: [doc('doc:a1'), doc('doc:a2')],
      nodes: [{ id: 'concept:a', title: 'A', kind: 'concept', depth: 0 }, { id: 'concept:agent-maker', title: 'Maker', kind: 'concept', depth: 0 }] },
  ],
};

const rows = (html) => [...html.matchAll(/class="(lnb-[a-z]+)[^"]*"[^>]*?(data-(?:group|doc|nfold|fold|nodeid)="[^"]*")/g)].map((m) => `${m[1]} ${m[2]}`);
const opts = (active = null, expanded = ['eng', 'eng/app', 'own:eng']) => ({ expanded: new Set(expanded), seen: new Set(), active });

test('R2 the same rows and counts in both views, documents first and the node group last', () => {
  const m = model.buildTopicTree(res);
  const docsView = v.treeHtml(m, opts({ kind: 'topic', topic: 'eng' }));
  const graphView = v.treeHtml(m, opts({ kind: 'topic', topic: 'eng' }));
  assert.equal(docsView, graphView);
  const r = rows(docsView);
  const at = (s) => r.findIndex((x) => x.includes(s));
  assert.ok(at('data-fold="eng"') < at('data-group="eng/app"'));
  assert.ok(at('data-group="eng/app"') < at('data-nfold="eng"'));
  assert.ok(at('data-doc="doc:a2"') < at('data-nfold="eng/app"'));
  assert.ok(docsView.includes('COPY.ui.lnb.nodeItems(1)'));
});

test('R14 a folded node group makes no node rows until it is expanded', () => {
  const m = model.buildTopicTree(res);
  assert.ok(!v.treeHtml(m, opts()).includes('data-nodeid='));
  const open = v.treeHtml(m, opts(null, ['eng', 'eng/app', 'nodes:eng/app']));
  assert.ok(open.includes('data-nodeid="concept:a"'));
});

test('R11 agent nodes are not in the tree and node counts leave them out', () => {
  const m = model.buildTopicTree(res);
  const html = v.treeHtml(m, opts(null, ['eng', 'eng/app', 'nodes:eng/app']));
  assert.ok(!html.includes('concept:agent-maker'));
  assert.ok(html.includes('COPY.ui.lnb.nodeItems(1)'));
  assert.ok(!html.includes('COPY.ui.lnb.nodeItems(2)'));
});

test('R11 documents of a reserved topic go under the nearest visible topic or the unfiled row', () => {
  const hidden = 'vinc/agent';
  const m = model.buildTopicTree({ executed: true, unfiled: [], domains: [{ domain: hidden, concepts: 0, docs: [doc('doc:h')] }] });
  const html = v.treeHtml(m, opts());
  assert.ok(!html.includes(`data-group="${hidden}"`));
  const where = know.visibleTopic(hidden);
  if (where) assert.ok(m.topics.find((t) => t.path === where).docs.some((d) => d.doc_id === 'doc:h'));
  else assert.ok(m.unfiled.some((d) => d.doc_id === 'doc:h'));
});

test('R3 a node row opens the node page in documents and focuses in place in the graph', () => {
  assert.deepEqual(v.rowAct('docs', 'docs', { kind: 'node', id: 'concept:a', topic: 'eng/app' }), { hash: '#home/node/concept%3Aa' });
  const g = v.rowAct('graph', 'graph', { kind: 'node', id: 'concept:a', topic: 'eng/app' });
  assert.equal(g.entry.via, 'lnb-node');
  assert.equal(g.entry.id, 'concept:a');
  assert.ok(!g.entry.open, 'clicking a node in LNB in graph mode selects in dial without forcing the detail rail');
  assert.ok(!('hash' in g));
});

test('R4 a document row opens the document page in docs and selects the node in place in graph', async () => {
  assert.deepEqual(v.rowAct('docs', 'graph', { kind: 'doc', doc: 'doc:a1', topic: 'eng/app' }), { hash: '#home/doc/doc%3Aa1' });
  const g = v.rowAct('graph', 'graph', { kind: 'doc', doc: 'doc:a1', node: 'concept:a', topic: 'eng/app' });
  assert.deepEqual(g.entry, { via: 'lnb-node', id: 'concept:a', domain: 'eng/app' });
  const unfiled = v.rowAct('graph', 'graph', { kind: 'doc', doc: 'doc:u', topic: '' });
  assert.deepEqual(unfiled.entry, { via: 'reader', doc: 'doc:u' });
});

test('R5 a topic click selects, a click on the selected topic only toggles', () => {
  assert.equal(v.topicClick(false), 'select');
  assert.equal(v.topicClick(true), 'toggle');
  assert.deepEqual(v.rowAct('docs', 'docs', { kind: 'topic', topic: 'eng' }), { hash: '#home/topic/eng' });
  assert.deepEqual(v.rowAct('graph', 'docs', { kind: 'topic', topic: 'eng' }).entry, { via: 'lnb-topic', topic: 'eng' });
});

test('R8 a topic click on the agents page opens in the remembered mode', () => {
  assert.deepEqual(v.rowAct('agents', 'docs', { kind: 'topic', topic: 'eng' }), { hash: '#home/topic/eng' });
  const g = v.rowAct('agents', 'graph', { kind: 'topic', topic: 'eng' });
  assert.ok(g.hash.startsWith('#view'));
  assert.ok(g.hash.includes('eng'));
});

test('R13 the selected topic row is marked and the tree keeps its unfiled row', () => {
  const m = model.buildTopicTree(res);
  const html = v.treeHtml(m, opts({ kind: 'topic', topic: 'eng/app' }));
  assert.match(html, /lnb-group on"[^>]*aria-selected="true" data-group="eng\/app"/);
  assert.ok(html.includes('COPY.ui.lnb.unfiled'));
});

test('home button resets graph selection to unscoped view and docs or agents back to home', async () => {
  assert.deepEqual(v.rowAct('graph', 'graph', { kind: 'home' }), { entry: { via: 'lnb-topic', topic: null } });
  assert.deepEqual(v.rowAct('docs', 'docs', { kind: 'home' }), { hash: '#home' });
  assert.deepEqual(v.rowAct('agents', 'docs', { kind: 'home' }), { hash: '#home' });
  assert.deepEqual(v.rowAct('agents', 'graph', { kind: 'home' }), { hash: '#view' });
  const nav = await import(navUrl);
  const p = nav.plan({ scope: 'eng/app', focus: 'concept:a', panel: 'detail' }, { via: 'lnb-topic', topic: null });
  assert.deepEqual(p.next, nav.HOME);
});
