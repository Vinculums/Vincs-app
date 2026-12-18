import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { loadTs } from './ts-load.mjs';

const { KEYWORDS, formatViewUrl, parseViewUrl, viewAddress, absoluteViewUrl } = await loadTs('view-url.ts');

const TABLE = JSON.parse(await readFile(new URL('./fixtures/view-url-table.json', import.meta.url), 'utf8'));
const MIRROR = await readFile(new URL('../../vinc_mcp/viewurl.py', import.meta.url), 'utf8');

const normalize = ({ sel, depth }) => {
  const out = { kind: sel.kind, scope: [], node: '', doc: '', ids: [], depth };
  if (sel.kind === 'domains') out.scope = sel.domains;
  if (sel.kind === 'ids') out.ids = sel.ids;
  if (sel.kind === 'node') { out.node = sel.id; out.scope = sel.domains ?? []; }
  if (sel.kind === 'doc') { out.doc = sel.id; out.scope = sel.domains ?? []; }
  if (sel.kind === 'read') {
    out.node = sel.id; out.doc = sel.doc ?? ''; out.scope = sel.domains ?? [];
    if (!out.doc) out.kind = 'node';
  }
  return out;
};

const grammarForms = () => {
  const body = MIRROR.split('GRAMMAR: tuple[str, ...] = (')[1].split('\n)')[0];
  return [...body.matchAll(/^\s*"([^"]+)",$/gm)].map((m) => m[1]);
};

test('the reserved words are the five the mirror reserves', () => {
  assert.deepEqual([...KEYWORDS], ['trace', 'ids', 'doc', 'read', 'as']);
  const mirror = MIRROR.match(/_KEYWORDS = \(([^)]*)\)/)[1].match(/"([^"]+)"/g).map((w) => w.slice(1, -1));
  assert.deepEqual(mirror, [...KEYWORDS]);
});

test('every row of the shared table parses to the same scope, target and depth', () => {
  assert.ok(TABLE.length > 40);
  for (const want of TABLE) {
    assert.deepEqual(normalize(parseViewUrl(want.url)), {
      kind: want.kind, scope: want.scope, node: want.node, doc: want.doc, ids: want.ids, depth: want.depth,
    }, want.url);
  }
});

test('every form the mirror pins as GRAMMAR is in the table and reads to a selection', () => {
  const forms = grammarForms();
  assert.ok(forms.length >= 20);
  const urls = new Set(TABLE.map((r) => r.url));
  for (const form of forms) {
    assert.ok(urls.has(form), `table is missing GRAMMAR form ${form}`);
    const want = TABLE.find((r) => r.url === form);
    const got = parseViewUrl(form);
    if (form !== '#view' && want.kind !== 'all') assert.notEqual(got.sel.kind, 'all', form);
  }
});

test('the three scoped forms read a scope and a target', () => {
  assert.deepEqual(parseViewUrl('#view/vinc%2Feng/trace/concept%3Ax/d2').sel,
    { kind: 'node', id: 'concept:x', domains: ['vinc/eng'] });
  assert.deepEqual(parseViewUrl('#view/vinc%2Feng/doc/vinc.spec.x').sel,
    { kind: 'doc', id: 'vinc.spec.x', domains: ['vinc/eng'] });
  assert.deepEqual(parseViewUrl('#view/vinc%2Feng/read/concept%3Ax/vinc.spec.x').sel,
    { kind: 'read', id: 'concept:x', doc: 'vinc.spec.x', domains: ['vinc/eng'] });
  assert.deepEqual(parseViewUrl('#view/vinc%2Feng/read/concept%3Ax').sel,
    { kind: 'read', id: 'concept:x', domains: ['vinc/eng'] });
});

test('read without a scope reads as a read target', () => {
  assert.deepEqual(parseViewUrl('#view/read/concept%3Ax/doc-1').sel,
    { kind: 'read', id: 'concept:x', doc: 'doc-1' });
  assert.deepEqual(parseViewUrl('#view/read/concept%3Ax').sel, { kind: 'read', id: 'concept:x' });
  assert.equal(parseViewUrl('#view/read/concept%3Ax/doc-1/d3/as/2d').depth, 3);
  assert.equal(parseViewUrl('#view/read').sel.kind, 'all');
});

test('a first segment that is not reserved and has no boundary is still a topic list', () => {
  for (const url of ['#view/vinc/engineering', '#view/a/trace', '#view/a/doc', '#view/a/read',
    '#view/a/trace/x/y', '#view/a/read/n/d/e', '#view/a/trace/']) {
    assert.equal(parseViewUrl(url).sel.kind, 'domains', url);
  }
  assert.deepEqual(parseViewUrl('#view/vinc/engineering').sel,
    { kind: 'domains', domains: ['vinc/engineering'] });
});

test('format then parse round-trips scope plus node, doc and read', () => {
  const topics = ['vinc', '한글', '한글/주제', 'vinc/engineering', 'a b', 'q?x#y', 'ünï'];
  for (const topic of topics) {
    for (const sel of [
      { kind: 'node', id: 'concept:x', domains: [topic] },
      { kind: 'doc', id: 'vinc.spec.dataplane', domains: [topic] },
      { kind: 'read', id: 'concept:한글', doc: 'vinc.spec.dataplane', domains: [topic] },
      { kind: 'read', id: 'concept:x', domains: [topic] },
    ]) {
      for (const opts of [{}, { depth: 2 }, { depth: 1, viewpoint: 'timeline' }]) {
        const url = formatViewUrl(sel, opts);
        const back = parseViewUrl(url);
        assert.deepEqual(back.sel, sel, url);
        assert.equal(back.depth, opts.depth ?? 0, url);
        assert.equal(back.viewpoint, opts.viewpoint ?? '', url);
      }
    }
  }
});

test('a topic with a slash is written as one encoded segment', () => {
  assert.equal(formatViewUrl({ kind: 'node', id: 'concept:x', domains: ['vinc/engineering'] }),
    '#view/vinc%2Fengineering/trace/concept%3Ax');
  assert.equal(formatViewUrl({ kind: 'doc', id: 'doc-1', domains: ['한글/주제'] }),
    '#view/%ED%95%9C%EA%B8%80%2F%EC%A3%BC%EC%A0%9C/doc/doc-1');
  assert.equal(formatViewUrl({ kind: 'read', id: 'concept:x', doc: 'doc-1', domains: ['vinc/engineering'] }, { depth: 1 }),
    '#view/vinc%2Fengineering/read/concept%3Ax/doc-1/d1');
});

test('a scope list round-trips as a comma list', () => {
  const sel = { kind: 'node', id: 'concept:x', domains: ['a', 'b/c'] };
  assert.equal(formatViewUrl(sel), '#view/a,b%2Fc/trace/concept%3Ax');
  assert.deepEqual(parseViewUrl(formatViewUrl(sel)).sel, sel);
});

test('formatting without a scope writes the old forms unchanged', () => {
  assert.equal(formatViewUrl({ kind: 'node', id: 'concept:x' }, { depth: 2 }), '#view/trace/concept%3Ax/d2');
  assert.equal(formatViewUrl({ kind: 'node', id: 'concept:x', domains: [] }), '#view/trace/concept%3Ax');
  assert.equal(formatViewUrl({ kind: 'doc', id: 'doc-1' }), '#view/doc/doc-1');
  assert.equal(formatViewUrl({ kind: 'read', id: 'concept:x' }), '#view/read/concept%3Ax');
  assert.equal(formatViewUrl({ kind: 'read', id: 'concept:x', doc: 'doc-1' }), '#view/read/concept%3Ax/doc-1');
  assert.equal(formatViewUrl({ kind: 'domains', domains: ['a', 'b'] }, { depth: 3 }), '#view/a,b/d3');
  assert.equal(formatViewUrl({ kind: 'ids', ids: ['a', 'b'] }), '#view/ids/a,b');
});

test('a scope equal to a reserved word is left out', () => {
  for (const word of KEYWORDS) {
    for (const [sel, want] of [
      [{ kind: 'node', id: 'concept:x', domains: [word] }, '#view/trace/concept%3Ax'],
      [{ kind: 'doc', id: 'doc-1', domains: [word] }, '#view/doc/doc-1'],
      [{ kind: 'read', id: 'concept:x', doc: 'doc-1', domains: [word] }, '#view/read/concept%3Ax/doc-1'],
      [{ kind: 'node', id: 'concept:x', domains: ['vinc', word] }, '#view/trace/concept%3Ax'],
    ]) {
      const url = formatViewUrl(sel);
      assert.equal(url, want, `${word}: ${url}`);
      const back = parseViewUrl(url).sel;
      assert.equal(back.domains, undefined, url);
      assert.equal(back.id, sel.id, url);
    }
  }
  assert.equal(formatViewUrl({ kind: 'node', id: 'x', domains: ['docs'] }), '#view/docs/trace/x');
  assert.equal(formatViewUrl({ kind: 'node', id: 'x', domains: ['Trace'] }), '#view/Trace/trace/x');
});

test('an address for the assistant never carries a scope', () => {
  globalThis.location = { origin: 'https://vincs.io', pathname: '/app/' };
  try {
    const scoped = ['vinc/engineering', 'a'];
    const cases = [
      [{ kind: 'node', id: 'concept:x', domains: scoped }, { depth: 1 },
        'https://vincs.io/app/?space=personal#view/trace/concept%3Ax/d1'],
      [{ kind: 'doc', id: 'doc-1', domains: scoped }, {},
        'https://vincs.io/app/?space=personal#view/doc/doc-1'],
      [{ kind: 'read', id: 'concept:x', doc: 'doc-1', domains: scoped }, { depth: 2, viewpoint: '2d' },
        'https://vincs.io/app/?space=personal#view/read/concept%3Ax/doc-1/d2/as/2d'],
      [{ kind: 'node', id: 'concept:x' }, { depth: 1 },
        'https://vincs.io/app/?space=personal#view/trace/concept%3Ax/d1'],
    ];
    for (const [sel, opts, want] of cases) {
      const got = absoluteViewUrl(sel, opts, 'personal');
      assert.equal(got, want);
      assert.ok(!got.includes('vinc%2Fengineering') && !got.includes('/a/'), got);
      assert.equal(parseViewUrl(got).sel.domains, undefined, got);
    }
    assert.equal(absoluteViewUrl({ kind: 'domains', domains: ['a'] }, {}, 'personal'),
      'https://vincs.io/app/?space=personal#view/a');
  } finally {
    delete globalThis.location;
  }
});

test('the address builder still carries the space before the hash', () => {
  const url = viewAddress('https://vincs.io/app/', 'personal',
    { kind: 'node', id: 'concept:x', domains: ['vinc'] }, { depth: 1 });
  assert.equal(url, 'https://vincs.io/app/?space=personal#view/vinc/trace/concept%3Ax/d1');
});
