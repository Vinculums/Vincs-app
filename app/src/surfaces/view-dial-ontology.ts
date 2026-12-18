import type { DecisionsInForce, EntityBrief } from "../entity-force";

export const forceOf = (brief: EntityBrief | null | undefined): DecisionsInForce | null => brief?.decisions_in_force || null;
export const briefKey = (entity: string, asOf: string): string => `${entity}@${asOf}`;

export type Force = Map<string, { st: "force" | "over" | "conflict"; own: boolean }>;
export function forceMap(f: DecisionsInForce | null, entity: string): Force {
  const out: Force = new Map(); if (!f) return out;
  for (const d of f.decisions || []) out.set(d.id, { st: "force", own: d.via === entity });
  for (const d of f.overridden || []) out.set(d.id, { st: "over", own: d.via === entity });
  for (const c of f.conflicts || []) for (const s of c.sides || []) if (s.id) out.set(s.id, { st: "conflict", own: s.via === entity });
  return out;
}
