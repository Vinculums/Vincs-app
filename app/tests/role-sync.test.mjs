import assert from 'node:assert/strict';
import { test } from 'node:test';
import { readFile } from 'node:fs/promises';
import { tsUrl, COPY_STUB, COMPONENTS_STUB } from './ts-load.mjs';

const calls = [];
globalThis.__invoke = async (cmd, args) => { calls.push([cmd, args]); return JSON.stringify({ kind: 'role_sync', hosts: [{ host: 'claude-code', status: 'written' }] }); };
globalThis.window = { dispatchEvent: () => true, addEventListener() {}, removeEventListener() {} };
globalThis.CustomEvent = class { constructor(t, o) { this.type = t; this.detail = o?.detail; } };
const store = new Map();
globalThis.localStorage = { getItem: (k) => store.get(k) ?? null, setItem: (k, v) => store.set(k, v), removeItem: (k) => store.delete(k) };

const mod = await import(await tsUrl('role-sync.ts', {
  './api': `export const WEB = false; export const messageOf = (e) => String(e?.message || e); export const logError = () => {};
    export const cfg = { owner: 'me', team: '01a1e451' };
    export const api = { roleExport: async (o, id, f) => globalThis.__export(id, f) };
    export const shellInvoke = async () => globalThis.__invoke;`,
  './choice-menu': `export const toggleChoiceMenu = () => {};`,
  './tabs': `export const storedTab = (k, keys, f) => f, storeTab = () => {};`,
  './role-export': `export const download = () => {}, hostOptions = () => [], rowHint = () => ''; export const exportFile = (o) => o && o.executed ? { filename: o.filename, mime: 'text/markdown', text: o.content, bytes: new TextEncoder().encode(o.content) } : null;`,
  './copy': COPY_STUB,
  './components': COMPONENTS_STUB,
  './surfaces/settings': `export const openSettings = () => {};`,
}));

test('the check result maps to the three status lines and per host failures', () => {
  assert.equal(mod.syncState({ hosts: [] }).kind, 'none');
  assert.equal(mod.syncState({ hosts: [{ host: 'skill', status: 'unchanged' }] }).kind, 'done');
  assert.equal(mod.syncState({ hosts: [{ host: 'skill', status: 'unchanged' }, { host: 'agents-md', status: 'stale' }] }).kind, 'stale');
  const f = mod.syncState({ hosts: [{ host: 'skill', status: 'failed', error: 'held' }, { host: 'claude-code', status: 'written' }] });
  assert.equal(f.kind, 'failed');
  assert.deepEqual(f.fails, [{ host: 'skill', why: 'held' }]);
  assert.equal(mod.syncState({ executed: false, error: 'boom' }).kind, 'failed');
});

test('only hosts that role sync can write are listed', () => {
  const rows = mod.hostRows({ hosts: [
    { id: 'claude-code', label: 'Claude Code', available: true, syncable: true, enabled: true, dirs: ['/h/p'] },
    { id: 'gpt', label: 'GPT', available: true, syncable: false },
    { id: 'codex', label: 'Codex', available: false, syncable: false },
  ] });
  assert.deepEqual(rows.map((r) => r.id), ['claude-code']);
});

test('apply on save is off by default and a burst of saves runs one sync', async () => {
  assert.equal(mod.autoSyncOn(), false);
  mod.rolesSaved();
  await new Promise((r) => setTimeout(r, mod.ROLE_SYNC_DELAY + 100));
  assert.equal(calls.length, 0);
  mod.setAutoSync(true);
  mod.rolesSaved(); mod.rolesSaved(); mod.rolesSaved();
  await new Promise((r) => setTimeout(r, mod.ROLE_SYNC_DELAY + 100));
  assert.deepEqual(calls, [['roles_sync', {}]]);
});

test('a malformed sidecar answer is a failure, not a stale line', () => {
  assert.equal(mod.syncState(mod.parse('not json')).kind, 'failed');
  assert.equal(mod.syncState(mod.parse('null')).kind, 'failed');
  assert.equal(mod.syncState(mod.parse('not json')).fails[0].why, mod.MALFORMED);
});

test('the web line gives the sync command for this space', () => {
  assert.equal(mod.syncCommand('01a1e451'), 'vinc --space 01a1e451 role sync');
  assert.equal(mod.syncCommand(''), 'vinc --space personal role sync');
});

test('per host downloads export every role, and AGENTS.md sections join into one file', async () => {
  const seen = [];
  globalThis.__export = async (id, f) => { seen.push([id, f]); return { executed: true, id: `concept:${id}`, rev: 3, hash: 'h' + id, filename: `${id}.md`, content: `## ${id}` }; };
  const claude = await mod.hostFiles('claude', ['a', 'b']);
  assert.deepEqual(claude.map((f) => f.filename), ['a.md', 'b.md']);
  const md = await mod.hostFiles('agents-md', ['a', 'b'], true);
  assert.equal(md.length, 1);
  assert.equal(md[0].filename, 'AGENTS.md');
  assert.equal(md[0].text, '<!-- vinc role section: space 01a1e451, a rev 3, contract hash ha -->\n## a\n<!-- vinc role section end: space 01a1e451, a -->\n'
    + '\n<!-- vinc role section: space 01a1e451, b rev 3, contract hash hb -->\n## b\n<!-- vinc role section end: space 01a1e451, b -->\n');
  assert.deepEqual(seen.slice(0, 2), [['a', 'claude'], ['b', 'claude']]);
  globalThis.__export = async () => ({ executed: false });
  assert.equal(await mod.hostFiles('skill', ['a']), null);
});

test('the AGENTS.md download carries the markers role sync adopts, with the space id', async () => {
  const py = await readFile(new URL('../../api/cli_hosts.py', import.meta.url), 'utf8');
  const pat = (name) => new RegExp(eval([...py.matchAll(new RegExp(`${name} = re\\.compile\\(((?:r"[^"]*"\\s*)+)\\)`, 'g'))][0][1]
    .split(/\s+(?=r")/).map((x) => JSON.stringify(x.trim().slice(2, -1))).join('+')));
  const begin = pat('SECTION_BEGIN'), end = pat('SECTION_END');
  globalThis.__export = async (id) => ({ executed: true, id: `concept:${id}`, rev: 7, hash: 'abc', filename: 'x', content: `## ${id}\r\nbody\n\n` });
  const [f] = await mod.hostFiles('agents-md', ['agent-maker'], true);
  const lines = f.text.split('\n');
  assert.deepEqual(lines[0].match(begin).slice(1, 3), ['01a1e451', 'agent-maker']);
  assert.deepEqual(lines[3].match(end).slice(1, 3), ['01a1e451', 'agent-maker']);
  assert.equal(lines[1], '## agent-maker');
});
