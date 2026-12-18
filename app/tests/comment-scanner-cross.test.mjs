import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { test } from 'node:test';
import ts from 'typescript';
import { rng, shrink } from './helpers/fuzz.mjs';

const SEED = 1146;
const SAMPLES = 1500;
const SCRIPTS = fileURLToPath(new URL('../../scripts/', import.meta.url));
const PYTHON = process.env.PYTHON || 'python3';
const PY = [
  'import json, sys',
  'sys.path.insert(0, sys.argv[1])',
  'import gate_comments as g',
  'srcs = json.loads(sys.stdin.buffer.read().decode("utf-8"))',
  'sys.stdout.write(json.dumps([g.comment_lines("probe.ts", s) for s in srcs]))',
].join('\n');

function gateComments(srcs) {
  const res = spawnSync(PYTHON, ['-X', 'utf8', '-c', PY, SCRIPTS],
    { input: JSON.stringify(srcs), encoding: 'utf8', maxBuffer: 1 << 28 });
  if (res.status !== 0) throw new Error(`gate_comments failed: ${res.stderr || res.error}`);
  return JSON.parse(res.stdout);
}

const add = (out, line, text) => { out[line] = `${out[line] ?? ''} ${text}`.trim(); };

function parse(src) {
  return ts.createSourceFile('probe.ts', src, ts.ScriptTarget.Latest, true, ts.ScriptKind.TS);
}

export function tsComments(src) {
  const sf = parse(src);
  const ranges = new Map();
  const take = (rs) => { for (const r of rs ?? []) ranges.set(r.pos, r.end); };
  take(ts.getLeadingCommentRanges(src, 0));
  const visit = (node) => {
    const kids = ts.isJSDoc(node) ? [] : node.getChildren(sf);
    if (!kids.length) {
      take(ts.getLeadingCommentRanges(src, node.pos));
      take(ts.getTrailingCommentRanges(src, node.end));
    }
    kids.forEach(visit);
  };
  visit(sf);
  const out = {};
  for (const [pos, end] of [...ranges].sort((a, b) => a[0] - b[0])) {
    const line = src.slice(0, pos).split('\n').length;
    src.slice(pos, end).split('\n').forEach((part, k) => add(out, String(line + k), part));
  }
  return out;
}

const valid = (src) => parse(src).parseDiagnostics.length === 0;

const WORDS = ['a', 'x1', 'b c', '//', '/*', '*', '#', '{', '}', '${', '$', ' ', '/', "'", '"', '`', '-->'];

function gen(r, eol) {
  const text = (bad, extra = []) => r.many(0, 4, () => r.pick([...WORDS, ...extra])).join('')
    .split('').filter((c) => !bad.includes(c)).join('');
  const ident = () => r.pick(['a', 'b', 'c', 'x', 'y', 'v1']);
  const keyword = () => r.pick(['if', 'for', 'while', 'with', 'else', 'throw', 'return', 'typeof', 'case', 'in',
    'of', 'void', 'yield', 'await', 'do', 'new']);
  const quoted = (q) => {
    const body = r.many(0, 3, () => r.pick([
      () => text([q, '\\']),
      () => `\\${q}`,
      () => '\\\\',
      () => '\\n',
      () => `\\${eol}`,
    ])()).join('');
    return q + body + q;
  };
  const regex = () => {
    const first = r.pick(['a', "'", '"', '`', '#', 'x', '\\/', '[/]', '[^/]', '\\\\', '[*]']);
    const rest = r.many(0, 3, () => r.pick(['a', "'", '"', '`', '#', ' ', '.', '\\/', '[/"]', "[']", '+', '\\[']));
    return `/${first}${rest.join('')}/${r.pick(['', 'g', 'i', 'gi'])}`;
  };
  const template = (depth) => {
    const body = r.many(0, 3, () => r.pick([
      () => text(['`', '\\', '$'], [eol]),
      () => '\\`',
      () => '\\${',
      () => '$',
      () => `\${${expr(depth + 1)}}`,
      () => `\${ /* ${text(['*'])} */ ${ident()} }`,
      () => `\${({ k: "}" }).k}`,
    ])()).join('');
    return '`' + body + '`';
  };
  const expr = (depth = 0) => r.pick([
    () => quoted('"'),
    () => quoted("'"),
    () => String(r.int(100)),
    ident,
    regex,
    () => `(${ident()} + ${ident()}) / 2`,
    () => `${ident()} ? ${regex()} : ${quoted('"')}`,
    () => `[${regex()}, ${ident()}]`,
    ...(depth < 2 ? [() => template(depth)] : []),
  ])();
  const lineComment = () => `//${text([], ['*/'])}`;
  const blockComment = () => `/*${text(['*'], ['/*', eol, '//'])}*/`;
  const trail = () => r.chance(0.35) ? ` ${r.chance(0.5) ? lineComment() : blockComment()}` : '';
  const stmt = (depth = 0) => r.pick([
    () => `const ${ident()} = ${expr()};${trail()}`,
    () => `let ${ident()} = ${ident()} / ${ident()} / ${ident()};${trail()}`,
    () => `${ident()} = (${ident()}) / 2;${trail()}`,
    () => `if (${ident()}) ${regex()}.test(${ident()});${trail()}`,
    () => `while (${ident()}) ${regex()}.exec(${ident()});${trail()}`,
    () => `if (f(${ident()}, (${ident()}))) ${regex()}.test(${ident()});${trail()}`,
    () => `for (;;) ${regex()}.test(${ident()});${trail()}`,
    () => `if (${ident()}) ${ident()}; else ${regex()}.test(${ident()});${trail()}`,
    () => `throw ${regex()};${trail()}`,
    () => `${ident()} = f(${ident()}) / ${ident()} / 2;${trail()}`,
    () => `${ident()}.${keyword()}(${ident()}) / 2;${trail()}`,
    () => `${ident()} = ${ident()}${r.pick(['.', '?.', '. '])}${keyword()} / ${ident()};${trail()}`,
    () => `f(${regex()}, ${expr()});${trail()}`,
    () => `function g() { return ${regex()}; }${trail()}`,
    () => `const o = { k: ${expr()}, m: [${regex()}, ${expr()}] };${trail()}`,
    () => `${ident()}++ / 2;${trail()}`,
    () => `${ident()}-- / ${ident()};${trail()}`,
    () => `x = typeof ${regex()};${trail()}`,
    () => `switch (${ident()}) { case ${regex()}.source: break; }${trail()}`,
    () => `const h = () => ${regex()};${trail()}`,
    () => `const t = ${template(0)};${trail()}`,
    () => lineComment(),
    () => blockComment(),
    () => `${blockComment()} const z = ${expr()};`,
    ...(depth < 2 ? [() => `{${eol}${r.many(0, 3, () => stmt(depth + 1)).join(eol)}${eol}}${trail()}`] : []),
  ])();
  return r.many(1, 8, () => stmt());
}

test('gate_comments counts the same TypeScript comments as the TypeScript scanner', () => {
  const r = rng(SEED);
  const cases = [];
  let rejected = 0;
  while (cases.length < SAMPLES) {
    const eol = r.chance(0.3) ? '\r\n' : '\n';
    const parts = gen(r, eol);
    const src = parts.join(eol) + eol;
    if (valid(src)) cases.push({ parts, eol, src });
    else rejected++;
  }
  console.log(`${SAMPLES} valid sources, ${rejected} rejected by the TypeScript parser`);
  assert.ok(rejected < SAMPLES, `the generator made ${rejected} invalid sources for ${SAMPLES} valid ones`);
  const got = gateComments(cases.map((c) => c.src));
  const bad = cases.filter((c, k) => !isDeepStrictEqual(got[k], tsComments(c.src)));
  if (!bad.length) return;
  const minimal = new Set();
  for (const { parts, eol } of bad.slice(0, 5)) {
    const failing = (p) => {
      const src = p.join(eol) + eol;
      return valid(src) && !isDeepStrictEqual(gateComments([src])[0], tsComments(src));
    };
    minimal.add(shrink(parts, failing).join(eol) + eol);
  }
  const shown = [...minimal].map((m) => `input: ${JSON.stringify(m)}\n`
    + `  gate_comments: ${JSON.stringify(gateComments([m])[0])}\n  TypeScript: ${JSON.stringify(tsComments(m))}`);
  assert.fail(`${bad.length}/${SAMPLES} sources differ. Minimal inputs:\n${shown.join('\n')}`);
});

function isDeepStrictEqual(a, b) {
  try { assert.deepStrictEqual(a, b); return true; } catch { return false; }
}
