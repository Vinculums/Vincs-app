export type EdgeKind = "directed" | "bridge" | "cross" | "related";
export const ANCESTRY_RELS = ["DERIVES_FROM", "INHERITS_FROM"];
const DIRECTED_RELS = ["PREREQUISITE_OF", ...ANCESTRY_RELS];
export function edgeKindOf(e: { type: string; cross_domain?: boolean }): EdgeKind {
  if (DIRECTED_RELS.includes(e.type)) return "directed";
  if (e.type === "CONNECTS") return "bridge";
  if (e.cross_domain) return "cross";
  return "related";
}

export type ViewPrefs = {
  railW: number | null;
  cardOpen: boolean | null;
};


export const dayOf = (ts: string): string => ts.slice(0, 10);
export const utcDay = (t: Date): string => dayOf(t.toISOString());
export function localStamp(t: Date | string): string {
  if (typeof t === "string" && t.length <= 10) return t;
  const d = typeof t === "string" ? new Date(t) : t;
  if (Number.isNaN(d.getTime())) return typeof t === "string" ? t : "";
  return new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, 19);
}

export const RAIL_MIN = 16;
export const RAIL_MAX = 120;

const KEY = "vinc.view.prefs";
const PREFS_VERSION = 6;
const DEFAULTS: ViewPrefs = {
  railW: null,
  cardOpen: null,
};

export function loadPrefs(): ViewPrefs {
  try {
    const raw = localStorage.getItem(KEY);
    if (!raw) return { ...DEFAULTS };
    const p = JSON.parse(raw);
    const w = Number(p?.railW);
    return { railW: w > 0 ? Math.min(RAIL_MAX, Math.max(RAIL_MIN, w)) : DEFAULTS.railW,
      cardOpen: typeof p?.cardOpen === "boolean" ? p.cardOpen : DEFAULTS.cardOpen };
  } catch {
    return { ...DEFAULTS };
  }
}

export function shellRailW(): number {
  const w = typeof document === "undefined" ? NaN
    : parseFloat(getComputedStyle(document.documentElement).getPropertyValue("--side-panel-w"));
  return Math.min(RAIL_MAX, Math.max(RAIL_MIN, Number.isFinite(w) ? w : RAIL_MIN));
}

export function savePrefs(p: ViewPrefs) {
  localStorage.setItem(KEY, JSON.stringify({ ...p, pv: PREFS_VERSION }));
}

