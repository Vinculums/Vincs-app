import { TYPE_PREFIX, turnTo, type DialModel } from "./view-dial-model";
import { focusOf, openData, openWork, want, type DialState, type Pending } from "./view-dial-wing";

const POINTS = new Set(["ABOUT", "ATTACHES_TO", "TYPED", "GOVERNS", "APPLIES_TO"]);

export function followTarget(m: DialModel, id: string): Pending | null {
  const out = (m.adj.get(id) || []).filter(([a]) => a === id).map(([, b, t]) => [b, t] as const);
  const to = out.filter(([, t]) => POINTS.has(t.toUpperCase())).map(([b]) => b);
  const isClass = (x: string) => x.startsWith(TYPE_PREFIX) && m.classes.has(x), isEnt = (x: string) => m.classOf.has(x);
  let cls = to.find(isClass) ?? null, ent = to.find(isEnt) ?? null;
  if (!cls && !ent) ent = out.map(([b]) => b).find(isEnt) ?? null;
  if (ent && !cls) cls = m.classOf.get(ent)!;
  if (!cls) return null;
  const top = m.topOf(cls), sub = cls === top && !ent ? null : ent ? m.classOf.get(ent)! : m.subOf(cls);
  return { top, sub, ent };
}

export function turnTop(s: DialState, top: string): DialState {
  const B = s.wings.B, i = B.items.indexOf(top); if (i < 0) return s;
  return { ...s, wings: { ...s.wings, B: { ...B, target: turnTo(B.items.length, B.target, i) } } };
}

export function followFrom(s: DialState, m: DialModel, zone: "L" | "B" | "D"): DialState {
  if (zone === "B") { const top = focusOf(s, "B"); return top ? want({ ...s, sel: top }, top, null, null) : s; }
  if (zone === "D") return { ...s, sel: focusOf(s, openData(s)) };
  const id = focusOf(s, openWork(s)); if (!id) return s;
  const p = followTarget(m, id), sel = { ...s, sel: id };
  return p ? want(turnTop(sel, p.top), p.top, p.sub, p.ent) : sel;
}

export function selectNode(s: DialState, m: DialModel, id: string): DialState {
  const sub = m.classOf.get(id);
  if (sub) { const top = m.topOf(sub); return want(turnTop({ ...s, sel: id }, top), top, sub, id); }
  if (m.tops.includes(id)) return want(turnTop({ ...s, sel: id }, id), id, null, null);
  const p = followTarget(m, id), sel = { ...s, sel: id };
  return p ? want(turnTop(sel, p.top), p.top, p.sub, p.ent) : sel;
}
