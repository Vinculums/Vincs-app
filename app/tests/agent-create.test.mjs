import assert from 'node:assert/strict';
import { test } from 'node:test';
import { readFile } from 'node:fs/promises';
import { tsUrl, srcText, COPY_STUB, COMPONENTS_STUB } from './ts-load.mjs';

const mod = await import(await tsUrl('agent-create.ts', {
  './api': `export const api = {}; export const cfg = { owner: 'me', team: '' }; export const isCommunitySpace = () => false;
    export const isWriteConflict = () => false; export const messageOf = (e) => String(e); export const WEB = true;`,
  './copy': COPY_STUB,
  './components': COMPONENTS_STUB,
  './page-top': `export const pageTop = () => {};`,
  './lnb': `export const AGENTS_BOARD = '#home/agents';`,
  './agent-ids': `export const AGENT_ID_PREFIX = 'concept:agent-'; export const withoutPrefix = (id, p) => id.startsWith(p) ? id.slice(p.length) : id;`,
  './surfaces/agent-map': `export const invalidateAgentMap = () => {};`,
  './surfaces/settings': `export const openSettings = () => {};`,
  './agent-roster': `export const AGENT_TOPICS = ['agent', 'vinc/agent']; export const buildAgentRoster = () => [];`,
}));

const contractRequired = async () => {
  const py = await readFile(new URL('../../api/role_contract.py', import.meta.url), 'utf8');
  return [...py.match(/^REQUIRED = \(([^)]*)\)/m)[1].matchAll(/"([a-z_]+)"/g)].map((m) => m[1]);
};
test('a created Agent carries every required contract key, including rung', async () => {
  const node = mod.agentNode('concept:agent-notes', { name: 'Notes writer', mission: ' Writes  the notes. ', tier: 'deliver', rung: 'fast' });
  for (const key of await contractRequired()) assert.ok(key in node.props, `missing ${key}`);
  assert.equal(node.props.rung, 'fast');
  assert.equal(node.props.tier, 'deliver');
  assert.equal(node.props.mission, 'Writes the notes.');
  assert.equal(node.one_liner, node.props.mission);
  assert.deepEqual(node.props.gates.map((g) => [g.id, g.on_fail]),
    [['person_only', 'interrupt'], ['side_effect_evidence', 'block'], ['handoff_manifest', 'block']]);
  assert.equal(node.domain, 'agent');
});

test('the seed has no host or vendor field', () => {
  const props = mod.agentSeed({ name: 'x', mission: 'y', tier: 'execute', rung: 'strong' });
  assert.deepEqual(Object.keys(props).sort(), ['gates', 'mission', 'never', 'person_only', 'procedures', 'rung', 'tier']);
  assert.doesNotMatch(JSON.stringify(props), /claude|opus|sonnet|haiku|codex|cursor|gemini|host|model/i);
});

test('the team from the board is kept', () => {
  assert.equal(mod.agentSeed({ name: 'x', mission: 'y', tier: 'execute', rung: 'strong', team: 'Docs' }).team, 'Docs');
});

test('step three starts on the rung most Agents in the space use, else strong', () => {
  assert.equal(mod.spaceDefaultRung(['fast', 'fast', 'strongest', 'claude-opus', undefined]), 'fast');
  assert.equal(mod.spaceDefaultRung([]), 'strong');
  assert.equal(mod.spaceDefaultRung(['opus']), 'strong');
});

test('ids come from the name and never collide', () => {
  const taken = new Set(['concept:agent-notes-writer']);
  assert.equal(mod.agentIdFor('Notes writer', taken), 'concept:agent-notes-writer-2');
  assert.equal(mod.agentIdFor('릴리스 담당', new Set(), 'abc'), 'concept:agent-agent-abc');
});

test('the map and its empty state both open the one create route', async () => {
  assert.equal(mod.agentCreateHash(), '#home/agents/new');
  assert.equal(mod.agentCreateHash('Product Eng'), '#home/agents/new/Product%20Eng');
  const map = await srcText('surfaces/agent-map.ts');
  const board = await srcText('surfaces/agents-board.ts');
  assert.match(map, /openAgentCreate\(\)/);
  assert.doesNotMatch(map, /kind === "add-agent"/);
  assert.match(board, /data-act="add-agent"[\s\S]*addEventListener\("click", \(\) => openAgentCreate\(\)\)/);
});

test('agentCreatePayload adds rationale Decision and optional inherits_from edge when provided', () => {
  const base = { name: 'Release Writer', mission: 'Write notes.', tier: 'deliver', rung: 'fast' };
  const plain = mod.agentCreatePayload('concept:agent-release-writer', base);
  assert.equal(plain.nodes.length, 1);
  assert.equal(plain.edges.length, 0);

  const full = mod.agentCreatePayload('concept:agent-release-writer', {
    ...base,
    why: 'Needs release-tag publish permission separate from Maker.',
    inheritsFrom: 'concept:agent-maker',
  });
  assert.equal(full.nodes.length, 2);
  const dec = full.nodes.find((n) => n.type === 'decision');
  assert.equal(dec.id, 'decision:role-release-writer');
  assert.equal(dec.one_liner, 'Needs release-tag publish permission separate from Maker.');
  assert.equal(dec.props.decided_by, 'person');
  assert.equal(dec.props.why, 'Needs release-tag publish permission separate from Maker.');
  assert.deepEqual(full.edges, [
    { from: 'decision:role-release-writer', to: 'concept:agent-release-writer', type: 'about' },
    { from: 'concept:agent-release-writer', to: 'concept:agent-maker', type: 'inherits_from' },
  ]);
});
