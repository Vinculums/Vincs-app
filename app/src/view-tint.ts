import { palette, topicJewels, type ThemeMode } from "./theme";
import { areaKeys } from "./area-key";

function jewelAt(list: readonly number[], i: number): string {
  const base = list[i % list.length];
  const round = Math.floor(i / list.length);
  const turn = round === 0 ? 0 : (round % 2 ? 1 : -1) * Math.ceil(round / 2) * 20;
  return turn ? rotateHue(base, turn) : hex(base);
}

const hex = (n: number) => `#${n.toString(16).padStart(6, "0")}`;

function rotateHue(n: number, deg: number): string {
  const r = (n >> 16) / 255, g = ((n >> 8) & 255) / 255, b = (n & 255) / 255;
  const max = Math.max(r, g, b), min = Math.min(r, g, b), l = (max + min) / 2, d = max - min;
  if (d === 0) return hex(n);
  const s = d / (1 - Math.abs(2 * l - 1));
  const h0 = max === r ? ((g - b) / d) % 6 : max === g ? (b - r) / d + 2 : (r - g) / d + 4;
  const h = (((h0 * 60 + deg) % 360) + 360) % 360;
  const c = (1 - Math.abs(2 * l - 1)) * s, x = c * (1 - Math.abs(((h / 60) % 2) - 1)), m = l - c / 2;
  const seg = Math.floor(h / 60);
  const [r1, g1, b1] = seg === 0 ? [c, x, 0] : seg === 1 ? [x, c, 0] : seg === 2 ? [0, c, x]
    : seg === 3 ? [0, x, c] : seg === 4 ? [x, 0, c] : [c, 0, x];
  const q = (v: number) => Math.round((v + m) * 255).toString(16).padStart(2, "0");
  return `#${q(r1)}${q(g1)}${q(b1)}`;
}


const TOPIC_TURN = [0, 4, -4, 8, -8, 12, -12];

function rawPlanColour(a: number, k: number, mode: ThemeMode): string {
  const base = jewelAt(topicJewels[mode], a), turn = TOPIC_TURN[k % TOPIC_TURN.length];
  return turn ? rotateHue(parseInt(base.slice(1), 16), turn) : base;
}
export function planColour(a: number, k: number, mode: ThemeMode): string {
  return markColour(rawPlanColour(a, k, mode), mode);
}

export function tintPlan(domains: (string | undefined)[], mode: ThemeMode): {
  topics: Map<string, string>; areas: Map<string, string>; areaOf: Map<string, string>;
} {
  const uniq = [...new Set(domains.map((d) => (d || "").trim()).filter(Boolean))].sort();
  const keys = areaKeys(uniq);
  const areaList = [...new Set(keys)].sort();
  const rank = new Map(areaList.map((a, i) => [a, i]));
  const areas = new Map(areaList.map((a, i) => [a, planColour(i, 0, mode)]));
  const seen = new Map<string, number>();
  const topics = new Map<string, string>(), areaOf = new Map<string, string>();
  uniq.forEach((d, i) => {
    const a = keys[i], k = seen.get(a) ?? 0;
    seen.set(a, k + 1);
    topics.set(d, planColour(rank.get(a)!, k, mode));
    areaOf.set(d, a);
  });
  return { topics, areas, areaOf };
}

const MARK_FLOOR = 3;
const GROUND_EPSILON = 0.005;
const ROW_HOVER = 0.07, ROW_PICK = 0.16;

type Rgb = [number, number, number];
const rgbOf = (n: number): Rgb => [(n >> 16) / 255, ((n >> 8) & 255) / 255, (n & 255) / 255];
const lin = (v: number) => (v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4);
const gam = (v: number) => (v <= 0.0031308 ? 12.92 * v : 1.055 * v ** (1 / 2.4) - 0.055);
const lum = (c: Rgb) => 0.2126 * lin(c[0]) + 0.7152 * lin(c[1]) + 0.0722 * lin(c[2]);
const over = (fg: Rgb, a: number, bg: Rgb): Rgb => [0, 1, 2].map((i) => Math.round((fg[i] * a + bg[i] * (1 - a)) * 255) / 255) as Rgb;
const roundHalfEven = (x: number) => { const f = Math.floor(x), d = x - f; return d > 0.5 + 1e-9 ? f + 1 : d < 0.5 - 1e-9 ? f : f % 2 === 0 ? f : f + 1; };
function drawnRgb(n: number): Rgb {
  const [r, g, b] = rgbOf(n), mx = Math.max(r, g, b), mn = Math.min(r, g, b), l = (mx + mn) / 2, d = mx - mn;
  let h = 0, s = 0;
  if (d > 0) {
    s = l <= 0.5 ? d / (mx + mn) : d / (2 - mx - mn);
    const rc = (mx - r) / d, gc = (mx - g) / d, bc = (mx - b) / d;
    h = ((((r === mx ? bc - gc : g === mx ? 2 + rc - bc : 4 + gc - rc) / 6) % 1) + 1) % 1;
  }
  const H = roundHalfEven(h * 360) % 360, S = roundHalfEven(s * 100) / 100, L = roundHalfEven(l * 100) / 100;
  const k = (m: number) => (m + H / 30) % 12, a = S * Math.min(L, 1 - L);
  const f = (m: number) => Math.round((L - a * Math.max(-1, Math.min(k(m) - 3, 9 - k(m), 1))) * 255) / 255;
  return [f(0), f(8), f(4)];
}

const groundCache = new Map<ThemeMode, number[]>();
function groundLums(mode: ThemeMode): number[] {
  let g = groundCache.get(mode);
  if (g) return g;
  const p = palette[mode], base = drawnRgb(mode === "light" ? p.surface : p.background), drawer = drawnRgb(p.card);
  g = [base, drawer].flatMap((s) => [s, over(drawnRgb(p.text), ROW_HOVER, s), over(drawnRgb(p.ring), ROW_PICK, s)]).map(lum);
  groundCache.set(mode, g);
  return g;
}
const worstRatio = (c: Rgb, mode: ThemeMode) => Math.min(...groundLums(mode).map((b) => {
  const a = lum(c); return (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
}));

function toLab(c: Rgb): Rgb {
  const [r, g, b] = c.map(lin);
  const l = Math.cbrt(0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b);
  const m = Math.cbrt(0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b);
  const s = Math.cbrt(0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b);
  return [0.2104542553 * l + 0.793617785 * m - 0.0040720468 * s,
    1.9779984951 * l - 2.428592205 * m + 0.4505937099 * s,
    0.0259040371 * l + 0.7827717662 * m - 0.808675766 * s];
}
function fromLab(L: number, a: number, b: number): Rgb | null {
  const l = (L + 0.3963377774 * a + 0.2158037573 * b) ** 3;
  const m = (L - 0.1055613458 * a - 0.0638541728 * b) ** 3;
  const s = (L - 0.0894841775 * a - 1.291485548 * b) ** 3;
  const out = [4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s,
    -1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s,
    -0.0041960863 * l - 0.7034186147 * m + 1.707614701 * s];
  return out.every((v) => v >= -1e-7 && v <= 1 + 1e-7) ? (out.map((v) => gam(Math.min(1, Math.max(0, v)))) as Rgb) : null;
}
function atL(L: number, C: number, h: number): Rgb {
  const at = (c: number) => fromLab(L, c * Math.cos(h), c * Math.sin(h));
  const full = at(C);
  if (full) return full;
  let lo = 0, hi = C;
  for (let i = 0; i < 24; i++) { const mid = (lo + hi) / 2; if (at(mid)) lo = mid; else hi = mid; }
  return at(lo)!;
}
const toHex = (c: Rgb) => `#${c.map((v) => Math.round(v * 255).toString(16).padStart(2, "0")).join("")}`;
const markCache = new Map<string, string>();

function markColour(hexColour: string, mode: ThemeMode): string {
  const key = `${mode}${hexColour}`, hit = markCache.get(key);
  if (hit) return hit;
  const need = MARK_FLOOR + GROUND_EPSILON, src = rgbOf(parseInt(hexColour.slice(1), 16));
  let out = hexColour.toLowerCase();
  if (worstRatio(src, mode) < need) {
    const lab0 = toLab(src), [L, a, b] = lab0, C = Math.hypot(a, b), h = Math.atan2(b, a), end = mode === "light" ? 0 : 1;
    const q = (c: Rgb): Rgb => c.map((v) => Math.round(v * 255) / 255) as Rgb;
    let best = Infinity;
    for (let cs = 0.5; cs <= 1.1 + 1e-9; cs += 0.02) {
      let lo = 0, hi = 1;
      for (let i = 0; i < 30; i++) { const t = (lo + hi) / 2; if (worstRatio(q(atL(L + (end - L) * t, C * cs, h)), mode) >= need) hi = t; else lo = t; }
      const c = q(atL(L + (end - L) * hi, C * cs, h));
      if (worstRatio(c, mode) < need) continue;
      const l1 = toLab(c), d = Math.hypot(l1[0] - lab0[0], l1[1] - lab0[1], l1[2] - lab0[2]);
      if (d < best) { best = d; out = toHex(c); }
    }
  }
  markCache.set(key, out);
  return out;
}

const passes = (hexColour: string, mode: ThemeMode) => worstRatio(rgbOf(parseInt(hexColour.slice(1), 16)), mode) >= MARK_FLOOR + GROUND_EPSILON;
export const floorKit = { rawPlanColour, passes, floor: MARK_FLOOR, turns: TOPIC_TURN.length };

export function topicRing(r: number, colour: string, width: number, cls = ""): string {
  const n = Math.max(8, Math.round((2 * Math.PI * r) / 4.2)), per = (2 * Math.PI * r) / n, dash = per * 0.55;
  return `<circle${cls ? ` class="${cls}"` : ""} cx="0" cy="0" r="${r}" fill="none" style="stroke:${colour}" stroke-width="${width}"`
    + ` stroke-dasharray="${dash.toFixed(2)} ${(per - dash).toFixed(2)}" stroke-linecap="butt"/>`;
}

export function topicRingIcon(size = 11, width = 2): string {
  const h = size / 2, r = h - width / 2;
  return `<svg viewBox="${-h} ${-h} ${size} ${size}" width="${size}" height="${size}" aria-hidden="true" focusable="false">${topicRing(r, "currentColor", width)}</svg>`;
}
