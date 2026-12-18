import assert from 'node:assert/strict';
import { test } from 'node:test';
import { installDom, settle, El } from './mini-dom.mjs';
import { tsUrl, COPY_STUB, COMPONENTS_STUB } from './ts-load.mjs';

installDom();
const S = globalThis.__ht = { puts: [], stored: null, cm: null };
const titleUrl = await tsUrl('doc-title.ts', { './copy': COPY_STUB });
const T = await import(titleUrl);
const editor = await import(await tsUrl('doc-editor.ts', {
  './api': `export const api = {
      docGet: async () => globalThis.__ht.stored,
      docPut: async (...a) => { globalThis.__ht.puts.push(a);
        return { executed: true, doc_id: a[2] || 'made-1', content_hash: 'h' + globalThis.__ht.puts.length }; },
      docReembed: async () => ({ queued: 0 }) };
    export const cfg = { owner: 'u' }; export const docMidWrite = () => false; export const logError = () => {};
    export const storeDownReason = () => ''; export const shellInvoke = async () => null;`,
  './copy': COPY_STUB,
  './doc-title': titleUrl,
  './rich-blocks': `export const hydrateRich = () => {};`,
  './components': COMPONENTS_STUB,
  './vinc-loaders.js': `export const loaderRows = () => '';`,
  './cm-insert': `export const tableCaret = () => 0; export const tableMarkdown = () => '';`,
  './codemirror-editor': `export const mountEditor = (el, o) => {
      let v = o.initial;
      const h = { opts: o, getValue: () => v, setValue: (t) => { v = t; }, focus() {}, destroy() {},
        setHighlights() {}, scrollToHighlight() {}, scrollToOffset() {}, lineTop: () => 0, openInsert() {},
        type: (t) => { v = t; o.onChange(t); }, save: () => o.onSave() };
      globalThis.__ht.cm = h;
      return h; };`,
  './authoring': `export const findNodes = async () => ({ hits: [], note: '' });`,
  './extract-list': `export const offerExtraction = async () => {};`,
  './node-composer': `export const openComposer = async () => null;`,
  './doc-delete': `export const deleteDocument = async () => 'unknown';`,
  './lnb': `export const refreshLnb = async () => {};`,
}));

const STORED = '# Workspace environment: the server, the agents and the vinc graph\n\nThe server is the place.\n';

async function open(opts) {
  S.puts.length = 0;
  const host = new El('div');
  document.body.append(host);
  const handle = await editor.mountDocEditor(host, { owner: 'u', autoFocus: false, ...opts });
  return { host, handle, cm: S.cm };
}

async function saveNow(cm) { cm.save(); await settle(); await settle(); }

test('the title is the text of the first # heading, past front matter and code', () => {
  assert.equal(T.bodyTitle(STORED), 'Workspace environment: the server, the agents and the vinc graph');
  assert.equal(T.bodyTitle('---\ntitle: x\n---\n# Real\nbody'), 'Real');
  assert.equal(T.bodyTitle('```\n# not a title\n```\n# Title'), 'Title');
  assert.equal(T.bodyTitle('## Sub\n#hashtag\n# Closed ##'), 'Closed');
  assert.equal(T.bodyTitle('plain text\n\nno heading'), '');
  assert.equal(T.bodyTitle('# \nbody'), '');
  assert.deepEqual(T.splitTitle('intro\n# T\nrest'), { title: 'T', body: 'intro\nrest', line: 1 });
  assert.equal(T.retitle('# Old\nbody', 'New'), '# New\nbody');
  assert.equal(T.retitle('no heading', 'New'), 'no heading');
});

test('a file saved with CRLF line endings has the same title', () => {
  assert.equal(T.bodyTitle('# Tide ledger\r\n\r\nbody\r\n'), 'Tide ledger');
  assert.equal(T.bodyTitle('---\r\ntitle: x\r\n---\r\n```\r\n# no\r\n```\r\n# Real\r\n'), 'Real');
  assert.equal(T.retitle('# Old\r\nbody\r\n', 'New'), '# New\r\nbody\r\n');
});

test('a # line inside an HTML comment is not the title', () => {
  assert.equal(T.bodyTitle('<!--\n# draft note\n-->\n# Real'), 'Real');
  assert.equal(T.bodyTitle('<!-- one line -->\n# Real'), 'Real');
  assert.equal(T.bodyTitle('<!-- a\r\n# draft\r\n -->\r\n# Real\r\n'), 'Real');
});

test('only a line that starts with <!-- opens a comment', () => {
  assert.equal(T.bodyTitle('# Title <!-- draft -->\n\n# Part two\nbody'), 'Title');
  assert.equal(T.bodyTitle('Use `<!--` to open a comment.\n\n# Real\nbody'), 'Real');
  assert.equal(T.bodyTitle('   <!-- indented\n# hidden\n-->\n# Real'), 'Real');
  assert.equal(T.bodyTitle('<!-- note\n# Real\nbody'), '');
  assert.equal(T.bodyTitle('```\n<!--\n```\n# Real'), 'Real');
});

test('a heading with an inline comment keeps its title when the body is saved', async () => {
  const initial = '# Title <!-- draft -->\n\n# Part two\nbody';
  const { cm } = await open({ docId: 'k1', initial, title: 'Title', contentHash: 'h0' });
  S.stored = { executed: true, text: initial, title: 'Title', content_hash: 'h0' };
  cm.type(initial + ' more');
  await saveNow(cm);
  assert.equal(S.puts.length, 1);
  assert.equal(S.puts[0][3], 'Title');
});

test('the editor has no title field, and an existing document shows its title once, in the body', async () => {
  const { host, cm } = await open({ docId: 'governance.workspace-environment', initial: STORED,
    title: 'Workspace environment: the server, the agents and the vinc graph', contentHash: 'h0' });
  assert.equal(host.querySelector('#ed-title'), null);
  assert.deepEqual(host.querySelectorAll('input').map((i) => i.id), ['ed-ctime']);
  assert.equal(cm.getValue(), STORED, 'the body is shown as stored, with nothing put before it');
  assert.equal(cm.opts.caret, undefined);
});

test('editing the first heading renames the document when it saves', async () => {
  const { handle, cm } = await open({ docId: 'd1', initial: '# Old name\n\nbody', title: 'Old name', contentHash: 'h0' });
  S.stored = { executed: true, text: '# Old name\n\nbody', title: 'Old name', content_hash: 'h0' };
  cm.type('# New name\n\nbody');
  assert.equal(handle.getTitle(), 'New name');
  await saveNow(cm);
  assert.equal(S.puts.length, 1);
  const [, text, id, title] = S.puts[0];
  assert.deepEqual([text, id, title], ['# New name\n\nbody', 'd1', 'New name']);
});

test('a body with no # heading keeps the current title', async () => {
  const saved = [];
  const { handle, cm } = await open({ docId: 'd2', initial: 'notes only', title: 'Kept title', contentHash: 'h0',
    onSaved: (_id, t) => saved.push(t) });
  S.stored = { executed: true, text: 'notes only', title: 'Kept title', content_hash: 'h0' };
  cm.type('notes only, edited');
  await saveNow(cm);
  assert.equal(S.puts.length, 1);
  assert.equal(S.puts[0][3], undefined, 'no title is sent, so the store keeps the one it has');
  assert.equal(handle.getTitle(), 'Kept title');
  assert.deepEqual(saved, ['Kept title']);
});

test('a new document starts with "# " and the caret after it, and saves only with a title and a body', async () => {
  S.stored = null;
  const { host, cm } = await open({});
  assert.equal(cm.getValue(), '# ');
  assert.equal(cm.opts.caret, 2);
  await saveNow(cm);
  assert.equal(S.puts.length, 0);
  const v = host.querySelector('#ed-validation');
  assert.equal(v.hidden, false);
  assert.match(v.textContent, /edNeedHeading/);
  cm.type('# Tide ledger');
  await saveNow(cm);
  assert.equal(S.puts.length, 0, 'a heading alone is not a document yet');
  assert.match(v.textContent, /needBody/);
  cm.type('# Tide ledger\n\nThe keeper logs every tide.');
  await saveNow(cm);
  assert.equal(S.puts.length, 1);
  assert.equal(S.puts[0][3], 'Tide ledger');
  assert.equal(v.hidden, true);
});

test('the writer names the new document id after the heading', async () => {
  const asked = [];
  const { cm } = await open({ declareId: async (t) => { asked.push(t); return 'tide-ledger'; } });
  assert.equal(cm.getValue(), '# ');
  cm.type('# Tide ledger\n\nThe keeper logs every tide.');
  await saveNow(cm);
  assert.deepEqual(asked, ['Tide ledger']);
  assert.deepEqual(S.puts[0].slice(1, 4), ['# Tide ledger\n\nThe keeper logs every tide.', 'tide-ledger', 'Tide ledger']);
});

test('an imported text file takes its title from its first heading, and keeps the file name without one', async () => {
  const puts = [];
  const imp = await import(await tsUrl('doc-import.ts', {
    './import-plan': await tsUrl('import-plan.ts', {}),
    './api': `export const logError = () => {}; export const api = { docPut: async (...a) => { globalThis.__ht.importPuts.push(a);
        return { executed: true, doc_id: 'x', created: true }; } };
      export const remote = () => false;`,
    './copy': COPY_STUB, './doc-title': titleUrl }));
  S.importPuts = puts;
  const file = (name, text) => ({ name, size: text.length, text: async () => text });
  const a = await imp.importDocFile(file('notes-2026.md', '# Tide ledger\n\nbody'), 'u');
  const b = await imp.importDocFile(file('plain.txt', 'no heading here'), 'u');
  const c = await imp.importDocFile(file('notes-2026.md', '# Tide ledger\r\n\r\nbody\r\n'), 'u');
  assert.deepEqual(puts.map((p) => p[3]), ['Tide ledger', 'plain', 'Tide ledger']);
  assert.deepEqual([a.title, b.title, c.title], ['Tide ledger', 'plain', 'Tide ledger']);
});
