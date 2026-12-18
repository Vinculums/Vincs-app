import assert from 'node:assert/strict';
import { test } from 'node:test';
import { readFile } from 'node:fs/promises';
import ts from 'typescript';
const js = ts.transpileModule(await readFile(new URL('../src/job-templates-model.ts', import.meta.url), 'utf8'),
  { compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 } }).outputText;
const M = await import(`data:text/javascript;base64,${Buffer.from(js).toString('base64')}`);
const row = (id, draft = false) => ({ id, label: { en: id.toUpperCase(), ko: id + ' 한국어' }, line: { en: 'line ' + id, ko: '설명 ' + id }, draft });

test('draft templates are never listed and General is the default', () => {
  const list = M.readTemplates({ default: 'general', templates: [row('general'), row('research'), row('secret', true)] });
  assert.equal(list.ok, true);
  assert.deepEqual(list.rows.map(r => r.id), ['general', 'research']);
  assert.equal(list.fallback, 'general');
  assert.equal(M.chosenFor(list, null), 'general');
  assert.equal(M.chosenFor(list, 'secret'), 'general');
  assert.equal(M.chosenFor(list, 'research'), 'research');
});

test('a failed or empty list falls back to General', () => {
  for (const raw of [null, undefined, {}, { templates: 'x' }, { templates: [] }, { templates: [row('a', true)] }]) {
    const list = M.readTemplates(raw);
    assert.equal(list.ok, false);
    assert.deepEqual(list.rows, []);
    assert.equal(M.chosenFor(list, 'research'), 'general');
  }
});

test('a default that is a draft or missing is not chosen', () => {
  assert.equal(M.readTemplates({ default: 'secret', templates: [row('research'), row('general'), row('secret', true)] }).fallback, 'general');
  assert.equal(M.readTemplates({ templates: [row('research')] }).fallback, 'research');
});

test('labels and lines read in EN and KO with an English fallback', () => {
  const t = row('planning');
  assert.equal(M.pick(t.label, 'ko'), 'planning 한국어');
  assert.equal(M.pick(t.line, 'en'), 'line planning');
  assert.equal(M.pick({ en: 'Only English' }, 'ko'), 'Only English');
});

test('the hub answer reads as applied, already there or failed', () => {
  assert.deepEqual(M.readApply({ executed: true, created: ['a', 'b'], skipped: ['c'], graph_md: 'created' }), { state: 'applied', created: 3, skipped: 1 });
  assert.deepEqual(M.readApply({ executed: true, created: [], skipped: ['a', 'b'], graph_md: 'kept' }), { state: 'present', skipped: 2 });
  assert.deepEqual(M.readApply({ executed: false, error: 'unknown_template' }), { state: 'failed' });
  assert.deepEqual(M.readApply(null), { state: 'failed' });
});

test('Add job template leaves General out and keeps the other rows', () => {
  const list = M.addable(M.readTemplates({ default: 'general', templates: [row('general'), row('research'), row('x', true)] }));
  assert.deepEqual(list.rows.map(r => r.id), ['research']);
});
