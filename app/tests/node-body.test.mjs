import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { loadTs } from './ts-load.mjs';

const { BODY_KEYS, REFERENCE_KEY_TAILS, pickBody } = await loadTs('node-body.ts');
const CASES = JSON.parse(await readFile(new URL('../../tests/fixtures/node_body_cases.json', import.meta.url), 'utf8'));

test('named keys match the shared fixture', () => {
  assert.deepEqual([...BODY_KEYS], CASES.named_keys);
  assert.deepEqual([...REFERENCE_KEY_TAILS], CASES.reference_key_tails);
});

for (const c of CASES.cases) {
  test(`shared case: ${c.name}`, () => {
    const got = pickBody(c.props, c.title);
    assert.deepEqual([got.text, got.src, got.key], [c.text, c.src, c.key]);
  });
}
