import { AGENT_ID_PREFIX, POLICY_ID_PREFIX, PROCEDURE_ID_PREFIX } from "./agent-ids";
import { AGENT_PICK } from "./agent-deeplink";
import { hashFor, type Entry, type Mode } from "./nav-state";

export type Here = Mode | "agents";
export type GroupKey = "docs" | "nodes" | "agents";
export type AgentKind = "role" | "procedure" | "policy";

export type Hit = {
  kind: GroupKey;
  id: string;
  title: string;
  topic: string;
  snippet: string;
  body: string;
  temporal: string;
  semantic: boolean;
  agent?: AgentKind;
  doc?: string;
};

export type Section = { kind: AgentKind; hits: Hit[] };
export type Group = { key: GroupKey; hits: Hit[]; more: number; sections: Section[] };
export type Caps = Record<GroupKey, number>;

export const CAPS: Caps = { docs: 5, nodes: 5, agents: 4 };
export const NO_CAPS: Caps = { docs: Infinity, nodes: Infinity, agents: Infinity };

export const GROUP_ORDER: Record<Here, GroupKey[]> = {
  docs: ["docs", "nodes", "agents"],
  graph: ["nodes", "docs", "agents"],
  agents: ["agents", "docs", "nodes"],
};

const AGENT_KINDS: AgentKind[] = ["role", "procedure", "policy"];

export function agentKind(id: string): AgentKind | null {
  if (id.startsWith(AGENT_ID_PREFIX)) return "role";
  if (id.startsWith(PROCEDURE_ID_PREFIX)) return "procedure";
  if (id.startsWith(POLICY_ID_PREFIX)) return "policy";
  return null;
}

export type SearchInput = { docs?: any[]; nodeHits?: any[]; chunkRows?: any[] };
export type GroupOpts = { caps?: Caps; title?: (raw: string) => string; temporal?: (row: any) => string;
  primary?: (docId: string) => string };

const text = (v: unknown): string => (v == null ? "" : String(v));

export function primaryOf(list?: { doc_id?: string; primary_concept_id?: string }[] | null): (docId: string) => string {
  const by = new Map((list || []).map((d) => [text(d.doc_id), text(d.primary_concept_id)]));
  return (docId) => by.get(docId) || "";
}

export function plainLine(raw: string): string {
  return raw
    .replace(/!\[([^\]]*)\]\([^)]*\)/g, "$1")
    .replace(/\[([^\]]*)\]\([^)]*\)/g, "$1")
    .replace(/\[\[([^\]|]*)(?:\|([^\]]*))?\]\]/g, (_m, a, b) => b || a)
    .replace(/<[^>]+>/g, " ")
    .replace(/^\s*(?:#{1,6}\s+|>\s*|[-*+]\s+(?:\[[ xX]\]\s+)?|\d+[.)]\s+)/gm, "")
    .replace(/^\s*\|?\s*:?-{3,}:?\s*(?:\|\s*:?-{3,}:?\s*)*\|?\s*$/gm, " ")
    .replace(/\s*\|\s*/g, " ")
    .replace(/(^|\s)#{1,6}(?=\s)/g, "$1")
    .replace(/(\*\*|__|~~|`+)/g, "")
    .replace(/(^|[\s(])[*_]([^*_\s][^*_]*?)[*_](?=[\s).,;:!?]|$)/g, "$1$2")
    .replace(/\s+/g, " ").trim();
}

function chunkDoc(row: any): string {
  if (row?.doc_id) return text(row.doc_id);
  const id = text(row?.id);
  const at = id.lastIndexOf("#");
  return at > 0 ? id.slice(0, at) : "";
}

export function groupHits(input: SearchInput, here: Here, opts: GroupOpts = {}): Group[] {
  const caps = opts.caps || CAPS;
  const title = opts.title || ((s: string) => s);
  const when = opts.temporal || (() => "");
  const docs = new Map<string, Hit>();
  for (const d of input.docs || []) {
    const id = text(d?.doc_id);
    if (!id || docs.has(id)) continue;
    docs.set(id, { kind: "docs", id, doc: id, title: title(text(d.title)) || id, topic: text(d.topic),
      snippet: "", body: "", temporal: when(d), semantic: false });
  }
  for (const r of input.chunkRows || []) {
    const id = chunkDoc(r);
    if (!id) continue;
    const line = plainLine(text(r.snippet || r.text || r.section_title)).slice(0, 120);
    const known = docs.get(id);
    if (known) { if (!known.body) known.body = line; continue; }
    docs.set(id, { kind: "docs", id, doc: id, title: title(text(r.title || r.doc_title)) || id, topic: text(r.domain),
      snippet: "", body: line, temporal: when(r), semantic: false });
  }
  const nodes: Hit[] = [];
  const agents: Hit[] = [];
  const seen = new Set<string>();
  for (const n of input.nodeHits || []) {
    const id = text(n?.id);
    if (!id || seen.has(id)) continue;
    seen.add(id);
    const kind = agentKind(id);
    const hit: Hit = { kind: kind ? "agents" : "nodes", id, title: text(n.title) || id, topic: text(n.domain),
      snippet: text(n.one_liner || n.snippet).slice(0, 90), body: "", temporal: when(n),
      semantic: ["graph", "semantic"].includes(n.matched_in), ...(kind ? { agent: kind } : {}) };
    (kind ? agents : nodes).push(hit);
  }
  const docList = [...docs.values()];
  const primary = opts.primary;
  const shownPrimaries = new Set(primary ? docList.slice(0, caps.docs).map((d) => primary(d.id)).filter(Boolean) : []);
  const all: Record<GroupKey, Hit[]> = { docs: docList, nodes: nodes.filter((n) => !shownPrimaries.has(n.id)), agents };
  const out: Group[] = [];
  for (const key of GROUP_ORDER[here]) {
    const list = all[key];
    if (!list.length) continue;
    if (key !== "agents") {
      const hits = list.slice(0, caps[key]);
      out.push({ key, hits, more: list.length - hits.length, sections: [] });
      continue;
    }
    const sorted = AGENT_KINDS.flatMap((k) => list.filter((h) => h.agent === k));
    const hits = sorted.slice(0, caps.agents);
    const sections = AGENT_KINDS.map((k) => ({ kind: k, hits: hits.filter((h) => h.agent === k) }))
      .filter((s) => s.hits.length);
    out.push({ key, hits, more: list.length - hits.length, sections });
  }
  return out;
}

export const flatHits = (groups: Group[]): Hit[] => groups.flatMap((g) => g.hits);
export const firstHit = (groups: Group[]): Hit | null => groups[0]?.hits[0] || null;

export const searchHash = (q: string): string => (q.trim() ? `#search/${encodeURIComponent(q.trim())}` : "#search");

export type Act = { hash: string } | { entry: Entry };

export function enterAct(groups: Group[], q: string, here: Here | null, remembered: Mode): Act {
  const hit = firstHit(groups);
  return hit ? hitAct(hit, here, remembered) : { hash: searchHash(q) };
}

export function hitAct(hit: Hit, here: Here | null, remembered: Mode): Act {
  if (hit.kind === "agents") return { hash: `${AGENT_PICK}${encodeURIComponent(hit.id)}` };
  if (here === "graph") {
    if (hit.kind === "docs") return { entry: { via: "reader", doc: hit.doc || hit.id } };
    return { entry: { via: "search", id: hit.id, domain: hit.topic || undefined, open: true } };
  }
  const mode: Mode = here === "docs" || here === "agents" ? "docs" : remembered;
  const topic = mode === "graph" && hit.topic ? { topic: hit.topic } : {};
  if (hit.kind === "docs") return { hash: hashFor(mode, { kind: "doc", doc: hit.doc || hit.id, ...topic }) };
  return { hash: hashFor(mode, { kind: "node", id: hit.id, ...topic }) };
}

export function nodeAct(id: string, here: Here | null, remembered: Mode, domain?: string): Act {
  const kind = agentKind(id);
  return hitAct({ kind: kind ? "agents" : "nodes", id, title: id, topic: domain || "", snippet: "", body: "",
    temporal: "", semantic: false }, here, remembered);
}
