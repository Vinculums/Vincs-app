import assert from 'node:assert/strict';
import { test } from 'node:test';
import { readFile } from 'node:fs/promises';
import { loadTs, COPY_STUB, COMPONENTS_STUB } from './ts-load.mjs';

const mod = await loadTs('role-export.ts', {
  './api': 'export const api = {}; export const cfg = {}; export const WEB = true; export const logError = () => {};',
  './copy': COPY_STUB,
  './components': COMPONENTS_STUB + '\nexport const openSheet = () => null, sheetProgress = () => "";',
  './tabs': `export function stepTab(keys, current, key) { const i = keys.indexOf(current); if (i < 0) return null;
    if (key === "ArrowRight") return keys[(i + 1) % keys.length]; if (key === "ArrowLeft") return keys[(i - 1 + keys.length) % keys.length];
    if (key === "Home") return keys[0]; if (key === "End") return keys[keys.length - 1]; return null; }`,
  './role-sync': 'export const applyRoles = async () => null, failLines = () => "", listHosts = async () => null, syncState = () => ({});',
  './agent-test': 'export const cannotEnforce = () => [];',
  './agent-editor': 'export const hostLine = () => ({});',
});
const { exportFile, hostOptions, fileOf, stepRadio } = mod;

const adapter = (id, label, delivery) => ({ id, label, delivery, fields: {} });
const HOSTS = { executed: true, hosts: [
  adapter('vincpack', 'Vinc pack', { kind: 'bundle', format: 'vincpack' }),
  adapter('claude-code', 'Claude Code', { kind: 'file', format: 'claude', file: '{name}.md', scope_hint: '.claude/agents' }),
  adapter('agents-md', 'Tools that read AGENTS.md', { kind: 'section', format: 'agents-md', file: 'AGENTS.md' }),
  adapter('mcp', 'MCP connection settings', { kind: 'read', format: 'mcp' }),
  adapter('cursor', 'Grok Build (Cursor)', { kind: 'file', format: 'cursor', file: '{name}.md', scope_hint: '.cursor/agents, .grok/agents' }),
] };

test('the sheet lists the hosts the adapters send, hosts first and the other outputs after', () => {
  const opts = hostOptions(HOSTS);
  assert.deepEqual(opts.map((o) => o.id), ['claude-code', 'cursor', 'agents-md', 'vincpack', 'mcp']);
  assert.deepEqual(opts.map((o) => o.other), [false, false, false, true, true]);
  assert.equal(fileOf(opts[0], 'agent-maker'), 'agent-maker.md');
  assert.equal(opts[0].scope, '.claude/agents');
  assert.deepEqual(hostOptions({ executed: false }), []);
  assert.deepEqual(hostOptions(null), []);
});

test('arrow keys move through the radio list and wrap', () => {
  const keys = ['a', 'b', 'c'];
  assert.equal(stepRadio(keys, 'a', 'ArrowDown'), 'b');
  assert.equal(stepRadio(keys, 'a', 'ArrowUp'), 'c');
  assert.equal(stepRadio(keys, 'b', 'ArrowRight'), 'c');
  assert.equal(stepRadio(keys, 'b', 'End'), 'c');
  assert.equal(stepRadio(keys, 'b', 'Enter'), null);
});

test('a text export is shown and copied as text, a pack is bytes only', () => {
  const text = exportFile({ executed: true, filename: 'agent-maker/SKILL.md', encoding: 'utf8',
                            mime: 'text/markdown; charset=utf-8', content: '# Maker\n' });
  assert.equal(text.filename, 'SKILL.md');
  assert.equal(text.text, '# Maker\n');
  assert.deepEqual([...text.bytes], [...new TextEncoder().encode('# Maker\n')]);
  const pack = exportFile({ executed: true, filename: 'agent-maker.vincpack', encoding: 'base64',
                            mime: 'application/octet-stream', content: Buffer.from([80, 75, 3, 4]).toString('base64') });
  assert.equal(pack.text, null);
  assert.deepEqual([...pack.bytes], [80, 75, 3, 4]);
});

test('a refused or found:false export is no file', () => {
  assert.equal(exportFile({ executed: false, error: 'invalid_export_format' }), null);
  assert.equal(exportFile({ executed: true, found: false }), null);
  assert.equal(exportFile(null), null);
});
