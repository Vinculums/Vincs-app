import assert from 'node:assert/strict';
import { test } from 'node:test';
import { installDom } from './mini-dom.mjs';
import { tsUrl, COPY_STUB, COMPONENTS_STUB } from './ts-load.mjs';

const { body } = installDom({ hash: '#home/agents' });
const El = body.constructor;
const MAKER = 'concept:agent-maker';
const S = globalThis.__ae = { writes: [], hostWrites: [], rev: 7, warnings: [], props: {}, adapters: [], desk: null, catalog: [] };

const API = `
  const S = globalThis.__ae;
  export const WEB = false; export const cfg = { owner: 'me', team: 't1' }; export const logError = () => {};
  export const messageOf = (e) => String(e?.message || e); export const isCommunitySpace = () => false; export const spaceName = () => 'vinc';
  export const isWriteConflict = (r) => r?.error === 'write_conflict';
  export const api = {
    roleHosts: async () => ({ executed: true, hosts: S.adapters }),
    roleRules: async () => ({ executed: true, catalog: S.catalog }),
    nodeContext: async (o, id) => id.startsWith('concept:agent-host-') ? { executed: true, found: true, rev: 3, props: {} }
      : { executed: true, title: 'Maker', props: S.props, rev: S.rev },
    editNode: async (n, rev) => {
      if (n.id.startsWith('concept:agent-host-')) { S.hostWrites.push([n, rev]); const a = S.adapters.find((x) => 'concept:agent-host-' + x.id === n.id); a.agents = n.props.agents || {}; return { executed: true, merged: { nodes: { matched: 1 } } }; }
      S.writes.push([n, rev]);
      if (rev !== S.rev) return { executed: false, error: 'write_conflict' };
      S.rev += 1; S.props = { ...S.props, ...n.props_patch };
      return { executed: true, merged: { nodes: { matched: 1 } }, warnings: S.warnings };
    },
  };`;
const hostsUrl = await tsUrl('hosts.ts', {
  './api': API, './api-space': `export const canAdminHere = async () => true;`,
  './copy': COPY_STUB, './components': COMPONENTS_STUB, './role-sync': `export const listHosts = async () => globalThis.__ae.desk;`,
  './node-validity': await tsUrl('node-validity.ts'),
});
const mod = await import(await tsUrl('agent-editor.ts', {
  './role-sync': `export const rolesSaved = () => {}; export const listHosts = async () => globalThis.__ae.desk;`,
  './api': API, './copy': COPY_STUB, './components': COMPONENTS_STUB,
  './page-top': `export const pageTop = () => {};`, './lnb': `export const AGENTS_BOARD = '#home/agents'; export const refreshLnb = () => {};`,
  './view-url': `export const absoluteViewUrl = () => '';`, './vinc-loaders.js': `export const loaderRows = () => '';`,
  './hosts': hostsUrl, './role-fields': await tsUrl('role-fields.ts'),
  './retired-tools': await tsUrl('retired-tools.ts', { './copy': COPY_STUB, './components': COMPONENTS_STUB, './role-fields': await tsUrl('role-fields.ts') }),
  './agent-roster': `export const buildAgentRoster = () => [];`,
  './role-eval': `export const evalCardsHtml = () => ''; export const sharedEvalCardsHtml = () => '';`,
  './agent-test': `export const mountAgentTest = () => {};`,
  './common-rules': `export const loadCommonRules = async () => { const c = globalThis.__ae.common; if (!c) throw new Error('none'); return c; };
    export const commonRulesFor = (id, rules) => rules.filter((r) => r.scope.kind === 'space' || r.scope.agents.includes(id));`,
  './gate-editor': `export const canon = (v) => JSON.stringify(v ?? null); export const declaredRepos = () => [];
    export const mountGateEditor = (el, o) => ({ get: () => ({ value: o.value, errors: [] }) });`,
  './procedure-panel': `export const writesHtml = () => '';`,
  './procedure-order': `export const mountProcedureOrder = () => {};`,
  './agent-create': `export const openAgentCreate = () => {};`,
}));

const field = (state, map, key = 'k') => ({ key, map, state, resolves_as: state === 'unverified' ? 'text_only' : state, space_keys: [] });
const claude = () => ({ id: 'claude-code', label: 'Claude Code', delivery: { kind: 'file' }, agents: {}, extra_deny: [], space: null, fields: {
  model: field('enforced', { strongest: 'fable', strong: 'opus' }, 'model'), effort: field('unverified', { low: 'low' }, 'effort'),
  limits: field('enforced', { model_calls: 'maxTurns' }, null), tools_deny: field('enforced', null) } });
const gpt = () => ({ id: 'gpt', label: 'GPT', delivery: { kind: 'paste' }, agents: {}, extra_deny: [], space: null, fields: {
  model: field('text_only', null), effort: field('text_only', null), limits: field('text_only', null), tools_deny: field('text_only', null) } });
const mcp = () => ({ id: 'mcp', label: 'MCP', delivery: { kind: 'read' }, agents: {}, extra_deny: [], space: null, fields: {
  model: field('none', null), effort: field('none', null), limits: field('none', null), tools_deny: field('none', null) } });
const settle = async () => { for (let i = 0; i < 5; i++) await new Promise((r) => setTimeout(r, 0)); };

async function mount(props, extra = {}) {
  Object.assign(S, { writes: [], hostWrites: [], rev: 7, warnings: [], props, adapters: [claude(), gpt(), mcp()], desk: null, catalog: [] }, extra);
  body.innerHTML = '';
  const host = body.append(new El('div'));
  mod.mountAgentEditor(host, { id: MAKER, title: 'Maker', props, rev: S.rev, readOnly: false });
  await settle();
  return host;
}
const rows = (host) => host.querySelectorAll('[data-host-line]');
const cells = (row) => row.querySelectorAll('td').map((c) => c.textContent.replace(/\s+/g, ' ').trim());

test('R1 the run section shows a row per enabled host with model, effort, limit and state', async () => {
  const host = await mount({ mission: 'Builds.', rung: 'strong', effort: 'low', budget: { model_calls: 100 } },
    { desk: [{ id: 'claude-code', label: 'Claude Code', enabled: true, dirs: [] }, { id: 'gpt', label: 'GPT', enabled: false, dirs: [] }] });
  const r = rows(host);
  assert.deepEqual(r.map((x) => x.dataset.hostLine), ['claude-code', 'mcp']);
  const c = cells(r[0]);
  assert.match(c[0], /^opus .*states\.enforced/);
  assert.match(c[1], /^low .*states\.unverified/);
  assert.match(c[2], /^maxTurns 100 .*states\.enforced/);
  assert.deepEqual(r[0].querySelectorAll('td')[3].querySelectorAll('[data-state]').map((b) => b.dataset.state), ['enforced', 'unverified']);
  assert.match(cells(r[1])[0], /hostDecides .*states\.none/);
});

test('R1 without desktop host state every adapter is listed with its honest state', async () => {
  const host = await mount({ rung: 'strong', effort: 'low', budget: { model_calls: 5 } });
  const r = rows(host);
  assert.deepEqual(r.map((x) => x.dataset.hostLine), ['claude-code', 'gpt', 'mcp']);
  assert.match(cells(r[1])[2], /^5 .*states\.text_only/);
  assert.ok(host.querySelector('.ae-table').textContent.includes('webHosts'));
  assert.ok(host.querySelector('[data-common-rules]').hidden);
  mod.setCommonRulesCount(host, 2);
  assert.equal(host.querySelector('[data-common-rules]').textContent, 'COPY.ui.agentEditor.commonRules(2)');
});

test('the rules header shows how many common rules apply and keeps it after a repaint', async () => {
  S.common = [{ scope: { kind: 'space', agents: [] } }, { scope: { kind: 'agents', agents: [MAKER] } }, { scope: { kind: 'agents', agents: ['concept:agent-checker'] } }];
  try {
    const host = await mount({ mission: 'Builds.' });
    await new Promise((r) => setTimeout(r, 0));
    const slot = host.querySelector('[data-common-rules]');
    assert.equal(slot.hidden, false);
    assert.equal(slot.getAttribute('data-common-rules'), '2');
  } finally { delete S.common; }
});

test('R2 Only this Agent differs edits the override in that host adapter', async () => {
  const host = await mount({ mission: 'Builds.', rung: 'strong', budget: { model_calls: 100 } });
  host.querySelector('[data-override="claude-code"]').click();
  const form = host.querySelector('[data-override-form="claude-code"]');
  assert.ok(form);
  form.querySelector('[data-o="model"]').value = 'fable';
  form.querySelector('[data-o="calls"]').value = '40';
  form.fire('submit', { preventDefault() {} });
  await settle();
  assert.equal(S.hostWrites.length, 1);
  const [n, rev] = S.hostWrites[0];
  assert.equal(n.id, 'concept:agent-host-claude-code');
  assert.equal(rev, 3);
  assert.deepEqual(n.props.agents, { [MAKER]: { model: 'fable', model_calls: 40 } });
  const row = rows(host)[0];
  assert.match(cells(row)[0], /^fable/);
  assert.match(cells(row)[2], /^maxTurns 40/);
  assert.ok(row.textContent.includes('differs'));
  assert.equal(S.writes.length, 0);
});

test('R3 save checks first: problems stop the save and notices are listed', async () => {
  const host = await mount({ mission: 'Builds.', rung: 'strong', never: ['push to main'] });
  host.querySelector('#ae-title').value = 'Maker';
  host.querySelector('#ae-mission').value = '';
  host.querySelector('#ae-save').click();
  await settle();
  assert.equal(S.writes.length, 0);
  const box = host.querySelector('.ae-check');
  assert.ok(box.querySelector('.ae-problems'));
  assert.ok(box.textContent.includes('needMission'));
  assert.ok(box.textContent.includes('noticeNever(GPT,1)'));
});

test('R3 notices do not block the save and server warnings are not a failure', async () => {
  const host = await mount({ mission: 'Builds.', rung: 'strong', never: ['push to main'] });
  host.querySelector('#ae-title').value = 'Maker';
  host.querySelector('#ae-mission').value = 'Builds more.';
  S.warnings = ['concept:agent-maker: something to know'];
  host.querySelector('#ae-save').click();
  await settle();
  assert.equal(S.writes.length, 1);
  assert.deepEqual(S.writes[0][0].props_patch, { mission: 'Builds more.' });
  const box = host.querySelector('.ae-check');
  assert.ok(box.textContent.includes('savedWithNotices'));
  assert.ok(box.textContent.includes('something to know'));
  assert.ok(!box.textContent.includes('saveFail'));
});

test('R4 after a save with warnings the screen reads the new rev, so the next save is not stale', async () => {
  const host = await mount({ mission: 'Builds.', rung: 'strong' });
  S.warnings = ['concept:agent-maker: a notice'];
  host.querySelector('#ae-title').value = 'Maker';
  host.querySelector('#ae-mission').value = 'First.';
  host.querySelector('#ae-save').click();
  await settle();
  host.querySelector('#ae-title').value = 'Maker';
  host.querySelector('#ae-mission').value = 'Second.';
  host.querySelector('#ae-save').click();
  await settle();
  assert.deepEqual(S.writes.map((w) => w[1]), [7, 8]);
  assert.equal(S.props.mission, 'Second.');
  assert.ok(!host.querySelector('.ae-check').textContent.includes('stale'));
});

test('a new act line adds its capability to an existing allow list and says so', async () => {
  const props = { mission: 'Builds.', rung: 'strong', capabilities: { allow: ['fs.read'] } };
  const host = await mount(props, { catalog: [{ id: 'merge', action: 'merge', capabilities: ['github.pr.merge'] }] });
  host.querySelector('#ae-title').value = 'Maker';
  host.querySelector('#ae-mission').value = 'Builds.';
  host.querySelector('#ae-act').value = 'merge: act';
  host.querySelector('#ae-save').click();
  await settle();
  assert.deepEqual(S.writes[0][0].props_patch.capabilities, { allow: ['fs.read', 'github.pr.merge'] });
  assert.ok(host.querySelector('.ae-check').textContent.includes('noticeAllow(github.pr.merge)'));
  assert.deepEqual(mod.allowAdds({ capabilities: {} }, { merge: 'act' }, [{ action: 'merge', capabilities: ['github.pr.merge'] }]), []);
});

test('an Agent with no stored tool list shows no tool list field and never sends one', async () => {
  const host = await mount({ mission: 'Builds.', rung: 'strong', never: ['push to main'] });
  assert.equal(host.querySelector('#ae-disallowed_tools'), null);
  host.querySelector('#ae-mission').value = 'Builds one package.';
  host.querySelector('#ae-save').click();
  await settle();
  assert.equal(S.writes.length, 1);
  assert.ok(!('disallowed_tools' in S.writes[0][0].props_patch));
});

test('a stored tool list shows read only with a pointer to capabilities and is removed by sending null', async () => {
  const host = await mount({ mission: 'Builds.', rung: 'strong', disallowed_tools: ['Edit', 'Write'] });
  const box = host.querySelector('#ae-disallowed_tools');
  assert.ok(box && !box.querySelector('textarea'));
  assert.ok(box.textContent.includes('Edit') && box.textContent.includes('retiredTools'));
  host.querySelector('#ae-mission').value = 'Builds one package.';
  host.querySelector('#ae-save').click();
  await settle();
  assert.ok(!('disallowed_tools' in S.writes[0][0].props_patch), 'an unrelated save leaves the stored list alone');
  const again = await mount({ mission: 'Builds.', rung: 'strong', disallowed_tools: ['Edit', 'Write'] });
  again.querySelector('[data-retire]').click();
  assert.ok(again.querySelector('#ae-disallowed_tools').textContent.includes('retiredToolsRemoved'));
  again.querySelector('#ae-save').click();
  await settle();
  assert.deepEqual(S.writes[0][0].props_patch, { disallowed_tools: null });
});
