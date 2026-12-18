import assert from 'node:assert/strict';
import { test } from 'node:test';
import { loadTs } from './ts-load.mjs';

const m = await loadTs('types-model.ts');

const data = {
  as_of: '2026-12-05',
  types: [
    { id: 'concept:type-customer', name: 'customer', status: 'ratified', parents: [] },
    { id: 'concept:type-company', name: 'company', status: 'ratified', parents: ['customer'] },
    { id: 'concept:type-person', name: 'person', status: 'ratified', parents: ['customer'] },
    { id: 'concept:type-old', name: 'old', status: 'ended' },
    { id: 'concept:type-new', name: 'new', status: 'proposed' },
  ],
  relations: [
    { id: 'concept:rel-signs', name: 'signs', status: 'ratified', parents: [], domain: ['company'], range: ['contract'], inverse: 'signed_by' },
    { id: 'concept:rel-gone', name: 'gone', status: 'ended' },
    { id: 'concept:rel-maybe', name: 'maybe', status: 'proposed' },
  ],
};

test('the tree nests by parents, puts ended types last and leaves proposed ones out', () => {
  assert.deepEqual(m.typeTree(data).map((l) => [l.row.name, l.depth]),
    [['customer', 0], ['company', 1], ['person', 1], ['old', 0]]);
});

test('a parent cycle stops and an unknown parent makes a root', () => {
  const cyc = { types: [
    { id: 'a', name: 'a', status: 'ratified', parents: ['b'] },
    { id: 'b', name: 'b', status: 'ratified', parents: ['a'] },
    { id: 'c', name: 'c', status: 'ratified', parents: ['missing'] }] };
  const names = m.typeTree(cyc).map((l) => l.row.name);
  assert.ok(names.includes('a') && names.includes('b') && names.includes('c'));
  assert.ok(names.length <= 5);
});

test('relations list ratified then ended, and relationsOf finds domain and range uses', () => {
  assert.deepEqual(m.relationList(data).map((r) => r.name), ['signs', 'gone']);
  assert.deepEqual(m.relationsOf(data, 'company').map((r) => r.name), ['signs']);
  assert.deepEqual(m.relationsOf(data, 'contract').map((r) => r.name), ['signs']);
  assert.deepEqual(m.relationsOf(data, 'person'), []);
});

test('the menu item shows with ratified types or pending review, and hides otherwise', () => {
  assert.equal(m.hasTypes(data, 0), true);
  assert.equal(m.hasTypes({ types: [{ name: 'x', status: 'proposed' }] }, 0), false);
  assert.equal(m.hasTypes({ types: [] }, 2), true);
  assert.equal(m.hasTypes(null, 0), false);
});

test('isPast compares days against today', () => {
  const now = new Date(2026, 11, 5);
  assert.equal(m.today(now), '2026-12-05');
  assert.equal(m.isPast('2026-12-04', now), true);
  assert.equal(m.isPast('2026-12-05', now), false);
  assert.equal(m.isPast('nonsense', now), false);
});

test('a type or relation name round trips through the types route', () => {
  assert.equal(m.typesHash(), '#home/types');
  for (const name of ['customer', 'signed by', 'a/b', '고객%']) {
    const hash = m.typesHash(name);
    assert.ok(hash.startsWith('#home/types/'));
    assert.equal(m.typesPart(hash), name);
  }
  assert.equal(m.typesPart('#home/types'), '');
  assert.equal(m.typesPart('#home/types/review'), 'review');
  assert.equal(m.typesPart('#home/node/concept:x'), '');
  assert.equal(m.typesPart('#home/types/%E0%A4%A'), '%E0%A4%A');
});

test('the route name selects a type, then a relation, and unknown names select nothing', () => {
  assert.deepEqual(m.pickByName(data, 'company'), { kind: 'type', name: 'company' });
  assert.deepEqual(m.pickByName(data, 'old'), { kind: 'type', name: 'old' });
  assert.deepEqual(m.pickByName(data, 'signs'), { kind: 'relation', name: 'signs' });
  assert.equal(m.pickByName(data, 'new'), null);
  assert.equal(m.pickByName(data, 'maybe'), null);
  assert.equal(m.pickByName(data, 'nobody'), null);
  assert.equal(m.pickByName(data, ''), null);
  assert.equal(m.pickByName(null, 'company'), null);
});
