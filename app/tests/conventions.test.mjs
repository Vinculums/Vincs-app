import assert from 'node:assert/strict';
import { test } from 'node:test';
import { readFile } from 'node:fs/promises';
import ts from 'typescript';

const url = (js) => `data:text/javascript;base64,${Buffer.from(js).toString('base64')}`;
const load = async (f) => ts.transpileModule(await readFile(new URL(`../src/${f}`, import.meta.url), 'utf8'),
  { compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 } }).outputText;
let js = await load('conventions.ts');
let reviewJs = await load('type-review.ts');
const stubs = {
  './api': `export const cfg = { owner: 'o' }; export const logError = () => {}; export const messageOf = (e, f) => String(e?.message || f || e);
    export const remote = () => globalThis.__conv.remote;
    export const canWriteHere = async () => globalThis.__conv.writable;
    export const canAdminHere = async () => globalThis.__conv.admin;
    export const api = new Proxy({}, { get: (o, k) => (...a) => globalThis.__conv.call(k, a) });`,
  './copy': `export const COPY = { ui: { settingsUi: { readOnlySpace: 'readOnlySpace' }, types: new Proxy({}, { get: (o, k) => k }), conv: new Proxy({}, { get: (o, k) => k === 'path' ? { sync: 'P-sync', person: 'P-person' } : ['pending', 'came', 'firstSeen', 'uses', 'near', 'merged'].includes(k) ? (...a) => k + ':' + a.join('|') : k }) } };`,
  './choice-menu': `export const closeChoiceMenu = () => {};
    export const toggleChoiceMenu = (a, o) => { globalThis.__menu = o; };`,
  './components': `export const esc = (s) => String(s);
    export const sheetActions = (...b) => b.map((x) => '<button id="' + x.id + '">' + x.label + '</button>').join('');`,
};
for (const [from, to] of Object.entries(stubs)) reviewJs = reviewJs.replace(JSON.stringify(from), JSON.stringify(url(to)));
stubs['./type-review'] = reviewJs;
for (const [from, to] of Object.entries(stubs)) js = js.replace(JSON.stringify(from), JSON.stringify(url(to)));
const { mountConventions } = await import(url(js));
const { mountTypeReview } = await import(url(reviewJs));
globalThis.document ??= { getElementById: () => null };

function el(tag = 'div', attrs = {}, text = '') {
  const node = { tag, attrs, value: text, textContent: text, children: [], listeners: {}, isConnected: true,
    disabled: false, readOnly: false, hidden: false, focus() {}, select() {}, closest() { return el(); },
    addEventListener(type, fn) { (this.listeners[type] ||= []).push(fn); },
    async click() { await Promise.all((this.listeners.click || []).map((fn) => fn())); },
    setAttribute(k, v) { this.attrs[k] = v; }, removeAttribute(k) { delete this.attrs[k]; },
    get dataset() { return { act: this.attrs['data-act'], name: this.attrs['data-name'] }; },
    querySelectorAll(sel) { return this.children.filter((c) => sel.split(',').some((s) => matches(c, s.trim()))); },
    querySelector(sel) { return this.querySelectorAll(sel)[0] ?? null; },
    get innerHTML() { return this._html; },
    set innerHTML(html) {
      this._html = html;
      this.children = [];
      const re = /<(textarea|pre)([^>]*)>([\s\S]*?)<\/\1>|<(\w+)([^>]*)>/g;
      for (const m of html.matchAll(re)) {
        const raw = m[2] ?? m[5];
        const a = Object.fromEntries([...raw.matchAll(/([\w-]+)="([^"]*)"/g)].map((x) => [x[1], x[2]]));
        if (a.id || a.class || a['data-act']) this.children.push(el(m[1] ?? m[4], a, m[3] ?? ''));
      }
    },
  };
  node._html = '';
  return node;
}
function matches(node, sel) {
  if (sel.startsWith('#')) return node.attrs.id === sel.slice(1);
  if (sel.startsWith('.')) return (node.attrs.class || '').split(/\s+/).includes(sel.slice(1));
  if (sel === '[data-act]') return 'data-act' in node.attrs;
  return false;
}

const GEN = '<!-- vinc:generated start v1 -->\n- concept: things\n<!-- vinc:generated end -->';
const DOC = `# My conventions\n\nprose before\n${GEN}\nprose after`;

async function mount({ text = DOC, remote = false, types = [], putOk = true, writable = true, admin = true } = {}) {
  const calls = [];
  globalThis.__conv = { remote, writable, admin, call: async (op, args) => {
    calls.push([op, args]);
    if (op === 'conventions') return { text, doc_id: 'doc:graph-md' };
    if (op === 'docPut') return { executed: putOk };
    if (op === 'conventionsBuild') return { executed: true, text: `rebuilt\n${GEN}\n` };
    if (op === 'typeReview') return { executed: true, count: types.length, rows: types };
    if (op === 'typeMerge') return { executed: true, decision: 'decision:type-merge-skip-into-task' };
    return {};
  } };
  const host = el(), sheet = { body: el(), foot: el(), close() {} };
  await mountConventions(host, sheet);
  const review = el('div', { id: 'types-review' });
  await mountTypeReview(review);
  return { host, sheet, review, calls, ops: () => calls.map((c) => c[0]) };
}

test('the generated block is shown read only and the prose around it is editable', async () => {
  const { host } = await mount();
  const head = host.querySelector('#conv-head');
  assert.equal(head.tag, 'textarea');
  assert.match(head.value, /prose before/);
  assert.doesNotMatch(head.value, /vinc:generated/);
  const gen = host.querySelector('.conv-gen');
  assert.equal(gen.tag, 'pre');
  assert.equal(gen.attrs['aria-readonly'], 'true');
  assert.match(gen.textContent, /concept: things/);
  assert.match(host.querySelector('#conv-tail').value, /prose after/);
  assert.equal(host.querySelectorAll('.conv-ta').length, 2);
});

test('a broken marker pair edits the whole file in one box', async () => {
  for (const text of [`a\n<!-- vinc:generated start -->\nb`, `${GEN}\n${GEN}`, `<!-- vinc:generated end -->\n<!-- vinc:generated start -->`]) {
    const { host } = await mount({ text });
    assert.equal(host.querySelector('.conv-gen'), null);
    assert.equal(host.querySelector('#conv-head').value, text);
    assert.ok(host.querySelector('.conv-warn'));
  }
});

test('rebuild saves the edited prose before it asks for a rebuild', async () => {
  const s = await mount();
  s.host.querySelector('#conv-head').value = '# My conventions\n\nnew sentence';
  await s.sheet.foot.querySelector('#conv-rebuild').click();
  const ops = s.ops().filter((o) => o === 'docPut' || o === 'conventionsBuild');
  assert.deepEqual(ops, ['docPut', 'conventionsBuild']);
  const put = s.calls.find((c) => c[0] === 'docPut')[1];
  assert.match(put[1], /new sentence/);
  assert.match(put[1], /vinc:generated start/);
  assert.equal(put[2], 'doc:graph-md');
});

test('rebuild does not run when the save fails', async () => {
  const s = await mount({ putOk: false });
  await s.sheet.foot.querySelector('#conv-rebuild').click();
  assert.ok(s.ops().includes('docPut'));
  assert.ok(!s.ops().includes('conventionsBuild'));
  assert.equal(s.sheet.foot.querySelector('#conv-status').textContent, 'saveFailed');
});

const TYPES = [{ name: 'skip', kind: 'node', paths: ['sync:dev-1', 'person'], first_seen: '2026-12-01T10:00:00Z',
  entities: 3, nearest: ['task'], rejected_before: false }];
const acts = (s) => s.review.querySelectorAll('[data-act]')
  .map((b) => [b.dataset.act, b.dataset.name]);

test('GRAPH.md keeps only a link to the review list on the Types screen, with its count', async () => {
  const s = await mount({ types: TYPES });
  const link = s.host.querySelector('#conv-ratify');
  assert.match(link.innerHTML, /pending:1/);
  assert.match(link.innerHTML, /openReview/);
  assert.equal(link.querySelectorAll('[data-act]').length, 0);
  let closed = 0; s.sheet.close = () => { closed++; };
  globalThis.location = { hash: '' };
  await link.querySelector('#conv-open-types').click();
  assert.equal(globalThis.location.hash, '#home/types/review');
  assert.equal(closed, 1);
});

test('the desktop lists proposed types with the review buttons', async () => {
  const local = await mount({ remote: false, types: TYPES });
  assert.match(local.review.innerHTML, /pending:1/);
  assert.deepEqual(acts(local), [['more', 'skip']]);
  assert.ok(local.ops().includes('typeReview'));
  assert.ok(!local.ops().includes('types'));
  assert.ok(!local.ops().includes('themes'));
});

test('on the web an admin gets the same list and buttons for the space theme', async () => {
  const web = await mount({ remote: true, types: TYPES, admin: true });
  const ratify = web.review;
  assert.match(ratify.innerHTML, /pending:1/);
  assert.doesNotMatch(ratify.innerHTML, /webOnly|adminOnly/);
  assert.ok(!web.ops().includes('themes'));
  assert.deepEqual(acts(web), [['more', 'skip']]);
});

test('on the web an editor sees the list without review buttons', async () => {
  const web = await mount({ remote: true, types: TYPES, admin: false });
  const ratify = web.review;
  assert.match(ratify.innerHTML, /pending:1/);
  assert.match(ratify.innerHTML, /skip/);
  assert.match(ratify.innerHTML, /adminOnly/);
  assert.deepEqual(acts(web), []);
});

test('a viewer sees GRAPH.md and the proposed list, with no write control', async () => {
  const s = await mount({ remote: true, writable: false, admin: false, types: TYPES });
  assert.match(s.host.innerHTML, /readOnlySpace/);
  const ratify = s.review;
  assert.match(ratify.innerHTML, /pending:1/);
  assert.match(ratify.innerHTML, /skip/);
  assert.deepEqual(acts(s), []);
  assert.equal(s.host.querySelectorAll('.conv-ta').length, 0);
  assert.equal(s.sheet.foot.innerHTML, '');
});

test('each row shows where the type came from, when, how many items use it and the close approved names', async () => {
  const { review } = await mount({ types: [...TYPES, { name: 'Again', kind: 'edge', paths: [], entities: 0, nearest: [],
    rejected_before: true }] });
  const html = review.innerHTML;
  assert.match(html, /pending:2/);
  assert.match(html, /came:P-sync, P-person/);
  assert.match(html, /firstSeen:2026-12-01/);
  assert.match(html, /uses:3/);
  assert.match(html, /near:task/);
  assert.match(html, /cameUnknown/);
  assert.match(html, /rejectedBefore/);
  assert.deepEqual(acts({ review }).filter((a) => a[1] === 'Again').map((a) => a[0]), ['more']);
});

test('a new type has no approve step, and the more menu holds rename, merge and retire', async () => {
  const m = await mount({ types: TYPES });
  assert.doesNotMatch(m.review.innerHTML, /ratify|approve/i);
  await m.review.querySelectorAll('[data-act]').find((b) => b.dataset.act === 'more').click();
  assert.deepEqual(globalThis.__menu.choices.map((c) => c.value), ['rename', 'merge', 'retire']);
  assert.ok(!m.ops().some((op) => op === 'typeRatify'));
});
