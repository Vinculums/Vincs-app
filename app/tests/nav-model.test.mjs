import assert from 'node:assert/strict';
import { test } from 'node:test';
import { loadTs, tsUrl } from './ts-load.mjs';

const IDS = await tsUrl('agent-ids.ts');
const VAL = await tsUrl('node-validity.ts');
const KNOW = await tsUrl('agent-knowledge.ts', { './agent-ids': IDS, './agent-roster': await tsUrl('agent-roster.ts', { './agent-ids': IDS, './node-validity': VAL }) });
const know = await import(KNOW);
const model = await loadTs('nav-model.ts', { './agent-knowledge': KNOW });

test('R7 isAgentKnowledgeId is true for the five prefixes only', () => {
  for (const id of ['concept:agent-maker', 'concept:procedure-build-a-package', 'decision:policy-route-work',
    'record:eval-card-1', 'episode:run-42']) assert.equal(know.isAgentKnowledgeId(id), true, id);
  for (const id of ['concept:doc.x', 'concept:agentic-x', 'decision:x', 'concept:agent', 'record:eval-x', 'episode:x', ''])
    assert.equal(know.isAgentKnowledgeId(id), false, id);
  assert.equal(know.AGENT_KNOWLEDGE_PREFIXES.length, 5);
});

test('reserved topics are hidden and the nearest visible ancestor is kept', () => {
  for (const p of ['agent', 'agent/roles', 'vinc/agent', 'vinc/agent/x', '/agent/']) assert.equal(know.isHiddenTopic(p), true, p);
  for (const p of ['agents', 'vinc/agentic', 'vinc', '', 'research/agent']) assert.equal(know.isHiddenTopic(p), false, p);
  assert.equal(know.visibleTopic('agent/roles'), '');
  assert.equal(know.visibleTopic('vinc/agent/roles'), 'vinc');
  assert.equal(know.visibleTopic('vinc/design'), 'vinc/design');
});

const doc = (id) => ({ doc_id: id, title: id, updated_at: '' });
const node = (id) => ({ id, title: id, kind: 'concept', depth: 1 });
const RES = {
  executed: true,
  domains: [
    { domain: 'vinc', concepts: 3, docs: [doc('v1')], nodes: [node('concept:v'), node('concept:agent-maker')] },
    { domain: 'vinc/agent', concepts: 2, docs: [doc('va1')], nodes: [node('concept:procedure-p'), node('concept:plain')] },
    { domain: 'vinc/agent/roles', concepts: 1, docs: [doc('var1')], nodes: [node('episode:run-1')] },
    { domain: 'agent', concepts: 1, docs: [doc('a1')], nodes: [node('concept:loose')] },
    { domain: 'agent/principles', concepts: 0, docs: [doc('ap1')], nodes: [] },
    { domain: 'research', concepts: 1, docs: [doc('r1')], nodes: [node('record:eval-card-1'), node('decision:x')] },
  ],
  unfiled: [doc('u1')],
};

test('R8 buildTopicTree drops reserved topics, moves their documents up and counts only non agent nodes', () => {
  const before = JSON.stringify(RES);
  const t = model.buildTopicTree(RES);
  assert.equal(JSON.stringify(RES), before, 'the input is not mutated');
  assert.deepEqual(t.paths, ['vinc', 'research']);
  const vinc = t.topics.find((x) => x.path === 'vinc');
  assert.deepEqual(vinc.docs.map((d) => d.doc_id), ['v1', 'va1', 'var1']);
  assert.deepEqual(vinc.nodes.map((n) => n.id), ['concept:v', 'concept:plain']);
  assert.equal(vinc.docCount, 3);
  assert.equal(vinc.nodeCount, 2);
  const research = t.topics.find((x) => x.path === 'research');
  assert.equal(research.nodeCount, 1);
  assert.deepEqual(t.unfiled.map((d) => d.doc_id), ['u1', 'a1', 'ap1'], 'root reserved documents go to the unfiled group');
  assert.notEqual(t.unfiled, RES.unfiled);
  assert.ok(!t.paths.some((p) => know.isHiddenTopic(p)));
});

test('R8 buildTopicTree takes an empty or missing response', () => {
  assert.deepEqual(model.buildTopicTree(null), { topics: [], unfiled: [], paths: [] });
  assert.deepEqual(model.buildTopicTree({ executed: false }), { topics: [], unfiled: [], paths: [] });
});
