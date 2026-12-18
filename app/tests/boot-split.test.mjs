import assert from 'node:assert/strict';
import { test } from 'node:test';
import { readFileSync, existsSync, mkdtempSync, mkdirSync, writeFileSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join, normalize } from 'node:path';
import { fileURLToPath } from 'node:url';

const SRC = join(dirname(fileURLToPath(import.meta.url)), '..', 'src');
const STATIC = /^\s*(?:import|export)\s+(?!type\b)(?:[^'";]*?\sfrom\s+)?["'](\.[^"']+)["']/gm;

function resolve(root, from, spec) {
  const base = normalize(join(dirname(from), spec));
  for (const f of [base, `${base}.ts`, `${base}.js`, join(base, 'index.ts')]) {
    if (existsSync(join(root, f)) && !f.endsWith('/')) return f;
  }
  return null;
}

function bootGraph(entry, root = SRC) {
  const seen = new Set([entry]);
  const todo = [entry];
  while (todo.length) {
    const file = todo.pop();
    const text = readFileSync(join(root, file), 'utf8');
    for (const m of text.matchAll(STATIC)) {
      const next = resolve(root, file, m[1]);
      if (next && /\.(ts|js)$/.test(next) && !seen.has(next)) { seen.add(next); todo.push(next); }
    }
  }
  return seen;
}

const LATER = ['surfaces/view.ts', 'surfaces/view-dial.ts', 'surfaces/view-reader.ts', 'surfaces/search.ts',
  'surfaces/records.ts', 'surfaces/settings.ts', 'storage-mode.ts', 'sheets.ts', 'topic-conversion.ts',
  'codemirror-editor.ts'];

test('the boot path of the app reaches the documents home but not the graph, search or settings', () => {
  const boot = bootGraph('main.ts');
  assert.ok(boot.has('surfaces/home.ts'));
  assert.ok(boot.has('copy.ts'));
  const early = LATER.filter((f) => boot.has(f));
  assert.deepEqual(early, [], `statically imported from main.ts: ${early.join(', ')}`);
});

test('the boot graph walker follows imports and re-exports and skips type-only and dynamic imports', () => {
  const root = mkdtempSync(join(tmpdir(), 'boot-split-'));
  try {
    mkdirSync(join(root, 'surfaces'));
    const put = (f, t) => writeFileSync(join(root, f), t);
    put('main.ts', 'import "./side";\nimport { a } from "./a";\nimport type { T } from "./typed";\nexport { b } from "./surfaces/b";\nconst later = () => import("./lazy");\n');
    for (const f of ['side.ts', 'a.ts', 'typed.ts', 'surfaces/b.ts', 'lazy.ts']) put(f, '');
    assert.deepEqual([...bootGraph('main.ts', root)].sort(), ['a.ts', 'main.ts', 'side.ts', 'surfaces/b.ts']);
  } finally { rmSync(root, { recursive: true, force: true }); }
});
