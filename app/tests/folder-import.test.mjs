import assert from 'node:assert/strict';
import test from 'node:test';
import { readdirSync, readFileSync, statSync } from 'node:fs';
import { dirname, join, relative, resolve, sep } from 'node:path';
import { fileURLToPath } from 'node:url';
import { El, installDom } from './mini-dom.mjs';
import { COMPONENTS_STUB, COPY_STUB, loadTs, tsUrl } from './ts-load.mjs';

const APP_ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const FIXTURES = resolve(APP_ROOT, '..', 'tests', 'fixtures');

function makeFakeFiles(rootDir, rootName) {
  const out = [];
  function walk(dir) {
    for (const name of readdirSync(dir).sort()) {
      const full = join(dir, name);
      if (statSync(full).isDirectory()) walk(full);
      else {
        const rel = relative(rootDir, full).split(sep).join('/');
        const buf = readFileSync(full);
        out.push({
          name,
          webkitRelativePath: `${rootName}/${rel}`,
          size: buf.length,
          async arrayBuffer() { return buf.buffer.slice(buf.byteOffset, buf.byteOffset + buf.byteLength); },
          async text() { return buf.toString('utf8'); },
        });
      }
    }
  }
  walk(rootDir);
  return out;
}

async function loadFolderImport() {
  const graphUrl = await tsUrl('folder-graph-parse.ts', {});
  const mdUrl = await tsUrl('folder-md-parse.ts', {});
  return loadTs('folder-import.ts', {
    './folder-graph-parse': graphUrl,
    './folder-md-parse': mdUrl,
  });
}

test('browser parser parses graph and markdown shared fixtures cleanly', async () => {
  const mod = await loadFolderImport();

  const pg = await mod.parseBrowserFolder(makeFakeFiles(join(FIXTURES, 'folder_import', 'csv_graph'), 'csv_graph'));
  assert.equal(pg.mode, 'graph');
  assert.equal(pg.source.fmt, 'csv_graph');
  assert.equal(pg.source.nodes.length, 5);
  assert.equal(pg.source.edges.length, 5);
  assert.equal(pg.source.duplicates.length, 1);
  assert.equal(pg.source.dangling_edges.length, 1);

  const tab = await mod.parseBrowserFolder(makeFakeFiles(join(FIXTURES, 'folder_import', 'tabular_csv'), 'tabular_csv'));
  assert.equal(tab.mode, 'graph');
  assert.equal(tab.source.fmt, 'notion_csv');
  assert.equal(tab.source.back_columns.length, 1);
  assert.equal(tab.source.back_columns[0].inverse_of, 'Projects.Owner');

  const nl = await mod.parseBrowserFolder(makeFakeFiles(join(FIXTURES, 'folder_import', 'json_nodelink'), 'json_nodelink'));
  assert.equal(nl.mode, 'graph');
  assert.equal(nl.source.fmt, 'json_nodelink');
  assert.equal(nl.source.nodes.length, 4);
  assert.equal(nl.source.edges.length, 3);

  const md = await mod.parseBrowserFolder(makeFakeFiles(join(FIXTURES, 'markdown_notes'), 'markdown_notes'));
  assert.equal(md.mode, 'markdown');
  assert.equal(md.vault.notes.length, 7);
  assert.equal(md.vault.skipped.length, 1);
  assert.ok(md.vault.pairs.length >= 4);
});

test('chunkGraphImport and chunkMarkdownMirror stay strictly under 3 MiB', async () => {
  const mod = await loadFolderImport();
  const limit = 3 * 1024 * 1024;
  const bigVal = 'x'.repeat(200_000);
  const nodes = Array.from({ length: 30 }, (_, i) => ({
    source_id: `n${i}`,
    source_type: 'Item',
    title: `Item ${i}`,
    props: { blob: bigVal },
    labels: ['Item'],
    tags: [],
    topic: null,
    date: null,
    origin: 'nodes.csv',
  }));
  const edges = Array.from({ length: 10 }, (_, i) => ({
    src: `n${i}`,
    dst: `n${i + 1}`,
    rel_type: 'LINKED',
    props: { note: bigVal },
    src_type: 'Item',
    dst_type: 'Item',
    origin: 'edges.csv',
  }));
  const source = {
    fmt: 'csv_graph',
    namespace: 'big',
    nodes,
    edges,
    duplicates: [],
    back_columns: [],
    dangling_edges: [],
    skipped_files: [],
    type_columns: { Item: ['blob'] },
  };
  const mapping = {
    version: 1,
    namespace: 'big',
    types: { Item: { target: 'concept', title: null, date: null, topic: null, props: ['blob'] } },
    relations: { LINKED: { action: 'relates_to', reverse: false } },
  };
  const chunks = mod.chunkGraphImport(source, mapping, limit);
  assert.ok(chunks.length >= 3, `expected multiple chunks, got ${chunks.length}`);
  const enc = new TextEncoder();
  let seenNodes = 0;
  let seenEdges = 0;
  let sawEdges = false;
  for (const ch of chunks) {
    const bytes = enc.encode(JSON.stringify(ch.body)).length;
    assert.ok(bytes <= limit, `chunk exceeded 3 MiB: ${bytes}`);
    if (ch.phase === 'nodes') {
      assert.equal(sawEdges, false, 'node chunks must come before edge chunks');
      seenNodes += ch.body.source.nodes.length;
    } else {
      sawEdges = true;
      seenEdges += ch.body.source.edges.length;
    }
  }
  assert.equal(seenNodes, 30);
  assert.equal(seenEdges, 10);

  const mirrorNodes = nodes.map((n) => ({ id: `concept:doc.${n.source_id}`, type: 'concept', tags: [], props: n.props }));
  const mirrorEdges = edges.map((e) => ({ from: `concept:doc.${e.src}`, to: `concept:doc.${e.dst}`, type: 'relates_to', evidence: 'body' }));
  const mdChunks = mod.chunkMarkdownMirror(mirrorNodes, mirrorEdges, limit);
  assert.ok(mdChunks.length >= 2);
  for (const mc of mdChunks) {
    const bytes = enc.encode(JSON.stringify(mc)).length;
    assert.ok(bytes <= limit, `markdown mirror chunk exceeded 3 MiB: ${bytes}`);
  }
});

async function mountIntake({ web = false, remoteMode = false, apiStub, invokeStub }) {
  installDom();
  const graphUrl = await tsUrl('folder-graph-parse.ts', {});
  const mdUrl = await tsUrl('folder-md-parse.ts', {});
  const folderUrl = await tsUrl('folder-import.ts', {
    './folder-graph-parse': graphUrl,
    './folder-md-parse': mdUrl,
  });
  globalThis.__TEST_API = apiStub;
  globalThis.__TEST_INVOKE = invokeStub;
  const apiModStub = `
    export const WEB = ${web ? 'true' : 'false'};
    export const cfg = { owner: 'tenant:local', team: '', base: 'http://127.0.0.1:8787', token: 't' }; export const logError = () => {};
    export const sidecarDiag = 'ok';
    export const remote = () => ${remoteMode ? 'true' : 'false'};
    export const teamsApi = { list: async () => [] };
    export const shellInvoke = async () => globalThis.__TEST_INVOKE;
    export const storage = { job: (id) => globalThis.__TEST_API.jobStatus(id) };
    export const api = new Proxy({}, { get: (_, k) => globalThis.__TEST_API[k] });
  `;
  const mod = await loadTs('surfaces/intake.ts', {
    '../copy': COPY_STUB,
    '../doc-title': 'export const docTitle = (s) => String(s || "");',
    '../packfile': 'export const readPackFile = async () => ({});',
    '../components': `${COMPONENTS_STUB}\nexport const header = () => "";`,
    '../icons': 'export const icon = () => ""; export const stateDot = () => "";',
    '../api': apiModStub,
    '../doc-import': 'export const isDocFile = () => false; export const importDocFile = async () => ({ docId: "d1", outcome: "added" }); export const originIndex = async () => new Map(); export const docImportError = () => null;',
    '../extract-list': 'export const offerExtraction = async () => {};',
    '../import-ties-view': 'export const mountExtractTies = () => {};',
    '../sample-pack.json': 'export default {};',
    '../folder-import': folderUrl,
    '../doc-editor': 'export const openDocSheet = async () => {};',
    '../sheets': 'export const openImportFiles = async () => {};',
  });
  const el = new El('div');
  el._root = true;
  mod.renderIntake(el, { withHeader: false, withNewDoc: false });
  return el;
}

async function flush(times = 8) {
  for (let i = 0; i < times; i++) await new Promise((r) => setTimeout(r, 5));
}

test('desktop folder picker previews, edits mapping, re-previews, applies with live job progress', async () => {
  const calls = [];
  let polls = 0;
  const baseMapping = {
    version: 1,
    namespace: 'csv-graph',
    types: { Person: { target: 'concept', title: 'name', date: null, topic: null, props: ['h_index'] } },
    relations: { AFFILIATED_WITH: { action: 'relates_to', reverse: false } },
  };
  const apiStub = {
    importFolderPreview: async (body) => {
      calls.push(['preview', body]);
      const mapping = body.mapping || baseMapping;
      return {
        executed: true,
        mode: 'graph',
        folder: body.path,
        format: 'csv_graph',
        namespace: mapping.namespace,
        draft_mapping: baseMapping,
        mapping,
        counts: {
          nodes_total: 5,
          nodes_planned: 5,
          nodes_by_type: { Person: 5 },
          nodes_by_kind: { [mapping.types.Person.target]: 5 },
          edges_total: 2,
          edges_planned: 2,
          edges_by_type: { AFFILIATED_WITH: 2 },
          edges_by_action: { [mapping.relations.AFFILIATED_WITH.action]: 2 },
        },
        unmapped: { types: [], relations: [] },
        refused_edges: [],
        dropped_fields: {},
        edge_losses: { relation_types_in_evidence: [], props_folded_into_evidence: 0, props_dropped: 0, collapsed_edges: [] },
        duplicates: [],
        dangling_edges: [],
        back_columns: [],
        skipped_files: [],
      };
    },
    importFolderApply: async (body) => {
      calls.push(['apply', body]);
      return { job_id: 'job-99', kind: 'import:folder:graph', status: 'queued' };
    },
    jobStatus: async (id) => {
      polls++;
      if (polls === 1) return { job_id: id, status: 'running', progress: { phase: 'nodes', done: 1, total: 2 } };
      return {
        job_id: id,
        status: 'done',
        progress: { phase: 'edges', done: 2, total: 2 },
        result: { executed: true, nodes: { created: 5, matched: 0 }, edges: { created: 2, unchanged: 0 } },
      };
    },
    domains: async () => ({ domains: [] }),
  };
  const invokeStub = async (cmd, payload) => {
    calls.push(['invoke', cmd, payload]);
    return '/tmp/my-graph-folder';
  };

  const el = await mountIntake({ web: false, remoteMode: false, apiStub, invokeStub });
  const btn = el.querySelector('#pick-folder');
  assert.ok(btn, 'desktop folder picker button must exist');
  btn.click();
  await flush(10);

  assert.equal(calls[0][0], 'invoke');
  assert.equal(calls[0][1], 'plugin:dialog|open');
  assert.equal(calls[0][2].options.directory, true);
  assert.equal(calls[1][0], 'preview');
  assert.equal(calls[1][1].path, '/tmp/my-graph-folder');

  const typeSel = el.querySelector('select[data-map-type="Person"]');
  assert.ok(typeSel, 'mapping editor must render target kind select');
  typeSel.value = 'entity';
  typeSel.fire('change');

  const relSel = el.querySelector('select[data-map-rel="AFFILIATED_WITH"]');
  assert.ok(relSel, 'mapping editor must render relation action select');
  relSel.value = 'keep';
  relSel.fire('change');

  el.querySelector('#folder-repreview').click();
  await flush(10);
  const reprev = calls.filter((c) => c[0] === 'preview');
  assert.equal(reprev.length, 2);
  assert.equal(reprev[1][1].mapping.types.Person.target, 'entity');
  assert.equal(reprev[1][1].mapping.relations.AFFILIATED_WITH.action, 'keep');

  el.querySelector('#folder-apply').click();
  await flush(40);
  const applies = calls.filter((c) => c[0] === 'apply');
  assert.equal(applies.length, 1);
  assert.equal(applies[0][1].mapping.types.Person.target, 'entity');
  assert.ok(polls >= 2);
  assert.ok(el.querySelector('#add-more'), 'should reach success view after job completes');
});

test('web folder picker parses in browser, previews, applies graph chunks with progress and resume', async () => {
  const calls = [];
  let failOnce = true;
  const apiStub = {
    importGraph: async (body) => {
      calls.push(body);
      if (body.action === 'plan') {
        const mapping = body.mapping || {
          version: 1,
          namespace: 'json-nodelink',
          types: {
            Concept: { target: 'concept', title: null, date: null, topic: null, props: [] },
            Decision: { target: 'decision', title: null, date: null, topic: null, props: [] },
            Episode: { target: 'episode', title: null, date: null, topic: null, props: [] },
            Widget: { target: 'concept', title: null, date: null, topic: null, props: [] },
          },
          relations: {
            about: { action: 'about', reverse: false },
            uses: { action: 'relates_to', reverse: false },
          },
        };
        return {
          executed: true,
          applied: false,
          action: 'plan',
          format: 'json_nodelink',
          namespace: mapping.namespace,
          draft_mapping: mapping,
          mapping,
          counts: {
            nodes_total: body.source.nodes.length,
            nodes_planned: body.source.nodes.length,
            nodes_by_type: { Concept: 1, Decision: 1, Episode: 1, Widget: 1 },
            nodes_by_kind: { concept: 2, decision: 1, episode: 1 },
            edges_total: body.source.edges.length,
            edges_planned: body.source.edges.length,
            edges_by_type: { about: 2, uses: 1 },
            edges_by_action: { about: 2, relates_to: 1 },
          },
          unmapped: { types: [], relations: [] },
          refused_edges: [],
          dropped_fields: {},
          edge_losses: { relation_types_in_evidence: [], props_folded_into_evidence: 0, props_dropped: 0, collapsed_edges: [] },
          duplicates: [],
          dangling_edges: [],
          back_columns: [],
        };
      }
      if (body.source.edges.length > 0 && failOnce) {
        failOnce = false;
        throw new Error('temporary network drop');
      }
      return {
        executed: true,
        applied: true,
        action: 'apply',
        merged: {
          nodes: { created: body.source.nodes.length, matched: 0 },
          edges: { created: body.source.edges.length, unchanged: 0 },
        },
      };
    },
    domains: async () => ({ domains: [] }),
  };

  const el = await mountIntake({ web: true, remoteMode: true, apiStub, invokeStub: null });
  const folderInput = el.querySelector('#folder-input');
  assert.ok(folderInput, 'web folder input must exist');
  assert.equal(folderInput.hasAttribute('webkitdirectory'), true);

  folderInput.files = makeFakeFiles(join(FIXTURES, 'folder_import', 'json_nodelink'), 'json_nodelink');
  folderInput.fire('change');
  await flush(15);

  assert.equal(calls.length, 1);
  assert.equal(calls[0].action, 'plan');
  assert.equal(calls[0].source.nodes.length, 4);

  el.querySelector('#folder-apply').click();
  await flush(25);
  const resumeBtn = el.querySelector('#folder-resume');
  assert.ok(resumeBtn, 'partial failure must offer a resume button');

  resumeBtn.click();
  await flush(25);
  assert.ok(el.querySelector('#add-more'), 're-running via resume must complete cleanly');
  const applyCalls = calls.filter((c) => c.action === 'apply');
  assert.ok(applyCalls.length >= 4);
});

test('web markdown folder shows dry-run preview before write, then puts docs and mirror chunks with resume', async () => {
  const putCalls = [];
  const ingestCalls = [];
  let seq = 0;
  let failOnce = true;
  const storedByOrigin = new Map();

  const apiStub = {
    docListPage: async () => ({
      executed: true,
      has_more: false,
      docs: [...storedByOrigin.values()],
    }),
    docPut: async (_owner, text, id, title, _ct, origin, topic) => {
      putCalls.push({ title, origin, topic });
      if (putCalls.length === 3 && failOnce) {
        failOnce = false;
        throw new Error('temporary doc put failure');
      }
      const docId = id || `doc-${++seq}`;
      const digest = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(text));
      const hash = [...new Uint8Array(digest)].map((b) => b.toString(16).padStart(2, '0')).join('');
      storedByOrigin.set(origin, { doc_id: docId, title, origin, content_hash: hash });
      return { executed: true, doc_id: docId, skipped: false };
    },
    ingestFragment: async (payload) => {
      ingestCalls.push(payload);
      return { executed: true, merged: { nodes: { created: payload.nodes.length }, edges: { created: payload.edges.length } } };
    },
    domains: async () => ({ domains: [] }),
  };

  const el = await mountIntake({ web: true, remoteMode: true, apiStub, invokeStub: null });
  const folderInput = el.querySelector('#folder-input');
  folderInput.files = makeFakeFiles(join(FIXTURES, 'markdown_notes'), 'markdown_notes');
  folderInput.fire('change');
  await flush(15);

  assert.equal(putCalls.length, 0, 'dry-run preview must not write before apply');
  assert.equal(ingestCalls.length, 0, 'dry-run preview must not ingest before apply');
  assert.ok(el.querySelector('#folder-apply'), 'preview must show apply CTA');

  el.querySelector('#folder-apply').click();
  await flush(25);
  assert.ok(el.querySelector('#folder-resume'), 'mid-run failure must offer resume');
  const firstRunPuts = putCalls.length;

  el.querySelector('#folder-resume').click();
  await flush(30);
  assert.ok(el.querySelector('#add-more'), `resume must complete markdown folder import: ${el.innerHTML}`);
  assert.equal(putCalls.length, firstRunPuts + 5, 'unchanged notes from first run must be skipped on resume');
  assert.ok(ingestCalls.length >= 1, 'mirror nodes and edges must be ingested');
  assert.ok(ingestCalls[0].nodes.length === 7);
  assert.ok(ingestCalls[0].edges.length >= 4);
});

test('D2: web plan and apply chunk > 4 MiB graph strictly under 3 MiB', async () => {
  const limit = 3 * 1024 * 1024;
  const enc = new TextEncoder();
  const bigVal = 'x'.repeat(200_000);
  const graphJson = JSON.stringify({
    nodes: Array.from({ length: 24 }, (_, i) => ({ id: `n${i}`, type: 'Item', title: `Item ${i}`, blob: bigVal })),
    edges: Array.from({ length: 23 }, (_, i) => ({ from: `n${i}`, to: `n${i + 1}`, type: 'LINKED' })),
  });
  const buf = Buffer.from(graphJson, 'utf8');
  const fakeFiles = [{
    name: 'graph.json',
    webkitRelativePath: 'big-folder/graph.json',
    size: buf.length,
    async arrayBuffer() { return buf.buffer.slice(buf.byteOffset, buf.byteOffset + buf.byteLength); },
    async text() { return graphJson; },
  }];
  const recorded = [];
  const apiStub = {
    importGraph: async (body) => {
      const bytes = enc.encode(JSON.stringify(body)).length;
      recorded.push({ action: body.action, bytes, nodes: body.source.nodes.length, edges: body.source.edges.length });
      assert.ok(bytes <= limit, `${body.action} request exceeded 3 MiB: ${bytes}`);
      const mapping = body.mapping || {
        version: 1,
        namespace: 'big-folder',
        types: { Item: { target: 'concept', title: null, date: null, topic: null, props: ['blob'] } },
        relations: { LINKED: { action: 'relates_to', reverse: false } },
      };
      if (body.action === 'plan') {
        return {
          executed: true,
          applied: false,
          action: 'plan',
          format: 'json_nodelink',
          namespace: 'big-folder',
          draft_mapping: mapping,
          mapping,
          counts: {
            nodes_total: body.source.nodes.length,
            nodes_planned: body.source.nodes.length,
            nodes_by_type: body.source.nodes.length ? { Item: body.source.nodes.length } : {},
            nodes_by_kind: body.source.nodes.length ? { concept: body.source.nodes.length } : {},
            edges_total: body.source.edges.length,
            edges_planned: body.source.edges.length,
            edges_by_type: body.source.edges.length ? { LINKED: body.source.edges.length } : {},
            edges_by_action: body.source.edges.length ? { relates_to: body.source.edges.length } : {},
          },
          unmapped: { types: [], relations: [] },
          refused_edges: [],
          dropped_fields: {},
          edge_losses: { relation_types_in_evidence: [], props_folded_into_evidence: 0, props_dropped: 0, collapsed_edges: [] },
          duplicates: [],
          dangling_edges: [],
          back_columns: [],
          id_map: Object.fromEntries(body.source.nodes.map((n) => [n.source_id, `concept:big-folder.${n.source_id}`])),
          kind_map: Object.fromEntries(body.source.nodes.map((n) => [n.source_id, 'concept'])),
        };
      }
      return {
        executed: true,
        applied: true,
        action: 'apply',
        merged: {
          nodes: { created: body.source.nodes.length, matched: 0 },
          edges: { created: body.source.edges.length, unchanged: 0 },
        },
      };
    },
    domains: async () => ({ domains: [] }),
  };

  const el = await mountIntake({ web: true, remoteMode: true, apiStub, invokeStub: null });
  const fi = el.querySelector('#folder-input');
  fi.files = fakeFiles;
  fi.fire('change');
  await flush(25);

  const planCalls = recorded.filter((r) => r.action === 'plan');
  assert.ok(planCalls.length >= 2, `expected chunked plan calls, got ${planCalls.length}`);
  assert.ok(planCalls.every((r) => r.bytes <= limit));
  assert.ok(el.querySelector('#folder-apply'), `preview must render apply button: ${el.innerHTML}`);

  el.querySelector('#folder-apply').click();
  await flush(30);
  const applyCalls = recorded.filter((r) => r.action === 'apply');
  assert.ok(applyCalls.length >= 3);
  assert.ok(applyCalls.every((r) => r.bytes <= limit));
  assert.ok(el.querySelector('#add-more'), 'apply must finish cleanly');
});

test('D2: oversized single graph node is excluded from chunks and reported in tooBig', async () => {
  const mod = await loadFolderImport();
  const limit = 3 * 1024 * 1024;
  const enc = new TextEncoder();
  const source = {
    fmt: 'json_nodelink',
    namespace: 'huge',
    nodes: [
      {
        source_id: 'big1',
        source_type: 'Item',
        title: 'Huge',
        props: { bio: 'z'.repeat(limit + 500) },
        labels: ['Item'],
        tags: [],
        topic: null,
        date: null,
        origin: 'g.json',
      },
      {
        source_id: 'ok1',
        source_type: 'Item',
        title: 'Small',
        props: { bio: 'hi' },
        labels: ['Item'],
        tags: [],
        topic: null,
        date: null,
        origin: 'g.json',
      },
    ],
    edges: [],
    duplicates: [],
    back_columns: [],
    dangling_edges: [],
    skipped_files: [],
    type_columns: { Item: ['bio'] },
  };
  const mapping = {
    version: 1,
    namespace: 'huge',
    types: { Item: { target: 'concept', props: ['bio'] } },
    relations: {},
  };
  const chunks = mod.chunkGraphImport(source, mapping, limit);
  assert.equal(chunks.length, 1);
  assert.equal(chunks[0].body.source.nodes.length, 1);
  assert.equal(chunks[0].body.source.nodes[0].source_id, 'ok1');
  for (const c of chunks) {
    assert.ok(enc.encode(JSON.stringify(c.body)).length <= limit);
  }
  const stats = mod.chunkGraphImportWithStats(source, mapping, limit);
  assert.equal(stats.tooBig, 1);
  assert.deepEqual(stats.skippedIds, ['big1']);
});

test('D2: oversized markdown note is reported as skipped in preview and apply, not silently dropped', async () => {
  const hugeMd = '# Huge Note\n' + 'a'.repeat(3 * 1024 * 1024 + 100);
  const smallMd = '# Small Note\nHello world';
  const hugeBuf = Buffer.from(hugeMd, 'utf8');
  const smallBuf = Buffer.from(smallMd, 'utf8');
  const mdFiles = [
    {
      name: 'huge.md',
      webkitRelativePath: 'md-big/huge.md',
      size: hugeBuf.length,
      async arrayBuffer() { return hugeBuf.buffer.slice(hugeBuf.byteOffset, hugeBuf.byteOffset + hugeBuf.byteLength); },
      async text() { return hugeMd; },
    },
    {
      name: 'small.md',
      webkitRelativePath: 'md-big/small.md',
      size: smallBuf.length,
      async arrayBuffer() { return smallBuf.buffer.slice(smallBuf.byteOffset, smallBuf.byteOffset + smallBuf.byteLength); },
      async text() { return smallMd; },
    },
  ];
  const putTitles = [];
  const apiStub = {
    docListPage: async () => ({ executed: true, has_more: false, docs: [] }),
    docPut: async (_o, _t, _id, title) => {
      putTitles.push(title);
      return { executed: true, doc_id: 'doc-1', skipped: false };
    },
    ingestFragment: async () => ({ executed: true, merged: { nodes: { created: 1 }, edges: { created: 0 } } }),
    domains: async () => ({ domains: [] }),
  };
  const el = await mountIntake({ web: true, remoteMode: true, apiStub, invokeStub: null });
  const fi = el.querySelector('#folder-input');
  fi.files = mdFiles;
  fi.fire('change');
  await flush(15);

  const summary = el.querySelector('.folder-summary')?.textContent || '';
  assert.equal(summary, 'COPY.ui.intakeUi.folderCountsMd(1,0,0)');
  assert.ok(el.innerHTML.includes('huge.md'), 'preview must explicitly list oversized markdown file');

  el.querySelector('#folder-apply').click();
  await flush(20);
  assert.deepEqual(putTitles, ['small']);
  assert.ok(el.querySelector('.success-failed'), 'apply success screen must explicitly warn about skipped oversized notes');
  assert.ok(el.innerHTML.includes('huge.md'), 'apply warning must name the skipped oversized file');
});


