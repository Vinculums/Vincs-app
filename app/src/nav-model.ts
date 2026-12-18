import type { NavGroup, NavNode, NavTreeRes } from "./api-types";
import { isAgentKnowledgeId, isHiddenTopic, visibleTopic } from "./agent-knowledge";

type NavDoc = NavGroup["docs"][number];
type Unfiled = NonNullable<NavTreeRes["unfiled"]>[number];

export type TopicEntry = { path: string; docs: NavDoc[]; nodes: NavNode[]; docCount: number; nodeCount: number };
export type TopicTreeModel = { topics: TopicEntry[]; unfiled: Array<NavDoc | Unfiled>; paths: string[] };

export function buildTopicTree(res: NavTreeRes | null | undefined): TopicTreeModel {
  const byPath = new Map<string, TopicEntry & { counted: number; listed: boolean }>();
  const unfiled: Array<NavDoc | Unfiled> = [...(res?.unfiled || [])];
  const entry = (path: string) => {
    let e = byPath.get(path);
    if (!e) { e = { path, docs: [], nodes: [], docCount: 0, nodeCount: 0, counted: 0, listed: false }; byPath.set(path, e); }
    return e;
  };
  for (const g of res?.domains || []) {
    const hidden = isHiddenTopic(g.domain);
    const path = hidden ? visibleTopic(g.domain) : g.domain;
    const nodes = (g.nodes || []).filter((n) => !isAgentKnowledgeId(n.id));
    if (!path) { unfiled.push(...g.docs); continue; }
    const e = entry(path);
    e.docs.push(...g.docs);
    e.nodes.push(...nodes);
    if (g.nodes) e.listed = true;
    else if (!hidden) e.counted += g.concepts;
  }
  const topics = [...byPath.values()].map(({ counted, listed, ...e }) => ({
    ...e, docCount: e.docs.length, nodeCount: listed ? e.nodes.length + counted : counted,
  }));
  return { topics, unfiled, paths: topics.map((t) => t.path) };
}
