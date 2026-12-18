import { readFile } from 'node:fs/promises';
import { tsUrl, dataUrl, transpile, srcText } from '../ts-load.mjs';

const answers = JSON.parse(await readFile(process.argv[2], 'utf8'));
const store = new Map();
globalThis.localStorage = { getItem: (k) => store.get(k) ?? null, setItem: (k, v) => store.set(k, String(v)) };
globalThis.requestAnimationFrame = () => 0;
const asked = [];
globalThis.__brief = async (q, n, options) => {
  asked.push({ q, n, options });
  if (!(q in answers)) throw new Error(`no brief answer for ${q}`);
  return answers[q];
};

const mod = await import(await tsUrl('ask.ts', {
  './api': `export const cfg = { owner: 'o' };
    export const api = { brief: (q, n, o) => globalThis.__brief(q, n, o),
      search: () => { throw new Error('Ask must not call search'); },
      nodeContext: () => { throw new Error('a resolved brief must not need node context'); } };`,
  './copy': `export const COPY = { ui: { ask: new Proxy({}, { get: (o, k) => typeof k === 'string'
    ? (k === 'relTag' ? {} : (...a) => k + a.join(' ')) : undefined }) } };`,
  './components': `export const esc = (s) => String(s ?? '');
    export const openSheet = () => ({ body: {}, close() {} });
    export const armsNotice = () => null;`,
  './search-open': 'export const openNodeHere = () => {};',
  './vinc-loaders.js': 'export const loaderInline = (s) => s;',
  './node-body': dataUrl(transpile(await srcText('node-body.ts'))),
}));
mod.initAsk({ hidden: true, innerHTML: '', querySelector: () => null, querySelectorAll: () => [] }, () => {});

const cards = {};
for (const q of Object.keys(answers)) {
  await mod.askSubmit(q);
  const turn = JSON.parse(store.get('vinc.ask.log')).at(-1);
  if (turn.role !== 'vinc') throw new Error(`no answer turn for ${q}`);
  cards[q] = turn.card;
}
process.stdout.write(JSON.stringify({ cards, asked }));
