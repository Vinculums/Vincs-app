import { AGENT_ID_PREFIX, EVAL_CARD_ID_PREFIX, POLICY_ID_PREFIX, PROCEDURE_ID_PREFIX, RUN_ID_PREFIX } from "./agent-ids";

export type AgentPickKind = "agent" | "procedure" | "policy";

export const AGENT_PICK = "#home/agents/pick/";

export function agentPickKind(id: string): AgentPickKind | null {
  if (id.startsWith(AGENT_ID_PREFIX)) return "agent";
  if (id.startsWith(PROCEDURE_ID_PREFIX)) return "procedure";
  if (id.startsWith(POLICY_ID_PREFIX)) return "policy";
  return null;
}

export function agentDeepLink(hash: string): string | null {
  const m = /^#view\/(?:[^/]+\/)?(?:trace|read)\/([^/?]+)/.exec(hash);
  if (!m) return null;
  let id: string;
  try { id = decodeURIComponent(m[1]); } catch { return null; }
  if (agentPickKind(id)) return `${AGENT_PICK}${encodeURIComponent(id)}`;
  if (id.startsWith(EVAL_CARD_ID_PREFIX) || id.startsWith(RUN_ID_PREFIX)) return `#home/node/${encodeURIComponent(id)}`;
  return null;
}
