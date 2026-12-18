export type Lang = "en" | "ko";
export type JobTemplate = { id: string; label: Record<string, string>; line: Record<string, string> };
export type TemplateList = { ok: true; rows: JobTemplate[]; fallback: string } | { ok: false; rows: JobTemplate[]; fallback: string };
export type ApplyOutcome = { state: "applied"; created: number; skipped: number } | { state: "present"; skipped: number } | { state: "failed" };

export const GENERAL = "general";

const text = (v: unknown): v is string => typeof v === "string" && v.trim().length > 0;

export function readTemplates(raw: unknown): TemplateList {
  const body = raw as { templates?: unknown; default?: unknown } | null;
  if (!body || !Array.isArray(body.templates)) return { ok: false, rows: [], fallback: GENERAL };
  const rows: JobTemplate[] = [];
  for (const t of body.templates as any[]) {
    if (!t || typeof t !== "object" || t.draft === true || !text(t.id)) continue;
    const label = t.label && typeof t.label === "object" ? t.label : {};
    const line = t.line && typeof t.line === "object" ? t.line : {};
    if (!text(label.en) && !text(label.ko)) continue;
    rows.push({ id: t.id, label, line });
  }
  if (!rows.length) return { ok: false, rows: [], fallback: GENERAL };
  const fallback = text(body.default) && rows.some((r) => r.id === body.default) ? body.default as string
    : rows.some((r) => r.id === GENERAL) ? GENERAL : rows[0].id;
  return { ok: true, rows, fallback };
}

export function pick(v: Record<string, string>, lang: Lang): string {
  return (text(v[lang]) ? v[lang] : text(v.en) ? v.en : text(v.ko) ? v.ko : "").trim();
}

export function readApply(raw: unknown): ApplyOutcome {
  const body = raw as { executed?: unknown; created?: unknown; skipped?: unknown; graph_md?: unknown } | null;
  if (!body || body.executed !== true) return { state: "failed" };
  const created = (Array.isArray(body.created) ? body.created.length : 0) + (body.graph_md === "created" ? 1 : 0);
  const skipped = Array.isArray(body.skipped) ? body.skipped.length : 0;
  return created > 0 ? { state: "applied", created, skipped } : { state: "present", skipped };
}

export function chosenFor(list: TemplateList, wanted: string | null | undefined): string {
  return wanted && list.rows.some((r) => r.id === wanted) ? wanted : list.fallback;
}

export function addable(list: TemplateList): TemplateList {
  return { ...list, rows: list.rows.filter((r) => r.id !== GENERAL) } as TemplateList;
}
