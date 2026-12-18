import assert from 'node:assert/strict';
import { test } from 'node:test';
import { installDom } from './mini-dom.mjs';
import { tsUrl, copyBlock, copyStub, COMPONENTS_STUB } from './ts-load.mjs';

installDom({ hash: '#home/agents' });
const ids = await tsUrl('agent-ids.ts');
const rules = await import(await tsUrl('common-rules.ts', {
  './api': `export const api = {}; export const cfg = { owner: 'me' }; export const isWriteConflict = () => false;`,
  './copy': copyStub(`{ ui: { commonRules: ${await copyBlock('commonRules', 0)} } }`),
  './components': COMPONENTS_STUB,
  './agent-ids': ids,
  './agent-ontology': `export const idSlugOf = (t) => t.toLowerCase().replace(/[^a-z0-9]+/g, '-');`,
}));

const MAKER = 'concept:agent-maker', CHECKER = 'concept:agent-checker';
const listing = { executed: true, policies: [
  { id: 'decision:policy-all', title: 'All', statement: '', scope: { kind: 'space', agents: [] }, rule: {} },
  { id: 'decision:policy-maker', title: 'Maker', statement: '', scope: { kind: 'agents', agents: [MAKER] }, rule: {} },
  { id: 'decision:policy-bound', title: 'Bound to a procedure', statement: '' },
  { id: 'decision:policy-bad', title: 'Bad', scope: { kind: 'agents', agents: [] } },
] };

test('only scoped policies are common rules', () => {
  assert.deepEqual(rules.rulesOf(listing).map((r) => r.id), ['decision:policy-all', 'decision:policy-maker']);
});

test('an agent counts only the common rules in its scope', () => {
  const list = rules.rulesOf(listing);
  assert.equal(rules.commonRulesFor(MAKER, list).length, 2);
  assert.equal(rules.commonRulesFor(CHECKER, list).length, 1);
  assert.match(rules.commonRuleCountHtml(2), /data-common-rules="2"/);
});

test('a space scope goes out with an empty agent list', () => {
  assert.deepEqual(rules.scopeWire({ kind: 'space' }), { kind: 'space', agents: [] });
  assert.equal(rules.ruleApplies(null, MAKER), false);
});
