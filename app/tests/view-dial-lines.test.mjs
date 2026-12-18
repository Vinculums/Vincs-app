import test from 'node:test';
import assert from 'node:assert/strict';
import { loadDial, DIAL_DATA } from './helpers/dial-fixture.mjs';
import { loadTs } from './ts-load.mjs';

const { T, M, W, F, L, S, D, N } = await loadDial();
const t = T.initialTime('2026-12-10');
const m = M.dialModel(DIAL_DATA);

const R = { about: 'about', attached: 'att', attachedDer: 'att-der', supersedes: 'sup', derives: 'der', related: 'rel', first: 'first', returns: 'ret', types: 'types', subclass: 'sub' };
const nb = (mm, id) => N.neighbours(mm, id, t, R).map((x) => `${x.id}:${x.rel}:${x.ty}:${x.up}`).sort();

test('at rest nothing is selected', () => {
  assert.equal(W.initialDial(m, t).sel, null);
  assert.deepEqual(L.HOPS, [1, 2, 3]);
});

test('one hop of a decision: about, attached record and a meaning relation, each with its kind', () => {
  assert.deepEqual(nb(m, 'x6'), ['bge-m3-ko:rel:RELATED:null', 'onnx:about:ABOUT:null', 'q1:att:ATTACH:x6']);
});

test('a derives_from attachment, a derivation and a replacement point from the older end', () => {
  const data = { nodes: [...DIAL_DATA.nodes, { id: 'q9', k: 'record', t: 'q9' }], edges: [...DIAL_DATA.edges, ['q9', 'x6', 'ATTACHES_TO', 'derives_from'], ['x2', 'x1', 'SUPERSEDES']] };
  const mm = M.dialModel(data);
  assert.ok(nb(mm, 'x6').includes('q9:att-der:ATTACH_DER:x6'));
  assert.ok(nb(mm, 'x1').includes('x2:sup:SUPERSEDES:x1'), 'the bead runs from the old version to the new one');
  assert.ok(nb(m, 'bge-m3').includes('bge-m3-ko:der:DERIVES:bge-m3'));
});

test('an entity reaches its classes through types, not through a stored edge', () => {
  assert.ok(nb(m, 'initech').includes('concept:type.customer:types:TYPES:null'));
  assert.ok(nb(m, 'initech').includes('concept:type.supplier:types:TYPES:null'));
  assert.ok(nb(m, 'concept:type.customer').includes('concept:type.party:sub:INHERITS:concept:type.party'));
});

test('MENTIONS GOVERNS PATH_PARENT_OF IN_DOMAIN PARENT_OF CROSSES TYPED and CONNECTS are never a line', () => {
  const hid = ['MENTIONS', 'GOVERNS', 'PATH_PARENT_OF', 'IN_DOMAIN', 'PARENT_OF', 'CROSSES', 'TYPED', 'CONNECTS'];
  const data = { nodes: [...DIAL_DATA.nodes, { id: 'h1', k: 'concept', t: 'h' }], edges: hid.map((k) => ['x9', 'h1', k]) };
  assert.deepEqual(N.neighbours(M.dialModel(data), 'x9', t, R), []);
});

test('a node not yet valid on the as-of day is no neighbour', () => {
  const data = { nodes: [...DIAL_DATA.nodes], edges: [...DIAL_DATA.edges, ['x9', 'c1', 'ABOUT']] };
  assert.deepEqual(nb(M.dialModel(data), 'c1'), [], 'x9 starts on 2026-12-20');
});

test('bridges: a node lists the bridges that end on it, a bridge lists its ends', () => {
  const data = { nodes: [...DIAL_DATA.nodes, { id: 'b1', k: 'bridge', t: 'b1' }, { id: 'c2', k: 'concept', t: 'c2' }], edges: [...DIAL_DATA.edges, ['b1', 'c1', 'CONNECTS'], ['b1', 'c2', 'CONNECTS']] };
  const mm = M.dialModel(data);
  assert.deepEqual(N.bridgesOf(mm, 'c1', t).map((b) => b.id), ['b1']);
  assert.deepEqual(N.bridgeEnds(mm, 'b1'), ['c1', 'c2']);
});

const dec = (id, ct, extra = {}) => ({ id, k: 'decision', t: id, ct, ...extra });
test('seed: newest live decision in 30 days pointing at a class or entity', () => {
  const s = S.seedOf(m, t);
  assert.equal(s.id, 'x6'); assert.equal(s.why, 'recent');
});

test('seed: same day ties go to more lines crossing the boundary', () => {
  const data = { nodes: [...DIAL_DATA.nodes, dec('y1', '2026-12-09'), dec('y2', '2026-12-09')],
    edges: [...DIAL_DATA.edges, ['y1', 'acme', 'ABOUT'], ['y2', 'acme', 'ABOUT'], ['y2', 'hooli', 'ABOUT']] };
  const mm = M.dialModel(data);
  assert.equal(S.crossCount(mm, 'y2'), 2);
  assert.equal(S.seedOf(mm, t).id, 'y2');
});

test('seed fallbacks: any linked decision, then the busiest concept, then the fullest subclass', () => {
  const old = { nodes: [dec('o1', '2025-01-01'), { id: 'c1', k: 'concept', t: 'c' }, { id: 'c2', k: 'concept', t: 'c2' }], edges: [['o1', 'c1', 'RELATED_TO'], ['c2', 'c1', 'RELATED_TO'], ['c2', 'o1', 'RELATED_TO']] };
  assert.deepEqual([S.seedOf(M.dialModel(old), t).id, S.seedOf(M.dialModel(old), t).why], ['o1', 'linked']);
  const cons = { nodes: [dec('o1', '2025-01-01'), { id: 'c1', k: 'concept', t: 'c' }, { id: 'c2', k: 'concept', t: 'c2' }], edges: [['c2', 'c1', 'RELATED_TO']] };
  assert.equal(S.seedOf(M.dialModel(cons), t).why, 'concept');
  const dataOnly = { nodes: DIAL_DATA.nodes.filter((n) => n.dl), edges: DIAL_DATA.edges.filter(([a, b]) => !/^[xqpc]\d/.test(a) && !/^[xqpc]\d/.test(b)) };
  const s = S.seedOf(M.dialModel(dataOnly), t);
  assert.equal(s.why, 'subclass'); assert.equal(s.id, 'concept:type.model');
});

test('seed opening is minimal: the seed group and the class it points at, the rest closed, hop 1', () => {
  const s0 = W.initialDial(m, t);
  const { closed, open } = S.seedEntry(s0, m, S.seedOf(m, t));
  assert.ok(Object.entries(closed.wings).every(([k, w]) => k === 'B' || k === 'V' || !w.open));
  const openWork = Object.keys(open.wings).filter((k) => k.startsWith('L:') && open.wings[k].open);
  assert.deepEqual(openWork, ['L:decision']);
  assert.equal(open.sel, 'x6');
  let settled = open; for (let i = 0; i < 400; i++) { const r = W.frame(settled, m, true); settled = r.state; if (!r.moving) break; }
  const openData = Object.keys(settled.wings).filter((k) => k.startsWith('D:') && settled.wings[k].open);
  assert.deepEqual(openData, ['D:concept:type.library']);
  assert.equal(S.OPEN_DELAY, 380);
});

test('dialDataFrom keeps types, marks data layer and survives a reply without types', () => {
  const d = D.dialDataFrom([{ id: 'e1', kind: 'entity', label: 'E' }, { id: 'concept:type.a', kind: 'concept', label: 'a' }, { id: 'n1', kind: 'decision', label: 'N', types: ['a'] }],
    [{ source: 'e1', target: 'concept:type.a', type: 'TYPED' }]);
  assert.deepEqual(d.nodes[0].ty, []); assert.equal(d.nodes[0].dl, true); assert.equal(d.nodes[1].dl, true); assert.equal(d.nodes[2].dl, undefined);
  assert.equal(d.edges.length, 1);
  assert.equal(N.HIDDEN.has('TYPED'), true, 'types are membership only, never a line');
  const r = D.dialDataFrom([{ id: 'q', kind: 'record', label: 'q' }, { id: 'c', kind: 'concept', label: 'c' }], [{ source: 'q', target: 'c', type: 'ATTACHES_TO', role: 'derives_from' }]);
  assert.deepEqual(r.edges, [['q', 'c', 'ATTACHES_TO', 'derives_from']], 'the attachment role reaches the dial');
  assert.equal(D.kindKey({ k: 'entity' }), 'entity');
});
