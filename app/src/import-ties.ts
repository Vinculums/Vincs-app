import type { SuggestTies, TieSuggestion } from "./api-types";
import { DOC_MIRROR } from "./share-docs";

export const TIE_CONCEPT_CAP = 12;
export const TIE_PARALLEL = 2;
export const TIE_PER_CONCEPT = 3;

export type TiePair = {
  from: string; fromTitle: string; to: string; toTitle: string;
  score: number; reason: string; sharedTags: string[];
};
export type TieOutcome = { pairs: TiePair[]; asked: number; failed: number };
export type TieAsk = (id: string) => Promise<SuggestTies | null | undefined>;
export type TieOptions = {
  parallel?: number; perConcept?: number; titles?: Record<string, string>; cancelled?: () => boolean;
};

export function conceptIds(ids: readonly unknown[], cap = TIE_CONCEPT_CAP): string[] {
  const out: string[] = [];
  const seen = new Set<string>();
  for (const raw of ids) {
    const id = typeof raw === "string" ? raw.trim() : "";
    if (!id.startsWith("concept:") || id.startsWith(DOC_MIRROR) || seen.has(id)) continue;
    seen.add(id);
    out.push(id);
    if (out.length >= cap) break;
  }
  return out;
}

export function humanId(id: string): string {
  return id.replace(/^concept:/, "").replace(/[-_]+/g, " ").trim() || id;
}

export function titlesOfItems(items: ReadonlyArray<{ kind?: string; pack?: any; fragment?: any }>): Record<string, string> {
  const out: Record<string, string> = {};
  for (const item of items) {
    const nodes: unknown[] = item.pack?.fragment?.nodes ?? item.fragment?.nodes ?? [];
    for (const n of nodes) {
      const row = n as { id?: unknown; title?: unknown } | null;
      const id = typeof row?.id === "string" ? row.id.trim() : "";
      const title = typeof row?.title === "string" ? row.title.trim() : "";
      if (id && title) out[id] = title;
    }
  }
  return out;
}

const pairKey = (a: string, b: string): string => (a < b ? `${a}\n${b}` : `${b}\n${a}`);

export async function gatherTies(ids: readonly unknown[], ask: TieAsk, opts: TieOptions = {}): Promise<TieOutcome> {
  const asked = conceptIds(ids);
  const perConcept = opts.perConcept ?? TIE_PER_CONCEPT;
  const titles = opts.titles ?? {};
  const answers: Array<TieSuggestion[] | null> = asked.map(() => null);
  const state = { next: 0, failed: 0 };
  const worker = async (): Promise<void> => {
    for (;;) {
      if (opts.cancelled?.()) return;
      const i = state.next++;
      if (i >= asked.length) return;
      try {
        const res = await ask(asked[i]!);
        if (res?.executed === true && Array.isArray(res.suggestions)) answers[i] = res.suggestions;
        else state.failed++;
      } catch { state.failed++; }
    }
  };
  const width = Math.max(1, Math.min(opts.parallel ?? TIE_PARALLEL, asked.length));
  await Promise.all(Array.from({ length: width }, worker));
  const seen = new Set<string>();
  const pairs: TiePair[] = [];
  answers.forEach((list, i) => {
    const from = asked[i]!;
    for (const s of (list ?? []).slice(0, perConcept)) {
      const to = typeof s?.id === "string" ? s.id.trim() : "";
      if (!to || to === from) continue;
      const key = pairKey(from, to);
      if (seen.has(key)) continue;
      seen.add(key);
      pairs.push({
        from, fromTitle: titles[from] || humanId(from), to, toTitle: s.title || humanId(to),
        score: Number(s.score) || 0, reason: String(s.reason || ""),
        sharedTags: Array.isArray(s.shared_tags) ? s.shared_tags.map(String) : [],
      });
    }
  });
  return { pairs, asked: asked.length, failed: state.failed };
}

export function tieFragment(pairs: readonly TiePair[], owner?: string): Record<string, unknown> {
  return {
    ...(owner ? { owner } : {}),
    edges: pairs.map((p) => ({ type: "relates_to", from: p.from, to: p.to })),
  };
}
