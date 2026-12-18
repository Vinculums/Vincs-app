import { NO_TYPE, TYPE_PREFIX, groupOf, type DialModel, type DialNode } from "./view-dial-model";
import { openSide, want, workKey, type DialState, type Wing } from "./view-dial-wing";
import { selectNode, turnTop } from "./view-dial-follow";
import { ended, listed, whenOf, type DialTime } from "./view-dial-time";
import { HIDDEN_LINES } from "./view-dial-lines";

export type SeedWhy = "recent" | "linked" | "concept" | "subclass";
export interface Seed { id: string; why: SeedWhy; cross: number }
export const OPEN_DELAY = 380;

const dayDiff = (a: string, b: string) => (Date.parse(b) - Date.parse(a)) / 86400000;
const isData = (n?: DialNode) => !!n && !!n.dl;
const lines = (m: DialModel, id: string) => (m.adj.get(id) || []).filter((e) => !HIDDEN_LINES.has(e[2]));

export function crossCount(m: DialModel, id: string): number {
  const me = m.byId.get(id); return lines(m, id).filter(([a, b]) => isData(m.byId.get(a === id ? b : a)) !== isData(me)).length;
}
const pointsAtData = (m: DialModel, id: string) => lines(m, id).some(([a, b]) => { const o = m.byId.get(a === id ? b : a); return !!o && (o.k === "entity" || o.id.startsWith(TYPE_PREFIX)); });

export function seedOf(m: DialModel, t: Pick<DialTime, "asOf" | "basis">, only?: ReadonlySet<string>): Seed | null {
  const live = (n: DialNode) => listed(n, t) && !ended(n, t);
  const decs = (m.work.get("decision") || []).filter((n) => live(n) && (!only || only.has(n.id)));
  const byTime = (a: DialNode, b: DialNode) => whenOf(b, t.basis).localeCompare(whenOf(a, t.basis));
  const recent = decs.filter((n) => { const w = whenOf(n, t.basis); return !!w && dayDiff(w, t.asOf) <= 30 && dayDiff(w, t.asOf) >= 0 && pointsAtData(m, n.id); })
    .sort((a, b) => byTime(a, b) || crossCount(m, b.id) - crossCount(m, a.id));
  if (recent.length) return { id: recent[0].id, why: "recent", cross: crossCount(m, recent[0].id) };
  const linked = decs.filter((n) => lines(m, n.id).length).sort(byTime);
  if (linked.length) return { id: linked[0].id, why: "linked", cross: crossCount(m, linked[0].id) };
  if (only) return null;
  const cons = (m.work.get("concept") || []).filter(live).sort((a, b) => lines(m, b.id).length - lines(m, a.id).length);
  if (cons.length) return { id: cons[0].id, why: "concept", cross: crossCount(m, cons[0].id) };
  let best: string | null = null, n = -1;
  for (const [sub, l] of m.members) if (sub !== NO_TYPE && l.length > n) { best = sub; n = l.length; }
  if (best == null && m.members.has(NO_TYPE)) best = NO_TYPE;
  return best == null ? null : { id: best, why: "subclass", cross: 0 };
}

export function seedEntry(s: DialState, m: DialModel, seed: Seed | null): { closed: DialState; open: DialState } {
  const wings: Record<string, Wing> = {};
  for (const [k, w] of Object.entries(s.wings)) wings[k] = k === "B" || k === "V" ? w : { ...w, open: false, u: 0 };
  const closed: DialState = { ...s, wings, all: false, actL: null, actD: null, pending: null, sel: null };
  if (!seed) return { closed, open: closed };
  if (seed.why === "subclass") { const top = m.topOf(seed.id); return { closed, open: want(turnTop(closed, top), top, seed.id === top ? (m.members.has(top) ? top : null) : seed.id, null) }; }
  const n = m.byId.get(seed.id), g = n ? groupOf(n) : null;
  let open = g ? openSide(closed, workKey(g), true) : closed;
  const k = g ? workKey(g) : null, w = k ? open.wings[k] : null, j = w ? w.items.indexOf(seed.id) : -1;
  if (k && w && j >= 0) open = { ...open, wings: { ...open.wings, [k]: { ...w, target: j } } };
  return { closed, open: selectNode(open, m, seed.id) };
}
