import { TYPE_PREFIX, type DialModel, type DialNode } from "./view-dial-model";
import { listed, type DialTime } from "./view-dial-time";

export type NbTy = "ABOUT" | "ATTACH" | "ATTACH_DER" | "SUPERSEDES" | "DERIVES" | "RELATED" | "REL" | "TYPES" | "INHERITS";
export interface Nb { id: string; rel: string; ty: NbTy; up: string | null }
export interface RelCopy { about: string; attached: string; attachedDer: string; supersedes: string; derives: string; related: string; first: string; returns: string; types: string; subclass: string }

export const HIDDEN = new Set(["MENTIONS", "GOVERNS", "PATH_PARENT_OF", "IN_DOMAIN", "PARENT_OF", "CROSSES", "TYPED", "CONNECTS", "APPLIES_TO"]);
export const classId = (name: string): string => TYPE_PREFIX + name;
type T = Pick<DialTime, "asOf" | "basis">;

const seen = (m: DialModel, id: string, t: T): boolean => {
  if (m.classes.has(id)) return true;
  const n = m.byId.get(id); return !!n && listed(n, t);
};

export function neighbours(m: DialModel, id: string, t: T, L: RelCopy): Nb[] {
  const out: Nb[] = [], keys = new Set<string>();
  const add = (x: string, rel: string, ty: NbTy, up: string | null) => {
    if (x === id || !seen(m, x, t)) return; const k = x + "|" + rel; if (keys.has(k)) return; keys.add(k); out.push({ id: x, rel, ty, up });
  };
  for (const [a, b, type, role] of m.adj.get(id) || []) {
    const T0 = type.toUpperCase(), o = a === id ? b : a;
    if (HIDDEN.has(type)) continue;
    if (T0 === "ABOUT") add(o, L.about, "ABOUT", null);
    else if (T0 === "ATTACHES_TO") add(o, role === "derives_from" ? L.attachedDer : L.attached, role === "derives_from" ? "ATTACH_DER" : "ATTACH", b);
    else if (T0 === "SUPERSEDES") add(o, L.supersedes, "SUPERSEDES", b);
    else if (T0 === "DERIVES_FROM") add(o, L.derives, "DERIVES", b);
    else if (T0 === "RELATED_TO" || T0 === "RELATES_TO") add(o, L.related, "RELATED", null);
    else if (T0 === "PREREQUISITE_OF") add(o, L.first, "REL", a);
    else if (T0 === "RETURNS_TO") add(o, L.returns, "REL", a);
    else if (T0 === "INHERITS_FROM") add(o, L.subclass, "INHERITS", b);
    else add(o, type, "REL", a);
  }
  const n = m.byId.get(id);
  if (n?.k === "entity") for (const ty of n.ty || []) add(classId(ty), L.types, "TYPES", null);
  return out;
}

export function bridgesOf(m: DialModel, id: string, t: T): DialNode[] {
  const out: DialNode[] = [];
  for (const [a, b, type] of m.adj.get(id) || []) {
    if (type !== "CONNECTS") continue; const o = m.byId.get(a === id ? b : a);
    if (o && o.k === "bridge" && listed(o, t) && !out.includes(o)) out.push(o);
  }
  return out;
}

export function bridgeEnds(m: DialModel, bridge: string): string[] {
  return (m.adj.get(bridge) || []).filter(([a, , type]) => type === "CONNECTS" && a === bridge).map(([, b]) => b);
}

export const isWork = (n: DialNode | undefined): boolean => !!n && !n.dl && (n.k === "decision" || n.k === "record" || n.k === "episode" || n.k === "concept" || n.k === "doc");
