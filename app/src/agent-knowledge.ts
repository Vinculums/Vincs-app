import { AGENT_ID_PREFIX, EVAL_CARD_ID_PREFIX, POLICY_ID_PREFIX, PROCEDURE_ID_PREFIX, RUN_ID_PREFIX } from "./agent-ids";
import { AGENT_TOPICS } from "./agent-roster";

export const AGENT_KNOWLEDGE_PREFIXES: readonly string[] = [
  AGENT_ID_PREFIX, PROCEDURE_ID_PREFIX, POLICY_ID_PREFIX, EVAL_CARD_ID_PREFIX, RUN_ID_PREFIX,
];

export const isAgentKnowledgeId = (id: string): boolean => AGENT_KNOWLEDGE_PREFIXES.some((p) => id.startsWith(p));

const clean = (path: string): string => path.trim().replace(/^\/+|\/+$/g, "");

export function isHiddenTopic(path: string): boolean {
  const p = clean(path);
  return AGENT_TOPICS.some((r) => p === r || p.startsWith(r + "/"));
}

export function visibleTopic(path: string): string {
  const segs = clean(path).split("/").filter(Boolean);
  while (segs.length && isHiddenTopic(segs.join("/"))) segs.pop();
  return segs.join("/");
}
