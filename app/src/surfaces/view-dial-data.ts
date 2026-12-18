import type { GraphNode } from "../api";
import { isDataLayer } from "../graph-layer";
import type { DialData, DialEdge, DialNode } from "./view-dial-model";

export interface DialNodeIn extends DialNode { d: string; g: number }
type GraphNodeIn = Pick<GraphNode, "id" | "kind" | "label" | "domain" | "degree" | "ts" | "content_ts" | "valid_from" | "valid_until" | "props" | "types" | "recorded_at"> & { title?: string; updated_at?: string };
type GraphEnd = string | { id: string };
type GraphEdgeIn = { source: GraphEnd; target: GraphEnd; type: string; role?: string; presentation?: boolean };

const idDate = (id: string) => { const m = /-(20\d\d-\d\d-\d\d)$/.exec(String(id)); return m ? m[1] : ""; };
export const kindKey = (n: Pick<DialNode, "k">) => (n.k === "decision" || n.k === "record" || n.k === "episode" || n.k === "bridge" || n.k === "entity" || n.k === "doc" ? n.k : "concept");

export function dialDataFrom(nodes: readonly GraphNodeIn[], edges: readonly GraphEdgeIn[]): DialData & { nodes: DialNodeIn[] } {
  const out: DialNodeIn[] = nodes.filter((n) => n.kind !== "domain" && n.kind !== "area").map((n) => ({
    id: n.id, k: String(n.id).startsWith("concept:doc.") ? "doc" : String(n.kind), t: n.label || n.title || n.id, d: n.domain || "",
    ts: String(n.ts || n.updated_at || "").slice(0, 10), ct: String(n.content_ts || "").slice(0, 10) || idDate(n.id) || undefined,
    vf: String(n.valid_from || n.props?.valid_from || "").slice(0, 10) || undefined, vu: n.valid_until || undefined,
    ty: Array.isArray(n.types) ? n.types.map(String) : [], g: n.degree || 0, ...(n.recorded_at ? { ra: String(n.recorded_at) } : {}), ...(isDataLayer(String(n.id), String(n.kind)) ? { dl: true as const } : {}) }));
  const byId = new Map(out.map((n) => [n.id, n]));
  const es: DialEdge[] = [];
  for (const e of edges) {
    const a = typeof e.source === "object" ? e.source.id : e.source, b = typeof e.target === "object" ? e.target.id : e.target;
    if (!byId.has(a) || !byId.has(b) || e.presentation) continue;
    es.push(e.role ? [a, b, e.type, e.role] : [a, b, e.type]);
  }
  return { nodes: out, edges: es };
}
