import assert from 'node:assert/strict';
import { test } from 'node:test';
import { RESULTS_URL } from './search-stubs.mjs';

const r = await import(RESULTS_URL);

const input = {
  docs: [{ doc_id: 'd1', title: 'Doc one' }, { doc_id: 'd2', title: 'Doc two' }],
  chunkRows: [{ id: 'd1#3', doc_id: 'd1', title: 'Doc one', text: 'first  body' },
    { id: 'd1#4', doc_id: 'd1', title: 'Doc one', text: 'second body' },
    { id: 'd3#0', title: 'Doc three', text: 'only body', domain: 't' }],
  nodeHits: [
    { id: 'concept:alpha', title: 'Alpha', domain: 'math', matched_in: 'graph' },
    { id: 'decision:policy-x', title: 'Policy X' },
    { id: 'concept:procedure-build', title: 'Build' },
    { id: 'concept:agent-maker', title: 'Maker' },
    { id: 'concept:beta', title: 'Beta', domain: 'math' },
  ],
};
const keys = (gs) => gs.map((g) => g.key);

test('R2 group order follows the view', () => {
  assert.deepEqual(keys(r.groupHits(input, 'docs')), ['docs', 'nodes', 'agents']);
  assert.deepEqual(keys(r.groupHits(input, 'graph')), ['nodes', 'docs', 'agents']);
  assert.deepEqual(keys(r.groupHits(input, 'agents'))[0], 'agents');
  assert.deepEqual(keys(r.groupHits(input, 'agents')), ['agents', 'docs', 'nodes']);
});

test('R3 agent prefixed hits sit only in the agents group, split into roles, procedures and policies', () => {
  const gs = r.groupHits(input, 'docs');
  const nodes = gs.find((g) => g.key === 'nodes');
  const agents = gs.find((g) => g.key === 'agents');
  assert.deepEqual(nodes.hits.map((h) => h.id), ['concept:alpha', 'concept:beta']);
  assert.deepEqual(agents.sections.map((s) => [s.kind, s.hits.map((h) => h.id)]),
    [['role', ['concept:agent-maker']], ['procedure', ['concept:procedure-build']], ['policy', ['decision:policy-x']]]);
  assert.deepEqual(agents.hits.map((h) => h.id), ['concept:agent-maker', 'concept:procedure-build', 'decision:policy-x']);
});

test('chunk hits fold into one document row with one body line', () => {
  const docs = r.groupHits(input, 'docs').find((g) => g.key === 'docs');
  assert.deepEqual(docs.hits.map((h) => [h.id, h.body]), [['d1', 'first body'], ['d2', ''], ['d3', 'only body']]);
});

test('each group has its cap and counts the rest', () => {
  const many = { nodeHits: Array.from({ length: 9 }, (_, i) => ({ id: `concept:n${i}` }))
    .concat(Array.from({ length: 6 }, (_, i) => ({ id: `concept:agent-a${i}` }))),
    docs: Array.from({ length: 7 }, (_, i) => ({ doc_id: `d${i}`, title: `D${i}` })) };
  const gs = r.groupHits(many, 'docs');
  assert.deepEqual(gs.map((g) => [g.key, g.hits.length, g.more]), [['docs', 5, 2], ['nodes', 5, 4], ['agents', 4, 2]]);
  const all = r.groupHits(many, 'docs', { caps: r.NO_CAPS });
  assert.deepEqual(all.map((g) => g.more), [0, 0, 0]);
  assert.equal(r.searchHash(' a b '), '#search/a%20b');
});

test('R6 Enter opens the first result of the first group, and the results page when there is none', () => {
  assert.deepEqual(r.enterAct(r.groupHits(input, 'graph'), 'al', 'graph', 'graph'),
    { entry: { via: 'search', id: 'concept:alpha', domain: 'math', open: true } });
  assert.deepEqual(r.enterAct(r.groupHits(input, 'docs'), 'al', 'docs', 'docs'), { hash: '#home/doc/d1' });
  assert.deepEqual(r.enterAct(r.groupHits(input, 'agents'), 'al', 'agents', 'docs'),
    { hash: '#home/agents/pick/concept%3Aagent-maker' });
  assert.deepEqual(r.enterAct([], 'no such', 'docs', 'docs'), { hash: '#search/no%20such' });
});

test('R4 R10 a click opens in the current view and never forces the graph', () => {
  const [node] = r.groupHits(input, 'docs').find((g) => g.key === 'nodes').hits;
  const [doc] = r.groupHits(input, 'docs').find((g) => g.key === 'docs').hits;
  const [agent] = r.groupHits(input, 'docs').find((g) => g.key === 'agents').hits;
  assert.deepEqual(r.hitAct(node, 'docs', 'graph'), { hash: '#home/node/concept%3Aalpha' });
  assert.deepEqual(r.hitAct(node, 'agents', 'graph'), { hash: '#home/node/concept%3Aalpha' });
  assert.deepEqual(r.hitAct(node, 'graph', 'graph'), { entry: { via: 'search', id: 'concept:alpha', domain: 'math', open: true } });
  assert.deepEqual(r.hitAct(doc, 'graph', 'graph'), { entry: { via: 'reader', doc: 'd1' } });
  assert.deepEqual(r.hitAct(doc, null, 'docs'), { hash: '#home/doc/d1' });
  assert.match(r.hitAct(node, null, 'graph').hash, /^#view\//);
  for (const here of ['docs', 'graph', 'agents', null])
    assert.deepEqual(r.hitAct(agent, here, 'graph'), { hash: '#home/agents/pick/concept%3Aagent-maker' });
});

test('R9 a node id from an ask card opens in the current view', () => {
  assert.deepEqual(r.nodeAct('concept:x', 'docs', 'docs'), { hash: '#home/node/concept%3Ax' });
  assert.deepEqual(r.nodeAct('concept:x', 'graph', 'graph'), { entry: { via: 'search', id: 'concept:x', domain: undefined, open: true } });
  assert.deepEqual(r.nodeAct('concept:procedure-p', 'docs', 'docs'), { hash: '#home/agents/pick/concept%3Aprocedure-p' });
});

test('VIN-1385 R1 the body line carries no Markdown markers', () => {
  const raw = '## Scope\n| col | other |\n|---|---|\n| **bold** | `code` |\n> quote with [a link](http://x) and [[wiki|Wiki]]\n- item _em_';
  const gs = r.groupHits({ chunkRows: [{ id: 'd9#0', title: 'Nine', text: raw }] }, 'docs');
  const body = gs[0].hits[0].body;
  assert.equal(body, 'Scope col other bold code quote with a link and Wiki item em');
  assert.doesNotMatch(body, /[#|*`>\[\]]/);
  assert.equal(r.plainLine('C# and a#b stay'), 'C# and a#b stay');
});

test('VIN-1385 R2 a node that is the primary concept of a listed document is not repeated in the nodes group', () => {
  const primary = r.primaryOf([{ doc_id: 'd1', primary_concept_id: 'concept:alpha' }, { doc_id: 'dx', primary_concept_id: 'concept:beta' }]);
  const gs = r.groupHits(input, 'docs', { primary });
  const nodes = gs.find((g) => g.key === 'nodes').hits.map((h) => h.id);
  assert.ok(!nodes.includes('concept:alpha'));
  assert.ok(nodes.includes('concept:beta'));
  assert.ok(gs.find((g) => g.key === 'docs').hits.some((h) => h.id === 'd1'));
  const plain = r.groupHits(input, 'docs').find((g) => g.key === 'nodes').hits.map((h) => h.id);
  assert.ok(plain.includes('concept:alpha'));
});
