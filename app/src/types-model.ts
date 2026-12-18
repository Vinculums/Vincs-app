export type TypeStatus = "ratified" | "proposed" | "ended";

export interface TypeRow {
  id: string;
  name: string;
  status: TypeStatus;
  parents?: string[];
  disjoint?: string[];
  entities?: number;
  decisions?: number;
}

export interface RelationRow extends TypeRow {
  domain?: string[];
  range?: string[];
  inverse?: string;
}

export interface TypeExport {
  as_of?: string;
  types?: TypeRow[];
  relations?: RelationRow[];
}

export interface TreeLine { row: TypeRow; depth: number }

export function typeTree(data: TypeExport | null | undefined): TreeLine[] {
  const rows = (data?.types || []).filter((t) => t && t.name);
  const ratified = rows.filter((t) => t.status === "ratified");
  const known = new Set(ratified.map((t) => t.name));
  const kids = new Map<string, TypeRow[]>();
  const roots: TypeRow[] = [];
  for (const t of ratified) {
    const ps = (t.parents || []).filter((p) => known.has(p) && p !== t.name);
    if (!ps.length) roots.push(t);
    for (const p of ps) kids.set(p, [...(kids.get(p) || []), t]);
  }
  const byName = (a: TypeRow, b: TypeRow) => a.name.localeCompare(b.name);
  const out: TreeLine[] = [];
  const walk = (t: TypeRow, depth: number, path: Set<string>) => {
    out.push({ row: t, depth });
    if (path.has(t.name)) return;
    const next = new Set(path).add(t.name);
    for (const k of (kids.get(t.name) || []).sort(byName)) if (!next.has(k.name)) walk(k, depth + 1, next);
  };
  for (const r of roots.sort(byName)) walk(r, 0, new Set());
  const seen = new Set(out.map((l) => l.row.name));
  for (const t of ratified.sort(byName)) if (!seen.has(t.name)) out.push({ row: t, depth: 0 });
  for (const t of rows.filter((r) => r.status === "ended").sort(byName)) out.push({ row: t, depth: 0 });
  return out;
}

export function relationList(data: TypeExport | null | undefined): RelationRow[] {
  const rows = (data?.relations || []).filter((r) => r && r.name && r.status !== "proposed");
  const rank = (r: RelationRow) => (r.status === "ratified" ? 0 : 1);
  return rows.sort((a, b) => rank(a) - rank(b) || a.name.localeCompare(b.name));
}

export function relationsOf(data: TypeExport | null | undefined, name: string): RelationRow[] {
  return relationList(data).filter((r) => r.status === "ratified"
    && ((r.domain || []).includes(name) || (r.range || []).includes(name)));
}

export function hasTypes(data: TypeExport | null | undefined, pending: number): boolean {
  return pending > 0 || (data?.types || []).some((t) => t?.status === "ratified")
    || (data?.relations || []).some((r) => r?.status === "ratified");
}

export function today(now = new Date()): string {
  const p = (n: number) => String(n).padStart(2, "0");
  return `${now.getFullYear()}-${p(now.getMonth() + 1)}-${p(now.getDate())}`;
}

export function isPast(day: string, now = new Date()): boolean {
  return /^\d{4}-\d{2}-\d{2}$/.test(day) && day < today(now);
}

export type TypePick = { kind: "type" | "relation"; name: string };

export const typesHash = (name = ""): string => name ? `#home/types/${encodeURIComponent(name)}` : "#home/types";

export function typesPart(hash: string): string {
  const m = /^#?home\/types\/([^/?]+)/.exec(hash);
  if (!m) return "";
  try { return decodeURIComponent(m[1]); } catch { return m[1]; }
}

export function pickByName(data: TypeExport | null | undefined, name: string): TypePick | null {
  if (!name) return null;
  if (typeTree(data).some((l) => l.row.name === name)) return { kind: "type", name };
  if (relationList(data).some((r) => r.name === name)) return { kind: "relation", name };
  return null;
}
