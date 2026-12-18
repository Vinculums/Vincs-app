import assert from 'node:assert/strict';
import { test } from 'node:test';
import { installDom } from './mini-dom.mjs';
import { tsUrl, COMPONENTS_STUB } from './ts-load.mjs';

const { body } = installDom({ hash: '#home' });

const outside = [];
const deps = async () => ({
  './components': COMPONENTS_STUB + `\nexport const wireOutsideDismiss = (panel, close) => { globalThis.__outside.push(close); return () => {}; };`,
  './keys': await tsUrl('keys.ts'),
  './topic-picker': `export const placePopover = (el, anchor, min) => { el.style.top = '1px'; el.dataset.min = String(min); };`,
});
globalThis.__outside = outside;
const cm = await import(await tsUrl('choice-menu.ts', await deps()));

const CHOICES = [{ value: 'recent', label: 'Recent' }, { value: 'name', label: 'Name' }, { value: 'topic', label: 'Topic' }];

function mount(current = 'name') {
  body.innerHTML = '';
  outside.length = 0;
  const anchor = body.append(new (body.constructor)('button'));
  anchor.setAttribute('aria-expanded', 'false');
  const chosen = [];
  const opts = { label: 'Sort', choices: CHOICES, current, choose: (v) => chosen.push(v) };
  cm.toggleChoiceMenu(anchor, opts);
  const menu = () => body.querySelector('.choice-menu');
  const rows = () => menu().querySelectorAll('[role="menuitemradio"]');
  const key = (k) => menu().fire('keydown', { key: k, preventDefault() {}, stopPropagation() {} });
  const stop = () => rows().find((r) => r.getAttribute('tabindex') === '0')?.dataset.value;
  return { anchor, opts, chosen, menu, rows, key, stop };
}

test('opening draws an app menu of radio rows with a check on the current one', () => {
  const m = mount('name');
  const el = m.menu();
  assert.ok(el, 'the menu is in the page');
  assert.equal(el.getAttribute('role'), 'menu');
  assert.equal(el.getAttribute('aria-label'), 'Sort');
  assert.ok(el.matches('.ctx-menu'), 'it wears the shared menu panel');
  assert.equal(m.anchor.getAttribute('aria-expanded'), 'true');
  assert.deepEqual(m.rows().map((r) => [r.dataset.value, r.getAttribute('aria-checked'), r.querySelector('.tb-mtick').textContent]),
    [['recent', 'false', ''], ['name', 'true', '✓'], ['topic', 'false', '']]);
  assert.ok(m.rows().every((r) => r.matches('.tb-mrow')));
  assert.equal(m.stop(), 'name', 'focus starts on the current row');
  assert.equal(el.dataset.min, '11');
  cm.closeChoiceMenu();
});

test('choosing a row closes the menu and reports the value', () => {
  const m = mount('recent');
  m.rows()[2].querySelector('.choice-name').click();
  assert.deepEqual(m.chosen, ['topic']);
  assert.equal(m.menu(), null);
  assert.equal(m.anchor.getAttribute('aria-expanded'), 'false');
});

test('Escape closes without choosing', () => {
  const m = mount();
  m.key('Escape');
  assert.equal(m.menu(), null);
  assert.deepEqual(m.chosen, []);
  assert.equal(m.anchor.getAttribute('aria-expanded'), 'false');
});

test('an outside click and a second press on the button close the menu', () => {
  let m = mount();
  assert.equal(outside.length, 1);
  outside[0]();
  assert.equal(m.menu(), null);
  m = mount();
  cm.toggleChoiceMenu(m.anchor, m.opts);
  assert.equal(m.menu(), null);
  assert.deepEqual(m.chosen, []);
});

test('arrow keys move between rows and wrap, Home and End jump, Tab closes', () => {
  const m = mount('name');
  m.key('ArrowDown');
  assert.equal(m.stop(), 'topic');
  m.key('ArrowDown');
  assert.equal(m.stop(), 'recent', 'down from the last row wraps to the first');
  m.key('ArrowUp');
  assert.equal(m.stop(), 'topic', 'up from the first row wraps to the last');
  m.key('Home');
  assert.equal(m.stop(), 'recent');
  m.key('End');
  assert.equal(m.stop(), 'topic');
  assert.equal(m.rows().filter((r) => r.getAttribute('tabindex') === '0').length, 1);
  m.key('Tab');
  assert.equal(m.menu(), null);
  assert.deepEqual(m.chosen, []);
});

test('an unknown current value marks no row and starts on the first', () => {
  const m = mount('bogus');
  assert.ok(m.rows().every((r) => r.getAttribute('aria-checked') === 'false'));
  assert.equal(m.stop(), 'recent');
  cm.closeChoiceMenu();
});
