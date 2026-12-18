import assert from 'node:assert/strict';
import { test } from 'node:test';
import { installDom } from './mini-dom.mjs';
import { tsUrl, copyBlock, copyStub, COMPONENTS_STUB } from './ts-load.mjs';

const { body } = installDom({ hash: '#home/agents' });
const El = body.constructor;

const picks = [], scrolls = [], mounted = [];
let calm = false;
globalThis.CustomEvent ||= class { constructor(type, init = {}) { this.type = type; this.detail = init.detail; } };
globalThis.dispatchEvent = (e) => { if (e.type === 'vinc:agent-pick') picks.push(e.detail); return true; };
globalThis.matchMedia = () => ({ matches: calm });
globalThis.__mounted = mounted;
const opened = [];
globalThis.__opened = opened;
El.prototype.scrollIntoView = function (opts) { scrolls.push({ el: this, opts }); };

const ids = await tsUrl('agent-ids.ts');
const ontology = await tsUrl('agent-ontology.ts', { './agent-ids': ids });
const tabs = await tsUrl('tabs.ts', { './components': COMPONENTS_STUB });
const enCopy = copyStub(`{ ui: { agentMap: ${await copyBlock('agentMap', 0)} } }`);
const map = await import(await tsUrl('surfaces/agent-map.ts', {
  '../api': `export const api = { nodeContext: async () => ({ executed: false }) }; export const cfg = { owner: 'me', team: 'team' }; export const logError = () => {};
    export const isCommunitySpace = () => false; export const isWriteConflict = () => false;`,
  '../copy': enCopy,
  '../components': COMPONENTS_STUB,
  '../agent-ids': ids,
  '../view-prefs': `export const edgeKindOf = () => 'plain';`,
  '../theme': `const p = { linkRamp: { base: '#000', cross: '#111', fade: '#222' }, focus: 0 }; export const palette = { light: p, dark: p }; export const hexStr = () => '#000';`,
  '../view-tint': `export const planColour = () => '#123456';`,
  '../agent-ontology': ontology,
  '../node-validity': `export const localToday = () => '2026-12-11';`,
  '../agent-create': `export const openAgentCreate = (t = '') => { (globalThis.__created ||= []).push(t); }; export const renderAgentCreate = async () => {};`,
  '../role-sync': `export const mountSyncLine = () => {};`,
  '../agent-editor': `export const announceRolesChanged = () => {}; export const copyRolePrompt = async () => {}; export const openAgentEditor = (o) => { globalThis.__opened.push(o); }; export const mountAgentEditor = (host, opts) => { globalThis.__mounted.push(opts); };`,
  '../icons': `export const icon = (name) => '<i data-icon="' + name + '"></i>';`,
  '../role-export': `export const openRoleExportSheet = () => {};`,
  '../tabs': tabs,
  '../gate-vocabulary': `export const SPACE_VOCABULARY_ID = 'space-vocabulary'; export const spaceVocabularyOf = () => undefined;`,
  '../gate-editor': `export const gateKindsOf = (r) => Array.isArray(r?.gate_kinds) ? r.gate_kinds : [];`,
  '../common-rules': `export const commonRuleCountHtml = (n) => '<span data-common-rules="' + n + '"></span>'; export const commonRulesFor = (id, rules) => rules.filter((r) => r.scope.kind === 'space' || r.scope.agents.includes(id));
    export const loadCommonRules = async () => []; export const mountCommonRules = async () => {};`,
  '../procedure-panel': `export const mountProcedurePanel = (host, opts) => { globalThis.__mounted.push(opts); };`,
}));

const MAKER = 'concept:agent-maker', CHECKER = 'concept:agent-checker';
const data = () => ({
  agents: [
    { id: MAKER, title: 'Maker', tier: 'execute', mission: 'Builds one package.', props: {}, domain: 'vinc/agent', decisions: [] },
    { id: CHECKER, title: 'Checker', tier: 'verify', mission: 'Checks it.', props: {}, domain: 'vinc/agent', decisions: [] }],
  procedures: [
    { id: 'concept:procedure-build', title: 'Build a package', agent: MAKER, policies: [], one_liner: '', props: {}, domain: 'vinc/agent', rev: 1, decisions: [] },
    { id: 'concept:procedure-check', title: 'Check a package', agent: CHECKER, policies: [], one_liner: '', props: {}, domain: 'vinc/agent', rev: 1, decisions: [] }],
  policies: [], decisions: [], relations: [],
});

function draw() {
  body.innerHTML = '';
  picks.length = 0; scrolls.length = 0; mounted.length = 0;
  const el = body.append(new El('div'));
  map.drawAgentMap(el, data());
  return el;
}
const card = (el, id) => el.querySelectorAll('.am-acard').find((c) => c.dataset.id === id);
const press = (el, id) => card(el, id).querySelector('[data-act="graph"]').fire('click');

test('the card button selects that agent on the map, opens its side panel, and scrolls the map into view, leaving the address alone', () => {
  const el = draw();
  const hash = location.hash;
  assert.match(el.querySelector('.am-side').innerHTML, /class="hint"/, 'nothing is picked yet');
  press(el, MAKER);
  assert.equal(location.hash, hash, 'the address does not change');
  assert.deepEqual(picks, [{ kind: 'agent', id: MAKER }]);
  assert.ok(el.querySelector(`.am-node[data-id="${MAKER}"]`).classList.contains('is-sel'), 'the agent is selected on the map');
  assert.ok(!el.querySelector(`.am-node[data-id="${CHECKER}"]`).classList.contains('is-sel'));
  assert.ok(card(el, MAKER).classList.contains('is-sel'));
  const side = el.querySelector('.am-side');
  assert.match(side.innerHTML, /<h2[^>]*>Maker<\/h2>/, 'the side panel shows the agent');
  assert.ok(side.querySelector('.am-proc-edit'), 'the editor slot of the panel is there');
  assert.equal(scrolls.length, 1);
  assert.ok(scrolls[0].el.matches('.am-canvas-wrap'), 'the map is what scrolls into view');
  assert.deepEqual(scrolls[0].opts, { block: 'nearest', behavior: 'smooth' });
});

test('pressing the button of another card moves the selection, and the scroll stays calm when motion is reduced', () => {
  const el = draw();
  press(el, MAKER);
  calm = true;
  press(el, CHECKER);
  calm = false;
  assert.deepEqual(picks.map((p) => p.id), [MAKER, CHECKER]);
  assert.ok(!el.querySelector(`.am-node[data-id="${MAKER}"]`).classList.contains('is-sel'));
  assert.ok(el.querySelector(`.am-node[data-id="${CHECKER}"]`).classList.contains('is-sel'));
  assert.deepEqual(scrolls.map((s) => s.opts.behavior), ['smooth', 'auto']);
  assert.match(el.querySelector('.am-side').innerHTML, /<h2[^>]*>Checker<\/h2>/);
});

test('the button does not switch the tab, and the other card buttons still work as before', () => {
  const el = draw();
  const tab = () => el.querySelector('[role="tab"].active')?.dataset.tab;
  const before = tab();
  press(el, MAKER);
  assert.equal(tab(), before);
  assert.equal(location.hash, '#home/agents');
  assert.ok(card(el, MAKER).querySelector('[data-act="copy"]') && card(el, MAKER).querySelector('[data-act="export"]'));
});

test('the map opens the one Agent editor from its side panel and from the card', () => {
  const el = draw();
  opened.length = 0;
  el.querySelector(`.am-node[data-id="${MAKER}"]`)?.fire('click');
  if (!el.querySelector('.am-open-editor')) press(el, MAKER);
  const open = el.querySelector('.am-side [data-act="open-editor"]');
  assert.ok(open, 'the side panel of a picked agent has the editor button');
  assert.equal(open.textContent, 'Open editor');
  open.fire('click');
  card(el, CHECKER).querySelector('[data-act="open"]').fire('click');
  assert.deepEqual(opened, [{ id: MAKER }, { id: CHECKER }]);
});

test('each agent card shows how many common rules apply to it', () => {
  body.innerHTML = '';
  const el = body.append(new El('div'));
  map.drawAgentMap(el, { ...data(), commonRules: [
    { id: 'decision:policy-all', title: 'All', statement: '', rule: {}, scope: { kind: 'space' } },
    { id: 'decision:policy-maker', title: 'Maker', statement: '', rule: {}, scope: { kind: 'agents', agents: [MAKER] } }] });
  assert.match(card(el, MAKER).innerHTML, /data-common-rules="2"/);
  assert.match(card(el, CHECKER).innerHTML, /data-common-rules="1"/);
});

test('shared procedures are counted once in the procedures tab and policy governance, and marked as shared', () => {
  body.innerHTML = '';
  const el = body.append(new El('div'));
  const SHARED = 'concept:procedure-shared';
  const POL = 'decision:policy-guard';
  const DEC = 'decision:why-shared';
  map.drawAgentMap(el, {
    agents: data().agents,
    procedures: [
      { id: 'concept:procedure-build', title: 'Build a package', agent: MAKER, policies: [POL], one_liner: '', props: {}, domain: 'vinc/agent', rev: 1, decisions: [] },
      { id: SHARED, title: 'Shared check', agent: MAKER, policies: [POL], one_liner: '', props: {}, domain: 'vinc/agent', rev: 1, decisions: [DEC] },
      { id: SHARED, title: 'Shared check', agent: CHECKER, policies: [POL], one_liner: '', props: {}, domain: 'vinc/agent', rev: 1, decisions: [DEC] },
    ],
    policies: [{ id: POL, title: 'Guard', rule: {}, domain: 'vinc/agent' }],
    decisions: [{ id: DEC, title: 'Why shared', domain: 'vinc/agent' }],
    relations: [],
  });
  const procTab = el.querySelector('[role="tab"][data-tab="procedures"]');
  assert.match(procTab.textContent, /2/, 'procedures tab counts unique procedures (2, not 3)');
  const polRow = el.querySelector(`.am-pol-rows [data-id="${POL}"]`);
  assert.match(polRow.textContent, /Governs 2 procedures/, 'policy row counts unique governed procedures');
  const sharedRows = el.querySelectorAll(`.am-panel .am-group [data-id="${SHARED}"]`);
  assert.equal(sharedRows.length, 2, 'shared procedure still appears under both role groups');
  for (const r of sharedRows) assert.match(r.textContent, /Shared by 2 agents/);
  const decOn = el.querySelectorAll(`.am-dec[data-dec="${DEC}"] [data-id="${SHARED}"]`);
  assert.equal(decOn.length, 1, 'decision row lists a shared procedure once');
  polRow.fire('click');
  const side = el.querySelector('.am-side');
  assert.match(side.textContent, /Governs 2 procedures/, 'policy side card counts unique governed procedures');
  assert.equal(side.querySelectorAll(`[data-detach="${SHARED}"]`).length, 1, 'policy card chips shared procedure once');
});

test('buildAgentRoster filters retired roles by valid_until <= today and superseded_by', async () => {
  const valUrl = await tsUrl('node-validity.ts');
  const roster = await import(await tsUrl('agent-roster.ts', { './agent-ids': ids, './node-validity': valUrl }));
  const got = roster.buildAgentRoster({
    nodes: [
      { id: 'concept:agent-active', label: 'Active', domain: 'vinc/agent', props: {} },
      { id: 'concept:agent-future', label: 'Future', domain: 'vinc/agent', valid_until: '2026-12-12', props: {} },
      { id: 'concept:agent-today', label: 'Today', domain: 'vinc/agent', valid_until: '2026-12-11', props: {} },
      { id: 'concept:agent-past', label: 'Past', domain: 'vinc/agent', props: { valid_until: '2026-12-10' } },
      { id: 'concept:agent-old', label: 'Old', domain: 'vinc/agent', props: { superseded_by: 'concept:agent-active' } },
    ],
    edges: [],
  }, '2026-12-11');
  assert.deepEqual(got.map((r) => r.id), ['concept:agent-active', 'concept:agent-future']);
});

test('overlap warning, unused nudge, and inline retire button render on cards and side panel', () => {
  body.innerHTML = '';
  const el = body.append(new El('div'));
  map.drawAgentMap(el, {
    agents: [
      { id: MAKER, title: 'Maker', tier: 'execute', mission: 'Builds.', props: { tier: 'execute', rung: 'strong' }, domain: 'vinc/agent', decisions: [], createdAt: '2026-11-01', rev: 2, recentRuns30d: 0, lastRunAt: null },
      { id: CHECKER, title: 'Clone', tier: 'execute', mission: 'Also builds.', props: { tier: 'execute', rung: 'strong' }, domain: 'vinc/agent', decisions: [], createdAt: '2026-12-10', rev: 1, recentRuns30d: 0, lastRunAt: null },
    ],
    procedures: [],
    policies: [],
    decisions: [],
    relations: [],
  });
  assert.match(card(el, MAKER).textContent, /Overlaps with Clone/);
  assert.match(card(el, MAKER).textContent, /Unused 30d/);
  assert.doesNotMatch(card(el, CHECKER).textContent, /Unused 30d/);
  press(el, MAKER);
  const side = el.querySelector('.am-side');
  assert.match(side.textContent, /Possible role overlap/);
  assert.match(side.textContent, /No recorded runs in the last 30 days/);
  const retireBtn = side.querySelector('[data-act="retire-role"]');
  assert.ok(retireBtn, 'retire button renders in side panel');
  retireBtn.fire('click');
  const form = side.querySelector('.am-retire-form');
  assert.equal(form.hidden, false);
  assert.ok(form.querySelector('input[name="reason"]'));
});
