import assert from 'node:assert/strict';
import { test } from 'node:test';
import { installDom, settle } from './mini-dom.mjs';
import { loadTs, COPY_STUB, COMPONENTS_STUB } from './ts-load.mjs';
import { NAV_URL, RESULTS_URL, searchViewUrl, OPEN_STUB } from './search-stubs.mjs';

installDom({ hash: '#search/zzz' });
const answer = { res: { rows: [], node_hits: [] }, docs: { docs: [] } };
const calls = [];
globalThis.__search = {
  search: async (...a) => { calls.push(a); return answer.res; },
  docTitleMatches: async () => answer.docs,
  docList: async () => ({ docs: [] }),
};

const COMPONENTS = COMPONENTS_STUB
  + '\nexport const header = () => ""; export const armsNoticeBadge = () => "";'
  + ' export const searchTemporalText = () => "";';
const searchSurface = await loadTs('surfaces/search.ts', {
  '../api': 'export const api = globalThis.__search; export const cfg = { owner: "u" };',
  '../copy': COPY_STUB,
  '../components': COMPONENTS,
  './records': 'export const renderBrowse = async () => {};',
  '../search-error': 'export const renderSearchError = () => "";',
  '../vinc-loaders.js': 'export const loaderRows = (s) => String(s);',
  '../nav-state': NAV_URL,
  '../doc-title': 'export const docTitle = (t) => t || "";',
  '../search-results': RESULTS_URL,
  '../search-view': await searchViewUrl(COPY_STUB, COMPONENTS),
  '../search-open': OPEN_STUB,
});

async function searched(res, docs = { docs: [] }) {
  Object.assign(answer, { res, docs });
  const el = document.createElement('div');
  searchSurface.renderSearch(el);
  await settle(5);
  return el;
}

test('a search that returns no rows shows the empty state', async () => {
  const el = await searched({ rows: [], node_hits: [] });
  const html = el.querySelector('#search-body').innerHTML;
  assert.match(html, /class="empty"/);
  assert.ok(html.includes('COPY.search.empty(zzz)'), html);
  assert.doesNotMatch(html, /data-hit/);
});

test('the results page has the time range select and no input of its own', async () => {
  const el = await searched({ rows: [], node_hits: [] });
  assert.ok(el.querySelector('#search-scope'));
  assert.equal(el.querySelector('#q'), null);
  assert.equal(el.querySelector('input'), null);
  assert.equal(calls.at(-1)[0], 'zzz');
});

test('the results page shows every hit grouped, a chunk merged into its document row', async () => {
  const el = await searched({
    rows: [{ id: 'a#1', doc_id: 'a', title: 'First', domain: 'math', text: 'inside' }],
    node_hits: [{ id: 'concept:b', title: 'Second', matched_in: 'graph' },
      { id: 'concept:agent-maker', title: 'Maker' }],
  }, { docs: [{ doc_id: 'a', title: 'First' }] });
  const html = el.querySelector('#search-body').innerHTML;
  assert.ok(html.includes('COPY.search.matches(3)'), html);
  assert.equal((html.match(/data-hit=/g) || []).length, 3, html);
  assert.deepEqual([...html.matchAll(/data-group="(\w+)"/g)].map((m) => m[1]), ['docs', 'nodes', 'agents']);
  assert.ok(html.includes('COPY.search.bodyLine(inside)'), html);
  assert.doesNotMatch(html, /domain:/);
});
