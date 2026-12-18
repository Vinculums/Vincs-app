import assert from 'node:assert/strict';
import { test } from 'node:test';
import { tsUrl } from './ts-load.mjs';

const ids = await tsUrl('agent-ids.ts');
const link = await import(await tsUrl('agent-deeplink.ts', { './agent-ids': ids }));

test('an agent deep link into the graph opens the agents page with the item picked', () => {
  assert.equal(link.agentDeepLink('#view/trace/concept:agent-x'), '#home/agents/pick/concept%3Aagent-x');
  assert.equal(link.agentDeepLink('#view/trace/concept%3Aprocedure-y'), '#home/agents/pick/concept%3Aprocedure-y');
  assert.equal(link.agentDeepLink('#view/read/decision:policy-z'), '#home/agents/pick/decision%3Apolicy-z');
  assert.equal(link.agentDeepLink('#view/topic/trace/concept:agent-x'), '#home/agents/pick/concept%3Aagent-x');
});

test('eval cards and runs open the node page', () => {
  assert.equal(link.agentDeepLink('#view/read/record:eval-card-x'), '#home/node/record%3Aeval-card-x');
  assert.equal(link.agentDeepLink('#view/trace/episode:run-1'), '#home/node/episode%3Arun-1');
});

test('a node address inside a mounted topic graph is not redirected, so the graph applies it in place', () => {
  assert.equal(link.agentDeepLink('#view/smoke%2Fharbour/trace/concept%3Asmoke-lighthouse'), null);
  assert.equal(link.agentDeepLink('#view/smoke%2Fharbour'), null);
});

test('other graph addresses are left alone', () => {
  for (const h of ['#view', '#view/trace/concept:other', '#view/read/decision:x/doc', '#home/agents', '#home/node/concept:agent-x']) {
    assert.equal(link.agentDeepLink(h), null, h);
  }
});

test('the pick kind follows the id prefix', () => {
  assert.equal(link.agentPickKind('concept:agent-a'), 'agent');
  assert.equal(link.agentPickKind('concept:procedure-a'), 'procedure');
  assert.equal(link.agentPickKind('decision:policy-a'), 'policy');
  assert.equal(link.agentPickKind('concept:a'), null);
});
