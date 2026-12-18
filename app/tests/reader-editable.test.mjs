import assert from 'node:assert/strict';
import { test } from 'node:test';
import { installDom, settle } from './mini-dom.mjs';
import { srcText } from './ts-load.mjs';
import { loadReader, loadDocEditor } from './helpers/doc-reader-load.mjs';

const { body } = installDom({ hash: '#view' });
globalThis.ResizeObserver ??= class { observe() {} disconnect() {} };

const STORED = { executed: true, text: '# Plan\n\nFirst line.\n', title: 'Plan', content_hash: 'h1',
  content_time: '2026-11', verified: true };

function fakeStore() {
  const puts = [];
  globalThis.__doc = {
    docGet: async () => STORED,
    docPut: async (...a) => { puts.push(a); return { executed: true, doc_id: a[2], content_hash: `h${puts.length + 1}` }; },
  };
  return puts;
}

function fakeMount() {
  const mounts = [];
  globalThis.__doc.mountEditor = async (host, opts) => {
    mounts.push(opts);
    return { dispose: async () => {}, getText: () => opts.initial, scrollToOffset() {}, pauseSaving: async () => {} };
  };
  return mounts;
}

const editor = await loadDocEditor();

function realEditor() {
  const cms = [];
  globalThis.__doc.mountEditor = (...a) => editor.mountDocEditor(...a);
  globalThis.__doc.disposeEditorsIn = (...a) => editor.disposeEditorsIn(...a);
  globalThis.__doc.mountCm = (_host, o) => {
    let v = o.initial;
    const cm = { opts: o, getValue: () => v, setValue: (t) => { v = t; }, focus() {}, destroy() {},
      setHighlights() {}, scrollToHighlight() {}, scrollToOffset() {}, lineTop: () => 0, openInsert() {},
      type: (t) => { v = t; o.onChange(t); } };
    cms.push(cm);
    return cm;
  };
  return cms;
}

async function openOn(docId = 'd1') {
  body.innerHTML = '';
  const r = await loadReader(body);
  await r.reader.openReader(docId);
  await settle(5);
  return r;
}

test('a document opens editable in the graph reader, with no read mode, edit toggle or bar above the body', async () => {
  fakeStore();
  const mounts = fakeMount();
  const { detail } = await openOn();
  assert.equal(mounts.length, 1);
  assert.equal(mounts[0].readOnly, false, 'the body is editable at once');
  assert.equal(mounts[0].hideBar, true, 'no bar sits above the body');
  assert.equal(detail.querySelector('#rdr-mode'), null, 'no edit or stop editing button');
  assert.equal(detail.querySelector('#rdr-mode-state'), null, 'no reading or editing tag');
  assert.equal(detail.querySelector('#rdr-readonly'), null, 'a writable space shows no read-only note');
  assert.equal(detail.querySelector('#rdr-title'), null, 'the title is the body heading, shown once');
  assert.ok(detail.querySelector('#rdr-state'), 'the save state sits in the reader meta row');
  mounts[0].onStatus('COPY.ui.viewx.edSaved');
  assert.equal(detail.querySelector('#rdr-state').textContent, 'COPY.ui.viewx.edSaved');
  assert.equal(mounts[0].contentTime, '2026-11', 'the stored content time goes to the editor, so a save keeps it');
});

test('a space this key cannot write opens read only, says why, and shows no edit control', async () => {
  fakeStore();
  globalThis.__doc.canWrite = false;
  const mounts = fakeMount();
  const { detail } = await openOn();
  assert.equal(mounts[0].readOnly, true);
  assert.equal(detail.querySelector('#rdr-readonly').textContent, 'COPY.ui.settingsUi.readOnlySpace');
  assert.equal(detail.querySelector('#rdr-mode'), null);
  detail.querySelector('#rdr-expand').click();
  await settle(5);
  assert.equal(globalThis.__doc.sheets.at(-1)[0].readOnly, true, 'the full view opens read only as well');
});

async function typedEdit() {
  const puts = fakeStore();
  const cms = realEditor();
  const r = await openOn();
  assert.equal(cms.length, 1, 'the real editor is mounted in the reader');
  cms[0].type('# Plan\n\nFirst line, edited.\n');
  assert.equal(r.detail.querySelector('#rdr-state').textContent, 'COPY.ui.viewx.edDirty');
  assert.equal(puts.length, 0, 'the edit is pending, not yet saved');
  return { ...r, puts };
}

const savedText = (puts) => puts.map((p) => p[1]);

test('closing the reader saves a pending edit', async () => {
  const { rail, puts } = await typedEdit();
  rail.closeRail();
  await settle(5);
  assert.deepEqual(savedText(puts), ['# Plan\n\nFirst line, edited.\n']);
  assert.equal(puts[0][4], '2026-11', 'the content time is kept, not cleared');
});

test('opening another node saves a pending edit', async () => {
  const { rail, detail, puts } = await typedEdit();
  rail.openRail();
  detail.innerHTML = '<h2>Another node</h2>';
  await settle(5);
  assert.deepEqual(savedText(puts), ['# Plan\n\nFirst line, edited.\n']);
});

test('opening another document from the reader saves a pending edit', async () => {
  const { reader, puts } = await typedEdit();
  await reader.openReader('d2');
  await settle(5);
  assert.deepEqual(savedText(puts), ['# Plan\n\nFirst line, edited.\n']);
  assert.equal(puts[0][2], 'd1', 'the edit is saved to the document it was made in');
});

test('switching surfaces saves a pending edit', async () => {
  const { puts } = await typedEdit();
  await editor.disposeEditorsIn(body);
  body.innerHTML = '';
  assert.deepEqual(savedText(puts), ['# Plan\n\nFirst line, edited.\n']);
  const main = await srcText('main.ts');
  assert.match(main, /disposeEditorsIn\(surfaceEl\);\s*surfaceEl\.innerHTML = "";\s*disposeEditorsIn\(docpaneBodyEl\);\s*docpaneBodyEl\.innerHTML = "";/,
    'the surface switch disposes the editors in both the surface and the document pane before clearing them');
});

test('a read-only document saves nothing when the reader closes', async () => {
  const puts = fakeStore();
  globalThis.__doc.canWrite = false;
  const cms = realEditor();
  const { rail } = await openOn();
  assert.equal(cms[0].opts.readOnly, true);
  rail.closeRail();
  await settle(5);
  assert.equal(puts.length, 0);
});
