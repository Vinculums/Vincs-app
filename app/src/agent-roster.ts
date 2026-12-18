import type { GraphEdge, GraphNode } from "./api";
import { AGENT_ID_PREFIX } from "./agent-ids";
import { isHistorical, localToday } from "./node-validity";

export const AGENT_TOPICS = ["agent", "vinc/agent"] as const;

const AGENT_ROSTER_CONCEPT = "concept:agent-orchestration";
const isRoleId = (id: string): boolean =>
  id.startsWith(AGENT_ID_PREFIX) && id !== AGENT_ROSTER_CONCEPT;
export const isAgentRoleId = isRoleId;
export const stripRolePrefix = (s: string): string => s.replace(/^Agent role:\s*/i, "");

const AGENT_TEAM_ORDER = [
  "Program Office",
  "Product Engineering",
  "Design",
  "Content and Marketing",
  "Quality and Security",
  "Platform and Release",
] as const;

export type AgentRel = { from: string[]; then: string[]; beside: string[] };
export type AgentRole = {
  id: string; domain: string; title: string; team: string;
  teamRole: string; mission: string; rel: AgentRel;
};

type GraphRoleNode = GraphNode & { props?: Record<string, unknown> };

export let agentRoster: AgentRole[] | null = null;

function strProp(props: Record<string, unknown> | undefined, key: string): string {
  const v = props?.[key];
  return typeof v === "string" ? v.trim() : "";
}

function roleTitle(n: GraphRoleNode): string {
  const job = strProp(n.props, "job_title");
  if (job) return job;
  return stripRolePrefix(String(n.label || n.id));
}

function roleRels(rid: string, byId: Map<string, GraphRoleNode>,
                  edges: GraphEdge[]): AgentRel {
  const from = new Set<string>();
  const then = new Set<string>();
  const beside = new Set<string>();
  const show = (other: string): string => {
    const n = byId.get(other);
    return n ? roleTitle(n) : other.replace(AGENT_ID_PREFIX, "");
  };
  for (const e of edges) {
    const src = e.source || "";
    const dst = e.target || "";
    if (rid !== src && rid !== dst) continue;
    if (src === dst || !byId.has(src) || !byId.has(dst)) continue;
    const other = src === rid ? dst : src;
    const kind = String(e.type || "").toUpperCase();
    if (kind === "PREREQUISITE_OF") {
      (src === rid ? then : from).add(show(other));
    } else if (kind === "RELATED_TO") {
      beside.add(show(other));
    }
  }
  const sort = (s: Set<string>) => [...s].sort((a, b) => a.localeCompare(b));
  return { from: sort(from), then: sort(then), beside: sort(beside) };
}

export function teamRank(team: string): number {
  const i = (AGENT_TEAM_ORDER as readonly string[]).indexOf(team);
  return i < 0 ? AGENT_TEAM_ORDER.length : i;
}
function teamRoleRank(role: string): number {
  if (role === "lead") return 0;
  if (role === "coordinator") return 1;
  return 2;
}

export function buildAgentRoster(g: { nodes?: GraphRoleNode[]; edges?: GraphEdge[] } | null
                          | undefined, today = localToday()): AgentRole[] {
  const nodes = [...new Map((g?.nodes || []).filter((n) => isRoleId(n.id) && !isHistorical(n, today))
    .map((n) => [n.id, n])).values()];
  const byId = new Map(nodes.map((n) => [n.id, n]));
  const edges = g?.edges || [];
  const rows: AgentRole[] = nodes.map((n) => ({
    id: n.id,
    domain: n.domain || AGENT_TOPICS[0],
    title: roleTitle(n),
    team: strProp(n.props, "team"),
    teamRole: strProp(n.props, "team_role"),
    mission: (typeof (n as { mission?: unknown }).mission === "string"
      ? String((n as { mission?: string }).mission) : strProp(n.props, "mission")).trim(),
    rel: roleRels(n.id, byId, edges),
  }));
  rows.sort((a, b) => {
    const td = teamRank(a.team) - teamRank(b.team);
    if (td) return td;
    if (a.team !== b.team) return a.team.localeCompare(b.team);
    const rd = teamRoleRank(a.teamRole) - teamRoleRank(b.teamRole);
    if (rd) return rd;
    return a.title.localeCompare(b.title);
  });
  return rows;
}

export const agentRoleCount = (): number | null => agentRoster ? agentRoster.length : null;
