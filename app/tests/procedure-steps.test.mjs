import assert from 'node:assert/strict';
import { test } from 'node:test';
import { loadTs, tsUrl, COPY_STUB, COMPONENTS_STUB } from './ts-load.mjs';

const panel = await loadTs('procedure-panel.ts', {
  './api': 'export const api = {}; export const cfg = {}; export const isWriteConflict = () => false; export const messageOf = () => "";',
  './role-sync': `export const rolesSaved = () => {};`,
  './copy': COPY_STUB,
  './components': COMPONENTS_STUB,
  './agent-ontology': 'export const compose = () => []; export const policySlug = (x) => x; export const repeatedInField = () => [];',
  './role-fields': await tsUrl('role-fields.ts'),
  './gate-editor': 'export const canon = (x) => JSON.stringify(x); export const declaredRepos = () => []; export const mountGateEditor = () => ({});',
  './surfaces/view-compass-shapes': await tsUrl('surfaces/view-compass-shapes.ts'),
  './retired-tools': await tsUrl('retired-tools.ts', { './copy': COPY_STUB, './components': COMPONENTS_STUB, './role-fields': await tsUrl('role-fields.ts') }),
});
const shapes = await loadTs('surfaces/view-compass-shapes.ts');

test('a procedure shows its steps as an ordered list in their stored order', () => {
  const steps = ['Search first.', 'Write the node with a source.', 'Read it back.'];
  assert.deepEqual(panel.stepsOf(steps), steps);
  assert.equal(panel.stepsHtml(steps),
    '<ol class="pe-steps"><li>Search first.</li><li>Write the node with a source.</li><li>Read it back.</li></ol>');
  assert.equal(panel.stepsHtml(['<b>x</b>']), '<ol class="pe-steps"><li>&lt;b&gt;x&lt;/b&gt;</li></ol>');
});

test('a procedure with no steps or a wrong shape shows no list', () => {
  for (const none of [undefined, null, 'Search first.', [], ['  ']]) {
    assert.deepEqual(panel.stepsOf(none), []);
    assert.equal(panel.stepsHtml(panel.stepsOf(none)), '');
  }
});

test('what a role leaves is drawn with the graph view node shape of each kind, filled when it leaves that kind', () => {
  const html = panel.writesHtml(['episode', 'decision'], 'Leaves', false);
  const items = [...html.matchAll(/<label class="cmp-lk pe-kind( off)?" data-kind="(\w+)">(.*?)<\/label>/g)];
  assert.deepEqual(items.map((m) => m[2]), ['episode', 'record', 'decision', 'concept']);
  for (const [, off, kind, body] of items) {
    const on = kind === 'episode' || kind === 'decision';
    assert.equal(!off, on, kind);
    assert.ok(body.includes(shapes.kindMark(kind, !on)), `${kind} uses the graph view mark`);
    assert.ok(body.includes(`<input type="checkbox" value="${kind}"${on ? ' checked' : ''}>`), `${kind} can be toggled`);
    assert.ok(body.endsWith(`<span>COPY.ui.procedure.kinds.${kind}</span>`), `${kind} has its label after the shape`);
  }
  assert.notEqual(shapes.kindMark('episode'), shapes.kindMark('decision'));
});

test('a read-only space shows the same shapes with no edit controls', () => {
  const html = panel.writesHtml(['episode', 'decision'], 'Leaves', true);
  assert.doesNotMatch(html, /<input|<label/);
  assert.ok(html.includes(`<span class="cmp-lk pe-kind" data-kind="episode">${shapes.kindMark('episode')}<span>COPY.ui.procedure.kinds.episode</span></span>`));
  assert.ok(html.includes(`<span class="cmp-lk pe-kind off" data-kind="record">${shapes.kindMark('record', true)}`));
});

test('a kind outside the four is kept and shown with its own shape', () => {
  const html = panel.writesHtml(['document', 'run/log'], 'Leaves', false);
  assert.match(html, /data-extra="document\nrun\/log"/);
  assert.ok(html.includes(`<span class="cmp-lk pe-kind pe-kind-kept">${shapes.kindMark('doc')}<span>COPY.ui.compass.kinds.doc</span></span>`));
  assert.ok(html.includes(`<span class="cmp-lk pe-kind pe-kind-kept">${shapes.kindMark('concept')}<span>run/log</span></span>`));
});
