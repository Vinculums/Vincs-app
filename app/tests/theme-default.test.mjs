import assert from 'node:assert/strict';
import { test } from 'node:test';
import { readFile } from 'node:fs/promises';
import ts from 'typescript';

const read = (p) => readFile(new URL(`../${p}`, import.meta.url), 'utf8');
const src = (await read('src/theme-apply.ts')).replace(/^import .*$/gm, '');
const out = ts.transpileModule(src, {
  compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 },
}).outputText;
const T = await import(`data:text/javascript;base64,${Buffer.from(out).toString('base64')}`);

function store(init = {}) {
  const data = { ...init };
  const writes = [];
  return { data, writes, getItem: (k) => data[k] ?? null, setItem: (k, v) => { writes.push(k); data[k] = String(v); } };
}

test('with nothing stored the app is light on desktop and web', () => {
  for (const web of [false, true]) {
    const s = store();
    assert.equal(T.readTheme(s, web), 'light');
    assert.equal(T.resolveTheme(T.readTheme(s, web), true), 'light');
    assert.deepEqual(s.writes, []);
  }
});

test('an explicit dark or light choice is stored and honoured', () => {
  for (const c of ['dark', 'light']) {
    const desk = store();
    T.writeTheme(desk, false, c);
    assert.deepEqual(desk.data, { 'vinc.theme': c });
    assert.equal(T.resolveTheme(T.readTheme(desk, false), c === 'light'), c);
    const web = store();
    T.writeTheme(web, true, c);
    assert.deepEqual(web.data, { 'vinc.theme': c, 'vinc.site.theme.v3': c });
  }
});

test('auto follows the OS', () => {
  const s = store({ 'vinc.theme': 'auto' });
  assert.equal(T.resolveTheme(T.readTheme(s, false), true), 'dark');
  assert.equal(T.resolveTheme(T.readTheme(s, false), false), 'light');
});

test('the web skin follows the site key when the app key is unset; v2 is ignored', () => {
  assert.equal(T.readTheme(store({ 'vinc.site.theme.v3': 'dark' }), true), 'dark');
  assert.equal(T.readTheme(store({ 'vinc.site.theme.v3': 'dark' }), false), 'light');
  assert.equal(T.readTheme(store({ 'vinc.site.theme.v2': 'dark' }), true), 'light');
  assert.equal(T.readTheme(store({ 'vinc.theme': 'light', 'vinc.site.theme.v3': 'dark' }), true), 'light');
});
