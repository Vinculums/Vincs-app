const ACTION_KEY = /^[a-z][a-z0-9]*(?:_[a-z0-9]+)*$/;

export type PersonAction = { action: string; reason: string };

export const isPersonAction = (v: unknown): v is PersonAction =>
  !!v && typeof v === "object" && !Array.isArray(v)
  && typeof (v as PersonAction).action === "string" && typeof (v as PersonAction).reason === "string";

export function listLines(v: unknown): string[] {
  if (!Array.isArray(v)) return [];
  return v.map((x) => typeof x === "string" ? x : isPersonAction(x) ? `${x.action}: ${x.reason}` : JSON.stringify(x));
}

export const linesOf = (s: string): string[] => s.split("\n").map((x) => x.trim()).filter(Boolean);

export const fieldChanged = (text: string, stored: unknown): boolean =>
  linesOf(text).join("\n") !== listLines(stored).map((x) => x.trim()).filter(Boolean).join("\n");

export type FoldedPersonOnly = { ok: true; value: Array<string | PersonAction> } | { ok: false; bad: string[] };

export function foldPersonOnly(lines: string[], stored: unknown): FoldedPersonOnly {
  const seen = new Set<string>();
  const parsed = lines.map((line) => {
    const m = /^([^\s:]+)\s*:\s*(\S.*)$/.exec(line);
    if (!m || !ACTION_KEY.test(m[1]) || seen.has(m[1])) return null;
    seen.add(m[1]);
    return { action: m[1], reason: m[2].trim() };
  });
  if (parsed.every((p) => p !== null)) return { ok: true, value: parsed as PersonAction[] };
  const structured = Array.isArray(stored) && stored.some(isPersonAction);
  if (structured) return { ok: false, bad: lines.filter((_, i) => parsed[i] === null) };
  return { ok: true, value: lines };
}

export const OUTPUT_KINDS = ["prose", "code", "verdict", "write_proposal", "none"] as const;
const ACT_MODES = ["act", "act_and_report", "ask_first", "never"] as const;
const BUDGET_INTS = ["tool_calls", "model_calls", "tokens"] as const;
const BUDGET_NUMBERS = ["cost_usd", "wall_seconds"] as const;
export const BUDGET_KEYS = [...BUDGET_INTS, ...BUDGET_NUMBERS] as const;
export const CAPABILITY_LISTS = ["allow", "approve", "deny"] as const;
const CAPABILITY_ID = /^[a-z][a-z0-9_-]*(?:\.[a-z0-9_-]+)*(?:\.\*)?$/;

export const ABSENT = undefined;
export type Folded<T> = { ok: true; value: T | undefined } | { ok: false; bad: string[] };

const isRecord = (v: unknown): v is Record<string, unknown> =>
  !!v && typeof v === "object" && !Array.isArray(v);

export const actLines = (v: unknown): string[] =>
  isRecord(v) ? Object.entries(v).map(([k, m]) => `${k}: ${m}`) : [];

export function foldActPolicy(lines: string[], personActions: string[]): Folded<Record<string, string>> {
  const value: Record<string, string> = {};
  const bad: string[] = [];
  for (const line of lines) {
    const m = /^([^\s:]+)\s*:\s*(\S+)$/.exec(line);
    const ok = m && ACTION_KEY.test(m[1]) && !(m[1] in value)
      && (ACT_MODES as readonly string[]).includes(m[2])
      && !(personActions.includes(m[1]) && (m[2] === "act" || m[2] === "act_and_report"));
    if (!ok) bad.push(line);
    else value[m![1]] = m![2];
  }
  if (bad.length) return { ok: false, bad };
  return { ok: true, value: lines.length ? value : ABSENT };
}

export const budgetFields = (v: unknown): Record<string, string> =>
  Object.fromEntries(BUDGET_KEYS.map((k) => [k, isRecord(v) && typeof v[k] === "number" ? String(v[k]) : ""]));

export function foldBudget(fields: Record<string, string>): Folded<Record<string, number>> {
  const value: Record<string, number> = {};
  const bad: string[] = [];
  for (const key of BUDGET_KEYS) {
    const text = (fields[key] || "").trim();
    if (!text) continue;
    const n = Number(text);
    const whole = (BUDGET_INTS as readonly string[]).includes(key);
    if (!/^\d+(\.\d+)?$/.test(text) || !Number.isFinite(n) || n < 0 || (whole && !Number.isInteger(n))) bad.push(key);
    else value[key] = n;
  }
  if (bad.length) return { ok: false, bad };
  return { ok: true, value: Object.keys(value).length ? value : ABSENT };
}

export const capabilityFields = (v: unknown): Record<string, string> =>
  Object.fromEntries(CAPABILITY_LISTS.map((k) => [k, isRecord(v) && Array.isArray(v[k])
    ? (v[k] as unknown[]).map(String).join(", ") : ""]));

export function foldCapabilities(fields: Record<string, string>): Folded<Record<string, string[]>> {
  const value: Record<string, string[]> = {};
  const bad: string[] = [];
  const seen = new Map<string, string>();
  for (const key of CAPABILITY_LISTS) {
    const ids = (fields[key] || "").split(",").map((x) => x.trim()).filter(Boolean);
    for (const id of ids) {
      if (!CAPABILITY_ID.test(id) || (seen.has(id) && seen.get(id) !== key)) bad.push(id);
      seen.set(id, key);
    }
    if (ids.length) value[key] = [...new Set(ids)];
  }
  if (bad.length) return { ok: false, bad };
  return { ok: true, value: Object.keys(value).length ? value : ABSENT };
}

export function samePolicy(a: unknown, b: unknown): boolean {
  if (isRecord(a) && isRecord(b)) {
    const ka = Object.keys(a), kb = Object.keys(b);
    return ka.length === kb.length && ka.every((k) => samePolicy(a[k], b[k]));
  }
  if (Array.isArray(a) && Array.isArray(b)) return a.length === b.length && a.every((x, i) => samePolicy(x, b[i]));
  return a === b;
}
