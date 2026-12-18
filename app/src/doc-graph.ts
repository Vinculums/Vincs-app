const DECISION_ID = /\bdecision:[a-z0-9][a-z0-9.-]*[a-z0-9]/g;
const EVIDENCE_MAX = 300;

export function namedDecisions(text: string): { id: string; line: string }[] {
  const out: { id: string; line: string }[] = [];
  const seen = new Set<string>();
  for (const line of text.split("\n")) {
    for (const m of line.matchAll(DECISION_ID)) {
      if (seen.has(m[0])) continue;
      seen.add(m[0]);
      const t = line.trim();
      out.push({ id: m[0], line: t.length > EVIDENCE_MAX ? t.slice(0, EVIDENCE_MAX - 1) + "…" : t });
    }
  }
  return out;
}

export const docMirrorId = (docId: string): string => `concept:doc.${docId}`;
