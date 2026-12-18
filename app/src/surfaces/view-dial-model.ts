import { ended, listed, whenOf, type DialTime, type TimedNode } from "./view-dial-time";

export interface DialNode extends TimedNode { id: string; k: string; t: string; ty?: string[]; dl?: true; ra?: string }
export type DialEdge = [string, string, string, string?];
export interface DialData { nodes: readonly DialNode[]; edges: readonly DialEdge[] }
export type GroupKey = "decision" | "record" | "episode" | "concept";
export interface DialClass { id: string; name: string; t: string; parent: string | null; vu?: string; by: string | null; synthetic: boolean }
export interface DialModel {
  byId: Map<string, DialNode>; groups: GroupKey[]; work: Map<GroupKey, DialNode[]>; classes: Map<string, DialClass>;
  tops: string[]; kids: Map<string, string[]>; members: Map<string, DialNode[]>; classOf: Map<string, string>; adj: Map<string, DialEdge[]>; subOf: (c: string) => string; topOf: (c: string) => string;
}

export const TYPE_PREFIX = "concept:type.";
export const NO_TYPE = "type:none";
export const GROUPS: readonly GroupKey[] = ["decision", "record", "episode", "concept"];
export const groupOf = (n: DialNode): GroupKey | null =>
  n.dl || n.k === "bridge" || n.k === "topic" ? null : n.k === "decision" || n.k === "record" || n.k === "episode" ? n.k : n.k === "concept" || n.k === "doc" ? "concept" : null;
export const mod = (i: number, n: number): number => (n ? ((i % n) + n) % n : 0);
export const ringAt = <T,>(list: readonly T[], target: number): T | undefined => list[mod(Math.round(target), list.length)];
export function turnTo(n: number, cur: number, i: number): number {
  const c = Math.round(cur); let d = mod(i - mod(c, n), n); if (d > n / 2) d -= n; return c + d;
}

const classId = (name: string) => TYPE_PREFIX + name;
export function dialModel(data: DialData): DialModel {
  const byId = new Map(data.nodes.map((n) => [n.id, n])), adj = new Map<string, DialEdge[]>(data.nodes.map((n) => [n.id, []]));
  for (const e of data.edges) { if (!byId.has(e[0]) || !byId.has(e[1])) continue; adj.get(e[0])!.push(e); adj.get(e[1])!.push(e); }
  const classes = new Map<string, DialClass>();
  for (const n of data.nodes) if (n.id.startsWith(TYPE_PREFIX)) classes.set(n.id, { id: n.id, name: n.id.slice(TYPE_PREFIX.length), t: n.t, parent: null, vu: n.vu, by: null, synthetic: false });
  for (const [a, b, t] of data.edges) {
    if (t === "INHERITS_FROM" && classes.has(a) && classes.has(b) && a !== b) classes.get(a)!.parent = b;
    if (t === "SUPERSEDES" && classes.has(a) && classes.has(b)) classes.get(b)!.by = a;
  }
  const ents = data.nodes.filter((n) => n.k === "entity");
  for (const e of ents) for (const ty of e.ty || []) if (!classes.has(classId(ty))) classes.set(classId(ty), { id: classId(ty), name: ty, t: ty, parent: null, by: null, synthetic: true });
  const topOf = (c: string) => { const seen = new Set<string>(); let x = c; while (classes.get(x)?.parent && !seen.has(x)) { seen.add(x); x = classes.get(x)!.parent!; } return x; };
  const subOf = (c: string) => { const seen = new Set<string>(); let x = c; while (classes.get(x)?.parent && classes.get(classes.get(x)!.parent!)?.parent && !seen.has(x)) { seen.add(x); x = classes.get(x)!.parent!; } return x; };
  const members = new Map<string, DialNode[]>(), classOf = new Map<string, string>();
  for (const e of ents) { const ty = (e.ty || [])[0], sub = ty ? subOf(classId(ty)) : NO_TYPE; classOf.set(e.id, sub); if (!members.has(sub)) members.set(sub, []); members.get(sub)!.push(e); }
  const tops = [...classes.values()].filter((c) => !c.parent).map((c) => c.id);
  const kids = new Map<string, string[]>(tops.map((t) => [t, [] as string[]]));
  for (const c of classes.values()) if (c.parent && topOf(c.id) !== c.id && subOf(c.id) === c.id) kids.get(topOf(c.id))?.push(c.id);
  for (const t of tops) if (members.has(t)) kids.get(t)!.unshift(t);
  if (members.has(NO_TYPE)) { tops.push(NO_TYPE); kids.set(NO_TYPE, [NO_TYPE]); }
  const ab = (e: DialNode) => adj.get(e.id)!.filter(([a, b]) => { const o = byId.get(a === e.id ? b : a); return !!o && !o.dl; }).length;
  const relN = (e: DialNode) => adj.get(e.id)!.filter(([a, b, t]) => { const o = byId.get(a === e.id ? b : a); return !!o && !!o.dl && t !== "TYPED" && t !== "INHERITS_FROM"; }).length;
  const score = new Map(ents.map((e) => [e.id, [ab(e), relN(e)] as const]));
  for (const l of members.values()) l.sort((a, b) => score.get(b.id)![0] - score.get(a.id)![0] || score.get(b.id)![1] - score.get(a.id)![1] || a.t.localeCompare(b.t));
  const work = new Map<GroupKey, DialNode[]>(GROUPS.map((g) => [g, [] as DialNode[]]));
  for (const n of data.nodes) { const g = groupOf(n); if (g) work.get(g)!.push(n); }
  return { byId, groups: GROUPS.slice(), work, classes, tops, kids, members, classOf, adj, subOf: (c) => (c === NO_TYPE ? c : subOf(c)), topOf: (c) => (c === NO_TYPE ? c : topOf(c)) };
}

export function workItems(m: DialModel, g: GroupKey, t: Pick<DialTime, "asOf" | "basis">): string[] {
  const l = (m.work.get(g) || []).filter((n) => listed(n, t)), by = (a: DialNode, b: DialNode) => whenOf(b, t.basis).localeCompare(whenOf(a, t.basis));
  return [...l.filter((n) => !ended(n, t)).sort(by), ...l.filter((n) => ended(n, t)).sort(by)].map((n) => n.id);
}
export function entityItems(m: DialModel, sub: string, t: Pick<DialTime, "asOf" | "basis">): string[] {
  const l = (m.members.get(sub) || []).filter((n) => listed(n, t));
  return [...l.filter((n) => !ended(n, t)), ...l.filter((n) => ended(n, t))].map((n) => n.id);
}
export function classTime(m: DialModel, id: string, t: Pick<DialTime, "asOf">): { ended: boolean; by: string | null } {
  const c = m.classes.get(id); if (!c) return { ended: false, by: null };
  return { ended: !!c.vu && c.vu.slice(0, 10) <= t.asOf, by: c.by };
}
