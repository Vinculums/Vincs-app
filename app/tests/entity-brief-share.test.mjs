import test from 'node:test';
import assert from 'node:assert/strict';
import { tsUrl, copyStub, COMPONENTS_STUB } from './ts-load.mjs';

globalThis.__briefCalls = [];
const API = `export const cfg = { owner: 'o', team: '' };
export const api = { brief: async (id, n, o) => { globalThis.__briefCalls.push([id, n, o]); return { decisions_in_force: { decisions: [] } }; }, typeExport: async () => ({ types: [] }) };`;
const P = await import(await tsUrl('entity-panel.ts', {
  './api': API, './copy': copyStub('{}'), './components': COMPONENTS_STUB + '\nexport const armsNotice = () => null;',
  './entity-force': await tsUrl('entity-force.ts'), './types-model': 'export const typesHash = (n) => "#types/" + n;',
  './view-time-state': await tsUrl('view-time-state.ts'),
}));

test('the dial and the rail panel share one brief for the same entity and day', async () => {
  const a = P.entityBrief('acme', '2026-12-10', 1000), b = P.entityBrief('acme', '2026-12-10', 2000);
  assert.equal(a, b);
  await a;
  assert.deepEqual(globalThis.__briefCalls, [['acme', 1, { as_of: '2026-12-10' }]]);
});

test('another day or a stale entry asks the server again', async () => {
  globalThis.__briefCalls.length = 0;
  await P.entityBrief('acme', '2026-12-01', 1000);
  await P.entityBrief('acme', '2026-12-01', 1000 + 16_000);
  assert.equal(globalThis.__briefCalls.length, 2);
});
