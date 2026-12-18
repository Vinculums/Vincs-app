import assert from 'node:assert/strict';
import { test } from 'node:test';
import { readFile } from 'node:fs/promises';
import ts from 'typescript';

const url = (js) => `data:text/javascript;base64,${Buffer.from(js).toString('base64')}`;
const src = ts.transpileModule(await readFile(new URL('../src/ask.ts', import.meta.url), 'utf8'),
  { compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 } }).outputText;
const nodeBody = ts.transpileModule(await readFile(new URL('../src/node-body.ts', import.meta.url), 'utf8'),
  { compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 } }).outputText;
const stubs = {
  './node-body': nodeBody,
  './api': `export const cfg = { owner: 'o' };
    export const api = { brief: (q, n, o) => globalThis.__ask.brief(q, n, o),
      search: () => { throw new Error('Ask must not call search'); },
      nodeContext: (owner, id, n) => globalThis.__ask.context(id, n) };`,
  './copy': `export const COPY = { ui: { ask: new Proxy({}, { get: (o, k) => typeof k === 'string'
    ? (k === 'relTag' ? {} : (...a) => k + a.join(' ')) : undefined }) } };`,
  './components': `export const esc = (s) => String(s ?? '').replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
    export const openSheet = () => ({ body: {}, close() {} });
    export const armsNotice = (res) => res && res.vector_note ? { text: 'arms:' + res.vector_note } : null;`,
  './search-open': 'export const openNodeHere = (id) => { (globalThis.__opened ||= []).push(id); };',
  './vinc-loaders.js': 'export const loaderInline = (s) => s;',
};

const store = new Map();
globalThis.localStorage = { getItem: (k) => store.get(k) ?? null, setItem: (k, v) => store.set(k, String(v)) };
globalThis.requestAnimationFrame = () => 0;

let fresh = 0;
let panel;
let picks = [];
async function loadAsk() {
  let js = src;
  for (const [from, to] of Object.entries(stubs)) js = js.replace(JSON.stringify(from), JSON.stringify(url(to)));
  const mod = await import(url(`${js}\n// ${fresh++}`));
  picks = [];
  panel = { hidden: true, innerHTML: '', querySelector: () => null,
    querySelectorAll: (sel) => sel === '[data-pick]' ? picks : [] };
  mod.initAsk(panel, () => {});
  return mod;
}
async function ask(q, answer, contexts = {}) {
  store.clear();
  const seen = [];
  const calls = [];
  globalThis.__ask = {
    brief: async (...args) => { calls.push(args); return typeof answer === 'function' ? answer(...args) : answer; },
    context: async (id) => { seen.push(id); return contexts[id] ?? { title: id }; },
  };
  const mod = await loadAsk();
  await mod.askSubmit(q);
  const turns = JSON.parse(store.get('vinc.ask.log'));
  return { mod, card: turns.at(-1).card, turn: turns.at(-1), seen, calls };
}
const cand = (id, title) => ({ id, title, domain: 'd', hit_tokens: 0, title_tokens: 0 });
const resolved = (node, extra = {}) => ({ kind: 'brief', executed: true, status: 'resolved',
  node: { domain: 'd', valid_until: '', ...node }, one_liner: '', body_src: 'none', body_cite: '',
  excerpts: [], links: { items: [], degree: 0, attached: 0 }, candidates: [], ...extra });

test('Ask asks brief once with the question and the excerpt budget, never search', async () => {
  const { calls } = await ask('what is vinc', { executed: true, status: 'none', candidates: [] });
  assert.deepEqual(calls, [['what is vinc', 3, {}]]);
});

test('a resolved brief is the answer card, built without another node context round trip', async () => {
  const items = Array.from({ length: 9 }, (_, i) => ({ id: `r${i}`, title: `R${i}`, type: 'RELATES_TO',
    dir: 'out', evidence: i % 2 === 0, confidence: (9 - i) / 10 }));
  const { card, seen } = await ask('payment failure', resolved(
    { id: 'concept:b', title: 'Payment failure', domain: 'pay', valid_until: '2026-01-01' },
    { one_liner: 'from the doc', body_src: 'doc', body_cite: 'Doc · 2',
      links: { items, degree: 7, attached: 2 } }));
  assert.deepEqual(seen, []);
  assert.equal(card.kind, 'answer');
  assert.deepEqual([card.id, card.title, card.domain, card.ended], ['concept:b', 'Payment failure', 'pay', '2026-01-01']);
  assert.deepEqual([card.body, card.bodySrc, card.bodyCite], ['from the doc', 'doc', 'Doc · 2']);
  assert.deepEqual(card.related.map((r) => r.id), ['r0', 'r1', 'r2', 'r3', 'r4', 'r5']);
  assert.equal(card.relatedTotal, 9);
  assert.deepEqual([card.degree, card.attached], [7, 2]);
});

test('choose shows every server candidate in server order and opens none', async () => {
  const candidates = ['e', 'c', 'a', 'd', 'b'].map((id) => cand(id, id.toUpperCase()));
  const { card, seen } = await ask('which', { executed: true, status: 'choose', candidates });
  assert.equal(card.kind, 'choose');
  assert.deepEqual(card.options.map((o) => o.id), ['e', 'c', 'a', 'd', 'b']);
  assert.deepEqual(seen, []);
});

test('token counts on candidates never turn a choose into an answer', async () => {
  const candidates = [{ ...cand('a', 'A'), hit_tokens: 3, title_tokens: 3 }, cand('b', 'B')];
  const { card } = await ask('what about a', { executed: true, status: 'choose', candidates });
  assert.equal(card.kind, 'choose');
});

test('none says nothing matched', async () => {
  const { card } = await ask('nothing here', { executed: true, status: 'none', candidates: [] });
  assert.deepEqual(card, { kind: 'none', query: 'nothing here' });
});

test('a brief that did not execute is a failure, not an empty answer', async () => {
  const { card } = await ask('x', { executed: false, status: 'none', candidates: [], note: 'no reachable store' });
  assert.deepEqual(card, { kind: 'error' });
});

test('the validity note and the arms notice are kept on the turn and drawn escaped', async () => {
  const { turn } = await ask('old claim', resolved({ id: 'concept:o', title: 'Old' },
    { validity_note: 'this claim is historical, not current; superseded by <b>x</b>', vector_note: 'down' }));
  assert.equal(turn.validity, 'this claim is historical, not current; superseded by <b>x</b>');
  assert.equal(turn.note, 'arms:down');
  assert.match(panel.innerHTML, /superseded by &lt;b&gt;x&lt;\/b&gt;/);
  assert.doesNotMatch(panel.innerHTML, /<b>x<\/b>/);
  assert.match(panel.innerHTML, /arms:down/);
});

test('a picked chip still opens its node through node context', async () => {
  const { mod } = await ask('which', { executed: true, status: 'choose', candidates: [cand('domain:pay', 'Pay')] });
  const handlers = [];
  picks.push({ dataset: { pick: 'domain:pay', title: 'Pay' }, textContent: 'Pay',
    addEventListener: (t, f) => handlers.push(f) });
  await mod.askSubmit('again');
  const seen = [];
  globalThis.__ask.context = async (id) => { seen.push(id); return { title: 'Pay', one_liner: 'the pay area' }; };
  await handlers.at(-1)();
  const card = JSON.parse(store.get('vinc.ask.log')).at(-1).card;
  assert.deepEqual(seen, ['domain:pay']);
  assert.deepEqual([card.kind, card.id, card.body], ['answer', 'domain:pay', 'the pay area']);
});

async function pick(ctx) {
  store.clear();
  globalThis.__ask = { brief: async () => ({ executed: true, status: 'choose', candidates: [cand('n', 'N')] }),
    context: async () => ctx };
  const mod = await loadAsk();
  const handlers = [];
  picks.push({ dataset: { pick: 'n', title: 'N' }, textContent: 'N', addEventListener: (t, f) => handlers.push(f) });
  await mod.askSubmit('x');
  await handlers.at(-1)();
  return { card: JSON.parse(store.get('vinc.ask.log')).at(-1).card };
}

test('with no one-liner the body is quoted from props, named keys first, then the longest', async () => {
  const named = await pick({ title: 'N', one_liner: '', props: { other: 'a much longer sentence than the note', note: 'the note' } });
  assert.equal(named.card.body, 'the note');
  assert.equal(named.card.bodySrc, 'props');
  const longest = await pick({ title: 'N', props: { a: 'short', b: 'twelve chars', c: 'this one is the longest value' } });
  assert.equal(longest.card.body, 'this one is the longest value');
  const oneLiner = await pick({ title: 'N', one_liner: 'stated', props: { note: 'the note' } });
  assert.equal(oneLiner.card.bodySrc, 'one_liner');
  const excerpt = await pick({ title: 'N', props: { a: 'too short' },
    excerpts: [{ excerpt: 'from the doc', doc_title: 'Doc', section: '2' }] });
  assert.deepEqual([excerpt.card.body, excerpt.card.bodySrc, excerpt.card.bodyCite], ['from the doc', 'doc', 'Doc · 2']);
  const spec = await pick({ title: 'The title is the claim', props: { encoder: 'intfloat/multilingual-e5-base int8 onnx, batch 16' } });
  assert.deepEqual([spec.card.body, spec.card.bodySrc], ['The title is the claim', 'title']);
});

test('related nodes stop at six and the total is kept', async () => {
  const items = Array.from({ length: 9 }, (_, i) => ({ id: `r${i}`, title: `R${i}`, confidence: i / 10 }));
  const { card } = await pick({ title: 'N', links: { items } });
  assert.equal(card.related.length, 6);
  assert.equal(card.relatedTotal, 9);
  assert.equal(card.related[0].id, 'r8');
});

test('the log keeps the last 60 turns', async () => {
  store.clear();
  const old = Array.from({ length: 70 }, (_, i) => ({ role: 'you', at: i, text: `q${i}` }));
  store.set('vinc.ask.log', JSON.stringify(old));
  globalThis.__ask = { brief: async () => ({ executed: true, status: 'none', candidates: [] }), context: async () => ({}) };
  const mod = await loadAsk();
  await mod.askSubmit('one more');
  const kept = JSON.parse(store.get('vinc.ask.log'));
  assert.equal(kept.length, 60);
  assert.equal(kept.at(-1).card.kind, 'none');
  assert.equal(kept.at(-2).text, 'one more');
  assert.equal(kept[0].text, 'q12');
});

test('a node chip inside an ask card opens through the current view, not the graph', async () => {
  store.clear();
  globalThis.__ask = { brief: async () => resolved({ id: 'concept:x', title: 'X' }), context: async () => ({ title: 'X' }) };
  const mod = await loadAsk();
  const handlers = [];
  const go = { dataset: { go: 'concept:x' }, addEventListener: (t, f) => handlers.push(f) };
  panel.querySelectorAll = (sel) => sel === '[data-go]' ? [go] : sel === '[data-pick]' ? picks : [];
  globalThis.__opened = [];
  await mod.askSubmit('x');
  handlers.at(-1)();
  assert.deepEqual(globalThis.__opened, ['concept:x']);
});
