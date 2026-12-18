import type { GraphNode, NodeLinks } from "./api";
import { COPY } from "./copy";
import { esc } from "./components";
import { conflictIds, isHistorical } from "./node-validity";
import { scopeDomains } from "./nav-state";
import type { N3 } from "./surfaces/view-host";

const inLens = (dom: string | undefined, lens: string[]) =>
  lens.some((d) => dom === d || (dom || "").startsWith(d.replace(/\/+$/, "") + "/"));

export const isGateway = (nd: { domain?: string; kind?: string }, lens: string[]) =>
  lens.length > 0 && !inLens(nd.domain, lens) && (nd.kind || "concept") !== "bridge";

export function toN3(nodes: GraphNode[], scope: string | null, markId?: string): N3[] {
  const lens = scopeDomains(scope);
  const today = new Date().toISOString().slice(0, 10);
  const conflicts = nodes.length > 1 ? conflictIds(nodes, today) : new Set<string>();
  return nodes.map((nd) => ({
    id: nd.id,
    label: nd.label === nd.id ? nd.id.replace(/^[a-z]+:/, "") : nd.label,
    domain: nd.domain, degree: nd.degree,
    kind: nd.kind || "concept",
    gateway: isGateway(nd, lens),
    focus: markId !== undefined && nd.id === markId,
    x: nd.x, y: nd.y, z: nd.z, ts: nd.ts,
    historical: isHistorical(nd, today),
    conflict: conflicts.has(nd.id),
  }));
}

export function nodeStatsHTML(nd: N3, links: NodeLinks, kind?: string): string {
  const { out, in: inn, attached: att, degree } = links;
  const row = (k: string, v: string) =>
    `<div class="stat-row"><span class="hint">${k}</span><b>${v}</b></div>`;
  const kindName = kind ? COPY.author.kinds[kind] : "";
  return (kindName ? row(COPY.ui.viewx.statKind, esc(kindName)) : "")
    + row(COPY.ui.viewx.statTopic, esc(nd.domain || COPY.ui.common.none))
    + row(COPY.ui.viewx.statLinks, String(degree))
    + (out + inn > 0 ? row(COPY.ui.viewx.statDirection, COPY.ui.viewx.statDir(out, inn)) : "")
    + (att > 0 ? row(COPY.ui.viewx.statAttached, String(att)) : "")
    + (nd.gateway ? `<p class="hint">${COPY.ui.viewx.gateway.replace(/^ · /, "")}</p>` : "")
    + `<p class="hint stat-note">${COPY.ui.viewx.statsFrom}</p>`;
}
