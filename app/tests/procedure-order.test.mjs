import assert from 'node:assert/strict';
import { test } from 'node:test';
import { installDom } from './mini-dom.mjs';
import { tsUrl, COPY_STUB, COMPONENTS_STUB } from './ts-load.mjs';

installDom({ hash: '#home/agents' });
const MAKER = 'concept:agent-maker', CHECKER = 'concept:agent-checker';
const A = 'concept:procedure-a', B = 'concept:procedure-b';
const S = globalThis.__po = { calls: [], nodes: {} };
const mod = await import(await tsUrl('procedure-order.ts', {
  './api': `const S = globalThis.__po; export const cfg = { owner: 'me' };
    export const isWriteConflict = (r) => r?.error === 'write_conflict';
    export const api = {
      nodeContext: async (o, id) => ({ executed: true, ...S.nodes[id] }),
      role: async () => ({ executed: true, procedures: [{ id: '${A}', title: 'A', rev: 4 }, { id: '${B}', title: 'B', rev: 5 }] }),
      roleRoster: async () => ({}),
      ingestFragment: async (f) => { S.calls.push(f); return { executed: true }; },
    };`,
  './copy': COPY_STUB, './components': COMPONENTS_STUB + 'export const confirmDestructive = async () => true;',
  './agent-roster': `export const buildAgentRoster = () => [{ id: '${MAKER}', title: 'Maker' }, { id: '${CHECKER}', title: 'Checker' }];`,
  './role-sync': `export const rolesSaved = () => {};`,
}));

test('reorderIds moves one item and keeps the rest', () => {
  assert.deepEqual(mod.reorderIds(['a', 'b', 'c'], 2, 0), ['c', 'a', 'b']);
  assert.deepEqual(mod.reorderIds(['a', 'b'], 0, 5), ['a', 'b']);
});

test('a move is one fragment that updates both Agents and the procedure, each with its rev', () => {
  const f = mod.moveFragment('me', { id: A, rev: 4 }, { id: MAKER, rev: 7, procedures: [A, B] }, { id: CHECKER, rev: 2, procedures: [] });
  assert.deepEqual(f.nodes, [
    { id: MAKER, type: 'concept', props_patch: { procedures: [B] }, expected_rev: 7 },
    { id: CHECKER, type: 'concept', props_patch: { procedures: [A] }, expected_rev: 2 },
    { id: A, type: 'concept', props_patch: { agent: CHECKER }, expected_rev: 4 },
  ]);
});

test('pressing Move sends exactly one write', async () => {
  S.calls = [];
  S.nodes = { [MAKER]: { rev: 7, props: { procedures: [A, B] } }, [CHECKER]: { rev: 2, props: { procedures: [] } } };
  const host = document.createElement('div'); document.body.appendChild(host);
  mod.mountProcedureOrder(host, { agentId: MAKER, readOnly: false, onAgentChanged: () => {} });
  for (let i = 0; i < 8; i++) await new Promise((r) => setTimeout(r, 0));
  const move = host.querySelector('.po-row [data-po="move"]');
  assert.ok(move);
  move.click();
  for (let i = 0; i < 8; i++) await new Promise((r) => setTimeout(r, 0));
  assert.equal(S.calls.length, 1);
  assert.deepEqual(S.calls[0].nodes.map((n) => n.id), [MAKER, CHECKER, A]);
});
