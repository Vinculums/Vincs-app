import { readFile } from 'node:fs/promises';
import ts from 'typescript';

export const dataUrl = (js) => `data:text/javascript;base64,${Buffer.from(js).toString('base64')}`;
export const srcText = (name) => readFile(new URL(`../src/${name}`, import.meta.url), 'utf8');
export const transpile = (code) => ts.transpileModule(code,
  { compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 } }).outputText;

let seq = 0;
export async function loadTs(name, stubs = {}) {
  return import(await tsUrl(name, stubs));
}

export async function tsUrl(name, stubs = {}, { patch } = {}) {
  let js = transpile(await srcText(name));
  if (patch) js = patch(js);
  for (const [spec, code] of Object.entries(stubs)) {
    const url = code.startsWith('data:') ? code : dataUrl(code);
    js = js.split(JSON.stringify(spec)).join(JSON.stringify(url));
  }
  const left = [...js.matchAll(/(?:from\s*|import\()\s*"(\.{1,2}\/[^"]+)"/g)].map((m) => m[1]);
  if (left.length) throw new Error(`${name}: no stub for ${[...new Set(left)].join(', ')}`);
  return dataUrl(`${js}\n// ${++seq}`);
}

export const COPY_STUB = `
const mk = (path) => new Proxy(function () {}, {
  get: (_, k) => k === Symbol.toPrimitive || k === 'toString' ? () => path
    : k === 'then' ? undefined : mk(path + '.' + String(k)),
  apply: (_, __, args) => path + '(' + args.join(',') + ')',
});
export const COPY = mk('COPY');`;

export const COMPONENTS_STUB = `
export const esc = (s) => String(s ?? '').replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));`;

export async function copyBlock(key, nth = 0) {
  const src = await srcText('copy.ts');
  const re = new RegExp(`\\b${key}: \\{`, 'g');
  let m; for (let i = 0; i <= nth; i++) { m = re.exec(src); if (!m) throw new Error(`copy.ts: no ${key} #${nth}`); }
  let depth = 0, i = m.index + m[0].length - 1;
  const from = i;
  for (; i < src.length; i++) { if (src[i] === '{') depth++; else if (src[i] === '}' && --depth === 0) break; }
  return transpile(`export default (${src.slice(from, i + 1)});`).replace(/^export default /, '').replace(/;\s*$/, '');
}

export const copyStub = (over) => `
const mk = (path, o) => new Proxy(function () {}, {
  get: (_, k) => {
    if (o && Object.prototype.hasOwnProperty.call(o, k)) {
      const v = o[k];
      return v && typeof v === 'object' && !Array.isArray(v) ? mk(path + '.' + String(k), v) : v;
    }
    return k === Symbol.toPrimitive || k === 'toString' ? () => path
      : k === 'then' ? undefined : mk(path + '.' + String(k));
  },
  apply: (_, __, args) => path + '(' + args.join(',') + ')',
});
export const COPY = mk('COPY', ${over});`;
