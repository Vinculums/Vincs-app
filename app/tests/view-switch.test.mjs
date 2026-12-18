import assert from 'node:assert/strict';
import { test } from 'node:test';
import { readFileSync } from 'node:fs';
import { loadTs, tsUrl, COPY_STUB, COMPONENTS_STUB } from './ts-load.mjs';

const navUrl = await tsUrl('nav-state.ts', { './view-url': await tsUrl('view-url.ts') });
const sw = await loadTs('view-switch.ts', {
  './copy': COPY_STUB, './components': COMPONENTS_STUB, './icons': 'export const icon = () => "";', './nav-state': navUrl,
});
const lnbState = await loadTs('lnb-state.ts', { './topic-tint-table': 'export const topicTint = () => "";', './nav-state': navUrl });

test('R7 the agents page shows the remembered mode as an outline', () => {
  assert.deepEqual(sw.switchLook('#home/agents', 'graph'), { docs: 'off', graph: 'remembered' });
  assert.deepEqual(sw.switchLook('#home/agents/new', 'docs'), { docs: 'remembered', graph: 'off' });
  assert.deepEqual(sw.switchLook('#home', 'graph'), { docs: 'on', graph: 'off' });
  assert.deepEqual(sw.switchLook('#view', 'docs'), { docs: 'off', graph: 'on' });
});

test('R7 a segment returns to the last place in that mode', () => {
  const last = { kind: 'node', id: 'concept:a' };
  assert.equal(sw.switchTarget('docs', '#home/agents', last, () => 'x'), '#home/node/concept%3Aa');
  assert.ok(sw.switchTarget('graph', '#home/agents', last, () => 'x').startsWith('#view'));
  assert.equal(sw.switchTarget('graph', '#home', last, (m) => `cur:${m}`), 'cur:graph');
  assert.equal(sw.switchTarget('docs', '#home/doc/x', last, () => 'x'), null);
  assert.equal(sw.switchTarget('graph', '#home/agents', { kind: 'doc', doc: 'note-1', topic: 'vinc' }, () => 'x'),
    '#view/vinc/trace/concept%3Adoc.note-1');
});

test('R7 keys 1 and 2 pick a mode and key 3 does nothing', () => {
  assert.equal(sw.keyMode('1'), 'docs');
  assert.equal(sw.keyMode('2'), 'graph');
  assert.equal(sw.keyMode('3'), null);
  const sc = readFileSync(new URL('../src/shortcuts.ts', import.meta.url), 'utf8');
  assert.match(sc, /SURFACE_ORDER = \["home", "view"\]/);
});

test('R10 boot removes the old sidebar kind and keeps the open state', () => {
  const store = new Map([['vinc.shell.lnb.kind', 'agent'], ['vinc.shell.lnb', 'closed']]);
  lnbState.dropOldKind({ removeItem: (k) => store.delete(k) });
  assert.equal(store.has('vinc.shell.lnb.kind'), false);
  assert.equal(store.get('vinc.shell.lnb'), 'closed');
  const lnb = readFileSync(new URL('../src/lnb.ts', import.meta.url), 'utf8');
  assert.match(lnb, /dropOldKind\(localStorage\)/);
});
