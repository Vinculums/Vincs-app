export const SPACE_VOCABULARY_ID = "concept:action-vocabulary";

export const NEUTRAL_ACTIONS = ["merge", "commit", "push", "edit", "sign_off", "deploy", "graph_delete", "graph_merge", "migration"] as const;

const keys = (v: unknown): string[] => v && typeof v === "object" && !Array.isArray(v) ? Object.keys(v as Record<string, unknown>) : [];

export function vocabularyOptions(...vocabularies: unknown[]): { actions: string[]; rules: string[] } {
  const actions: string[] = [...NEUTRAL_ACTIONS];
  const rules: string[] = [];
  for (const v of vocabularies) {
    const o = v && typeof v === "object" && !Array.isArray(v) ? v as Record<string, unknown> : {};
    for (const a of keys(o.actions)) if (!actions.includes(a)) actions.push(a);
    for (const r of keys(o.copy_rules)) if (!rules.includes(r)) rules.push(r);
  }
  return { actions, rules };
}

export function spaceVocabularyOf(read: unknown): Record<string, unknown> | undefined {
  const r = read && typeof read === "object" ? read as { executed?: unknown; props?: unknown } : {};
  const props = r.executed && r.props && typeof r.props === "object" ? r.props as Record<string, unknown> : {};
  const v = props.vocabulary;
  return v && typeof v === "object" && !Array.isArray(v) ? v as Record<string, unknown> : undefined;
}
