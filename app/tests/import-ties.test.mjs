import assert from 'node:assert/strict';
import { test } from 'node:test';
import { loadTs, tsUrl } from './ts-load.mjs';

const ties = await loadTs('import-ties.ts', { './share-docs': await tsUrl('share-docs.ts', {}) });

const sug = (id, title = id, score = 1, extra = {}) =>
  ({ id, title, domain: 'd', shared_tags: [], score, reason: 'same_domain', ...extra });
const ok = (suggestions) => ({ executed: true, suggestions });
const ids = (n) => Array.from({ length: n }, (_, i) => `concept:c${i}`);

test('only real concepts count: kinds, document mirrors and repeats are dropped, and twelve is the cap', () => {
  const picked = ties.conceptIds(['concept:a', 'decision:d', 'concept:doc.x', 'concept:a', ' concept:b ', 7, null, 'record:r']);
  assert.deepEqual(picked, ['concept:a', 'concept:b']);
  assert.equal(ties.conceptIds(ids(40)).length, 12);
  assert.deepEqual(ties.conceptIds(ids(40)), ids(12));
  assert.deepEqual(ties.conceptIds([]), []);
});

test('at most two calls run at a time and every concept is asked once', async () => {
  let live = 0, peak = 0;
  const seen = [];
  const ask = async (id) => {
    seen.push(id); live++; peak = Math.max(peak, live);
    await new Promise((r) => setTimeout(r, 5));
    live--;
    return ok([]);
  };
  const out = await ties.gatherTies(ids(30), ask);
  assert.equal(peak, 2);
  assert.deepEqual([...seen].sort(), [...ids(12)].sort());
  assert.equal(out.asked, 12);
  assert.equal(out.failed, 0);
});

test('the top three per concept are kept, in the order the server ranked them', async () => {
  const ask = async () => ok([sug('concept:x1'), sug('concept:x2'), sug('concept:x3'), sug('concept:x4'), sug('concept:x5')]);
  const out = await ties.gatherTies(['concept:a'], ask);
  assert.deepEqual(out.pairs.map((p) => p.to), ['concept:x1', 'concept:x2', 'concept:x3']);
  assert.ok(out.pairs.every((p) => p.from === 'concept:a'));
});

test('A to B and B to A are one pair, whatever order the answers arrive in', async () => {
  const answers = {
    'concept:a': ok([sug('concept:b', 'B title', 4), sug('concept:z', 'Z', 1)]),
    'concept:b': ok([sug('concept:a', 'A title', 4), sug('concept:y', 'Y', 1)]),
  };
  const ask = async (id) => {
    await new Promise((r) => setTimeout(r, id === 'concept:a' ? 20 : 1));
    return answers[id];
  };
  const out = await ties.gatherTies(['concept:a', 'concept:b'], ask, { titles: { 'concept:a': 'A title', 'concept:b': 'B title' } });
  assert.deepEqual(out.pairs.map((p) => [p.from, p.to]),
    [['concept:a', 'concept:b'], ['concept:a', 'concept:z'], ['concept:b', 'concept:y']]);
  assert.equal(out.pairs[0].fromTitle, 'A title');
  assert.equal(out.pairs[0].toTitle, 'B title');
});

test('a concept never ties to itself and a missing title falls back to its id', async () => {
  const ask = async () => ok([sug('concept:a'), sug('concept:grant-committee', '')]);
  const out = await ties.gatherTies(['concept:a'], ask);
  assert.deepEqual(out.pairs.map((p) => p.to), ['concept:grant-committee']);
  assert.equal(out.pairs[0].fromTitle, 'a');
  assert.equal(out.pairs[0].toTitle, 'grant committee');
});

test('a failed or refused call is counted, never thrown, and the others still count', async () => {
  const ask = async (id) => {
    if (id === 'concept:c0') throw new Error('boom');
    if (id === 'concept:c1') return { executed: false, error: 'old server' };
    if (id === 'concept:c2') return undefined;
    return ok([sug('concept:t')]);
  };
  const out = await ties.gatherTies(ids(5), ask);
  assert.equal(out.failed, 3);
  assert.equal(out.asked, 5);
  assert.equal(out.pairs.length, 2);
  const all = await ties.gatherTies(ids(3), async () => { throw new Error('down'); });
  assert.deepEqual([all.pairs.length, all.failed, all.asked], [0, 3, 3]);
  const none = await ties.gatherTies(ids(3), async () => ok([]));
  assert.deepEqual([none.pairs.length, none.failed, none.asked], [0, 0, 3]);
});

test('nothing is asked once the view is gone', async () => {
  let calls = 0;
  let gone = false;
  const ask = async () => { calls++; gone = true; return ok([]); };
  await ties.gatherTies(ids(12), ask, { cancelled: () => gone });
  assert.ok(calls <= 2, `asked ${calls} times after the view closed`);
  assert.equal((await ties.gatherTies([], ask)).asked, 0);
});

test('accepting writes relates_to edges only, with no nodes and no import mode', () => {
  const pairs = [
    { from: 'concept:a', to: 'concept:b', fromTitle: 'A', toTitle: 'B', score: 1, reason: '', sharedTags: [] },
    { from: 'concept:a', to: 'concept:c', fromTitle: 'A', toTitle: 'C', score: 1, reason: '', sharedTags: [] },
  ];
  assert.deepEqual(ties.tieFragment(pairs, 'tenant:local'), {
    owner: 'tenant:local',
    edges: [{ type: 'relates_to', from: 'concept:a', to: 'concept:b' }, { type: 'relates_to', from: 'concept:a', to: 'concept:c' }],
  });
  const bare = ties.tieFragment(pairs.slice(0, 1));
  assert.deepEqual(Object.keys(bare), ['edges']);
});

test('titles come from the files that were imported', () => {
  const titles = ties.titlesOfItems([
    { kind: 'pack', pack: { fragment: { nodes: [{ id: 'concept:a', title: 'Alpha' }, { id: 'concept:b' }] } } },
    { kind: 'fragment', fragment: { nodes: [{ id: 'concept:c', title: ' Gamma ' }] } },
    { kind: 'doc' },
  ]);
  assert.deepEqual(titles, { 'concept:a': 'Alpha', 'concept:c': 'Gamma' });
});
