import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

const read = (f) => readFileSync(fileURLToPath(new URL(`../src/${f}`, import.meta.url)), "utf8");
const css = read("css/compass.css").replace(/\/\*[\s\S]*?\*\//g, "");

const rules = [...css.matchAll(/([^{}]+)\{([^}]*)\}/g)].map((m) => ({ sel: m[1].trim(), body: m[2] }));
const tokenRef = { "--c-soft": "--muted-foreground", "--c-mute": "--caption-foreground", "--c-ink": "--foreground" };

const block = (file, head) => {
  const src = read(file).replace(/\/\*[\s\S]*?\*\//g, "");
  const at = src.indexOf(head);
  assert.ok(at >= 0, `${file} has ${head}`);
  return src.slice(at, src.indexOf("}", at));
};
const channel = (body, name) => {
  const m = body.match(new RegExp(`${name}:\\s*([\\d.]+)\\s+([\\d.]+)%\\s+([\\d.]+)%`));
  assert.ok(m, `token ${name}`);
  return m.slice(1).map(Number);
};
const rgb = ([h, s, l]) => {
  s /= 100; l /= 100;
  const k = (n) => (n + h / 30) % 12, a = s * Math.min(l, 1 - l);
  return [0, 8, 4].map((n) => l - a * Math.max(-1, Math.min(k(n) - 3, Math.min(9 - k(n), 1))));
};
const lum = (c) => c.map((v) => (v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4)).reduce((t, v, i) => t + v * [0.2126, 0.7152, 0.0722][i], 0);
const contrast = (a, b) => { const [x, y] = [lum(a), lum(b)].sort((p, q) => q - p); return (x + 0.05) / (y + 0.05); };

const THEMES = [
  ["tokens.web.css", ':root[data-skin="web"] {'],
  ["tokens.web.css", ':root[data-skin="web"][data-theme="dark"] {'],
  ["tokens.desktop.css", ":root {"],
  ["tokens.desktop.css", '[data-theme="dark"] {'],
];

test("a far compass node dims its shapes, never its label", () => {
  const dimmed = rules.filter((r) => /\.node\.far\b/.test(r.sel) && /opacity/.test(r.body));
  assert.ok(dimmed.length > 0);
  for (const r of dimmed) for (const sel of r.sel.split(",")) assert.match(sel.trim(), /:not\(text\)$/, sel);
});

test("far compass labels take a theme token that reads at 4.5:1 on the graph background", () => {
  const fill = (re) => {
    const r = rules.filter((x) => re.test(x.sel) && /fill:/.test(x.body)).pop();
    assert.ok(r, String(re));
    const v = r.body.match(/fill:\s*var\((--c-[a-z]+)\)/);
    assert.ok(v && tokenRef[v[1]], `${r.sel} fills from a theme token`);
    return tokenRef[v[1]];
  };
  const label = fill(/\.node\.far text$/);
  for (const [file, head] of THEMES) {
    const body = block(file, head);
    const ratio = contrast(rgb(channel(body, label)), rgb(channel(body, "--background")));
    assert.ok(ratio >= 4.5, `${file} ${head} ${label} ${ratio.toFixed(2)}`);
  }
  const badge = fill(/\.node\.far \.badge$/);
  for (const [file, head] of THEMES.filter(([, h]) => h.includes("dark"))) {
    const body = block(file, head);
    const ratio = contrast(rgb(channel(body, badge)), rgb(channel(body, "--background")));
    assert.ok(ratio >= 4.5, `${file} ${head} ${badge} ${ratio.toFixed(2)}`);
  }
});
