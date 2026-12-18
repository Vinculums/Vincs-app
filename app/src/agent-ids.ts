export const AGENT_ID_PREFIX = "concept:agent-";
export const PROCEDURE_ID_PREFIX = "concept:procedure-";
export const POLICY_ID_PREFIX = "decision:policy-";

export const withoutPrefix = (id: string, prefix: string): string =>
  id.startsWith(prefix) ? id.slice(prefix.length) : id;
export const EVAL_CARD_ID_PREFIX = "record:eval-card-";
export const RUN_ID_PREFIX = "episode:run-";
