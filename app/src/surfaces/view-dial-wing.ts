import { entityItems, ringAt, workItems, type DialModel } from "./view-dial-model";
import { listed, type DialTime } from "./view-dial-time";

export const SLOT = 7;
export const SETTLED = 0.03;
export interface Wing { items: string[]; pos: number; target: number; u: number; open: boolean; cy: number | null }
export interface Pending { top: string; sub: string | null; ent: string | null }
export interface DialState { wings: Readonly<Record<string, Wing>>; top: string; all: boolean; actL: string | null; actD: string | null; pending: Pending | null; sel: string | null }
type T = Pick<DialTime, "asOf" | "basis">;

export const workKey = (g: string) => "L:" + g;
export const dataKey = (c: string) => "D:" + c;
const wing = (items: string[], open = false): Wing => ({ items, pos: 0, target: 0, u: open ? 1 : 0, open, cy: null });
const side = (k: string) => k.slice(0, 2);

export function initialDial(m: DialModel, t: T): DialState {
  const wings: Record<string, Wing> = { B: wing(m.tops.slice(), true), V: wing([], true) };
  for (const g of m.groups) wings[workKey(g)] = wing(workItems(m, g, t));
  for (const top of m.tops) for (const k of m.kids.get(top) || []) wings[dataKey(k)] = wing(entityItems(m, k, t));
  return { wings, top: m.tops[0] || "", all: false, actL: null, actD: null, pending: null, sel: null };
}

export function refreshDial(s: DialState, m: DialModel, t: T): DialState {
  const wings: Record<string, Wing> = { ...s.wings };
  for (const [k, w] of Object.entries(s.wings)) {
    if (k === "B" || k === "V") continue;
    const items = k.startsWith("L:") ? workItems(m, k.slice(2) as never, t) : entityItems(m, k.slice(2), t);
    wings[k] = { ...w, items, target: Math.min(w.target, Math.max(0, items.length - 1)), open: w.open && items.length > 0 };
  }
  const n = s.sel ? m.byId.get(s.sel) : undefined, sel = n && !listed(n, t) ? null : s.sel;
  return { ...s, wings, sel };
}

const put = (s: DialState, k: string, w: Partial<Wing>): DialState => ({ ...s, wings: { ...s.wings, [k]: { ...s.wings[k], ...w } } });

export function openSide(s: DialState, k: string, on: boolean): DialState {
  const p = side(k), wings: Record<string, Wing> = { ...s.wings };
  if (!s.all) for (const o of Object.keys(wings)) if (o !== k && o.startsWith(p) && wings[o].open) wings[o] = { ...wings[o], open: false };
  wings[k] = { ...wings[k], open: on };
  return { ...s, wings, ...(on ? (p === "L:" ? { actL: k } : { actD: k }) : {}) };
}

export type ExpandMode = "single" | "all" | "folded";

export function expandModeOf(s: DialState): ExpandMode {
  if (s.all) return "all";
  for (const [k, w] of Object.entries(s.wings)) {
    if ((k.startsWith("L:") || k.startsWith("D:")) && w.open) return "single";
  }
  return "folded";
}

export function setExpandMode(s: DialState, m: DialModel, mode: ExpandMode): DialState {
  if (mode === "folded") {
    const wings: Record<string, Wing> = { ...s.wings };
    for (const [k, w] of Object.entries(wings)) {
      if (k.startsWith("L:") || k.startsWith("D:")) wings[k] = { ...w, open: false };
    }
    return { ...s, all: false, wings, pending: null, sel: null };
  }
  let next = setAll(s, m, mode === "all");
  if (!openWork(next)) {
    const pickL = (next.actL && next.wings[next.actL]?.items.length ? next.actL : null)
      ?? m.groups.map(workKey).find((k) => (next.wings[k]?.items.length ?? 0) > 0) ?? null;
    if (pickL) next = openSide(next, pickL, true);
  }
  if (!next.pending || next.pending.top === next.top) {
    const kids = m.kids.get(next.top) || [];
    const hasOpenD = kids.some((k) => { const w = next.wings[dataKey(k)]; return !!w && w.open && w.items.length > 0; });
    if (!hasOpenD) {
      const pickD = (next.actD && kids.includes(next.actD.slice(2)) && next.wings[next.actD]?.items.length ? next.actD : null)
        ?? kids.map(dataKey).find((k) => (next.wings[k]?.items.length ?? 0) > 0) ?? null;
      if (pickD) next = openSide(next, pickD, true);
    }
  }
  const sel = next.sel ?? focusOf(next, openWork(next)) ?? focusOf(next, openData(next)) ?? (next.top || null);
  return { ...next, sel };
}

export function setAll(s: DialState, m: DialModel, on: boolean): DialState {
  const wings: Record<string, Wing> = { ...s.wings }, kids = m.kids.get(s.top) || [];
  const switching = !!s.pending && s.pending.top !== s.top;
  for (const [k, w] of Object.entries(wings)) {
    if (on && w.items.length && (k.startsWith("L:") || (!switching && k.startsWith("D:") && kids.includes(k.slice(2))))) wings[k] = { ...w, open: true };
    if (!on && ((k.startsWith("L:") && k !== s.actL) || (k.startsWith("D:") && k !== s.actD))) wings[k] = { ...w, open: false };
  }
  return { ...s, all: on, wings };
}

export function nearest(s: DialState, prefix: "L:" | "D:", y: number, mid = 350): string | null {
  let best: string | null = null, bd = Infinity;
  for (const [k, w] of Object.entries(s.wings)) if (k.startsWith(prefix) && w.open && w.items.length) { const d = Math.abs((w.cy ?? mid) - y); if (d < bd) { bd = d; best = k; } }
  return best;
}
export const wingAt = (s: DialState, zone: "L" | "B" | "D", y: number, mid?: number): string | null =>
  zone === "B" ? "B" : nearest(s, zone === "L" ? "L:" : "D:", y, mid);

export function focusOf(s: DialState, k: string | null): string | null {
  if (!k) return null; if (k === "B") return ringAt(s.wings.B.items, s.wings.B.target) ?? null;
  const w = s.wings[k]; return w && w.items.length ? w.items[Math.max(0, Math.min(w.items.length - 1, Math.round(w.target)))] : null;
}
export const openWork = (s: DialState): string | null => (s.actL && s.wings[s.actL]?.open ? s.actL : Object.keys(s.wings).find((k) => k.startsWith("L:") && s.wings[k].open) ?? null);
export const openData = (s: DialState): string | null => (s.actD && s.wings[s.actD]?.open ? s.actD : Object.keys(s.wings).find((k) => k.startsWith("D:") && s.wings[k].open) ?? null);

export function want(s: DialState, top: string, sub: string | null, ent: string | null): DialState {
  const next: DialState = { ...s, pending: { top, sub, ent } };
  if (top === s.top) return next;
  const wings: Record<string, Wing> = { ...s.wings, V: { ...s.wings.V, open: false } };
  for (const k of Object.keys(wings)) if (k.startsWith("D:") && wings[k].open) wings[k] = { ...wings[k], open: false };
  return { ...next, wings };
}

export function stepWing(s: DialState, k: string, by: number): DialState {
  if (k === "B") { const n = put(s, "B", { target: s.wings.B.target - by }); return want(n, ringAt(n.wings.B.items, n.wings.B.target) ?? s.top, null, null); }
  const w = s.wings[k]; if (!w) return s;
  return { ...put(s, k, { target: Math.max(0, Math.min(w.items.length - 1, Math.round(w.target) + by)) }), ...(k.startsWith("L:") ? { actL: k } : { actD: k }) };
}
export function jumpWing(s: DialState, k: string, to: "first" | "last"): DialState {
  const w = s.wings[k]; if (!w || k === "B") return s;
  return put(s, k, { target: to === "first" ? 0 : Math.max(0, w.items.length - 1) });
}

const dataSettled = (s: DialState) => Object.entries(s.wings).every(([k, w]) => !(k === "V" || k.startsWith("D:")) || w.u <= SETTLED);
export function applyPending(s: DialState, m: DialModel): DialState {
  const p = s.pending; if (!p) return s;
  let top = s.top; const wings: Record<string, Wing> = { ...s.wings };
  if (p.top !== s.top) { if (!dataSettled(s)) return s; top = p.top; wings.V = { ...wings.V, open: true }; }
  const kids = m.kids.get(top) || [];
  for (const k of Object.keys(wings)) if (k.startsWith("D:")) wings[k] = { ...wings[k], open: s.all && kids.includes(k.slice(2)) && wings[k].items.length > 0 };
  let actD = s.actD;
  if (p.sub) { const k = dataKey(p.sub), w = wings[k]; if (w && w.items.length) { const j = p.ent ? w.items.indexOf(p.ent) : -1; wings[k] = { ...w, open: true, ...(j >= 0 ? { target: j } : {}) }; actD = k; } }
  else if (!s.all && openWork(s)) {
    const pickD = (actD && kids.includes(actD.slice(2)) && wings[actD]?.items.length ? actD : null)
      ?? kids.map(dataKey).find((k) => (wings[k]?.items.length ?? 0) > 0) ?? null;
    if (pickD) { wings[pickD] = { ...wings[pickD], open: true }; actD = pickD; }
  }
  return { ...s, top, wings, actD, pending: null };
}

export function ease(w: Wing, reduced = false): { wing: Wing; moving: boolean } {
  const du = (w.open ? 1 : 0) - w.u, dp = w.target - w.pos; let moving = false, u = w.u, pos = w.pos;
  if (Math.abs(du) > 0.01) { u += reduced ? du : du * 0.32; moving = true; } else u = w.open ? 1 : 0;
  if (Math.abs(dp) > 0.01) { pos += reduced ? dp : dp * 0.35; moving = true; } else pos = w.target;
  return { wing: moving || u !== w.u || pos !== w.pos ? { ...w, u, pos } : w, moving };
}
export function frame(s: DialState, m: DialModel, reduced = false): { state: DialState; moving: boolean } {
  const a = applyPending(s, m); let moving = !!a.pending; const wings: Record<string, Wing> = {};
  for (const [k, w] of Object.entries(a.wings)) { const r = ease(w, reduced); wings[k] = r.wing; if (r.moving) moving = true; }
  return { state: { ...a, wings }, moving };
}
export const windowAlpha = (a: number): number => Math.max(0, Math.min(1, SLOT / 2 + 0.5 - a));
export function windowOf(w: Wing): number[] {
  const out: number[] = []; for (let i = 0; i < w.items.length; i++) if (windowAlpha(Math.abs(i - w.pos)) > 0) out.push(i); return out;
}
export function boundaryRows(s: DialState, mid: number, gap: number): { id: string; y: number }[] {
  const B = s.wings.B, n = B.items.length;
  return B.items.map((id, i) => { let d = ((i - B.pos) % n + n) % n; if (d > n / 2) d -= n; return { id, y: mid + d * gap }; });
}
