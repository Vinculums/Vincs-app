import assert from 'node:assert/strict';
import { test } from 'node:test';
import { EditorState, EditorSelection } from '@codemirror/state';
import { installDom, settle } from './mini-dom.mjs';
import { loadTs, tsUrl, copyStub, copyBlock, COMPONENTS_STUB } from './ts-load.mjs';

installDom();
const KEYS_STUB = 'export const pushLayer = () => () => {};';
const cmInsertUrl = await tsUrl('cm-insert.ts', { './api': 'export const logError = () => {};', './components': COMPONENTS_STUB, './keys': KEYS_STUB });
const cmi = await import(cmInsertUrl);
const assist = await loadTs('cm-assist.ts', { './components': COMPONENTS_STUB, './keys': KEYS_STUB });
const COPY = copyStub(`{ ui: { viewx: { slash: ${await copyBlock('slash')}, ins: ${await copyBlock('ins')} } } }`);
const editor = await loadTs('doc-editor.ts', {
  './api': `export const api = {}; export const cfg = { owner: 'u' }; export const docMidWrite = () => false; export const logError = () => {};
    export const storeDownReason = () => ''; export const shellInvoke = async () => null;`,
  './copy': COPY,
  './doc-title': await tsUrl('doc-title.ts', { './copy': COPY }),
  './rich-blocks': `export const hydrateRich = () => {};`,
  './components': COMPONENTS_STUB,
  './vinc-loaders.js': `export const loaderRows = () => '';`,
  './cm-insert': cmInsertUrl,
  './codemirror-editor': `export const mountEditor = () => { throw new Error('no editor in tests'); };`,
  './authoring': `export const findNodes = async () => ({ hits: [], note: '' });`,
  './extract-list': `export const offerExtraction = async () => {};`,
  './node-composer': `export const openComposer = async () => null;`,
  './doc-delete': `export const deleteDocument = async () => 'unknown';`,
  './lnb': `export const refreshLnb = async () => {};`,
});
const { blocks, labels } = editor.insertOpts();

function viewOf(marked) {
  const a = marked.indexOf('{'), b = marked.indexOf('}'), c = marked.indexOf('|');
  const doc = marked.replace(/[{}|]/g, '');
  const sel = c >= 0 ? EditorSelection.single(c) : EditorSelection.single(a, b - 1);
  const v = {
    state: EditorState.create({ doc, selection: sel }),
    dispatch(spec) { v.state = v.state.update(spec).state; },
    focus() {},
    coordsAtPos: () => ({ left: 0, right: 0, top: 0, bottom: 0 }),
    dom: { isConnected: true },
  };
  return v;
}
const text = (v) => v.state.doc.toString();
const caret = (v) => v.state.selection.main.head;
const block = (k) => blocks.find((b) => b.key === k);

test('the insert menu lists every block, formats only with a selection and the clipboard only on right click', () => {
  const plain = viewOf('Some text|');
  const menu = new cmi.InsertMenu(plain, { blocks, labels });
  menu.show({ x: 10, y: 10 }, { clipboard: false });
  const dom = document.body.children.at(-1);
  assert.equal(dom.querySelectorAll('.cm-ins-row[data-i]').length, 12);
  assert.equal(dom.querySelectorAll('[data-fmt]').length, 0);
  assert.equal(dom.querySelectorAll('[data-clip]').length, 0);
  menu.hide();

  const sel = viewOf('Some {text}');
  const ctx = new cmi.InsertMenu(sel, { blocks, labels });
  ctx.show({ x: 10, y: 10 }, { clipboard: true });
  const dom2 = document.body.children.at(-1);
  assert.equal(dom2.querySelectorAll('.cm-ins-row[data-i]').length, 12);
  assert.deepEqual(dom2.querySelectorAll('[data-fmt]').map((b) => b.dataset.fmt), ['bold', 'italic', 'strike', 'code', 'link']);
  assert.deepEqual(dom2.querySelectorAll('[data-clip]').map((b) => b.dataset.clip), ['cut', 'copy', 'paste']);
  dom2.querySelector('[data-fmt="bold"]').click();
  assert.equal(text(sel), 'Some **text**');
  cmi.applyFormat(sel, 'bold');
  assert.equal(text(sel), 'Some text');
});

test('a table cell formats its own text the same way the editor formats a selection', () => {
  const onText = (marked, key) => {
    const a = marked.indexOf('{'), b = marked.indexOf('}');
    const t = marked.replace(/[{}]/g, '');
    const ed = cmi.formatEdit((x, y) => t.slice(Math.max(0, x), Math.max(0, y)), a, b - 1, key, 'link text');
    let next = t;
    for (const ch of [...ed.changes].sort((x, y) => y.from - x.from))
      next = next.slice(0, ch.from) + ch.insert + next.slice(ch.to);
    return [next, ed.anchor, ed.head];
  };
  for (const [marked, key] of [['high {water}', 'bold'], ['high **{water}**', 'bold'], ['{high} water', 'italic'],
                               ['**{high}** water', 'italic'], ['high {water}', 'strike'], ['~~{high}~~', 'strike'],
                               ['high {water}', 'link'], ['high water{}', 'link'], ['{}', 'bold']]) {
    const v = viewOf(marked);
    cmi.applyFormat(v, key, 'link text');
    assert.deepEqual(onText(marked, key), [text(v), v.state.selection.main.anchor, v.state.selection.main.head],
                     `${key} on ${marked}`);
  }
  assert.deepEqual(onText('high {water}', 'bold'), ['high **water**', 7, 12]);
  assert.deepEqual(onText('high **{water}**', 'bold'), ['high water', 5, 10]);
});

test('choosing a block from the menu inserts markdown source', () => {
  const v = viewOf('Intro\n|');
  const menu = new cmi.InsertMenu(v, { blocks, labels });
  menu.show({ x: 0, y: 0 }, { clipboard: false });
  const dom = document.body.children.at(-1);
  dom.querySelector(`.cm-ins-row[data-i="${blocks.indexOf(block('math'))}"]`).click();
  assert.equal(text(v), 'Intro\n\n$$\n\n$$\n');
  assert.equal(caret(v), 'Intro\n\n$$\n'.length);
});

test('on an empty line each block puts in its markdown', () => {
  const want = { h1: '# ', h2: '## ', h3: '### ', bullet: '- ', number: '1. ', task: '- [ ] ', quote: '> ',
    code: '```\n\n```\n', math: '$$\n\n$$\n', diagram: '```mermaid\ngraph TD\n  A --> B\n```\n', hr: '---\n' };
  for (const [k, out] of Object.entries(want)) {
    const v = viewOf('|');
    cmi.insertBlock(v, block(k));
    assert.equal(text(v), out, k);
  }
  const t = viewOf('|');
  cmi.insertBlock(t, block('table'), [2, 3]);
  assert.equal(text(t), '| Column 1 | Column 2 | Column 3 |\n| --- | --- | --- |\n|   |   |   |\n');
  assert.equal(text(t).slice(caret(t) - 2, caret(t)), '| ');
  assert.ok(caret(t) > text(t).indexOf('---'));
});

test('a line marker on a written line changes the line kind and keeps the words', () => {
  const v = viewOf('- buy milk|');
  cmi.insertBlock(v, block('h2'));
  assert.equal(text(v), '## buy milk');
  cmi.insertBlock(v, block('task'));
  assert.equal(text(v), '- [ ] buy milk');
  assert.equal(caret(v), text(v).length);
});

test('a divider after a paragraph gets a blank line so it cannot turn the paragraph into a heading', () => {
  const v = viewOf('A paragraph|\nNext line');
  cmi.insertBlock(v, block('hr'));
  assert.equal(text(v), 'A paragraph\n\n---\n\n\nNext line');
  const w = viewOf('A paragraph\n|\nNext line');
  cmi.insertBlock(w, block('hr'));
  assert.equal(text(w), 'A paragraph\n\n---\n\n\nNext line');
  assert.doesNotMatch(text(w), /A paragraph\n---/, 'the divider never sits right under the paragraph');
});

test('slash filters the same blocks and replaces the slash line', () => {
  assert.equal(cmi.filterBlocks(blocks, '').length, 12);
  assert.equal(cmi.filterBlocks(blocks, 'ma')[0].key, 'math');
  assert.deepEqual(cmi.filterBlocks(blocks, 'list').map((b) => b.key), ['bullet', 'number', 'task']);
  assert.equal(cmi.filterBlocks(blocks, 'mermaid')[0].key, 'diagram');
  assert.deepEqual(cmi.filterBlocks(blocks, 'zzz'), []);
  const v = viewOf('Intro\n/tab|');
  cmi.insertBlock(v, cmi.filterBlocks(blocks, 'tab')[0], [3, 3], true);
  assert.ok(text(v).startsWith('Intro\n\n| Column 1 | Column 2 | Column 3 |\n| --- | --- | --- |\n'), text(v));
  assert.ok(!text(v).includes('/tab'));
});

test('two open brackets find nodes and put in the picked title', async () => {
  const { MentionMenu, MENTION_RE } = assist;
  assert.equal(MENTION_RE.exec('see [[Gra')[1], 'Gra');
  assert.equal(MENTION_RE.exec('see [[Graph]] and'), null);
  assert.equal(MENTION_RE.exec(`[[${'x'.repeat(61)}`), null);
  const searched = [];
  const o = {
    search: async (q) => { searched.push(q); return { hits: [{ id: 'concept:graph', title: 'Graph store', domain: 'vinc/core' }], note: '' }; },
    create: async (q) => `Made ${q}`,
    createLabel: (q) => `Create concept: ${q}`, noneLabel: 'No match',
  };
  const v = viewOf('see [[Gra|');
  const m = new MentionMenu(v, o);
  m.update(4, 'Gra');
  await settle(200);
  assert.deepEqual(searched, ['Gra']);
  const rowsEl = m.dom.querySelectorAll('.cm-assist-row');
  assert.deepEqual(rowsEl.map((r) => r.querySelector('.cm-assist-name').textContent), ['Graph store', 'Create concept: Gra']);
  await m.choose(0);
  assert.equal(text(v), 'see Graph store');

  const w = viewOf('x [[New idea|');
  const n = new MentionMenu(w, o);
  n.update(2, 'New idea');
  await settle(200);
  await n.choose(1);
  assert.equal(text(w), 'x Made New idea');
});

test('a created concept is not put in when the text moved on meanwhile', async () => {
  let release;
  const o = { search: async () => ({ hits: [], note: '' }), create: () => new Promise((r) => { release = r; }),
    createLabel: (q) => q, noneLabel: '' };
  const v = viewOf('[[Idea|');
  const m = new assist.MentionMenu(v, o);
  m.update(0, 'Idea');
  const done = m.choose(0);
  v.dispatch({ changes: { from: 0, to: v.state.doc.length, insert: 'rewritten' } });
  release('Idea');
  await done;
  assert.equal(text(v), 'rewritten');
});
