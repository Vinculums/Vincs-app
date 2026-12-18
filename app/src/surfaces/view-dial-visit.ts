import { groupOf, type DialModel, type DialNode } from "./view-dial-model";
import { frame, openSide, workKey, type DialState } from "./view-dial-wing";
import { selectNode } from "./view-dial-follow";
import { ended, listed, type DialTime } from "./view-dial-time";
import { HOPS, type Hops } from "./view-dial-lines";

export const VISIT_KEY = "vinc.dial.visit";
export const VISIT_DAYS = 7;
const DAY = 86400000;
export interface Visit { at: string; open: string[]; top: string; all: boolean; sel: string | null; hops: Hops; infer: boolean }
export type VisitStore = Pick<Storage, "getItem" | "setItem">;
type T = Pick<DialTime, "asOf" | "basis">;

export const visitKey = (space: string): string => `${VISIT_KEY}:${space}`;
export function readVisit(s: VisitStore, space: string): Visit | null {
  try {
    const v = JSON.parse(s.getItem(visitKey(space)) || "null");
    if (!v || typeof v.at !== "string" || Number.isNaN(Date.parse(v.at))) return null;
    return { at: v.at, open: Array.isArray(v.open) ? v.open.filter((k: unknown) => typeof k === "string") : [], top: typeof v.top === "string" ? v.top : "",
      all: v.all === true, sel: typeof v.sel === "string" ? v.sel : null, hops: HOPS.includes(v.hops) ? v.hops : 2, infer: v.infer === true };
  } catch { return null; }
}
export function writeVisit(s: VisitStore, space: string, v: Visit): void {
  try { s.setItem(visitKey(space), JSON.stringify(v)); } catch { return; }
}
export const isFresh = (v: Visit | null, now: number): v is Visit => !!v && now - Date.parse(v.at) >= 0 && now - Date.parse(v.at) <= VISIT_DAYS * DAY;
export function visitOf(s: DialState, hops: Hops, infer: boolean, at: string): Visit {
  const open = Object.entries(s.wings).filter(([k, w]) => k !== "B" && k !== "V" && w.open).map(([k]) => k);
  return { at, open, top: s.top, all: s.all, sel: s.sel, hops, infer };
}

export function settle(s: DialState, m: DialModel): DialState {
  for (let i = 0; i < 8; i++) { const r = frame(s, m, true); s = r.state; if (!r.moving) break; }
  return s;
}
const live = (n: DialNode | undefined, t: T): boolean => !!n && listed(n, t) && !ended(n, t);
export function successorOf(m: DialModel, id: string, t: T): string | null {
  const by = (m.adj.get(id) || []).filter(([a, b, r]) => r === "SUPERSEDES" && b === id && a !== id).map(([a]) => m.byId.get(a));
  return by.find((n) => live(n, t))?.id ?? null;
}

export type Restored = { state: DialState; seed: false } | { state: null; seed: true };
export function restoreVisit(base: DialState, m: DialModel, v: Visit, t: T): Restored {
  let sel = v.sel, group: string | null = null;
  if (sel && !m.byId.has(sel) && !m.classes.has(sel) && !m.tops.includes(sel)) return { state: null, seed: true };
  const n = sel ? m.byId.get(sel) : undefined;
  if (n && !live(n, t)) { const g = groupOf(n); sel = successorOf(m, n.id, t); if (!sel && g) group = workKey(g); }
  let s: DialState = { ...base, all: v.all, sel: null };
  const B = s.wings.B, i = B.items.indexOf(v.top);
  if (i >= 0) s = { ...s, top: v.top, wings: { ...s.wings, B: { ...B, target: i, pos: i } } };
  if (sel) s = selectNode(s, m, sel);
  s = settle(s, m);
  for (const k of [...v.open, ...(group ? [group] : [])]) if (s.wings[k]?.items.length && (!k.startsWith("D:") || (m.kids.get(s.top) || []).includes(k.slice(2)))) s = openSide(s, k, true);
  return { state: settle(s, m), seed: false };
}

export interface Since { day: string; fresh: string[]; ended: string[]; newest: string | null }
export function sinceVisit(m: DialModel, v: Visit, t: T): Since {
  const day = v.at.slice(0, 10), work = m.groups.flatMap((g) => m.work.get(g) || []);
  const fresh = work.filter((n) => live(n, t) && !!n.ra && n.ra > v.at);
  const endedNow = (m.work.get("decision") || []).filter((n) => !!n.vu && n.vu.slice(0, 10) > day && n.vu.slice(0, 10) <= t.asOf);
  const decs = fresh.filter((n) => n.k === "decision").sort((a, b) => b.ra!.localeCompare(a.ra!));
  return { day, fresh: fresh.map((n) => n.id), ended: endedNow.map((n) => n.id), newest: decs[0]?.id ?? null };
}

export function revealWork(s: DialState, m: DialModel, id: string): DialState {
  const n = m.byId.get(id), g = n ? groupOf(n) : null; if (!g) return selectNode(s, m, id);
  const k = workKey(g), o = openSide(s, k, true), w = o.wings[k], j = w ? w.items.indexOf(id) : -1;
  return selectNode(j >= 0 ? { ...o, wings: { ...o.wings, [k]: { ...w, target: j } } } : o, m, id);
}
