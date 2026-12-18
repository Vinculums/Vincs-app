import assert from 'node:assert/strict';
import { test } from 'node:test';
import { installDom } from './mini-dom.mjs';
import { loadTs, tsUrl, COPY_STUB, COMPONENTS_STUB } from './ts-load.mjs';

const { body } = installDom({ hash: '#home/agents' });
const El = body.constructor;
const S = globalThis.__pp = { writes: [] };
const fields = await tsUrl('role-fields.ts');
const retired = await tsUrl('retired-tools.ts', { './copy': COPY_STUB, './components': COMPONENTS_STUB, './role-fields': fields });
const panel = await loadTs('procedure-panel.ts', {
  './api': `export const api = { editNode: async (n, rev) => { globalThis.__pp.writes.push(n); return { executed: true, warnings: [] }; },
    nodeContext: async () => ({ executed: false }) }; export const cfg = {}; export const isWriteConflict = () => false; export const messageOf = () => "";`,
  './role-sync': `export const rolesSaved = () => {};`,
  './copy': COPY_STUB,
  './components': COMPONENTS_STUB,
  './agent-ontology': 'export const compose = () => []; export const policySlug = (x) => x; export const repeatedInField = () => [];',
  './role-fields': fields,
  './gate-editor': 'export const canon = (x) => JSON.stringify(x ?? null); export const declaredRepos = () => []; export const mountGateEditor = (el, o) => ({ get: () => ({ value: o.value, errors: [] }) });',
  './surfaces/view-compass-shapes': await tsUrl('surfaces/view-compass-shapes.ts'),
  './retired-tools': retired,
});
const settle = async () => { for (let i = 0; i < 5; i++) await new Promise((r) => setTimeout(r, 0)); };

function mount(props, readOnly = false) {
  S.writes = [];
  body.innerHTML = '';
  const host = body.append(new El('div'));
  panel.mountProcedurePanel(host, { id: 'concept:procedure-build', title: 'Build', oneLiner: 'Build one package.', props, rev: 3,
    agentTitle: 'Maker', agentProps: {}, policies: [], policyNames: new Map(), readOnly, onSaved: () => {} });
  return host;
}

test('a procedure with no stored tool list shows no tool list field', () => {
  const host = mount({ kind: 'procedure' });
  assert.equal(host.querySelector('#pe-disallowed_tools'), null);
});

test('a stored tool list on a procedure is read only, points to capabilities and is removed by sending null', async () => {
  const host = mount({ kind: 'procedure', disallowed_tools: ['Edit'] });
  const box = host.querySelector('#pe-disallowed_tools');
  assert.ok(box && !box.querySelector('textarea'));
  assert.ok(box.textContent.includes('Edit') && box.textContent.includes('retiredTools'));
  host.querySelector('#pe-desc').value = 'Build one package well.';
  host.querySelector('#pe-save').click();
  await settle();
  assert.ok(!('disallowed_tools' in (S.writes[0].props_patch || {})), 'an unrelated save leaves the stored list alone');
  const again = mount({ kind: 'procedure', disallowed_tools: ['Edit'] });
  again.querySelector('[data-retire]').click();
  again.querySelector('#pe-save').click();
  await settle();
  assert.equal(S.writes[0].props_patch.disallowed_tools, null);
  assert.ok('disallowed_tools' in S.writes[0].props_patch);
});

test('a read-only space shows the stored list with no remove button', () => {
  const host = mount({ kind: 'procedure', disallowed_tools: ['Edit'] }, true);
  assert.ok(host.querySelector('#pe-disallowed_tools'));
  assert.equal(host.querySelector('[data-retire]'), null);
});
