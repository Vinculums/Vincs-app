export type ImportMode = "add_new" | "replace";

export type Tally = { nodes: number; edges: number; documents: number };
export type PreviewCounts = { new: Tally; changed: Tally; skipped: Tally };
export type PreviewEntry = {
  id?: string; edge?: string; kind: string; title?: string;
  fields?: string[]; role_fields?: string[]; reason?: string;
};
export type ImportPreview = {
  target: string;
  counts: PreviewCounts;
  new: PreviewEntry[];
  changed: PreviewEntry[];
  skipped: PreviewEntry[];
  truncated: boolean;
  tooBig: number;
  refused: { error: string; note?: string } | null;
};

export type Moves = { created: number; replaced: number; skipped: number };
export type Landing = {
  created_ids: string[]; replaced_ids: string[]; skipped: number;
  nodes: Moves; edges: Moves; documents: Moves; replayed: number;
};

export const LIST_CAP = 200;
export const PREVIEW_ITEM_CAP = 10_000;
export const REPLACE_ID_CAP = 20_000;
export const DECLARED_ID_CAP = 20_000;

const STATES = ["new", "changed", "skipped"] as const;
const KINDS = ["nodes", "edges", "documents"] as const;

export const zeroTally = (): Tally => ({ nodes: 0, edges: 0, documents: 0 });
const zeroMoves = (): Moves => ({ created: 0, replaced: 0, skipped: 0 });

export function emptyPreview(): ImportPreview {
  return {
    target: "",
    counts: { new: zeroTally(), changed: zeroTally(), skipped: zeroTally() },
    new: [], changed: [], skipped: [], truncated: false, tooBig: 0, refused: null,
  };
}

const num = (v: unknown): number => (typeof v === "number" && Number.isFinite(v) ? v : 0);

export function addPreview(into: ImportPreview, r: any): ImportPreview {
  if (typeof r?.target === "string" && r.target) into.target = r.target;
  for (const s of STATES) {
    for (const k of KINDS) into.counts[s][k] += num(r?.counts?.[s]?.[k]);
    const rows: PreviewEntry[] = Array.isArray(r?.[s]) ? r[s] : [];
    for (const row of rows) {
      if (into[s].length >= LIST_CAP) { into.truncated = true; break; }
      into[s].push(row);
    }
  }
  if (r?.truncated === true) into.truncated = true;
  if (r?.refused && typeof r.refused === "object" && !into.refused)
    into.refused = { error: String(r.refused.error || "refused"), ...(r.refused.note ? { note: String(r.refused.note) } : {}) };
  return into;
}

export function sumTally(t: Tally): number {
  return t.nodes + t.edges + t.documents;
}

export function totals(p: ImportPreview): { new: number; changed: number; skipped: number } {
  return { new: sumTally(p.counts.new), changed: sumTally(p.counts.changed), skipped: sumTally(p.counts.skipped) };
}

export function replaceIdsFrom(p: ImportPreview): string[] | undefined {
  if (p.truncated) return undefined;
  const ids: string[] = [];
  for (const row of p.changed) {
    const id = row.edge || row.id;
    if (id && row.kind !== "document") ids.push(id);
  }
  if (ids.length > REPLACE_ID_CAP) return undefined;
  return ids;
}

export function emptyLanding(): Landing {
  return {
    created_ids: [], replaced_ids: [], skipped: 0,
    nodes: zeroMoves(), edges: zeroMoves(), documents: zeroMoves(), replayed: 0,
  };
}

const addMoves = (into: Moves, from: any): void => {
  into.created += num(from?.created);
  into.replaced += num(from?.replaced);
  into.skipped += num(from?.skipped);
};

export function addLanding(into: Landing, res: any): Landing {
  const landed = res?.landed;
  if (res?.replayed === true) into.replayed++;
  if (!landed || typeof landed !== "object") return into;
  if (Array.isArray(landed.created_ids)) into.created_ids.push(...landed.created_ids);
  if (Array.isArray(landed.replaced_ids)) into.replaced_ids.push(...landed.replaced_ids);
  into.skipped += num(landed.skipped);
  addMoves(into.nodes, landed.nodes);
  addMoves(into.edges, landed.edges);
  addMoves(into.documents, landed.documents);
  return into;
}

export function mergeLanding(into: Landing, other: Landing): Landing {
  into.created_ids.push(...other.created_ids);
  into.replaced_ids.push(...other.replaced_ids);
  into.skipped += other.skipped;
  into.replayed += other.replayed;
  for (const k of ["nodes", "edges", "documents"] as const) {
    into[k].created += other[k].created;
    into[k].replaced += other[k].replaced;
    into[k].skipped += other[k].skipped;
  }
  return into;
}

export function addDocMove(into: Landing, move: "created" | "replaced" | "skipped"): Landing {
  into.documents[move]++;
  if (move === "skipped") into.skipped++;
  return into;
}

export function landedTotals(l: Landing): { created: number; replaced: number; skipped: number } {
  return {
    created: l.nodes.created + l.edges.created + l.documents.created,
    replaced: l.nodes.replaced + l.edges.replaced + l.documents.replaced,
    skipped: l.nodes.skipped + l.edges.skipped + l.documents.skipped,
  };
}

const hex = (bytes: Uint8Array): string =>
  Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");

export function newImportId(): string {
  const c = globalThis.crypto;
  if (typeof c?.randomUUID === "function") return c.randomUUID();
  const b = c.getRandomValues(new Uint8Array(16));
  b[6] = (b[6]! & 0x0f) | 0x40;
  b[8] = (b[8]! & 0x3f) | 0x80;
  const h = hex(b);
  return `${h.slice(0, 8)}-${h.slice(8, 12)}-${h.slice(12, 16)}-${h.slice(16, 20)}-${h.slice(20)}`;
}

export async function uuid5(namespace: string, name: string): Promise<string> {
  const ns = namespace.replace(/-/g, "");
  const nsBytes = new Uint8Array(16);
  for (let i = 0; i < 16; i++) nsBytes[i] = parseInt(ns.slice(i * 2, i * 2 + 2), 16);
  const nameBytes = new TextEncoder().encode(name);
  const data = new Uint8Array(16 + nameBytes.length);
  data.set(nsBytes, 0);
  data.set(nameBytes, 16);
  const h = new Uint8Array(await globalThis.crypto.subtle.digest("SHA-1", data)).slice(0, 16);
  h[6] = (h[6]! & 0x0f) | 0x50;
  h[8] = (h[8]! & 0x3f) | 0x80;
  const s = hex(h);
  return `${s.slice(0, 8)}-${s.slice(8, 12)}-${s.slice(12, 16)}-${s.slice(16, 20)}-${s.slice(20)}`;
}

export async function chunkOperationId(importId: string | undefined, key: string): Promise<string | undefined> {
  if (!importId) return undefined;
  try { return await uuid5(importId, key); } catch { return undefined; }
}

export async function sha256Hex(text: string): Promise<string | undefined> {
  try {
    const digest = await globalThis.crypto.subtle.digest("SHA-256", new TextEncoder().encode(text));
    return hex(new Uint8Array(digest));
  } catch { return undefined; }
}

export type PreviewFailure = "readonly" | "unsupported" | "error";

type Failure = { status?: number; code?: string; reason?: string; message?: string; body?: unknown };

function failureReason(e: Failure): string {
  if (typeof e.reason === "string" && e.reason) return e.reason;
  const err = (e.body as { error?: { reason?: unknown; extra?: { reason?: unknown } } } | undefined)?.error;
  const r = err && typeof err === "object" ? (err.extra?.reason ?? err.reason) : "";
  return typeof r === "string" ? r : "";
}

export function classifyFailure(e: unknown): PreviewFailure {
  const f = (e && typeof e === "object" ? e : {}) as Failure;
  const status = Number(f.status) || 0;
  const reason = failureReason(f);
  const code = String(f.code || "");
  if (reason === "key_readonly" || reason === "team_role_required") return "readonly";
  if (status === 403 && !/csrf/i.test(code)) return "readonly";
  if (status === 404 || status === 405 || status === 501) return "unsupported";
  if (status !== 200 && /unsupported (proxy )?op/i.test(`${code} ${f.message || ""}`)) return "unsupported";
  return "error";
}

type Chunk = { stage: "nodes" | "edges" | "documents"; count: number; pack: Record<string, unknown> };

export function splitForPreview(chunk: Chunk, cap = PREVIEW_ITEM_CAP): Chunk[] {
  if (chunk.stage === "documents" || chunk.count <= cap) return [chunk];
  const fragment = chunk.pack.fragment as { nodes: unknown[]; edges: unknown[] };
  const items = fragment[chunk.stage] as unknown[];
  const out: Chunk[] = [];
  for (let i = 0; i < items.length; i += cap) {
    const part = items.slice(i, i + cap);
    out.push({
      stage: chunk.stage, count: part.length,
      pack: { ...chunk.pack, fragment: { nodes: [], edges: [], [chunk.stage]: part } },
    });
  }
  return out;
}

const idOf = (n: unknown): string => String((n as { id?: unknown } | null)?.id ?? "").trim();

export function declaredFor(edges: unknown[], declared: Set<string>): string[] {
  const out = new Set<string>();
  for (const e of edges) {
    const from = String((e as { from?: unknown } | null)?.from ?? "").trim();
    const to = String((e as { to?: unknown } | null)?.to ?? "").trim();
    if (from && declared.has(from)) out.add(from);
    if (to && declared.has(to)) out.add(to);
  }
  return [...out];
}

export function packNodeIds(pack: any): Set<string> {
  return new Set<string>(((pack?.fragment?.nodes as unknown[]) || []).map(idOf).filter(Boolean));
}

export function previewRequests(chunk: Chunk, declared: Set<string>): Record<string, unknown>[] {
  if (chunk.stage !== "edges") return [{ pack: chunk.pack }];
  const edges = ((chunk.pack.fragment as { edges: unknown[] }).edges) || [];
  const ids = declaredFor(edges, declared);
  if (ids.length <= DECLARED_ID_CAP || edges.length < 2)
    return [{ pack: chunk.pack, ...(ids.length ? { declared_ids: ids } : {}) }];
  const mid = Math.ceil(edges.length / 2);
  const half = (part: unknown[]): Chunk => ({
    stage: "edges", count: part.length,
    pack: { ...chunk.pack, fragment: { nodes: [], edges: part } },
  });
  return [...previewRequests(half(edges.slice(0, mid)), declared),
          ...previewRequests(half(edges.slice(mid)), declared)];
}

