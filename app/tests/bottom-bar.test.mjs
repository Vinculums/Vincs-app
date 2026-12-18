import assert from 'node:assert/strict';
import { test } from 'node:test';
import { readFileSync } from 'node:fs';
import { loadTs, tsUrl, COPY_STUB, COMPONENTS_STUB } from './ts-load.mjs';

const keysUrl = await tsUrl('keys.ts');
const keys = await import(keysUrl);
const bar = await loadTs('bottom-bar.ts', {
  './copy': COPY_STUB, './components': COMPONENTS_STUB, './icons': 'export const icon = () => "";', './keys': keysUrl,
});
const navUrl = await tsUrl('nav-state.ts', { './view-url': await tsUrl('view-url.ts') });
const sw = await loadTs('view-switch.ts', {
  './copy': COPY_STUB, './components': COMPONENTS_STUB, './icons': 'export const icon = () => "";', './nav-state': navUrl,
});
const src = (f) => readFileSync(new URL(`../src/${f}`, import.meta.url), 'utf8');

test('R5 Esc closes the drawer and returns focus to the navigation button', () => {
  let open = true, focused = '';
  const drop = bar.drawerLayer({ open: () => open, close: () => { open = false; }, focus: (id) => { focused = id; } });
  assert.equal(keys.escapeTop(), true);
  assert.equal(open, false);
  assert.equal(focused, 'bb-nav');
  assert.equal(keys.escapeTop(), false);
  drop();
});

test('R3 the agents button goes to the agents page and leaves the drawer alone', () => {
  assert.equal(bar.agentsHash('#home'), '#home/agents');
  assert.equal(bar.agentsHash('#home/agents'), null);
  assert.doesNotMatch(src('bottom-bar.ts'), /setOpen|toggleDrawer\(\)[^;]*agents/);
});

test('R7 the drawer and the bar switches share one state', () => {
  const seg = (mode) => ({ dataset: { mode }, a: {}, setAttribute(k, v) { this.a[k] = v; }, removeAttribute(k) { delete this.a[k]; } });
  const drawer = [seg('docs'), seg('graph')], barSegs = [seg('docs'), seg('graph')];
  sw.paintSegs([...drawer, ...barSegs], sw.switchLook('#home/agents', 'graph'));
  for (const s of [drawer, barSegs]) {
    assert.equal(s[0].a['aria-pressed'], 'false');
    assert.equal(s[1].a['aria-pressed'], 'false');
    assert.equal(s[1].a['data-remembered'], '');
    assert.equal('data-remembered' in s[0].a, false);
  }
  sw.paintSegs([...drawer, ...barSegs], sw.switchLook('#home', 'graph'));
  assert.deepEqual(drawer.map((s) => s.a), barSegs.map((s) => s.a));
  assert.equal(drawer[0].a['aria-pressed'], 'true');
  assert.deepEqual(sw.SWITCH_GROUPS, ['tb-switch', 'bb-switch']);
});
