import assert from 'node:assert/strict';
import { test } from 'node:test';
import { readFile } from 'node:fs/promises';

test('sidecar token stays out of localStorage and legacy stored token is cleared', async () => {
  const apiConfigSrc = await readFile(new URL('../src/api-config.ts', import.meta.url), 'utf8');
  assert.match(apiConfigSrc, /localStorage\.removeItem\(TOKEN_KEY\)/);
  assert.doesNotMatch(apiConfigSrc, /localStorage\.setItem\(TOKEN_KEY/);
  assert.doesNotMatch(apiConfigSrc, /localStorage\.getItem\(TOKEN_KEY/);

  const mainRs = await readFile(new URL('../src-tauri/src/main.rs', import.meta.url), 'utf8');
  assert.match(mainRs, /localStorage\.removeItem\('vinc\.sidecar\.token'\)/);
  assert.doesNotMatch(mainRs, /localStorage\.setItem\('vinc\.sidecar\.token'/);
});
