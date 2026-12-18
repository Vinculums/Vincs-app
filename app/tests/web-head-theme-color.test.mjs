import assert from 'node:assert/strict';
import { test } from 'node:test';
import { readFile } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';
import { loadConfigFromFile } from 'vite';

const APP = new URL('../', import.meta.url);
const LIGHT = 'hsl(60, 7%, 95%)';
const DARK = 'hsl(0, 0%, 4%)';
const html = await readFile(new URL('index.html', APP), 'utf8');
const { config } = await loadConfigFromFile({ command: 'build', mode: 'production' },
  fileURLToPath(new URL('vite.config.ts', APP)), fileURLToPath(APP), 'silent');
const plugin = config.plugins.flat().find((p) => p && p.name === 'vinc-web-shell');

function shell(base, selfHosted = false) {
  const saved = process.env.VITE_SELF_HOSTED;
  if (selfHosted) process.env.VITE_SELF_HOSTED = '1'; else delete process.env.VITE_SELF_HOSTED;
  try {
    plugin.configResolved({ base });
    return plugin.transformIndexHtml(html);
  } finally {
    if (saved === undefined) delete process.env.VITE_SELF_HOSTED; else process.env.VITE_SELF_HOSTED = saved;
  }
}

function firstPaint(page, stored, { prefersDark = true, storageFails = false } = {}) {
  const head = page.slice(0, page.indexOf('<body'));
  const metas = [];
  const root = { dataset: {} };
  const document = {
    documentElement: root,
    createElement: (tag) => ({ tag }),
    head: { appendChild: (el) => { metas.push({ ...el }); return el; } },
  };
  const localStorage = { getItem: (k) => { if (storageFails) throw new Error('denied'); return stored[k] ?? null; } };
  const matchMedia = () => ({ matches: prefersDark });
  for (const [, code] of head.matchAll(/<script>([\s\S]*?)<\/script>/g))
    new Function('localStorage', 'matchMedia', 'document', code)(localStorage, matchMedia, document);
  return { theme: root.dataset.theme, colors: metas.filter((m) => m.tag === 'meta' && m.name === 'theme-color').map((m) => m.content) };
}

for (const [label, selfHosted] of [['hosted', false], ['self-hosted', true]]) {
  test(`the ${label} web build sets theme-color from the stored theme before <body>`, () => {
    const page = shell('/app/', selfHosted);
    assert.doesNotMatch(page, /<meta[^>]+name=["']theme-color["']/i);
    const cases = [
      [{ 'vinc.site.theme.v3': 'dark' }, {}, 'dark', DARK],
      [{ 'vinc.site.theme.v3': 'light' }, {}, 'light', LIGHT],
      [{ 'vinc.site.theme.v2': 'dark' }, {}, 'light', LIGHT],
      [{ 'vinc.theme': 'light', 'vinc.site.theme.v3': 'dark' }, {}, 'light', LIGHT],
      [{ 'vinc.theme': 'dark' }, { prefersDark: false }, 'dark', DARK],
      [{ 'vinc.theme': 'auto' }, { prefersDark: false }, 'light', LIGHT],
      [{ 'vinc.theme': 'auto' }, { prefersDark: true }, 'dark', DARK],
      [{}, {}, 'light', LIGHT],
      [{ 'vinc.theme': 'dark' }, { storageFails: true }, 'light', LIGHT],
    ];
    for (const [stored, opts, theme, color] of cases) {
      assert.deepEqual(firstPaint(page, stored, opts), { theme, colors: [color] }, JSON.stringify([stored, opts]));
    }
  });
}

test('the desktop build is left as written, with no theme-color', () => {
  const page = shell('/');
  assert.equal(page, html);
  assert.doesNotMatch(page, /theme-color/);
});
