import assert from 'node:assert/strict';
import { test } from 'node:test';
import { loadTs, COMPONENTS_STUB } from './ts-load.mjs';

const t = await loadTs('tabs.ts', { './components': COMPONENTS_STUB });
const KEYS = ['agents', 'procedures', 'policies'];

test('arrow keys move one tab and wrap at both ends', () => {
  assert.equal(t.stepTab(KEYS, 'agents', 'ArrowRight'), 'procedures');
  assert.equal(t.stepTab(KEYS, 'policies', 'ArrowRight'), 'agents');
  assert.equal(t.stepTab(KEYS, 'agents', 'ArrowLeft'), 'policies');
  assert.equal(t.stepTab(KEYS, 'procedures', 'Home'), 'agents');
  assert.equal(t.stepTab(KEYS, 'procedures', 'End'), 'policies');
});

test('other keys leave the tab alone', () => {
  assert.equal(t.stepTab(KEYS, 'agents', 'Enter'), null);
  assert.equal(t.stepTab(KEYS, 'agents', 'ArrowDown'), null);
  assert.equal(t.stepTab(KEYS, 'gone', 'ArrowRight'), null);
});

test('a stored tab that is not one of the keys falls back', () => {
  assert.equal(t.readTab('procedures', KEYS, 'agents'), 'procedures');
  assert.equal(t.readTab('legend', KEYS, 'agents'), 'agents');
  assert.equal(t.readTab(null, KEYS, 'agents'), 'agents');
});

test('the stored tab survives a new page load', () => {
  const store = new Map();
  globalThis.localStorage = { getItem: (k) => store.get(k) ?? null, setItem: (k, v) => store.set(k, String(v)) };
  try {
    assert.equal(t.storedTab('vinc.agents.tab', KEYS, 'agents'), 'agents');
    t.storeTab('vinc.agents.tab', 'policies');
    assert.equal(t.storedTab('vinc.agents.tab', KEYS, 'agents'), 'policies');
  } finally { delete globalThis.localStorage; }
});

test('one tab is selected and focusable, and each tab names its panel', () => {
  const html = t.tabsHtml('am', 'Kinds', [
    { key: 'agents', label: 'Agents', count: 2 }, { key: 'procedures', label: 'Procedures', count: 5 },
    { key: 'policies', label: 'Policies & rules' }], 'procedures');
  assert.match(html, /role="tablist" aria-label="Kinds"/);
  const tabs = [...html.matchAll(/<button[^>]*role="tab"[^>]*>/g)].map((m) => m[0]);
  assert.equal(tabs.length, 3);
  const sel = tabs.filter((b) => b.includes('aria-selected="true"'));
  assert.equal(sel.length, 1);
  assert.match(sel[0], /data-tab="procedures"/);
  assert.match(sel[0], /tabindex="0"/);
  assert.equal(tabs.filter((b) => b.includes('tabindex="-1"')).length, 2);
  for (const k of KEYS) {
    assert.match(html, new RegExp(`id="am-tab-${k}"\\s+aria-controls="am-panel-${k}"`));
    const attrs = t.tabPanelAttrs('am', k, 'procedures');
    assert.match(attrs, new RegExp(`id="am-panel-${k}" aria-labelledby="am-tab-${k}"`));
    assert.equal(attrs.includes('hidden'), k !== 'procedures');
  }
  assert.match(html, /<span class="lg-tab-count">5<\/span>/);
  assert.match(html, /Policies &amp; rules/);
});
