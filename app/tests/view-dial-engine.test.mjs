import assert from 'node:assert/strict';
import { test } from 'node:test';
import { loadDial, DIAL_DATA } from './helpers/dial-fixture.mjs';

const { T, M, W, F } = await loadDial();
const t = T.initialTime('2026-12-10');
const m = M.dialModel(DIAL_DATA);
const fresh = () => W.initialDial(m, t);
const settle = (s, reduced = false, frames = []) => { for (let i = 0; i < 400; i++) { const r = W.frame(s, m, reduced); s = r.state; frames.push(s); if (!r.moving) return s; } throw new Error('never settled'); };
const ty = (x) => `concept:type.${x}`;

test('the boundary lists the top classes in a ring, with a no-type place last', () => {
  assert.deepEqual(m.tops, [ty('party'), ty('software'), ty('place'), M.NO_TYPE]);
  assert.deepEqual(m.kids.get(ty('party')), [ty('customer'), ty('supplier'), ty('reseller')]);
  assert.deepEqual(m.kids.get(M.NO_TYPE), [M.NO_TYPE]);
  assert.deepEqual(M.entityItems(m, M.NO_TYPE, t), ['crm-12']);
  assert.deepEqual(M.entityItems(m, ty('customer'), t), ['acme', 'initech', 'globex'], 'ended last, then by about count');
  assert.deepEqual(M.classTime(m, ty('reseller'), t), { ended: true, by: ty('supplier') });
  assert.deepEqual(M.classTime(m, ty('customer'), t), { ended: false, by: null });
});

test('top classes sit at equal gaps that never shrink; turning the count comes back, past the last is the first', () => {
  const s = fresh(), ys = W.boundaryRows(s, 300, 50).map((r) => r.y).sort((a, b) => a - b);
  assert.deepEqual(ys.slice(1).map((y, i) => y - ys[i]), [50, 50, 50]);
  let r = s; for (let i = 0; i < m.tops.length; i++) r = W.stepWing(r, 'B', -1);
  assert.equal(M.ringAt(r.wings.B.items, r.wings.B.target), m.tops[0]);
  r = s; for (let i = 0; i < m.tops.length - 1; i++) r = W.stepWing(r, 'B', -1);
  assert.equal(M.ringAt(r.wings.B.items, r.wings.B.target), M.NO_TYPE);
  r = W.stepWing(r, 'B', -1); assert.equal(M.ringAt(r.wings.B.items, r.wings.B.target), m.tops[0]);
  assert.equal(M.turnTo(4, 0, 3), -1); assert.equal(M.turnTo(4, 0, 2), 2); assert.equal(M.turnTo(5, 7, 0), 5); assert.equal(M.mod(-1, 4), 3);
});

test('work groups run decision, record, episode, concept; not-yet nodes are out and ended ones go last', () => {
  assert.deepEqual(m.groups, ['decision', 'record', 'episode', 'concept']);
  assert.deepEqual(M.workItems(m, 'decision', t), ['x6', 'x1', 'x2', 'x5']);
  assert.deepEqual(M.workItems(m, 'record', t), ['q2', 'q1']);
  const later = W.refreshDial(fresh(), m, T.setAsOf(t, '2026-12-21'));
  assert.ok(later.wings['L:decision'].items.includes('x9'));
});

test('opening one wing closes the others on the same side, not the other side', () => {
  let s = W.openSide(fresh(), 'L:decision', true); s = W.openSide(s, 'D:' + ty('customer'), true);
  s = W.openSide(s, 'L:record', true);
  assert.equal(s.wings['L:decision'].open, false); assert.equal(s.wings['L:record'].open, true); assert.equal(s.wings['D:' + ty('customer')].open, true);
  assert.equal(s.actL, 'L:record');
});

test('open all: every work group with items and every subclass group of the centre class; the wheel turns only the wing nearest the pointer', () => {
  let s = W.setAll(W.openSide(fresh(), 'L:decision', true), m, true);
  for (const g of m.groups) assert.equal(s.wings['L:' + g].open, s.wings['L:' + g].items.length > 0, g);
  for (const k of m.kids.get(ty('party'))) assert.equal(s.wings['D:' + k].open, s.wings['D:' + k].items.length > 0, k);
  assert.equal(s.wings['D:' + ty('customer')].open, true);
  assert.equal(s.wings['D:' + ty('model')].open, false);
  const wings = { ...s.wings }; wings['L:decision'] = { ...wings['L:decision'], cy: 100 }; wings['L:record'] = { ...wings['L:record'], cy: 300 }; wings['L:episode'] = { ...wings['L:episode'], cy: 420 }; wings['L:concept'] = { ...wings['L:concept'], cy: 520 };
  s = { ...s, wings };
  assert.equal(W.wingAt(s, 'L', 280), 'L:record'); assert.equal(W.wingAt(s, 'B', 280), 'B');
  const r = W.stepWing(s, W.wingAt(s, 'L', 120), 1);
  assert.equal(r.wings['L:decision'].target, 1); assert.equal(r.wings['L:record'].target, 0);
});

test('open all stays open when the centre class changes; turning it off keeps the last touched wing per side', () => {
  let s = W.setAll(W.openSide(W.openSide(fresh(), 'L:record', true), 'D:' + ty('supplier'), true), m, true);
  s = settle(F.selectNode(s, m, ty('software')));
  assert.equal(s.top, ty('software'));
  assert.equal(s.wings['D:' + ty('model')].open, true); assert.equal(s.wings['D:' + ty('library')].open, true);
  s = W.openSide(s, 'D:' + ty('library'), true);
  s = W.setAll(s, m, false);
  assert.deepEqual(Object.keys(s.wings).filter((k) => /^[LD]:/.test(k) && s.wings[k].open).sort(), ['D:' + ty('library'), 'L:record']);
});

test('a work node pointing at an entity turns the boundary the short way, opens its subclass group and centres the entity', () => {
  let s = W.openSide(fresh(), 'L:decision', true);
  for (const start of [0, 2, 3]) {
    let r = { ...s, wings: { ...s.wings, B: { ...s.wings.B, target: start, pos: start } } };
    r = F.followFrom(r, m, 'L');
    assert.equal(r.sel, 'x6');
    assert.ok(Math.abs(r.wings.B.target - start) <= m.tops.length / 2, `from ${start}`);
    assert.equal(M.ringAt(r.wings.B.items, r.wings.B.target), ty('software'));
    r = settle(r);
    const w = r.wings['D:' + ty('library')];
    assert.equal(r.top, ty('software')); assert.equal(w.open, true); assert.equal(w.items[w.target], 'onnx'); assert.equal(w.pos, w.target);
  }
  const far = F.selectNode(fresh(), m, 'm9'); const w = settle(far).wings['D:' + ty('model')];
  assert.equal(w.items[w.target], 'm9');
});

test('follow targets: a class first, then the class of an entity, then an entity by any line; nothing when there is none', () => {
  assert.deepEqual(F.followTarget(m, 'x1'), { top: ty('party'), sub: ty('customer'), ent: null });
  assert.deepEqual(F.followTarget(m, 'p2'), { top: ty('party'), sub: ty('customer'), ent: 'acme' });
  assert.equal(F.followTarget(m, 'q1'), null);
  assert.equal(F.followTarget(m, 'c1'), null);
});

test('while the boundary changes no frame shows the old and the new family in the data zone together', () => {
  for (const reduced of [false, true]) {
    let s = settle(W.openSide(F.selectNode(fresh(), m, 'acme'), 'L:decision', true));
    const frames = [s]; s = settle(F.selectNode(s, m, 'onnx'), reduced, frames);
    const seen = frames.map((f) => {
      const shown = Object.entries(f.wings).filter(([k, w]) => k.startsWith('D:') && w.u > W.SETTLED).map(([k]) => k.slice(2));
      const fams = new Set(shown.map((k) => m.topOf(k)));
      if (f.wings.V.u > W.SETTLED) fams.add(f.top);
      assert.ok(fams.size <= 1, `mixed frame ${[...fams]}`);
      return fams.size ? [...fams][0] : '(empty)';
    }).filter((x, i, a) => i === 0 || a[i - 1] !== x);
    assert.deepEqual(seen, [ty('party'), '(empty)', ty('software')]);
  }
});

test('the window holds seven rows around the dial position', () => {
  const s = settle(F.selectNode(fresh(), m, 'm5')), w = s.wings['D:' + ty('model')];
  assert.equal(w.items.length, 12); assert.equal(W.windowOf(w).length, W.SLOT);
  assert.ok(W.windowOf(w).includes(w.target));
  assert.deepEqual(W.jumpWing(s, 'D:' + ty('model'), 'last').wings['D:' + ty('model')].target, 11);
});
