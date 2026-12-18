import assert from 'node:assert/strict';
import { test } from 'node:test';
import { tsUrl, COPY_STUB, COMPONENTS_STUB } from './ts-load.mjs';

const writes = [];
globalThis.__ctx = { executed: false, found: false, status: 'unavailable' };
const mod = await import(await tsUrl('hosts.ts', {
  './api': `export const WEB = true; export const messageOf = (e) => String(e?.message || e);
    export const cfg = { owner: 'me', team: 't1' };
    export const isWriteConflict = (r) => r?.error === 'write_conflict';
    export const api = {
      nodeContext: async () => globalThis.__ctx,
      editNode: async (n, rev) => { globalThis.__writes.push(['edit', n, rev]); return globalThis.__res; },
      ingestFragment: async (f) => { globalThis.__writes.push(['create', f]); return globalThis.__res; },
    };`,
  './api-space': `export const canAdminHere = async () => false;`,
  './copy': COPY_STUB,
  './components': COMPONENTS_STUB,
  './role-sync': `export const listHosts = async () => null;`,
  './node-validity': await tsUrl('node-validity.ts'),
}));
globalThis.__writes = writes;

const cc = {
  id: 'claude-code', label: 'Claude Code', agents: { 'concept:agent-curator': { model_calls: 40 } }, extra_deny: [],
  space: { id: 'concept:agent-host-claude-code', applied: true },
  fields: {
    model: { key: 'model', map: { strongest: 'fable', strong: 'opus' }, state: 'enforced', verified: '2026-11-29', space_keys: ['strong'] },
    effort: { key: 'effort', map: { low: 'low' }, state: 'unverified', verified: null, resolves_as: 'text_only', space_keys: [] },
    hooks: { key: 'hooks', map: { builtin_defaults: false, handback: false }, state: 'enforced', space_keys: [] },
  },
};

test('the list carries exactly the adapter hosts', () => {
  const rows = mod.listRows([cc], [{ id: 'claude-code', label: 'Claude Code', enabled: true, dirs: ['/p'] }], new Set(['code']));
  assert.deepEqual(rows.map((r) => r.id), ['claude-code']);
  assert.equal(rows[0].unverified, 1);
  assert.equal(rows[0].mcp, 'on');
  assert.equal(rows[0].desk.enabled, true);
});

test('antigravity is listed once, from its adapter', () => {
  const ag = { ...cc, id: 'antigravity', label: 'Antigravity', agents: {}, fields: { model: { key: null, map: null, state: 'text_only', verified: null, space_keys: [] } } };
  const rows = mod.listRows([cc, ag], null, new Set());
  assert.deepEqual(rows.filter((r) => r.id === 'antigravity').map((r) => [r.adapter?.id, r.mcp, r.unverified]), [['antigravity', null, 0]]);
});

test('cursor is listed once, from its adapter, with its MCP state', () => {
  const cu = { ...cc, id: 'cursor', label: 'Cursor', agents: {}, fields: { model: { key: 'model', map: null, state: 'unverified', verified: null, space_keys: [] } } };
  const rows = mod.listRows([cc, cu], null, new Set());
  assert.deepEqual(rows.filter((r) => r.id === 'cursor').map((r) => [r.adapter?.id, r.mcp, r.unverified]), [['cursor', 'off', 1]]);
});

test('an unchecked field is text only, shows no key and is never called enforced', () => {
  const c = mod.fieldCells(cc.fields.effort);
  assert.equal(c.key, '');
  assert.equal(c.tone, 'warn');
  assert.match(String(c.badge), /hostStateUnverified/);
  assert.doesNotMatch(String(c.badge), /Enforced/);
  assert.equal(mod.fieldCells(cc.fields.model).key, 'model');
});

test('the space layer is only what this space set', () => {
  assert.deepEqual(mod.spaceLayer(cc), { fields: { model: { map: { strong: 'opus' } } },
    agents: { 'concept:agent-curator': { model_calls: 40 } } });
});

test('a first save creates the host node, a later one sends the read rev', async () => {
  globalThis.__res = { executed: true, merged: { nodes: { created: 1 } } };
  assert.equal(await mod.saveLayer(cc, { extra_deny: ['Bash'] }), '');
  assert.equal(writes[0][0], 'create');
  assert.equal(writes[0][1].create_only, true);
  assert.equal(writes[0][1].nodes[0].id, 'concept:agent-host-claude-code');
  globalThis.__ctx = { executed: true, rev: 4, props: {} };
  assert.equal(await mod.saveLayer(cc, {}), '');
  assert.deepEqual(writes[1], ['edit', { id: 'concept:agent-host-claude-code', type: 'concept', props: {} }, 4]);
});

test('the server refusal is shown, not swallowed', async () => {
  globalThis.__res = { executed: false, error: 'host_adapter_owner_only', note: 'only the owner' };
  assert.equal(await mod.saveLayer(cc, {}), 'host_adapter_owner_only: only the owner');
  globalThis.__res = { executed: true, merged: { nodes: {} }, warnings: ['host adapter x: refused, fields.limits is set by the release'] };
  assert.match(await mod.saveLayer(cc, {}), /refused, fields\.limits/);
  globalThis.__res = { error: 'write_conflict' };
  assert.match(String(await mod.saveLayer(cc, {})), /hostConflict/);
});

test('save, save again, reset one role and reset all each edit with the rev the server holds', async () => {
  writes.length = 0;
  let rev = 1;
  globalThis.__ctx = undefined;
  Object.defineProperty(globalThis, '__ctx', { configurable: true, get: () => ({ executed: true, rev, props: {} }) });
  globalThis.__res = { executed: true, merged: { nodes: { matched: 1 } } };
  const layers = [{ fields: { model: { map: { strong: 'opus' } } }, agents: { 'concept:agent-curator': { model_calls: 40 } } },
    { fields: { model: { map: { strong: 'opus' } } }, agents: { 'concept:agent-curator': { model_calls: 30 } } },
    { fields: { model: { map: { strong: 'opus' } } } }, {}];
  for (const l of layers) { assert.equal(await mod.saveLayer(cc, l), ''); rev += 1; }
  assert.deepEqual(writes.map((w) => [w[0], w[2]]), [['edit', 1], ['edit', 2], ['edit', 3], ['edit', 4]]);
  delete globalThis.__ctx;
});

test('a host with a built-in adapter is listed once, from its adapter', () => {
  const cx = { ...cc, id: 'codex', label: 'Codex', agents: {}, fields: { model: { key: 'model', map: null, state: 'unverified', verified: null, space_keys: [] } } };
  const rows = mod.listRows([cc, cx], null, new Set(['codex']));
  assert.deepEqual(rows.filter((r) => r.id === 'codex').map((r) => [r.adapter?.id, r.mcp, r.unverified]), [['codex', 'on', 1]]);
});

test('marking a field checked keeps the space layer and adds the date', () => {
  const got = mod.withVerified(cc, 'effort', '2026-11-30');
  assert.deepEqual(got, { fields: { model: { map: { strong: 'opus' } } },
    agents: { 'concept:agent-curator': { model_calls: 40 } }, verified: { effort: '2026-11-30' } });
  const marked = { ...cc, fields: { ...cc.fields, effort: { ...cc.fields.effort, state: 'enforced', verified: '2026-11-30', space_verified: '2026-11-30' } } };
  assert.deepEqual(mod.spaceLayer(marked).verified, { effort: '2026-11-30' });
  assert.deepEqual(mod.withVerified(marked, 'model', '2026-12-01').verified, { effort: '2026-11-30', model: '2026-12-01' });
});
