import assert from 'node:assert/strict';
import { test } from 'node:test';
import { tsUrl, COPY_STUB } from './ts-load.mjs';
import { rng } from './helpers/fuzz.mjs';

const SEED = 1146;
const INPUTS = 2000;
const T = await import(await tsUrl('doc-title.ts', { './copy': COPY_STUB }));

const PIECES = ['---', '...', '```', '~~~', '````', '~~~~', '# ', '#', '## ', '   # ', '    # ', ' #', '<!--', '-->',
  '<!-- c -->', 'Title', 'Ünï 제목', ' ', '\t', '\r', '\\#', ' #', ' ##', 'x', '`', '~', '-', ''];

function doc(r) {
  const line = () => r.many(0, 4, () => r.pick(PIECES)).join('');
  const lines = r.many(0, 10, line);
  return lines.join(r.chance(0.3) ? '\r\n' : '\n');
}

test('splitTitle, bodyTitle, retitle and docTitle survive seeded random documents', () => {
  const r = rng(SEED);
  let titled = 0;
  for (let k = 0; k < INPUTS; k++) {
    const text = doc(r);
    const word = r.pick(['', 'New title', '  spaced  ', 'Ünï 제목', 'a # b']);
    const run = () => {
      const split = T.splitTitle(text);
      return { split, title: T.bodyTitle(text), re: T.retitle(text, word), shown: String(T.docTitle(split.title)) };
    };
    const first = run();
    assert.deepEqual(run(), first, JSON.stringify(text));
    const { split, title, re } = first;
    assert.equal(title, split.title);
    assert.equal(split.title, split.title.trim(), JSON.stringify(text));
    if (split.line < 0) {
      assert.equal(split.body, text);
      assert.equal(re, text);
      continue;
    }
    titled++;
    const lines = text.split('\n');
    assert.equal(split.body, [...lines.slice(0, split.line), ...lines.slice(split.line + 1)].join('\n'));
    const again = T.splitTitle(re);
    assert.equal(again.line, split.line, JSON.stringify({ text, word }));
    assert.equal(again.title, word.trim(), JSON.stringify({ text, word }));
  }
  assert.ok(titled > INPUTS / 10 && titled < INPUTS, `${titled} of ${INPUTS} documents had a title`);
});
