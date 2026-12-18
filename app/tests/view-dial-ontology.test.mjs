import test from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { tsUrl, srcText } from './ts-load.mjs';

const brief = JSON.parse(await readFile(new URL('./helpers/dial-acme-brief.json', import.meta.url), 'utf8'));
const O = await import(await tsUrl('surfaces/view-dial-ontology.ts'));
const ACME = brief.entity, NOW = brief.as_of['2026-12-10'], THEN = brief.as_of['2026-12-01'];

test('the server verdict maps to one state per decision: in force, overridden or in conflict', () => {
  const f = O.forceMap(NOW, ACME);
  assert.deepEqual(f.get('decision:customer-terms'), { st: 'force', own: false });
  assert.deepEqual(f.get('decision:party-terms'), { st: 'over', own: false });
  assert.deepEqual(f.get('decision:acme-dollars'), { st: 'conflict', own: true });
  assert.deepEqual(f.get('decision:acme-pounds'), { st: 'conflict', own: true });
});

test('the app does not recompute rule keys or validity', async () => {
  const src = await srcText('surfaces/view-dial-ontology.ts');
  assert.doesNotMatch(src, /toLowerCase|localeCompare|valid_from|instance_of|\.rule\b/);
});

test('a different as-of day is a different brief, and the verdict follows it', () => {
  assert.notEqual(O.briefKey(ACME, '2026-12-10'), O.briefKey(ACME, '2026-12-01'));
  assert.deepEqual([...O.forceMap(THEN, ACME)].find(([id]) => id === 'decision:acme-pounds')[1], { st: 'force', own: true });
});

test('no brief, no verdict', () => {
  assert.equal(O.forceOf(null), null);
  assert.equal(O.forceMap(null, ACME).size, 0);
});
