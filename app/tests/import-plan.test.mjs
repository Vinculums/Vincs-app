import assert from 'node:assert/strict';
import { test } from 'node:test';
import { loadTs } from './ts-load.mjs';

const plan = await loadTs('import-plan.ts');
const row = (over) => ({ kind: 'concept', ...over });
const tally = (nodes = 0, edges = 0, documents = 0) => ({ nodes, edges, documents });
const answer = (over = {}) => ({ executed: true, target: 'u', counts: { new: tally(1), changed: tally(), skipped: tally() },
  new: [row({ id: 'concept:a', title: 'A' })], changed: [], skipped: [], truncated: false, ...over });

test('uuid5 matches the RFC 4122 vector and stays deterministic per chunk key', async () => {
  const dns = '6ba7b810-9dad-11d1-80b4-00c04fd430c8';
  assert.equal(await plan.uuid5(dns, 'python.org'), '886313e1-3b8a-5372-9b90-0c9aee199e5d');
  const id = plan.newImportId();
  const a = await plan.chunkOperationId(id, 'p0:0');
  assert.equal(a, await plan.chunkOperationId(id, 'p0:0'));
  assert.notEqual(a, await plan.chunkOperationId(id, 'p0:1'));
  assert.match(a, /^[0-9a-f]{8}-[0-9a-f]{4}-5[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/);
  assert.equal(await plan.chunkOperationId(undefined, 'p0:0'), undefined);
});

test('preview chunks add up and the lists stay capped', () => {
  const total = plan.emptyPreview();
  plan.addPreview(total, answer());
  plan.addPreview(total, answer({ counts: { new: tally(0, 2), changed: tally(1), skipped: tally(0, 0, 1) },
    new: [], changed: [row({ id: 'concept:b', fields: ['title'], role_fields: ['gates'] })],
    skipped: [{ id: 'd1', kind: 'document', reason: 'exists' }] }));
  assert.deepEqual(plan.totals(total), { new: 3, changed: 1, skipped: 1 });
  assert.deepEqual(total.counts.new, tally(1, 2));
  const big = plan.emptyPreview();
  plan.addPreview(big, answer({ new: Array.from({ length: 200 }, (_, i) => row({ id: `n${i}` })) }));
  plan.addPreview(big, answer({ new: [row({ id: 'late' })] }));
  assert.equal(big.new.length, plan.LIST_CAP);
  assert.equal(big.truncated, true);
  assert.equal(plan.replaceIdsFrom(big), undefined, 'a truncated list cannot name the ids to replace');
});

test('replace ids name the changed nodes and edges the person saw, and never documents', () => {
  const p = plan.emptyPreview();
  plan.addPreview(p, answer({ changed: [row({ id: 'concept:b' }), { kind: 'edge', edge: 'a|relates_to|b' },
    { kind: 'document', id: 'dX' }] }));
  assert.deepEqual(plan.replaceIdsFrom(p), ['concept:b', 'a|relates_to|b']);
});

test('landing sums chunks, counts replays and keeps skips', () => {
  const l = plan.emptyLanding();
  const chunk = { executed: true, landed: { created_ids: ['x'], replaced_ids: [], skipped: 2,
    nodes: { created: 1, replaced: 0, skipped: 2 }, edges: { created: 0, replaced: 0, skipped: 0 },
    documents: { created: 0, replaced: 0, skipped: 0 } } };
  plan.addLanding(l, chunk);
  plan.addLanding(l, { ...chunk, replayed: true });
  plan.addLanding(l, { executed: true, replayed: true });
  assert.equal(l.nodes.created, 2); assert.equal(l.skipped, 4); assert.equal(l.replayed, 2);
  assert.deepEqual(plan.landedTotals(l), { created: 2, replaced: 0, skipped: 4 });
});

test('failures: read only and old servers are told apart from real errors', () => {
  assert.equal(plan.classifyFailure({ status: 403, code: 'forbidden' }), 'readonly');
  assert.equal(plan.classifyFailure({ status: 401, reason: 'key_readonly' }), 'readonly');
  assert.equal(plan.classifyFailure({ status: 401, reason: 'team_role_required' }), 'readonly');
  assert.equal(plan.classifyFailure({ status: 401, body: { error: { code: 'not_authenticated', extra: { reason: 'key_readonly' } } } }), 'readonly');
  assert.equal(plan.classifyFailure({ status: 403, code: 'csrf_failed' }), 'error');
  assert.equal(plan.classifyFailure({ status: 404 }), 'unsupported');
  assert.equal(plan.classifyFailure({ status: 400, message: 'unsupported proxy op: import-preview' }), 'unsupported');
  assert.equal(plan.classifyFailure({ status: 200, code: 'unsupported_pack' }), 'error');
  assert.equal(plan.classifyFailure(new Error('boom')), 'error');
});

test('edge chunks declare only the pack nodes they touch, and split before the id cap', () => {
  const declared = plan.packNodeIds({ fragment: { nodes: [{ id: 'a' }, { id: ' b ' }, { id: 'c' }] } });
  assert.deepEqual([...declared], ['a', 'b', 'c']);
  const edges = [{ from: 'a', to: 'z' }, { from: 'b', to: 'a' }];
  assert.deepEqual(plan.declaredFor(edges, declared).sort(), ['a', 'b']);
  const chunk = { stage: 'edges', count: 2, pack: { vinc_pack: 1, fragment: { nodes: [], edges } } };
  const [one] = plan.previewRequests(chunk, declared);
  assert.deepEqual(one.declared_ids.sort(), ['a', 'b']);
  const many = Array.from({ length: 6 }, (_, i) => ({ from: `n${i}`, to: `m${i}` }));
  const ids = new Set(many.flatMap((e) => [e.from, e.to]));
  const small = plan.previewRequests({ stage: 'edges', count: 6, pack: { fragment: { nodes: [], edges: many } } }, ids);
  assert.equal(small.length, 1);
  const nodes = { stage: 'nodes', count: 25, pack: { fragment: { nodes: Array.from({ length: 25 }, (_, i) => ({ id: `n${i}` })), edges: [] } } };
  assert.deepEqual(plan.splitForPreview(nodes, 10).map((c) => c.count), [10, 10, 5]);
});
