import assert from 'node:assert/strict';
import { test } from 'node:test';
import { COMPONENTS_STUB, loadTs, tsUrl } from './ts-load.mjs';

const lang = { cfg: { lang: 'en' } };
globalThis.__lang = lang.cfg;
const josa = await tsUrl('josa.ts', {});
const copy = await loadTs('copy.ts', { './api': 'export const cfg = globalThis.__lang;', './josa': josa });
const copyUrl = `data:text/javascript;base64,${Buffer.from(
  `export const COPY = globalThis.__copy.COPY;`).toString('base64')}`;
globalThis.__copy = copy;
const planUrl = await tsUrl('import-plan.ts', {});
const view = await loadTs('import-sheet-view.ts', {
  './copy': copyUrl, './import-plan': planUrl,
  './components': `${COMPONENTS_STUB}\nexport const sheetProgress = (l) => '<div class="sheet-progress">' + l + '</div>';`,
});
const plan = await loadTs('import-plan.ts');
const t = (nodes = 0, edges = 0, documents = 0) => ({ nodes, edges, documents });
const preview = (over = {}) => ({ ...plan.emptyPreview(), ...over });
const ready = (p, extra = {}) => view.readyHtml({ files: ['demo.vincpack'], destination: 'Importing into your personal space',
  preview: p, unreadable: [], ...extra });

const withNew = preview({ counts: { new: t(2, 1), changed: t(), skipped: t() }, new: [{ id: 'concept:a', kind: 'concept', title: 'Alpha <b>' }] });
const withChange = preview({ counts: { new: t(1), changed: t(2), skipped: t(0, 0, 1) },
  new: [{ id: 'concept:a', kind: 'concept', title: 'A' }],
  changed: [{ id: 'concept:agent-x', kind: 'concept', fields: ['title', 'props'], role_fields: ['gates', 'never_checks'] },
            { edge: 'a|relates_to|b', kind: 'edge', fields: ['evidence'] }],
  skipped: [{ id: 'dE', kind: 'document', title: 'Doc', reason: 'owner_conflict' }] });

test('new only: counts, escaped titles, no replace box, add allowed', () => {
  const html = ready(withNew);
  assert.match(html, /2 nodes, 1 link/);
  assert.match(html, /Alpha &lt;b&gt;/);
  assert.doesNotMatch(html, /imp-replace-ok/);
  assert.deepEqual(view.footState(withNew, false), { canAdd: true, showReplace: false, canReplace: false });
});

test('changes: role fields are listed, the box names the count, replace waits for the tick', () => {
  const html = ready(withChange);
  assert.match(html, /Role fields: gates, never_checks/);
  assert.match(html, /Changes: title, props/);
  assert.match(html, /Replace 2 existing items/);
  assert.match(html, /data-sec="changed" open/);
  assert.match(html, /Its id belongs to another graph/);
  assert.equal(view.replaceCount(withChange), 2);
  assert.equal(view.footState(withChange, false).canReplace, false);
  assert.equal(view.footState(withChange, true).canReplace, true);
  assert.equal(view.footState(withChange, true).canAdd, true);
});

test('nothing new disables add and says why; a refused space disables everything', () => {
  const same = preview({ counts: { new: t(), changed: t(), skipped: t(3) } });
  assert.equal(view.footState(same, true).canAdd, false);
  assert.match(ready(same), /Nothing new to add/);
  const refused = preview({ ...withChange, refused: { error: 'domain_limit_reached' } });
  assert.deepEqual(view.footState(refused, true), { canAdd: false, showReplace: false, canReplace: false });
  assert.match(ready(refused), /domain_limit_reached/);
});

test('quiet states carry no apply and no error banner except a real failure', () => {
  assert.match(view.quietHtml('readonly'), /read only/);
  assert.doesNotMatch(view.quietHtml('readonly'), /error-banner/);
  assert.match(view.quietHtml('unsupported'), /Update the hub/);
  assert.doesNotMatch(view.quietHtml('unsupported'), /error-banner/);
  assert.match(view.quietHtml('error'), /error-banner/);
});

test('receipt shows the import id, what landed and the no undo line', () => {
  const l = plan.emptyLanding();
  plan.addLanding(l, { landed: { created_ids: ['a'], replaced_ids: ['b'], skipped: 4,
    nodes: { created: 2, replaced: 1, skipped: 3 }, edges: { created: 1, replaced: 0, skipped: 1 },
    documents: { created: 0, replaced: 0, skipped: 0 } } });
  const html = view.receiptHtml({ landing: l, importId: 'abc-id', mode: 'replace', receipted: true, tooBig: 0, failure: null });
  assert.match(html, /3 new items added/); assert.match(html, /1 existing item replaced/);
  assert.match(html, /abc-id/); assert.match(html, /There is no undo/); assert.match(html, /Left as they were/);
  const partial = view.receiptHtml({ landing: plan.emptyLanding(), importId: 'x', mode: 'add_new', receipted: false, tooBig: 2,
    failure: { partial: true, message: null } });
  assert.match(partial, /Stopped partway/); assert.doesNotMatch(partial, /Import ID/);
});

test('team send warning names the space', () => {
  assert.match(view.replaceWarningHtml('Team A'), /Existing items with the same ids in Team A will be replaced\./);
});
