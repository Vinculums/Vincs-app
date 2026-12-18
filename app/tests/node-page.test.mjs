import assert from 'node:assert/strict';
import { test } from 'node:test';
import { installDom, settle, El } from './mini-dom.mjs';
import { loadTs, tsUrl, COPY_STUB, COMPONENTS_STUB } from './ts-load.mjs';

const { body } = installDom({ hash: '#home/node/concept%3Aa' });

const API = `export const api = { nodeContext: (...a) => globalThis.__ctx(...a) };
  export const cfg = { owner: 'u', team: '' };
  export const canWriteHere = async () => true;`;
const page = await loadTs('surfaces/node-page.ts', {
  '../api': API, '../copy': COPY_STUB, '../components': COMPONENTS_STUB,
  '../nav-state': await tsUrl('nav-state.ts', { './view-url': await tsUrl('view-url.ts') }),
  '../doc-node-card': await tsUrl('doc-node-card.ts', {
    './api': API, './copy': COPY_STUB, './components': COMPONENTS_STUB,
    './doc-graph': `export const docMirrorId = (id) => 'concept:doc.' + id;`,
    './node-basics': `export const drawBasics = async (box, id) => { box.innerHTML = '<section class="node-basics">basics of ' + id + '</section>'; };`,
  }),
});

const mount = async () => {
  const el = new El('div');
  body.innerHTML = '';
  body.append(el);
  await page.renderNodePage(el, 'concept:a', () => true);
  await settle();
  return el;
};

test('R1 a node page shows the node title, kind, breadcrumbs to its topic, the card and a way to the graph', async () => {
  globalThis.__ctx = async () => ({ executed: true, found: true, title: 'Alpha', node_kind: 'concept', domain: 'vinc/design',
    one_liner: 'first' });
  const el = await mount();
  assert.equal(el.querySelector('.home-node-title').textContent, 'Alpha');
  assert.equal(el.querySelector('.home-node-kind').textContent, 'COPY.author.kinds.concept');
  assert.deepEqual(el.querySelectorAll('.home-crumbs .home-crumb').map((a) => a.getAttribute('href')),
    ['#home', '#home/topic/vinc', '#home/topic/vinc%2Fdesign']);
  const card = el.querySelector('.home-node-card');
  assert.equal(card.dataset.node, 'concept:a');
  assert.equal(card.querySelector('.ha-node-line').textContent, 'first');
  assert.match(card.querySelector('.node-basics').textContent, /basics of concept:a/);
  el.querySelector('[data-act="graph"]').click();
  assert.match(location.hash, /^#view\//);
  assert.match(decodeURIComponent(location.hash), /concept:a/);
});

test('R1 an unknown id shows an error line and a link to #home', async () => {
  for (const ctx of [{ executed: true, found: false }, { executed: false }, null]) {
    globalThis.__ctx = async () => { if (!ctx) throw new Error('down'); return ctx; };
    const el = await mount();
    assert.match(el.querySelector('.home-node-fail').textContent, /nodeMissing/);
    assert.equal(el.querySelector('.home-node-fail').getAttribute('role'), 'alert');
    assert.equal(el.querySelector('a.home-back').getAttribute('href'), '#home');
    assert.equal(el.querySelector('.home-node-card'), null);
  }
});

test('R1 a stale render does not paint over a newer page', async () => {
  globalThis.__ctx = async () => ({ executed: true, found: true, title: 'Late' });
  const el = new El('div');
  el.innerHTML = '<p id="newer"></p>';
  await page.renderNodePage(el, 'concept:a', () => false);
  assert.equal(el.querySelector('.home-node-title'), null);
});
