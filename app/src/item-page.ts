export type ItemLink = {
  id: string; title: string; domain?: string; type: string; dir: string;
  evidence?: boolean; evidence_text?: string;
  valid_from?: string; valid_until?: string;
  temporal?: { created_at?: string | null; valid_from?: string | null; valid_until?: string | null;
               superseded_by?: string | null } | null;
};

export type Saying =
  | { from: "prop"; key: string; text: string }
  | { from: "relation"; type: string; dir: string; id: string; title: string; text: string };

const NOT_SAID = new Set(["code", "subject_path", "figma", "measured_at", "measured_ref", "superseded_by",
  "valid_from", "valid_until", "date", "decided_at", "decided_by", "status", "values", "owner_words",
  "run_id", "role", "outcome", "trace_ref", "doc_id", "entity", "predicate", "scope", "value"]);
const FIRST = ["ruling", "chosen", "why", "note", "summary", "description", "correction"];

const sentence = (v: unknown): v is string =>
  typeof v === "string" && v.trim().length > 12 && /\s/.test(v.trim());

export function sayings(props: Record<string, unknown> | null | undefined, links: ItemLink[]): Saying[] {
  const p = props || {};
  const keys = Object.keys(p).filter((k) => !NOT_SAID.has(k) && sentence(p[k]));
  keys.sort((a, b) => {
    const ia = FIRST.indexOf(a), ib = FIRST.indexOf(b);
    return (ia < 0 ? 99 : ia) - (ib < 0 ? 99 : ib) || a.localeCompare(b);
  });
  const out: Saying[] = keys.map((k) => ({ from: "prop" as const, key: k, text: (p[k] as string).trim() }));
  for (const l of links) {
    const text = (l.evidence_text || "").trim();
    if (!sentence(text)) continue;
    out.push({ from: "relation", type: l.type, dir: l.dir, id: l.id, title: l.title, text });
  }
  return out;
}

export function statedStart(validFrom: string | null | undefined,
                            props: Record<string, unknown> | null | undefined): string {
  if (validFrom) return "";
  const p = props || {};
  for (const k of ["date", "decided_at"]) {
    const v = p[k];
    if (typeof v === "string" && /^\d{4}(-\d{2}(-\d{2})?)?$/.test(v.trim())) return v.trim();
  }
  return "";
}

export type Step = { id: string; title: string; date: string; ended: string;
  rel: "self" | "replaces" | "replaced_by" | "related" };

const dayOf = (s: string | null | undefined) => (s || "").slice(0, 10);

export function decisionSteps(self: { id: string; title: string; validFrom?: string | null;
  validUntil?: string | null; createdAt?: string | null }, links: ItemLink[]): Step[] {
  const steps = new Map<string, Step>();
  steps.set(self.id, { id: self.id, title: self.title, date: dayOf(self.validFrom || self.createdAt),
    ended: dayOf(self.validUntil), rel: "self" });
  for (const l of links) {
    const isDecision = l.id.startsWith("decision:");
    const supersede = l.type === "SUPERSEDES";
    if (!supersede && !isDecision) continue;
    if (steps.has(l.id)) continue;
    const t = l.temporal || {};
    const rel: Step["rel"] = supersede ? (l.dir === "out" ? "replaces" : "replaced_by") : "related";
    steps.set(l.id, { id: l.id, title: l.title,
      date: dayOf(l.valid_from || t.valid_from || t.created_at),
      ended: dayOf(l.valid_until || t.valid_until), rel });
  }
  return [...steps.values()].sort((a, b) =>
    (a.date ? 0 : 1) - (b.date ? 0 : 1) || a.date.localeCompare(b.date) || a.id.localeCompare(b.id));
}
