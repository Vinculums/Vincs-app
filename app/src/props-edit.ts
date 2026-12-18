export type PropKind = "text" | "list" | "number" | "bool" | "json";
export const PROP_KINDS: PropKind[] = ["text", "list", "number", "bool", "json"];

export type PropRow = { key: string; kind: PropKind; text: string };

type RowErrorCode = "key-empty" | "key-dup" | "number" | "bool" | "json";
type RowError = { index: number; code: RowErrorCode };

export function kindOf(v: unknown): PropKind {
  if (typeof v === "string") return "text";
  if (typeof v === "number") return "number";
  if (typeof v === "boolean") return "bool";
  if (Array.isArray(v) && v.every((x) => typeof x === "string")) return "list";
  return "json";
}

function textOf(v: unknown, kind: PropKind): string {
  if (v === undefined) return "";
  if (kind === "text" && typeof v === "string") return v;
  if (kind === "list" && Array.isArray(v)) return v.map(String).join("\n");
  if ((kind === "number" || kind === "bool") && typeof v !== "object") return String(v);
  return JSON.stringify(v, null, 2);
}

export function rowsFrom(props: Record<string, unknown>, order: string[] = []): PropRow[] {
  const keys = [...order.filter((k) => k in props),
                ...Object.keys(props).filter((k) => !order.includes(k))];
  return keys.map((key) => {
    const kind = kindOf(props[key]);
    return { key, kind, text: textOf(props[key], kind) };
  });
}

export function convertText(text: string, from: PropKind, to: PropKind): string {
  if (from === to) return text;
  if (to === "json") {
    const parsed = parseRow(text, from);
    return parsed.ok ? JSON.stringify(parsed.value, null, 2) : text;
  }
  if (from === "json") {
    try { return textOf(JSON.parse(text), to); } catch { return text; }
  }
  if (to === "bool") return text.trim() === "true" ? "true" : "false";
  return text;
}

type Parsed = { ok: true; value: unknown } | { ok: false; code: RowErrorCode };

function parseRow(text: string, kind: PropKind): Parsed {
  switch (kind) {
    case "text": return { ok: true, value: text };
    case "list":
      return { ok: true, value: text.split(/\r?\n/).map((s) => s.trim()).filter(Boolean) };
    case "number": {
      const t = text.trim();
      const n = Number(t);
      return t !== "" && Number.isFinite(n) ? { ok: true, value: n } : { ok: false, code: "number" };
    }
    case "bool": {
      const t = text.trim();
      return t === "true" || t === "false" ? { ok: true, value: t === "true" }
        : { ok: false, code: "bool" };
    }
    case "json":
      try { return { ok: true, value: JSON.parse(text) }; }
      catch { return { ok: false, code: "json" }; }
  }
}

export function propsFrom(rows: PropRow[]): { props: Record<string, unknown>; errors: RowError[] } {
  const props: Record<string, unknown> = {};
  const errors: RowError[] = [];
  const seen = new Set<string>();
  rows.forEach((r, index) => {
    const key = r.key.trim();
    if (!key) {
      if (r.text.trim() !== "") errors.push({ index, code: "key-empty" });
      return;
    }
    if (seen.has(key)) { errors.push({ index, code: "key-dup" }); return; }
    seen.add(key);
    const p = parseRow(r.text, r.kind);
    if (!p.ok) { errors.push({ index, code: p.code }); return; }
    props[key] = p.value;
  });
  return { props, errors };
}

export function sameProps(a: Record<string, unknown>, b: Record<string, unknown>): boolean {
  const canon = (v: unknown): unknown => {
    if (Array.isArray(v)) return v.map(canon);
    if (v && typeof v === "object") {
      const o = v as Record<string, unknown>;
      return Object.keys(o).sort().reduce<Record<string, unknown>>((acc, k) => {
        acc[k] = canon(o[k]); return acc;
      }, {});
    }
    return v;
  };
  return JSON.stringify(canon(a)) === JSON.stringify(canon(b));
}

const isObj = (v: unknown): v is Record<string, unknown> =>
  typeof v === "object" && v !== null && !Array.isArray(v);
const holdsNull = (v: unknown): boolean =>
  v === null || (isObj(v) && Object.values(v).some(holdsNull));

export function propsPatchOf(before: Record<string, unknown>,
                             after: Record<string, unknown>): Record<string, unknown> | null {
  const patch: Record<string, unknown> = {};
  for (const k of Object.keys(before)) if (!(k in after)) patch[k] = null;
  for (const [k, v] of Object.entries(after)) {
    const b = before[k];
    if (isObj(v) && isObj(b)) {
      const sub = propsPatchOf(b, v);
      if (sub === null) return null;
      if (Object.keys(sub).length) patch[k] = sub;
    } else if (!(k in before) || !sameProps({ v: b }, { v })) {
      if (holdsNull(v)) return null;
      patch[k] = v;
    }
  }
  return patch;
}

export const PROPS_EDITABLE_KINDS = ["concept", "decision", "record"];
export const propsEditable = (kind: string | undefined): boolean =>
  !!kind && PROPS_EDITABLE_KINDS.includes(kind);
