import assert from 'node:assert/strict';
import { test } from 'node:test';
import { loadTs, tsUrl } from './ts-load.mjs';

const IDS = await tsUrl('agent-ids.ts');
const VAL = await tsUrl('node-validity.ts');
const KNOW = await tsUrl('agent-knowledge.ts', { './agent-ids': IDS, './agent-roster': await tsUrl('agent-roster.ts', { './agent-ids': IDS, './node-validity': VAL }) });
const { withoutAgentKnowledge, isReservedScope } = await loadTs('graph-hide.ts', { './agent-knowledge': KNOW });

const scene = () => ({ executed: true,
  nodes: [
    { id: 'concept:agent-maker', label: 'Maker', domain: 'agent/roles', degree: 2 },
    { id: 'concept:procedure-build', label: 'Build', domain: 'agent/procedures', degree: 1 },
    { id: 'decision:policy-route', label: 'Route', domain: 'vinc', degree: 1 },
    { id: 'record:eval-card-1', label: 'Card', domain: 'vinc', degree: 0 },
    { id: 'episode:run-1', label: 'Run', domain: 'vinc', degree: 0 },
    { id: 'concept:doc.principles', label: 'Principles', domain: 'agent/principles', degree: 1 },
    { id: 'concept:plain', label: 'Plain', domain: 'vinc/agent/x', degree: 2 },
    { id: 'concept:keep', label: 'Keep', domain: 'vinc/design', degree: 3 },
    { id: 'concept:b-gone', label: 'B1', domain: '', kind: 'bridge', degree: 2 },
    { id: 'concept:b-half', label: 'B2', domain: '', kind: 'bridge', degree: 2 },
    { id: 'topic:agent', label: 'agent', domain: 'agent', degree: 0, topic_description: true },
  ],
  edges: [
    { source: 'concept:agent-maker', target: 'concept:keep', type: 'ABOUT', cross_domain: true },
    { source: 'concept:b-gone', target: 'concept:agent-maker', type: 'CONNECTS', cross_domain: true },
    { source: 'concept:b-gone', target: 'decision:policy-route', type: 'CONNECTS', cross_domain: true },
    { source: 'concept:b-half', target: 'concept:procedure-build', type: 'CONNECTS', cross_domain: true },
    { source: 'concept:b-half', target: 'concept:keep', type: 'CONNECTS', cross_domain: true },
    { source: 'concept:plain', target: 'concept:doc.principles', type: 'MENTIONS', cross_domain: false },
  ],
  topicEdges: [{ source: 'topic:agent', target: 'topic:vinc', type: 'CONNECTS', cross_domain: true },
    { source: 'topic:vinc', target: 'topic:vinc/design', type: 'CONTAINS', cross_domain: false }],
});

test('R3 agent prefixed nodes, their edges and bridges left without endpoints are gone', () => {
  const out = withoutAgentKnowledge(scene());
  const ids = out.nodes.map((n) => n.id);
  assert.deepEqual(ids, ['concept:doc.principles', 'concept:plain', 'concept:keep', 'concept:b-half']);
  assert.ok(out.edges.every((e) => ids.includes(e.source) && ids.includes(e.target)));
  assert.equal(out.edges.length, 2);
  assert.equal(out.nodes.find((n) => n.id === 'concept:keep').degree, 2);
  assert.equal(out.nodes.find((n) => n.id === 'concept:b-half').degree, 1);
  assert.deepEqual(out.topicEdges.map((e) => e.source), ['topic:vinc']);
});

test('R5 mirrors and unprefixed nodes under a reserved topic move to the nearest visible topic', () => {
  const out = withoutAgentKnowledge(scene());
  const at = Object.fromEntries(out.nodes.map((n) => [n.id, n.domain]));
  assert.equal(at['concept:doc.principles'], '');
  assert.equal(at['concept:plain'], 'vinc');
  assert.equal(at['concept:keep'], 'vinc/design');
  assert.ok(out.nodes.every((n) => !/^(vinc\/)?agent(\/|$)/.test(n.domain)), 'no domain left that would make a reserved hub');
});

test('a scene without agent knowledge comes back as the same object', () => {
  const g = { executed: true, nodes: [{ id: 'a', label: 'a', domain: 'x', degree: 0 }], edges: [] };
  assert.equal(withoutAgentKnowledge(g), g);
});

test('the input is not changed', () => {
  const g = scene(), before = structuredClone(g);
  withoutAgentKnowledge(g);
  assert.deepEqual(g, before);
});

test('R7 a scope made only of reserved topics is a reserved scope', () => {
  for (const d of [['agent'], ['agent/roles'], ['vinc/agent'], ['agent', 'vinc/agent/x']]) assert.equal(isReservedScope(d), true, d.join());
  for (const d of [[], ['vinc'], ['agent', 'vinc'], ['agents']]) assert.equal(isReservedScope(d), false, d.join());
});
