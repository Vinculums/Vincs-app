import assert from 'node:assert/strict';
import { test } from 'node:test';
import { installDom } from './mini-dom.mjs';
import { tsUrl, COPY_STUB, COMPONENTS_STUB } from './ts-load.mjs';

const { body } = installDom({ hash: '#home/agents' });
const El = body.constructor;
globalThis.CustomEvent ||= class { constructor(type, init = {}) { this.type = type; this.detail = init.detail; } };
const listeners = new Map();
globalThis.addEventListener = (t, f) => { if (!listeners.has(t)) listeners.set(t, new Set()); listeners.get(t).add(f); };
globalThis.removeEventListener = (t, f) => listeners.get(t)?.delete(f);
globalThis.dispatchEvent = (e) => { for (const f of [...(listeners.get(e.type) || [])]) f(e); return true; };

const opened = [], mapsDrawn = [];
globalThis.__opened = opened;
globalThis.__maps = mapsDrawn;
globalThis.__hasMap = true;

const board = await import(await tsUrl('surfaces/agents-board.ts', {
  '../api': `export const api = { roleRoster: async () => ({}) }; export const cfg = { owner: 'me', team: 'team' }; export const isCommunitySpace = () => false;`,
  '../copy': COPY_STUB,
  '../components': COMPONENTS_STUB,
  '../agent-roster': `export const buildAgentRoster = () => globalThis.__noRoles ? [] : [
    { id: 'concept:agent-maker', title: 'Maker', mission: 'Builds.', team: '', teamRole: '', rel: { from: [], then: [], beside: [] } }];`,
  '../agent-create': `export const openAgentCreate = (t = '') => { (globalThis.__created ||= []).push(t); }; export const renderAgentCreate = async () => {};`,
  '../vinc-loaders.js': `export const loaderRows = () => '';`,
  '../agent-writes': `export const mountAgentWrites = async (box) => { (globalThis.__writes ||= []).push(box); };`,
  './agent-map': `export const loadAgentMap = async () => globalThis.__hasMap ? { agents: [] } : null;
    export const pickInAgentMap = () => {};
    export const updateAgentMap = (el) => { globalThis.__maps.push(el); el.innerHTML = '<div class="agent-map"></div>'; return true; };`,
  '../agent-deeplink': `export const agentPickKind = (id) => id.startsWith('concept:agent-') ? 'agent' : null;`,
}));

const MAKER = 'concept:agent-maker';
async function show(pick = '') {
  body.innerHTML = '';
  mapsDrawn.length = 0; opened.length = 0;
  const el = body.append(new El('div'));
  await board.renderAgentsBoard(el, () => true, pick);
  return el;
}
const settle = () => new Promise((r) => setTimeout(r, 0));

test('the agents page always draws the map and puts the recent writes under it', async () => {
  globalThis.__writes = [];
  const el = await show();
  assert.equal(mapsDrawn.length, 1);
  assert.ok(!el.querySelector('[data-view]'), 'no view toggle');
  assert.ok(!el.querySelector('.agents-team'), 'no list board');
  assert.ok(el.querySelector('.agent-map #agent-writes'));
  assert.equal(globalThis.__writes.length, 1);
});

test('a deep link to an agent shows the map', async () => {
  await show(MAKER);
  assert.equal(mapsDrawn.length, 1);
});

test('a space with no Agent shows the empty state with add agent', async () => {
  globalThis.__noRoles = true; globalThis.__created = [];
  const el = await show();
  globalThis.__noRoles = false;
  assert.equal(mapsDrawn.length, 0);
  assert.ok(el.querySelector('.home-empty'));
  el.querySelector('[data-act="add-agent"]').fire('click');
  assert.deepEqual(globalThis.__created, ['']);
});
