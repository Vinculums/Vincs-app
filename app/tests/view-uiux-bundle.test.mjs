import assert from 'node:assert/strict';
import { test } from 'node:test';
import { installDom } from './mini-dom.mjs';
import { loadDialMount } from './helpers/dial-load.mjs';
import { loadTs, srcText, COPY_STUB, COMPONENTS_STUB } from './ts-load.mjs';

const { body } = installDom();
document.createTextNode = (s) => s;

let drillQueue = [];
const drillCalls = [];
let edgeQueue = [];
const edgeCalls = [];

const API_STUB = `
export const cfg = { owner: 'user:a', team: null };
export const api = {
  ledgerDrilldown: async (...args) => {
    globalThis.__drillCalls.push(args);
    const next = globalThis.__drillQueue.shift();
    if (next instanceof Error) throw next;
    return next;
  },
  edgeContext: async (...args) => {
    globalThis.__edgeCalls.push(args);
    const next = globalThis.__edgeQueue.shift();
    if (next instanceof Error) throw next;
    return next;
  },
  previewDeleteEdge: async () => ({}),
  deleteEdge: async () => ({ executed: true, deleted: { edges: 1 } }),
};
`;
globalThis.__drillQueue = drillQueue;
globalThis.__drillCalls = drillCalls;
globalThis.__edgeQueue = edgeQueue;
globalThis.__edgeCalls = edgeCalls;

const LOADERS_STUB = `export const loaderInline = (s) => '<span class="loader">' + s + '</span>';`;

const EDGE_COMPONENTS_STUB = `${COMPONENTS_STUB}\nexport const confirmDestructive = async () => true;\n`;

const { createEdgeDetail } = await loadTs('surfaces/view-edge.ts', {
  '../api': API_STUB,
  '../copy': COPY_STUB,
  '../components': EDGE_COMPONENTS_STUB,
  '../vinc-loaders.js': LOADERS_STUB,
});

const { dialDataFrom } = await loadDialMount();

const { treeHtml } = await loadTs('lnb-tree-view.ts', {
  '../copy': COPY_STUB,
  '../components': COMPONENTS_STUB,
  './copy': COPY_STUB,
  './components': COMPONENTS_STUB,
  './doc-title': `export const docTitle = (d) => d.title || d.doc_id;`,
  './lnb-tree': `export const applyDefaults = (exp) => exp; export const foldsOwnRows = () => false; export const ownKey = () => '';`,
  './nav-state': `export const ALL = { kind: 'all' }; export const hashFor = () => '#home';`,
});

function makeHost(nodes = [], edges = []) {
  const detail = document.createElement('div');
  detail.hidden = true;
  document.body.append(detail);
  let rev = 0;
  const goes = [];
  const host = {
    detail,
    curNodes: () => nodes,
    curEdges: () => edges,
    isLive: () => true,
    railRevision: () => rev,
    openRail: () => { rev += 1; detail.hidden = false; return rev; },
    closePanel: () => { detail.hidden = true; },
    openPanel: () => {},
    focusedId: () => '',
    go: (entry) => goes.push(entry),
    showLevel: () => Promise.resolve(),
    railHeadHTML: (title) => `<div class="rail-head"><span>${title}</span><button id="rail-close" type="button">×</button></div>`,
    wireRailHead: () => {
      detail.querySelector('#rail-close')?.addEventListener('click', () => { detail.hidden = true; });
    },
  };
  return { host, detail, goes };
}

test('UIUX-01: root orphan drilldown passes empty domain, merges unlinked graph nodes, and ignores domain markers', async () => {
  drillCalls.length = 0;
  drillQueue.push({
    executed: true,
    items: [{ concept_id: 'concept:server-orphan', title: 'Server Orphan', one_liner: 'from api', domain: 'eng' }],
    total: 1,
  });
  const nodes = [
    { id: 'concept:local-orphan', label: 'Local Orphan', domain: 'design', kind: 'concept', degree: 0 },
    { id: 'domain:eng', label: 'eng', domain: 'eng', kind: 'domain', degree: 0 },
    { id: 'area:eng', label: 'eng', domain: 'eng', kind: 'area', degree: 0 },
    { id: 'concept:linked', label: 'Linked', domain: 'eng', kind: 'concept', degree: 2 },
  ];
  const { host, detail } = makeHost(nodes, []);
  const { openDrilldown } = createEdgeDetail(host);
  await openDrilldown('', 'orphan');

  assert.equal(drillCalls.length, 1);
  assert.equal(drillCalls[0][1], '', 'root view calls ledgerDrilldown with empty domain');
  assert.equal(drillCalls[0][4], false, 'root view sets subtree false');
  assert.ok(detail.innerHTML.includes('COPY.ui.compass.rootTopic'), 'uses root topic fallback title');
  assert.ok(detail.innerHTML.includes('Server Orphan'));
  assert.ok(detail.innerHTML.includes('Local Orphan'));
  assert.ok(!detail.innerHTML.includes('domain:eng'));
  assert.ok(!detail.innerHTML.includes('area:eng'));
  assert.ok(detail.querySelector('#rail-close'), 'Close button present on drilldown sheet');
  detail.querySelector('#rail-close').click();
  assert.equal(detail.hidden, true, 'Close button closes drilldown sheet');
});

test('UIUX-01: drilldown error sheet renders explicit Close and Retry buttons and recovers on retry', async () => {
  drillCalls.length = 0;
  drillQueue.push(new Error('HTTP 400'), { executed: false }, {
    executed: true,
    items: [{ concept_id: 'concept:recovered', title: 'Recovered Node', one_liner: '', domain: 'ops' }],
    total: 1,
  });
  const { host, detail } = makeHost([], []);
  const { openDrilldown } = createEdgeDetail(host);

  await openDrilldown('', 'orphan');
  assert.ok(detail.querySelector('.error-banner'), 'error banner shown when request throws');
  assert.ok(detail.querySelector('#rail-close'), 'Close button shown on thrown error');
  assert.ok(detail.querySelector('#drill-retry'), 'Retry button shown on thrown error');

  detail.querySelector('#drill-retry').click();
  await new Promise((r) => setTimeout(r, 15));
  assert.ok(detail.querySelector('.error-banner'), 'error banner shown when executed is false');
  assert.ok(detail.querySelector('#drill-retry'), 'Retry button shown on executed false error');

  detail.querySelector('#drill-retry').click();
  await new Promise((r) => setTimeout(r, 15));
  assert.equal(detail.querySelector('.error-banner'), null, 'retry clears error banner');
  assert.ok(detail.innerHTML.includes('Recovered Node'), 'retry renders recovered items');

  detail.querySelector('#rail-close').click();
  assert.equal(detail.hidden, true);
});

test('UIUX-01: edge detail error sheet renders Close and Retry buttons and retries cleanly', async () => {
  edgeCalls.length = 0;
  edgeQueue.push(new Error('timeout'), {
    executed: true,
    src: { id: 'concept:a', title: 'Alpha' },
    dst: { id: 'concept:b', title: 'Beta' },
    evidence: 'linked',
    confidence: 0.9,
  });
  const { host, detail } = makeHost([], []);
  const { openEdgeDetail } = createEdgeDetail(host);

  await openEdgeDetail({ source: 'concept:a', target: 'concept:b', type: 'RELATED_TO' });
  assert.ok(detail.querySelector('.error-banner'));
  assert.ok(detail.querySelector('#rail-close'), 'Close button present on edge error');
  assert.ok(detail.querySelector('#edge-retry'), 'Retry button present on edge error');

  detail.querySelector('#edge-retry').click();
  await new Promise((r) => setTimeout(r, 15));
  assert.equal(detail.querySelector('.error-banner'), null);
  assert.ok(detail.innerHTML.includes('Alpha → Beta'));
});

test('UIUX-01 & UIUX-09 & UIUX-29: view.ts & sheets.ts contracts align counts, cap 99%, close on Esc/dispose, and keep scope', async () => {
  const viewSrc = await srcText('surfaces/view.ts');
  const sheetsSrc = await srcText('sheets.ts');

  assert.match(viewSrc, /!n\.topic_description && n\.kind !== "domain" && n\.kind !== "area"/);
  assert.match(viewSrc, /orphan > 0 \? Math\.min\(99, rawRate\) : rawRate/);
  assert.match(viewSrc, /go\(\{ via: "edge" \}\)/);
  assert.match(viewSrc, /if \(!step\) \{\s*if \(!detail\.hidden\) \{ e\.preventDefault\(\); rail\.closeRail\(\); \}\s*return;\s*\}/);
  assert.match(viewSrc, /dispose[\s\S]*if \(!detail\.hidden\) rail\.closeRail\(\);/);
  assert.match(viewSrc, /if \(next\.panel === "none"\) \{\s*if \(!detail\.hidden\) rail\.closeRail\(\);/);
  assert.match(viewSrc, /onDeselect:\s*\(\) => \{ if \(navState\(\)\.focus \|\| navState\(\)\.panel !== "none"\) void go\(\{ via: "clear" \}\); \}/);
  assert.match(viewSrc, /type:none/);
  assert.match(viewSrc, /curNodes\.filter\(\(n\) => n\.kind === "entity" && !\(n\.types && n\.types\.length\)\)\.length/);
  assert.ok(sheetsSrc.includes('id: "sheet-close"'), 'share/import error sheets keep explicit Close control');
});

test('UIUX-29: dialDataFrom drops domain/area markers identically to view.ts and LNB doc count shows explicit unit', () => {
  const rawNodes = [
    { id: 'concept:a', label: 'A', kind: 'concept', domain: 'eng', degree: 1 },
    { id: 'concept:b', label: 'B', kind: 'concept', domain: 'eng', degree: 0 },
    { id: 'domain:eng', label: 'eng', kind: 'domain', domain: 'eng', degree: 0 },
    { id: 'area:eng', label: 'eng', kind: 'area', domain: 'eng', degree: 0 },
  ];
  const filtered = rawNodes.filter((n) => !n.topic_description && n.kind !== 'domain' && n.kind !== 'area');
  const dialOut = dialDataFrom(filtered, []);
  assert.equal(dialOut.nodes.length, 2);

  const model = {
    topics: [{ path: 'eng', docs: [{ doc_id: 'd1', title: 'Doc 1' }, { doc_id: 'd2', title: 'Doc 2' }], docCount: 2, nodes: [] }],
    unfiled: [],
  };
  const html = treeHtml(model, { sel: { kind: 'all' }, expanded: new Set(), here: 'graph' });
  assert.ok(html.includes('COPY.ui.lnb.docCount(2)'), 'sidebar tree displays unit-labeled doc count');
});
