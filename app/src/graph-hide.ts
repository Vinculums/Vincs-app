import type { GraphNode, GraphEdge } from "./api";
import { isAgentKnowledgeId, isHiddenTopic, visibleTopic } from "./agent-knowledge";

type Scene = { nodes?: GraphNode[]; edges?: GraphEdge[]; topicEdges?: GraphEdge[] };

const hiddenTopicNode = (n: GraphNode): boolean =>
  (!!n.topic_description || n.id.startsWith("topic:") || n.id.startsWith("domain:")) && isHiddenTopic(n.domain || "");

export function withoutAgentKnowledge<T extends Scene>(graph: T): T {
  const nodes = graph.nodes || [];
  const gone = new Set<string>();
  for (const n of nodes) if (isAgentKnowledgeId(n.id) || hiddenTopicNode(n)) gone.add(n.id);
  const ends = new Map<string, number>();
  for (const e of graph.edges || []) {
    if (e.type !== "CONNECTS") continue;
    for (const [b, o] of [[e.source, e.target], [e.target, e.source]]) {
      if (!gone.has(o)) ends.set(b, (ends.get(b) || 0) + 1);
      else if (!ends.has(b)) ends.set(b, 0);
    }
  }
  for (const n of nodes) if (n.kind === "bridge" && ends.get(n.id) === 0) gone.add(n.id);
  const moves = nodes.some((n) => isHiddenTopic(n.domain || "") || (n.domain2 && isHiddenTopic(n.domain2)));
  if (!gone.size && !moves) return graph;
  const lost = new Map<string, number>();
  const keepEdge = (e: GraphEdge) => {
    const ok = !gone.has(e.source) && !gone.has(e.target);
    if (!ok) for (const id of [e.source, e.target]) lost.set(id, (lost.get(id) || 0) + 1);
    return ok;
  };
  const edges = graph.edges?.filter(keepEdge);
  const kept = nodes.filter((n) => !gone.has(n.id)).map((n) => {
    const d = lost.get(n.id) || 0;
    const domain = isHiddenTopic(n.domain || "") ? visibleTopic(n.domain) : n.domain;
    const domain2 = n.domain2 && isHiddenTopic(n.domain2) ? visibleTopic(n.domain2) : n.domain2;
    if (!d && domain === n.domain && domain2 === n.domain2) return n;
    const out: GraphNode = { ...n, domain, degree: Math.max(0, (n.degree || 0) - d) };
    if (n.domain2 !== undefined) out.domain2 = domain2;
    return out;
  });
  const topicEdges = graph.topicEdges?.filter((e) => ![e.source, e.target].some((id) =>
    gone.has(id) || ((id.startsWith("topic:") || id.startsWith("domain:")) && isHiddenTopic(id.replace(/^[a-z]+:/, "")))));
  return { ...graph, nodes: graph.nodes && kept, edges, ...(graph.topicEdges ? { topicEdges } : {}) };
}

export const isReservedScope = (domains: readonly string[]): boolean =>
  domains.length > 0 && domains.every((d) => isHiddenTopic(d));
