export type DocText = "small" | "medium" | "large";
export type DocWidth = "narrow" | "standard" | "wide";
export type DocLines = "compact" | "standard" | "relaxed";
export type DocPrefs = { text: DocText; width: DocWidth; lines: DocLines };

const DOC_PREFS_KEY = "vinc.doc.prefs";
export const DOC_DEFAULTS: DocPrefs = { text: "medium", width: "standard", lines: "standard" };
const CHOICES = {
  text: ["small", "medium", "large"],
  width: ["narrow", "standard", "wide"],
  lines: ["compact", "standard", "relaxed"],
} as const;

export function readDocPrefs(raw: string | null): DocPrefs {
  let o: Record<string, unknown> = {};
  try { o = raw ? JSON.parse(raw) ?? {} : {}; } catch { o = {}; }
  const pick = <K extends keyof DocPrefs>(k: K): DocPrefs[K] =>
    ((CHOICES[k] as readonly string[]).includes(o[k] as string) ? o[k] : DOC_DEFAULTS[k]) as DocPrefs[K];
  return { text: pick("text"), width: pick("width"), lines: pick("lines") };
}

function load(): DocPrefs {
  try { return readDocPrefs(localStorage.getItem(DOC_PREFS_KEY)); } catch { return { ...DOC_DEFAULTS }; }
}

function save(p: DocPrefs) {
  try { localStorage.setItem(DOC_PREFS_KEY, JSON.stringify(p)); } catch {} // catch-allow: localStorage unavailable or quota exceeded
}

export function applyDocPrefs(p: DocPrefs, root: HTMLElement = document.documentElement) {
  for (const k of Object.keys(CHOICES) as (keyof DocPrefs)[]) {
    if (p[k] === DOC_DEFAULTS[k]) root.removeAttribute(`data-doc-${k}`);
    else root.setAttribute(`data-doc-${k}`, p[k]);
  }
}

export const DOC_CHOICES = CHOICES;
export function currentDocPrefs(): DocPrefs { return load(); }
export function setDocPrefs(next: DocPrefs) {
  prefs = readDocPrefs(JSON.stringify(next));
  save(prefs);
  applyDocPrefs(prefs);
}

let prefs: DocPrefs = { ...DOC_DEFAULTS };

export function applyStoredDocPrefs() {
  prefs = load();
  applyDocPrefs(prefs);
}
