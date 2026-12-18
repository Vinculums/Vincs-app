export const BODY_KEYS = ["note", "summary", "one_liner", "description", "desc",
  "finding", "lesson", "rationale", "why", "ruling", "detail", "evidence"] as const;

export const REFERENCE_KEY_TAILS = ["ref", "refs", "path", "paths", "url", "urls", "uri", "sha", "sha256",
  "hash", "digest", "id", "ids", "commit", "command", "cmd", "encoder",
  "model", "file", "files"] as const;

const EDGE_PUNCT = ".,;:!?()[]{}<>\"'`“”‘’«»…*";
const WORD = /^\p{L}[\p{L}'’-]*$/u;

function stripEdge(t: string): string {
  let a = 0;
  let b = t.length;
  while (a < b && EDGE_PUNCT.includes(t[a]!)) a++;
  while (b > a && EDGE_PUNCT.includes(t[b - 1]!)) b--;
  return t.slice(a, b);
}

function wordCount(value: unknown): number {
  if (typeof value !== "string") return 0;
  const tokens = value.split(/\s+/).filter(Boolean);
  const words = tokens.filter((t) => WORD.test(stripEdge(t))).length;
  return words * 2 >= tokens.length ? words : 0;
}

export const isProse = (value: unknown): boolean => wordCount(value) >= 2;
export const isSentence = (value: unknown): boolean => wordCount(value) >= 3;

const codePoints = (s: string): number => [...s].length;

export const isReferenceKey = (key: string): boolean =>
  (REFERENCE_KEY_TAILS as readonly string[]).includes(key.toLowerCase().split("_").pop() ?? "");

export function propBody(props: unknown): { key: string; text: string } {
  const p = (props && typeof props === "object" && !Array.isArray(props))
    ? props as Record<string, unknown> : {};
  for (const k of BODY_KEYS) {
    const v = p[k];
    if (isProse(v)) return { key: k, text: (v as string).trim() };
  }
  const named: readonly string[] = BODY_KEYS;
  const rest = Object.entries(p)
    .filter((kv): kv is [string, string] => !named.includes(kv[0]) && !isReferenceKey(kv[0]) && isSentence(kv[1]))
    .map(([k, v]) => [k, v.trim()] as [string, string])
    .sort((a, b) => codePoints(b[1]) - codePoints(a[1]) || (a[0] < b[0] ? -1 : a[0] > b[0] ? 1 : 0));
  return rest.length ? { key: rest[0]![0], text: rest[0]![1] } : { key: "", text: "" };
}

export function pickBody(props: unknown, title: unknown = ""):
  { text: string; src: "props" | "title" | "none"; key: string } {
  const got = propBody(props);
  if (got.text) return { text: got.text, src: "props", key: got.key };
  const t = String(title ?? "").trim();
  return t ? { text: t, src: "title", key: "" } : { text: "", src: "none", key: "" };
}
