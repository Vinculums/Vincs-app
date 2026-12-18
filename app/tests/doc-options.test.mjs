import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { test } from 'node:test';
import { installDom, El } from './mini-dom.mjs';
import { tsUrl, loadTs, COPY_STUB, COMPONENTS_STUB } from './ts-load.mjs';
import { NAV_URL, RESULTS_URL, searchViewUrl, OPEN_STUB } from './search-stubs.mjs';

const DOC_OPTIONS_URL = await tsUrl('doc-options.ts', {});
const t = await import(DOC_OPTIONS_URL);

const fakeRoot = () => {
  const a = new Map();
  return { a, setAttribute: (k, v) => a.set(k, v), removeAttribute: (k) => a.delete(k) };
};

test('nothing stored reads as the defaults', () => {
  assert.deepEqual(t.readDocPrefs(null), t.DOC_DEFAULTS);
  assert.deepEqual(t.readDocPrefs('not json'), t.DOC_DEFAULTS);
});

test('an unknown value falls back for that field only', () => {
  const p = t.readDocPrefs(JSON.stringify({ text: 'huge', width: 'wide', lines: 'relaxed' }));
  assert.deepEqual(p, { text: 'medium', width: 'wide', lines: 'relaxed' });
});

test('defaults clear the attributes and choices set them', () => {
  const r = fakeRoot();
  t.applyDocPrefs({ text: 'large', width: 'standard', lines: 'compact' }, r);
  assert.deepEqual([...r.a], [['data-doc-text', 'large'], ['data-doc-lines', 'compact']]);
  t.applyDocPrefs(t.DOC_DEFAULTS, r);
  assert.equal(r.a.size, 0);
});

const { body } = installDom();
document.getElementById = (id) => body.querySelector(`#${id}`);
document.documentElement.setAttribute = function (k, v) { (this.attrs ||= new Map()).set(k, String(v)); };
document.documentElement.removeAttribute = function (k) { this.attrs?.delete(k); };
document.documentElement.getAttribute = function (k) { return this.attrs?.get(k) ?? null; };
document.documentElement.style = { setProperty() {} };
const observers = [];
globalThis.ResizeObserver = class { constructor(cb) { observers.push(cb); } observe() {} disconnect() {} };

const indexHtml = await readFile(new URL('../index.html', import.meta.url), 'utf8');
body.innerHTML = indexHtml.slice(indexHtml.indexOf('<body'), indexHtml.indexOf('</body>'));
const shell = body.querySelector('#shell');
shell.style.setProperty = (k, v) => { shell.style[k] = v; };
const header = body.querySelector('#topbar');
const treeOrder = (id) => [...body.walk()].findIndex((e) => e.id === id);

const keyHandlers = [];
const addDocListener = document.addEventListener?.bind(document);
document.addEventListener = (type, fn, opts) => { if (type === 'keydown') keyHandlers.push(fn); addDocListener?.(type, fn, opts); };
const VIEW_HOOKS_URL = await tsUrl('view-hooks.ts', {});
const hooks = await import(VIEW_HOOKS_URL);
const gnb = await loadTs('gnb-search.ts', {
  './api': 'export const api = {}; export const cfg = { owner: "u", team: "" };',
  './copy': COPY_STUB,
  './doc-title': 'export const docTitle = (t) => t || "";',
  './icons': 'export const icon = () => "";',
  './components': COMPONENTS_STUB + '\nexport const armsNotice = () => "";',
  './keys': 'export const pushLayer = () => () => {}; export const shortcutsRest = () => false;',
  './view-prefs': 'export const dayOf = (ts) => ts.slice(0, 10);',
  './search-error': 'export const renderSearchError = () => "";',
  './vinc-loaders.js': 'export const loaderInline = (s) => String(s);',
  './doc-options': DOC_OPTIONS_URL,
  './nav-state': NAV_URL, './search-results': RESULTS_URL, './search-view': await searchViewUrl(), './search-open': OPEN_STUB,
  './gnb-fit': 'export const mountGnbFit = () => {};',
  './ask': 'export const initAsk = () => {}; export const askClose = () => {};', './doc-editor': 'export {};', './surfaces/records': 'export {};',
});

test('the graph tools stand in the canvas slot, and the last set leaves when the next arrives', () => {
  const slot = new El('div');
  slot.id = 'view-tools';
  body.querySelector('#surface').append(slot);
  const a = new El('span');
  const b = new El('span');
  hooks.setGraphTools(a);
  assert.equal(a.parent, slot);
  assert.ok(!header.contains(a));
  hooks.setGraphTools(b);
  assert.equal(a.parent, null, 'the older tools are taken out');
  assert.equal(b.parent, slot);
  hooks.setGraphTools(null);
  assert.equal(slot.childElementCount, 0);
  slot.remove();
});

localStorage.setItem('vinc.doc.prefs', JSON.stringify({ text: 'large' }));
let mounted = false;
const mountHeader = () => { if (!mounted) { mounted = true; gnb.mountGnbSearch(); } };

test('mounting the GNB applies the stored reading choices', () => {
  mountHeader();
  assert.equal(document.documentElement.getAttribute('data-doc-text'), 'large');
  assert.equal(document.documentElement.getAttribute('data-doc-width'), null, 'a default choice leaves no attribute');
});

test('Ctrl K and Cmd K focus the search and leave a closed sidebar closed', () => {
  mountHeader();
  shell.dataset.lnb = 'closed';
  const toggle = body.querySelector('#tb-shell-toggle');
  let toggled = 0;
  toggle.click = () => { toggled += 1; };
  const q = body.querySelector('#tb-q');
  let focused = 0;
  q.focus = () => { focused += 1; };
  q.select = () => {};
  for (const mod of [{ ctrlKey: true }, { metaKey: true }]) {
    const e = { key: 'k', ...mod, target: body, preventDefault() {} };
    for (const h of keyHandlers) h(e);
  }
  assert.equal(focused, 2);
  assert.equal(toggled, 0);
  assert.equal(shell.dataset.lnb, 'closed');
});
