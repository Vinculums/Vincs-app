import { api, cfg, isCommunitySpace, isWriteConflict, logError } from "../api";
import { COPY } from "../copy";
import { esc } from "../components";
import { AGENT_ID_PREFIX, POLICY_ID_PREFIX, PROCEDURE_ID_PREFIX, withoutPrefix } from "../agent-ids";
import { edgeKindOf } from "../view-prefs";
import { palette as signal, hexStr } from "../theme";
import { planColour } from "../view-tint";
import { agentLinks, agentOverlaps, bentPoint, viaPoint, DOT_R, foldsAt, idSlugOf, isPolicyId, isUnusedRole, labelBox, layoutMap, LINE_H, mapHeight, policySlug, readAgents, type AgentOverlap, type MapDecision, type MapRelation, type Props, type ReadAgent,
  type ReadPolicy, type ReadProcedure } from "../agent-ontology";
import { localToday } from "../node-validity";
import type { AgentRole } from "../agent-roster";
import { mountSyncLine } from "../role-sync";
import { announceRolesChanged, copyRolePrompt, openAgentEditor } from "../agent-editor";
import { openAgentCreate } from "../agent-create";
import { icon } from "../icons";
import { openRoleExportSheet } from "../role-export";
import { showTab, storedTab, storeTab, tabPanelAttrs, tabsHtml, wireTabs } from "../tabs";
import { SPACE_VOCABULARY_ID, spaceVocabularyOf } from "../gate-vocabulary";
import { gateKindsOf, type GateKind } from "../gate-editor";
import { commonRuleCountHtml, commonRulesFor, loadCommonRules, mountCommonRules, type CommonRule } from "../common-rules";

export interface MapData {
  agents: ReadAgent[];
  procedures: ReadProcedure[];
  policies: ReadPolicy[];
  decisions: MapDecision[];
  relations: MapRelation[];
  gateKinds: GateKind[];
  commonRules?: CommonRule[];
}

let memo: { key: string; at: number; p: Promise<MapData | null> } | null = null;
export function invalidateAgentMap(): void { memo = null; }
const readSpaceVocabulary = (): Promise<Record<string, unknown> | undefined> =>
  api.nodeContext(cfg.owner, SPACE_VOCABULARY_ID, 1).then(spaceVocabularyOf, () => undefined);
export function policyColour(): string { const mode = document.documentElement.dataset.theme === "dark" ? "dark" : "light"; return planColour(4, 0, mode); }
export function agentColours(agents: { id: string; title: string }[]): Map<string, string> {
  const mode = document.documentElement.dataset.theme === "dark" ? "dark" : "light", pick = [3, 2, 0, 1];
  const rank = (a: { title: string }) => { const i = ["maker", "checker"].indexOf(a.title.toLowerCase()); return i < 0 ? 9 : i; };
  const order = [...agents].sort((x, y) => rank(x) - rank(y) || x.title.localeCompare(y.title));
  return new Map(order.map((a, i) => [a.id, planColour(pick[i % pick.length] + 5 * Math.floor(i / pick.length), 0, mode)]));
}
export function loadAgentMap(roles: AgentRole[]): Promise<MapData | null> {
  const key = roles.map((r) => r.id).join("|");
  if (memo && memo.key === key && Date.now() - memo.at < 4000) return memo.p;
  const p = readAgentMap(roles); memo = { key, at: Date.now(), p }; p.catch(() => { memo = null; });
  return p;
}
async function readAgentMap(roles: AgentRole[]): Promise<MapData | null> {
  const reads = await api.roleDetails(cfg.owner, roles.map((r) => r.id));
  const { agents, procedures, policies, decisions, relations } = readAgents(roles, reads);
  if (!agents.length) return null;
  const commonRules = await loadCommonRules().catch(() => [] as CommonRule[]);
  try {
    const tree: any = await api.navTree(cfg.owner, { nodes: true, kind: "decision" });
    const loose = ([] as any[]).concat(...((tree?.domains || []).map((d: any) => d.nodes || [])), tree?.unfiled || [])
      .map((n: any) => String(n?.id || "")).filter((id: string) => id.startsWith(POLICY_ID_PREFIX) && !policies.has(id));
    const got = await Promise.all(loose.map((id: string) => api.nodeContext(cfg.owner, id, 1).catch(() => null)));
    got.forEach((n: any, i: number) => {
      if (n && n.executed !== false) policies.set(loose[i], { id: loose[i], title: String(n.title || policySlug(loose[i])),
        rule: ((n.props || {}) as Props).rule as Props || {}, domain: String(n.domain || "") });
    });
  } catch (e) { logError("agent-map.policies", e); }
  return { agents, procedures, policies: [...policies.values()], decisions: [...decisions.values()].sort((a, b) => a.title.localeCompare(b.title)), relations,
    gateKinds: reads.map(gateKindsOf).find((k) => k.length) ?? [], commonRules };
}

function shapeOf(d: MapData): string {
  return JSON.stringify([d.agents.map((a) => [a.id, a.title, a.domain, a.decisions]), d.procedures.map((p) => [p.id, p.title, p.agent, p.policies, p.decisions, p.domain]),
                         d.policies.map((p) => [p.id, p.title, p.domain, p.rule]), d.decisions.map((x) => [x.id, x.title]), d.relations.map((r) => [r.from, r.to, r.type]), (d.commonRules || []).map((r) => [r.id, r.title, r.statement, r.scope, r.rule])]);
}
let shown: { el: HTMLElement; data: MapData; shape: string } | null = null;

export function updateAgentMap(el: HTMLElement, data: MapData): boolean {
  if (shown && shown.el === el && el.querySelector(".agent-map") && shown.shape === shapeOf(data)) {
    const fresh = new Map<string, any>([...data.agents, ...data.procedures].map((x) => [x.id, x]));
    for (const x of [...shown.data.agents, ...shown.data.procedures]) {
      const f = fresh.get(x.id);
      if (f) Object.assign(x, { props: f.props, ...(f.rev !== undefined ? { rev: f.rev, one_liner: f.one_liner } : { mission: f.mission }) });
    }
    return false;
  }
  drawAgentMap(el, data);
  return true;
}

type Pick = { kind: "agent" | "procedure" | "policy"; id: string } | null;
const TAB_KEY = "vinc.agents.tab";
const TABS = ["agents", "procedures", "policies", "rules"] as const;
type Tab = typeof TABS[number];
const openOf = (data: MapData, p: Pick): string | null => !foldsAt(data.agents) || !p ? null
  : p.kind === "agent" ? p.id : p.kind === "procedure" ? data.procedures.find((x) => x.id === p.id)?.agent ?? null : null;
const tabOf = (kind: "agent" | "procedure" | "policy"): Tab => kind === "agent" ? "agents" : kind === "procedure" ? "procedures" : "policies";

function linkVars(): string {
  const mode = document.documentElement.dataset.theme === "dark" ? "dark" : "light";
  const p = signal[mode];
  return `--am-link-base:${p.linkRamp.base};--am-link-cross:${p.linkRamp.cross};--am-link-fade:${p.linkRamp.fade};--am-point:${hexStr(p.focus)}`;
}
let picked: Pick = null;
let chooseHook: ((kind: "agent" | "procedure" | "policy", id: string) => void) | null = null;
export function pickInAgentMap(kind: "agent" | "procedure" | "policy", id: string): boolean {
  picked = { kind, id };
  if (chooseHook && shown?.el.isConnected) { chooseHook(kind, id); return true; }
  return false;
}
let lastWidth = 0;

export function drawAgentMap(el: HTMLElement, data: MapData, refit = true): void {
  const M = COPY.ui.agentMap;
  shown = { el, data, shape: shapeOf(data) };
  const readOnly = isCommunitySpace(cfg.team);
  const openId = openOf(data, picked), folds = foldsAt(data.agents);
  const W = Math.max(300, Math.round(lastWidth || 760)), H = mapHeight(data.procedures, data.agents, W, openId, data.relations);
  const laid = layoutMap(data.agents, data.procedures, data.policies, W, H, data.relations, openId);
  const nodes = laid.nodes.filter((n) => n.kind !== "policy"), links = laid.links.filter((l) => l.type !== "ABOUT");
  for (const n of nodes) n.r = n.kind === "agent" ? DOT_R.agent : DOT_R.procedure;
  const at = new Map(nodes.map((n) => [n.id, n]));
  const proc = new Map(data.procedures.map((p) => [p.id, p]));
  const uniqueProcs = [...proc.values()];
  const procRoles = new Map<string, number>();
  for (const p of data.procedures) procRoles.set(p.id, (procRoles.get(p.id) || 0) + 1);
  const pol = new Map(data.policies.map((p) => [p.id, p]));
  const ag = new Map(data.agents.map((a) => [a.id, a]));
  const dec = new Map(data.decisions.map((d) => [d.id, d]));
  const titleOf = (id: string) => pol.get(id)?.title || dec.get(id)?.title || policySlug(id);
  const polChips = (ids: string[]) => `<p class="am-chips">${ids.map((id) =>
    `<button type="button" class="am-chip am-chip-pol" data-pick="policy" data-id="${esc(id)}">${esc(titleOf(id))}</button>`).join("")}</p>`;
  const decChips = (ids: string[]) => `<p class="am-chips am-dec-chips">${[...ids].sort((x, y) => titleOf(x).localeCompare(titleOf(y))).map((id) =>
    `<a class="am-chip am-chip-dec" href="#home/node/${encodeURIComponent(id)}" title="${esc(id)}"><span class="am-dec-mark" aria-hidden="true"></span>${esc(titleOf(id))}</a>`).join("")}</p>`;
  const decGroup = (head: string, ids: string[]) => ids.length ? `<h3 class="am-dec-h">${esc(head)}</h3>${decChips(ids)}` : "";
  if (picked && !at.has(picked.id) && !(picked.kind === "policy" && pol.has(picked.id))) picked = null;
  const domainOf = new Map<string, string>([...data.agents, ...data.procedures, ...data.policies].map((x) => [x.id, x.domain]));

  const AC = agentColours(data.agents);
  const colOf = (id: string) => AC.get(id) || AC.get(proc.get(id)?.agent || "") || "hsl(var(--muted-foreground))";
  const GAP = 5;
  const ray = (a: typeof nodes[number], b: typeof nodes[number], i: number, w0: number, w1: number) => {
    const dx = b.x - a.x, dy = b.y - a.y, L = Math.hypot(dx, dy) || 1, ux = dx / L, uy = dy / L, nx = -uy, ny = ux;
    const r0 = a.r + GAP, r1 = b.r + GAP; if (L <= r0 + r1 + 2) return { def: "", d: "" };
    const ax = a.x + ux * r0, ay = a.y + uy * r0, bx = b.x - ux * r1, by = b.y - uy * r1, f = (v: number) => v.toFixed(1);
    const d = `M${f(ax + nx * w0)} ${f(ay + ny * w0)}L${f(bx + nx * w1)} ${f(by + ny * w1)}L${f(bx - nx * w1)} ${f(by - ny * w1)}L${f(ax - nx * w0)} ${f(ay - ny * w0)}Z`;
    const def = `<linearGradient id="amg${i}" gradientUnits="userSpaceOnUse" x1="${f(ax)}" y1="${f(ay)}" x2="${f(bx)}" y2="${f(by)}"><stop offset="0" stop-color="${colOf(a.id)}"/><stop offset="1" stop-color="${colOf(b.id)}" stop-opacity=".75"/></linearGradient>`;
    return { def, d }; };
  const bent = (a: typeof nodes[number], b: typeof nodes[number], i: number, w0: number, w1: number, bend: number, via?: { x: number; y: number }) => {
    const pts = [...Array(41)].map((_, k) => via ? viaPoint(a, via, b, k / 40) : bentPoint(a, b, bend, k / 40))
      .filter((p) => Math.hypot(p.x - a.x, p.y - a.y) > a.r + GAP && Math.hypot(p.x - b.x, p.y - b.y) > b.r + GAP);
    if (pts.length < 3) return { def: "", d: "" };
    const f = (v: number) => v.toFixed(1), last = pts.length - 1;
    const side = pts.map((p, k) => {
      const q = pts[Math.min(last, k + 1)], o = pts[Math.max(0, k - 1)], L = Math.hypot(q.x - o.x, q.y - o.y) || 1, w = w0 + (w1 - w0) * k / last;
      return { l: `${f(p.x - (q.y - o.y) / L * w)} ${f(p.y + (q.x - o.x) / L * w)}`, r: `${f(p.x + (q.y - o.y) / L * w)} ${f(p.y - (q.x - o.x) / L * w)}` };
    });
    const d = `M${side.map((s) => s.l).join("L")}L${side.reverse().map((s) => s.r).join("L")}Z`;
    const def = `<linearGradient id="amg${i}" gradientUnits="userSpaceOnUse" x1="${f(pts[0].x)}" y1="${f(pts[0].y)}" x2="${f(pts[last].x)}" y2="${f(pts[last].y)}"><stop offset="0" stop-color="${colOf(a.id)}"/><stop offset="1" stop-color="${colOf(b.id)}" stop-opacity=".75"/></linearGradient>`;
    return { def, d }; };
  let svg = "";
  let lines = "", defs = "";
  links.forEach((l, i) => {
    let a = at.get(l.from)!, b = at.get(l.to)!;
    if (b.kind === "agent" && a.kind !== "agent") [a, b] = [b, a];
    const cross = (domainOf.get(l.from) || "") !== (domainOf.get(l.to) || "");
    const kind = edgeKindOf({ type: l.type, cross_domain: cross });
    const both = a.kind === "agent" && b.kind === "agent", w0 = l.soft ? 1.1 : both ? 2.2 : a.kind === "agent" ? 2.6 : 1.3, w1 = l.soft ? .4 : both ? .7 : .5;
    const r = both && (l.bend || l.via) ? bent(a, b, i, w0, w1, l.bend || 0, l.via) : ray(a, b, i, w0, w1); if (!r.d) return; defs += r.def;
    const cls = ["am-l", both ? "am-rel" : "", l.soft ? "am-soft" : "", kind === "cross" ? "am-cross" : ""].filter(Boolean).join(" ");
    lines += `<path class="${cls}" data-a="${esc(l.from)}" data-b="${esc(l.to)}"${both ? ` data-type="${esc(l.type)}"` : ""} d="${r.d}" fill="url(#amg${i})"/>`;
  });
  const diamond = (x: number, y: number, r: number) => { const d = r * 1.25; return `M${x} ${y - d}L${x + d} ${y}L${x} ${y + d}L${x - d} ${y}Z`; };
  for (const n of nodes) {
    const sel = picked?.id === n.id ? " is-sel" : "", c = colOf(n.id);
    const folded = folds && n.kind === "agent" && n.id !== openId ? data.procedures.filter((p) => p.agent === n.id).length : 0;
    const label = `${n.kind === "agent" ? M.agent : n.kind === "policy" ? M.policy : M.procedure}: ${n.label}${folded ? `, ${M.procedureCount(folded)}` : ""}`;
    const r = n.r, t = n.text;
    const spans = t.lines.map((line, k) => `<tspan x="${t.x}" dy="${k ? LINE_H : 0}">${esc(line)}</tspan>`).join("");
    svg += `<g class="am-node am-${n.kind}${sel}" data-pick="${n.kind}" data-id="${esc(n.id)}" tabindex="0" role="button" aria-label="${esc(label)}" style="--c:${c}">
      ${n.kind === "agent" ? `<circle class="am-halo" cx="${n.x}" cy="${n.y}" r="${r + 6}"/>` : ""}<circle class="am-ring" cx="${n.x}" cy="${n.y}" r="${r + 4}"/><circle class="am-shape" cx="${n.x}" cy="${n.y}" r="${r}"/>
      ${n.kind === "procedure" && (proc.get(n.id)?.policies.length || 0) ? `<path class="am-mark" style="fill:${policyColour()}" d="${diamond(n.x + r + 3, n.y - r - 3, 2.6)}"/>` : ""}
      <title>${esc(n.label)}</title><text x="${t.x}" y="${t.y}" text-anchor="${t.anchor}">${spans}</text>${folded ? `<g class="am-badge" aria-hidden="true"><circle cx="${n.x + 15}" cy="${n.y - 15}" r="9"/><text x="${n.x + 15}" y="${n.y - 11}" text-anchor="middle">${folded}</text></g>` : ""}</g>`;
  }

  const y0 = Math.max(0, Math.min(...nodes.map((n) => Math.min(n.y - 36, labelBox(n).y0 - 8))));
  const procChips = (ids: string[]) => `<p class="am-chips">${ids.map((id) => proc.get(id)).filter(Boolean).map((p) =>
    `<button type="button" class="am-chip am-chip-proc" data-pick="procedure" data-id="${esc(p!.id)}" style="--c:${colOf(p!.id)}"><span class="am-gdot" aria-hidden="true"></span>${esc(p!.title)}</button>`).join("")}</p>`;
  const ruleList = (xs: string[]) => xs.length ? `<ul class="am-pol-items">${xs.map((x) => `<li><code>${esc(x)}</code></li>`).join("")}</ul>` : `<p class="hint">${esc(M.polNothing)}</p>`;
  const polCard = (q: MapData["policies"][number]) => {
    const governed = uniqueProcs.filter((p) => p.policies.includes(q.id)), others = uniqueProcs.filter((p) => !p.policies.includes(q.id));
    const rule = q.rule as any, tools: string[] = rule.disallowed_tools || [], deny: string[] = (rule.capabilities || {}).deny || [];
    if (readOnly) return `<div class="am-pol-view" data-pol="${esc(q.id)}" style="--pc:${policyColour()}">
      <h3>${esc(M.polToolsRead)}</h3>${ruleList(tools)}<h3>${esc(M.polDenyRead)}</h3>${ruleList(deny)}
      <h3>${esc(M.governs(governed.length))}</h3>${governed.length ? procChips(governed.map((p) => p.id)) : `<p class="hint">${esc(M.polNone)}</p>`}</div>`;
    const chip = (p: MapData["procedures"][number]) => `<span class="am-chip am-gov" style="--c:${colOf(p.id)}"><span class="am-gdot" aria-hidden="true"></span><button type="button" class="am-link" data-pick="procedure" data-id="${esc(p.id)}">${esc(p.title)}</button><button type="button" class="am-x" data-detach="${esc(p.id)}" aria-label="${esc(M.detach)}">✕</button></span>`;
    return `<div class="am-pol-card" data-pol="${esc(q.id)}" style="--pc:${policyColour()}">
      <div class="pe-field"><label for="amp-t-${esc(q.id)}">${esc(M.polTitle)}</label><span class="am-pol-row"><span class="am-pol-mark" aria-hidden="true"></span><textarea id="amp-t-${esc(q.id)}" class="am-pol-title" rows="${Math.min(4, Math.max(1, Math.ceil(q.title.length / 34)))}">${esc(q.title)}</textarea></span></div>
      <div class="pe-field"><label for="amp-a-${esc(q.id)}">${esc(M.polTools)}</label><textarea id="amp-a-${esc(q.id)}" name="tools" rows="${Math.max(3, tools.length + 1)}">${esc(tools.join("\n"))}</textarea></div>
      <div class="pe-field"><label for="amp-b-${esc(q.id)}">${esc(M.polDeny)}</label><textarea id="amp-b-${esc(q.id)}" name="deny" rows="${Math.max(3, deny.length + 1)}">${esc(deny.join("\n"))}</textarea></div>
      <p class="am-pol-sub">${esc(M.governs(governed.length))}</p><p class="am-chips">${governed.map(chip).join("") || `<span class="hint">${esc(M.polNone)}</span>`}</p>
      <div class="am-pol-acts">${others.length ? `<select class="am-attach-pick" aria-label="${esc(M.attachPick)}"><option value="">${esc(M.attachPick)}</option>${
        others.map((p) => `<option value="${esc(p.id)}">${esc(p.title)}</option>`).join("")}</select><button type="button" class="btn" data-act="attach">${esc(M.attach)}</button>` : ""}</div>
      <div class="am-pol-acts am-pol-save"><span class="am-pol-status pe-status" role="status"></span><button type="button" class="btn btn-primary" data-act="pol-save">${esc(M.polSave)}</button></div>
    </div>`; };
  const decRow = (d: MapDecision) => {
    const on = [...data.agents.filter((a) => a.decisions.includes(d.id)).map((a) => ({ kind: "agent", id: a.id, title: a.title })),
                ...uniqueProcs.filter((p) => p.decisions.includes(d.id)).map((p) => ({ kind: "procedure", id: p.id, title: p.title }))];
    return `<li class="am-dec" data-dec="${esc(d.id)}"><span class="am-dec-mark" aria-hidden="true"></span><a class="am-dec-title" href="#home/node/${encodeURIComponent(d.id)}" title="${esc(d.id)}">${esc(d.title)}</a>
      <span class="am-dec-on"><span class="am-dec-label">${esc(M.decisionOn)}</span>${on.map((x) =>
        `<button type="button" class="am-link" data-pick="${x.kind}" data-id="${esc(x.id)}">${esc(x.title)}</button>`).join("")}</span></li>`; };
  const ordinary = data.decisions.filter((d) => !isPolicyId(d.id));
  const today = localToday();
  const overlaps = agentOverlaps(data.agents, data.procedures);
  const overlapReason = (o: AgentOverlap) => {
    const parts: string[] = [];
    if (o.sameProfile) parts.push(M.overlapSameProfile);
    if (o.totalProcedures > 0 && o.sharedProcedures / o.totalProcedures >= 0.5) parts.push(M.overlapSharedProcs(o.sharedProcedures, o.totalProcedures));
    return parts.join(" · ");
  };
  const sel = (id: string) => picked?.id === id ? " is-sel" : "";
  const agentCard = (a: ReadAgent) => {
    const links = agentLinks(a, data.procedures);
    const ovs = overlaps.get(a.id) || [];
    const unused = isUnusedRole(a, today);
    return `<article class="agent-card am-acard${sel(a.id)}" data-id="${esc(a.id)}" style="--c:${colOf(a.id)}">
      <header class="agent-card-top"><span class="am-gdot" aria-hidden="true"></span><h3 class="agent-name"><button type="button" class="am-card-title" data-pick="agent" data-id="${esc(a.id)}">${esc(a.title)}</button></h3></header>
      <p class="agent-mission">${esc(a.mission || COPY.ui.home.agentsNoMission)}</p>
      <p class="am-card-meta">${esc(M.procedureCount(links.procedures.length))} · ${esc(M.policyCount(links.policies.length))} · ${commonRuleCountHtml(commonRulesFor(a.id, data.commonRules || []).length)}</p>
      ${ovs.length ? `<p class="am-card-warn am-warn-overlap">${esc(M.overlapCard(ovs[0].peerTitle, ovs.length - 1))}</p>` : ""}
      ${unused ? `<p class="am-card-warn am-warn-unused">${esc(M.unusedBadge)}</p>` : ""}
      <footer class="agent-card-acts">
        <button class="btn btn-quiet agent-act" type="button" data-act="open"><span>${esc(M.openEditor)}</span></button>
        <button class="btn btn-quiet agent-act" type="button" data-act="copy"><span>${esc(COPY.ui.home.agentsCopy)}</span></button>
        <button class="btn btn-quiet agent-act" type="button" data-act="export"><span>${esc(COPY.ui.home.agentsExport)}</span></button>
        <button class="btn btn-quiet agent-act agent-act-icon" type="button" data-act="graph"
                aria-label="${esc(M.locate)}" data-tip="${esc(M.locate)}">${icon("graph", 14)}</button>
      </footer>
    </article>`; };
  const row = (kind: "procedure" | "policy", id: string, title: string, sub: string, meta: string, mark: string) =>
    `<li><button type="button" class="am-row${sel(id)}" data-pick="${kind}" data-id="${esc(id)}">${mark}<span class="am-row-text"><span class="am-row-title">${esc(title)}</span>${
      sub ? `<span class="am-row-sub">${esc(sub)}</span>` : ""}</span><span class="am-row-meta">${esc(meta)}</span></button></li>`;
  const procGroup = (a: ReadAgent) => {
    const list = data.procedures.filter((p) => p.agent === a.id);
    return `<section class="am-group" style="--c:${colOf(a.id)}"><h3 class="am-group-h"><span class="am-gdot" aria-hidden="true"></span>${esc(a.title)}<span class="am-dec-count">${list.length}</span></h3>
      ${list.length ? `<ul class="am-rows">${list.map((p) => {
        const shared = procRoles.get(p.id) || 1;
        const meta = shared > 1 ? `${M.sharedByRoles(shared)} · ${M.policyCount(p.policies.length)}` : M.policyCount(p.policies.length);
        return row("procedure", p.id, p.title, p.one_liner, meta,
          `<span class="am-gdot" aria-hidden="true" style="--c:${colOf(p.id)}"></span>`);
      }).join("")}</ul>` : `<p class="hint">${esc(M.noProcedures)}</p>`}</section>`; };
  const polRows = data.policies.map((q) => row("policy", q.id, q.title, "", M.governs(uniqueProcs.filter((p) => p.policies.includes(q.id)).length),
    `<span class="am-pol-mark" aria-hidden="true" style="--pc:${policyColour()}"></span>`)).join("");
  let tab: Tab = storedTab(TAB_KEY, TABS, "agents");
  el.innerHTML = `<div class="home agents agents-board agent-map">
    <header class="home-head"><h1>${esc(M.title)}</h1></header>
    <div class="role-sync-line hint" role="status" aria-live="polite"></div>
    ${readOnly ? "" : `<div class="am-adds"><button type="button" class="btn" data-act="add-agent"><span aria-hidden="true">+</span><span>${esc(M.addAgent)}</span></button>
      <button type="button" class="btn" data-act="add-proc"${data.agents.length ? "" : " disabled"}><span aria-hidden="true">+</span><span>${esc(M.addProcedure)}</span></button>
      <button type="button" class="btn" data-act="add-pol"><span aria-hidden="true">+</span><span>${esc(M.addPolicy)}</span></button>
      <form class="am-addform" hidden></form></div>`}
    <p class="agents-status" role="status"></p>
    <div class="am-tabs">${tabsHtml("am", M.tabsLabel, [
      { key: "agents", label: M.tabAgents, count: data.agents.length },
      { key: "procedures", label: M.tabProcedures, count: uniqueProcs.length },
      { key: "policies", label: M.tabPolicies, count: data.policies.length },
      { key: "rules", label: M.tabRules, count: (data.commonRules || []).length }], tab)}</div>
    <div class="am-stage"><div class="am-main">
      <section class="am-panel" ${tabPanelAttrs("am", "agents", tab)}>
        <div class="am-canvas-wrap" style="${linkVars()}"><svg class="am-svg" viewBox="0 ${y0} ${W} ${H - y0}" role="group" aria-label="${esc(M.mapLabel)}"><defs>${defs}</defs><g class="am-lines">${lines}</g>${svg}</svg></div>
        <div class="agents-grid am-agent-grid">${data.agents.map(agentCard).join("")}</div>
      </section>
      <section class="am-panel" ${tabPanelAttrs("am", "procedures", tab)}>
        ${data.procedures.length ? data.agents.map(procGroup).join("") : `<p class="hint">${esc(readOnly ? M.noProcedures : M.procEmpty)}</p>`}
      </section>
      <section class="am-panel" ${tabPanelAttrs("am", "policies", tab)}>
        ${polRows ? `<ul class="am-rows am-pol-rows">${polRows}</ul>` : `<p class="hint">${esc(readOnly ? M.noPolicies : M.polEmpty)}</p>`}
        ${ordinary.length ? `<section class="am-decisions"><div class="am-pol-head"><h2>${esc(M.decisionsTitle)}</h2><span class="am-dec-count">${ordinary.length}</span></div>
          <p class="am-dec-hint">${esc(M.decisionsHint)}</p><ul class="am-dec-list">${ordinary.map(decRow).join("")}</ul></section>` : ""}
      </section>
      <section class="am-panel am-rules" ${tabPanelAttrs("am", "rules", tab)}></section>
    </div>
      <aside class="am-side side-scroll" aria-label="${esc(M.sideLabel)}"></aside>
    </div>
  </div>`;
  const drawn = el.querySelector<SVGSVGElement>(".am-svg")?.getBoundingClientRect().width || 0;
  if (refit && drawn && Math.abs(drawn - W) > 24) { lastWidth = drawn; drawAgentMap(el, data, false); return; }
  function side(): string {
    if (!picked) return `<p class="hint">${esc(M.pick)}</p>`;
    if (picked.kind === "agent") {
      const a = ag.get(picked.id)!, links = agentLinks(a, data.procedures);
      const decs = a.decisions.filter((id) => !isPolicyId(id));
      const ovs = overlaps.get(a.id) || [];
      const unused = isUnusedRole(a, today);
      const overlapHtml = ovs.length ? `<div class="am-gov-warn am-overlap-warn"><h3>${esc(M.overlapTitle)}</h3><p class="hint">${esc(M.overlapHint)}</p><ul class="am-overlap-list">${ovs.map((o) =>
        `<li><button type="button" class="am-chip am-chip-proc" data-pick="agent" data-id="${esc(o.peerId)}" style="--c:${colOf(o.peerId)}"><span class="am-gdot" aria-hidden="true"></span>${esc(o.peerTitle)}</button><span class="am-overlap-why">${esc(overlapReason(o))}</span></li>`).join("")}</ul></div>` : "";
      const unusedHtml = unused ? `<div class="am-gov-warn am-unused-warn"><p>${esc(M.unusedNotice)}</p></div>` : "";
      return `<p class="am-kind">${esc(M.agent)}</p><h2 tabindex="-1">${esc(a.title)}</h2><p class="am-common">${commonRuleCountHtml(commonRulesFor(a.id, data.commonRules || []).length)}</p>
        <div class="am-side-acts"><button type="button" class="btn btn-primary am-open-editor" data-act="open-editor" data-id="${esc(a.id)}">${esc(M.openEditorFull)}</button>${readOnly ? "" : `<button type="button" class="btn btn-quiet am-retire-btn" data-act="retire-role" data-id="${esc(a.id)}">${esc(M.retireRole)}</button>`}</div>
        ${readOnly ? "" : `<form class="am-retire-form" data-id="${esc(a.id)}" hidden></form>`}
        ${unusedHtml}${overlapHtml}
        <h3>${esc(M.agentProcedures)}</h3>${links.procedures.length ? procChips(links.procedures) : `<p class="hint">${esc(M.noProcedures)}</p>`}
        ${links.policies.length ? `<h3>${esc(M.agentPolicies)}</h3>${polChips(links.policies)}` : ""}${decGroup(M.agentDecisions, decs)}<div class="am-proc-edit"></div>`;
    }
    if (picked.kind === "procedure") {
      const p = proc.get(picked.id)!, a = ag.get(p.agent);
      return `<p class="am-kind">${esc(M.procedure)}${a ? ` · <button type="button" class="am-link" data-pick="agent" data-id="${esc(a.id)}">${esc(a.title)}</button>` : ""}</p><h2 tabindex="-1">${esc(p.title)}</h2>
        <h3>${esc(M.governedBy)}</h3>${p.policies.length ? polChips(p.policies) : `<p class="hint">${esc(M.noPolicy)}</p>`}
        ${decGroup(M.decidedBy, p.decisions)}
        <div class="am-proc-edit"></div>`;
    }
    const q = pol.get(picked.id);
    if (!q) return `<p class="hint">${esc(M.pick)}</p>`;
    return `<p class="am-kind"><span class="am-pol-mark" aria-hidden="true" style="--pc:${policyColour()}"></span>${esc(M.policy)}</p><h2 tabindex="-1">${esc(q.title)}</h2>${polCard(q)}`;
  }

  const board = el.querySelector<HTMLElement>(".agent-map")!;
  const rulesHost = board.querySelector<HTMLElement>(".am-rules");
  if (rulesHost) void mountCommonRules(rulesHost, { agents: data.agents.map((a) => ({ id: a.id, title: a.title })), readOnly, rules: data.commonRules || [],
    onChanged: () => { invalidateAgentMap(); announceRolesChanged(); } });
  const syncLine = board.querySelector<HTMLElement>(".role-sync-line");
  if (syncLine) mountSyncLine(syncLine, () => data.agents.map((a) => a.id));
  let hoverId: string | null = null;
  const emphasize = () => {
    const id = hoverId ?? picked?.id ?? null;
    const wrap = board.querySelector(".am-canvas-wrap");
    wrap?.classList.toggle("has-focus", !!id);
    wrap?.querySelectorAll<SVGPathElement>(".am-l").forEach((ln) =>
      ln.classList.toggle("is-near", !!id && (ln.dataset.a === id || ln.dataset.b === id)));
  };
  board.addEventListener("mouseover", (e) => {
    const n = (e.target as Element).closest<HTMLElement>(".am-node");
    const id = n?.dataset.id ?? null;
    if (id !== hoverId) { hoverId = id; emphasize(); }
  });
  board.addEventListener("mouseleave", () => { hoverId = null; emphasize(); });
  const fillSide = () => {
    const box = board.querySelector<HTMLElement>(".am-side")!;
    box.innerHTML = side();
    const host = box.querySelector<HTMLElement>(".am-proc-edit");
    if (!host || !picked) return;
    if (picked.kind === "agent") {
      const a = ag.get(picked.id)!;
      void Promise.all([import("../agent-editor"), api.nodeContext(cfg.owner, a.id, 1).catch(() => null), readSpaceVocabulary()]).then(([{ mountAgentEditor }, cur, spaceVocabulary]: [any, any, unknown]) => {
        if (!host.isConnected) return;
        if (cur?.executed) { a.props = (cur.props || {}) as Props; a.mission = String(a.props.mission || ""); }
        mountAgentEditor(host, { id: a.id, title: a.title, props: a.props, rev: Number(cur?.rev ?? 0), readOnly, spaceVocabulary, gateKinds: data.gateKinds,
          onSaved: (fresh: { props: Props; title: string; rev: number }) => { const t0 = a.title; a.props = fresh.props; a.mission = String(fresh.props.mission || ""); (a as any).rev = fresh.rev; a.title = fresh.title;
            if (t0 !== fresh.title) { invalidateAgentMap(); announceRolesChanged(); } } });
      });
      return;
    }
    if (picked.kind !== "procedure") return;
    const p = proc.get(picked.id)!, a = ag.get(p.agent);
    void Promise.all([import("../procedure-panel"), readSpaceVocabulary()]).then(([{ mountProcedurePanel }, spaceVocabulary]) => {
      if (!host.isConnected) return;
      mountProcedurePanel(host, {
        id: p.id, title: p.title, oneLiner: p.one_liner, props: p.props, rev: p.rev, spaceVocabulary, gateKinds: data.gateKinds,
        agentTitle: a?.title || "", agentProps: a?.props || {},
        policies: p.policies.map((id) => ({ id, rule: pol.get(id)?.rule || {} })),
        policyNames: new Map(data.policies.map((x) => [x.id, x.title])), readOnly,
        onSaved: (fresh) => { const t0 = p.title; p.props = fresh.props; p.one_liner = fresh.oneLiner; p.rev = fresh.rev; p.title = fresh.title;
          if (t0 !== fresh.title) { invalidateAgentMap(); announceRolesChanged(); } },
      });
    });
  };
  fillSide();
  emphasize();
  const status = (s: string) => { board.querySelector(".agents-status")!.textContent = s; };
  const setTab = (k: Tab) => { tab = k; storeTab(TAB_KEY, k); showTab(board, k); };
  const tabList = board.querySelector<HTMLElement>('.am-tabs [role="tablist"]');
  if (tabList) wireTabs(tabList, TABS, () => tab, setTab);
  const focusPolicy = (id: string) => {
    const gov = new Set(data.procedures.filter((p) => p.policies.includes(id)).map((p) => p.id));
    board.querySelectorAll<HTMLElement>(".am-node").forEach((x) => { x.classList.toggle("is-sel", false); x.classList.toggle("is-gov", gov.has(x.dataset.id || "")); });
    board.querySelector(".am-canvas-wrap")?.classList.toggle("has-gov", gov.size > 0);
  };
  const select = (kind: "agent" | "procedure" | "policy", id: string, jump: boolean) => {
    if (folds && openOf(data, { kind, id }) !== openId) {
      picked = { kind, id };
      window.dispatchEvent(new CustomEvent("vinc:agent-pick", { detail: picked }));
      if (jump) storeTab(TAB_KEY, tabOf(kind));
      drawAgentMap(el, data, false);
      const again = el.querySelector<HTMLElement>(jump ? ".am-side h2" : `.am-node[data-id="${CSS.escape(id)}"]`);
      again?.focus({ preventScroll: true });
      if (jump) el.querySelector<HTMLElement>(`.am-panel:not([hidden]) [data-id="${CSS.escape(id)}"]`)?.scrollIntoView({ block: "nearest" });
      return;
    }
    picked = { kind, id };
    window.dispatchEvent(new CustomEvent("vinc:agent-pick", { detail: picked }));
    if (jump) setTab(tabOf(kind));
    board.querySelectorAll<HTMLElement>(".am-node, .am-row, .am-acard").forEach((x) => x.classList.toggle("is-sel", x.dataset.id === id));
    if (kind === "policy") focusPolicy(id);
    else { board.querySelectorAll<HTMLElement>(".am-node.is-gov").forEach((x) => x.classList.remove("is-gov")); board.querySelector(".am-canvas-wrap")?.classList.remove("has-gov"); }
    fillSide();
    emphasize();
    if (jump) board.querySelector<HTMLElement>(`.am-panel:not([hidden]) [data-id="${CSS.escape(id)}"]`)?.scrollIntoView({ block: "nearest" });
  };
  const locate = (id: string) => {
    select("agent", id, false);
    const calm = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    board.querySelector<HTMLElement>(".am-canvas-wrap")?.scrollIntoView({ block: "nearest", behavior: calm ? "auto" : "smooth" });
  };
  const choose = (t: HTMLElement) => {
    const fromSide = !!t.closest(".am-side");
    select(t.dataset.pick as "agent" | "procedure" | "policy", t.dataset.id!, fromSide);
    if (fromSide) board.querySelector<HTMLElement>(".am-side h2")?.focus({ preventScroll: true });
    else if (t.closest(".am-node")) t.focus({ preventScroll: true });
  };
  const writeEdge = async (fn: () => Promise<any>) => {
    status(M.saving);
    let ok = false;
    try { const r = await fn(); ok = r?.executed !== false && !(r?.warnings || []).length; } catch { ok = false; }
    status(ok ? "" : M.saveFail);
    if (ok) { invalidateAgentMap(); announceRolesChanged(); }
  };
  const wrote = (r: any) => r?.executed !== false && ((r?.merged?.nodes?.created || 0) + (r?.merged?.nodes?.matched || 0)) > 0;
  const freshId = (prefix: string, title: string, taken: Set<string>) => { const base = idSlugOf(title) || Date.now().toString(36); let id = prefix + base, k = 2;
    while (taken.has(id)) id = `${prefix}${base}-${k++}`; return id; };
  const known = new Set([...data.agents, ...data.procedures, ...data.policies].map((x) => x.id));
  function openAdd(kind: string) {
    const f = board.querySelector<HTMLFormElement>(".am-adds .am-addform"); if (!f) return;
    const def = picked?.kind === "agent" ? picked.id : picked?.kind === "procedure" ? proc.get(picked.id)?.agent || "" : "";
    f.dataset.kind = kind; f.hidden = false;
    f.innerHTML = `<input name="name" placeholder="${esc(M.newName)}" aria-label="${esc(M.newName)}" required>`
      + (kind === "add-proc" ? `<select name="agent" aria-label="${esc(M.forAgent)}">${data.agents.map((a) => `<option value="${esc(a.id)}"${a.id === def ? " selected" : ""}>${esc(a.title)}</option>`).join("")}</select>` : "")
      + `<button type="submit" class="btn btn-primary">${esc(M.create)}</button><button type="button" class="btn" data-act="add-cancel">${esc(M.cancel)}</button>`;
    f.querySelector<HTMLInputElement>("input")?.focus();
  }
  board.addEventListener("submit", (e) => {
    const rf = (e.target as HTMLElement).closest<HTMLFormElement>(".am-retire-form");
    if (rf) {
      e.preventDefault();
      const id = rf.dataset.id || "", a = ag.get(id);
      if (!a) return;
      const reason = (rf.querySelector<HTMLInputElement>('[name="reason"]')?.value || "").trim();
      const st = rf.querySelector<HTMLElement>(".am-retire-status");
      void (async () => {
        if (st) st.textContent = M.saving;
        const day = localToday();
        let rev = a.rev;
        if (rev === undefined) {
          const cur: any = await api.nodeContext(cfg.owner, a.id, 1).catch(() => null);
          rev = Number(cur?.rev ?? 0);
        }
        let res: any;
        try {
          res = await api.editNode({ id: a.id, type: "concept", valid_until: day, props_patch: { valid_until: day } }, rev);
        } catch (err) {
          res = { executed: false, error: String(err) };
        }
        if (res?.executed === false || (res?.warnings || []).length) {
          if (st) st.textContent = M.saveFail;
          return;
        }
        const decId = `decision:retire-${withoutPrefix(a.id, AGENT_ID_PREFIX)}-${day.replace(/-/g, "")}`;
        const why = reason || M.retireUnusedDefault;
        try {
          await api.ingestFragment({
            owner: cfg.owner,
            create_only: false,
            nodes: [{
              id: decId,
              type: "decision",
              title: `Retire ${a.title}`,
              domain: a.domain || "vinc/agent",
              one_liner: why,
              props: { decided_by: "person", statement: `Retired ${a.title} on ${day}.`, why },
            }],
            edges: [{ from: decId, to: a.id, type: "about" }],
          });
        } catch (err) { logError("agent-map.retire-decision", err); }
        picked = null;
        invalidateAgentMap();
        announceRolesChanged();
      })();
      return;
    }
    const f = (e.target as HTMLElement).closest<HTMLFormElement>(".am-addform"); if (!f) return; e.preventDefault();
    const name = (f.querySelector<HTMLInputElement>('[name="name"]')?.value || "").trim(); if (!name) return;
    const kind = f.dataset.kind;
    void (async () => {
      status(M.saving);
      try {
        if (kind === "add-proc") {
          const agentId = f.querySelector<HTMLSelectElement>('[name="agent"]')?.value || data.agents[0].id, a = ag.get(agentId)!;
          const id = freshId(PROCEDURE_ID_PREFIX, name, known);
          const r: any = await api.ingestFragment({ owner: cfg.owner, create_only: true, nodes: [{ id, type: "concept", title: name, domain: a.domain || "vinc/agent", props: { kind: "procedure", agent: agentId } }], edges: [] });
          if (isWriteConflict(r)) throw new Error("conflict");
          if (!wrote(r)) throw new Error("write");
          const fresh: any = await api.nodeContext(cfg.owner, agentId, 1);
          const list = Array.isArray(fresh?.props?.procedures) ? fresh.props.procedures : [];
          const r2: any = await api.editNode({ id: agentId, type: "concept", props_patch: { procedures: [...list, id] } }, Number(fresh.rev));
          if (!wrote(r2)) throw new Error("write");
          picked = { kind: "procedure", id };
        } else {
          const id = freshId(POLICY_ID_PREFIX, name, known), dom = data.policies[0]?.domain || data.agents[0]?.domain || "vinc/agent";
          const r: any = await api.ingestFragment({ owner: cfg.owner, create_only: true, nodes: [{ id, type: "decision", title: name, domain: dom, props: { rule: { disallowed_tools: [], capabilities: { deny: [] } } } }], edges: [] });
          if (isWriteConflict(r)) throw new Error("conflict");
          if (!wrote(r)) throw new Error("write");
          picked = { kind: "policy", id };
        }
        status(M.created); invalidateAgentMap(); announceRolesChanged();
      } catch (e) { status(/exists|conflict|409/i.test(String(e)) ? M.nameTaken : M.saveFail); }
    })();
  });
  const clearPick = () => { picked = null; window.dispatchEvent(new CustomEvent("vinc:agent-pick", { detail: null }));
    board.querySelectorAll<HTMLElement>(".am-node.is-sel, .am-row.is-sel, .am-acard.is-sel").forEach((x) => x.classList.remove("is-sel")); board.querySelectorAll<HTMLElement>(".am-node.is-gov").forEach((x) => x.classList.remove("is-gov"));
    board.querySelector(".am-canvas-wrap")?.classList.remove("has-gov"); fillSide(); emphasize(); };
  board.addEventListener("click", (e) => {
    const t = e.target as HTMLElement;
    const pick = t.closest<HTMLElement>("[data-pick]");
    if (pick) { choose(pick); return; }
    const opener = t.closest<HTMLElement>('[data-act="open-editor"]');
    if (opener?.dataset.id) { openAgentEditor({ id: opener.dataset.id }); return; }
    const retireBtn = t.closest<HTMLElement>('[data-act="retire-role"]');
    if (retireBtn?.dataset.id && !readOnly) {
      const a = ag.get(retireBtn.dataset.id);
      const rf = board.querySelector<HTMLFormElement>(".am-side .am-retire-form");
      if (a && rf) {
        const def = isUnusedRole(a, today) ? M.retireUnusedDefault : "";
        rf.hidden = false;
        rf.innerHTML = `<label class="pe-field"><span>${esc(M.retireReason)}</span><input type="text" name="reason" value="${esc(def)}" placeholder="${esc(M.retireReasonPh)}"/></label>
          <div class="am-retire-acts"><button type="submit" class="btn btn-primary">${esc(M.retireConfirm)}</button><button type="button" class="btn" data-act="retire-cancel">${esc(M.cancel)}</button><span class="am-retire-status hint" role="status"></span></div>`;
        rf.querySelector<HTMLInputElement>("input")?.focus();
      }
      return;
    }
    if (t.closest('[data-act="retire-cancel"]')) {
      const rf = board.querySelector<HTMLFormElement>(".am-side .am-retire-form");
      if (rf) { rf.hidden = true; rf.innerHTML = ""; }
      return;
    }
    if (t.closest(".am-canvas-wrap") && !t.closest(".am-node")) { clearPick(); return; }
    const agentCard = t.closest<HTMLElement>(".am-acard"), cardAct = t.closest<HTMLElement>(".am-acard [data-act]");
    if (agentCard && cardAct) {
      const id = agentCard.dataset.id!, act = cardAct.dataset.act;
      if (act === "open") openAgentEditor({ id });
      else if (act === "graph") locate(id);
      else if (act === "export") openRoleExportSheet(id, ag.get(id)?.title || id);
      else if (act === "copy") void copyRolePrompt(id).then(() => {
        const label = cardAct.querySelector("span");
        if (!label) return;
        label.textContent = COPY.ui.home.agentsCopied;
        setTimeout(() => { if (label.isConnected) label.textContent = COPY.ui.home.agentsCopy; }, 1600);
      }).catch((e) => logError("agent-map.copy", e));
      return;
    }
    if (agentCard && !t.closest("button, a")) { select("agent", agentCard.dataset.id!, false); return; }
    const card = t.closest<HTMLElement>("[data-pol]"), polId = card?.dataset.pol || "";
    const det = t.closest<HTMLElement>("[data-detach]");
    if (det && polId) {
      const to = det.dataset.detach!;
      void writeEdge(async () => api.deleteEdge(cfg.owner, polId, to, "about", await api.previewDeleteEdge(cfg.owner, polId, to, "about")));
      return;
    }
    if (t.closest('[data-act="attach"]') && card) {
      const to = (card.querySelector<HTMLSelectElement>(".am-attach-pick")?.value || "").trim();
      if (!to) return;
      void writeEdge(() => api.ingestFragment({ owner: cfg.owner, nodes: [], edges: [{ from: polId, to, type: "about", evidence: M.attachEvidence }] }));
      return;
    }
    const addAct = t.closest<HTMLElement>('[data-act="add-agent"], [data-act="add-proc"], [data-act="add-pol"]');
    if (addAct && !readOnly) { if (addAct.dataset.act === "add-agent") openAgentCreate(); else openAdd(addAct.dataset.act!); return; }
    if (t.closest('[data-act="add-cancel"]')) { board.querySelectorAll<HTMLFormElement>(".am-addform").forEach((f) => { f.hidden = true; f.innerHTML = ""; }); return; }
    if (t.closest('[data-act="pol-save"]') && card) {
      const st = card.querySelector<HTMLElement>(".am-pol-status")!, lines = (name: string) => (card.querySelector<HTMLTextAreaElement>(`textarea[name="${name}"]`)?.value || "")
        .split("\n").map((x) => x.trim()).filter(Boolean);
      const title = (card.querySelector<HTMLTextAreaElement>(".am-pol-title")?.value || "").replace(/\s+/g, " ").trim();
      void (async () => {
        st.textContent = M.saving;
        let fresh: any = null; try { fresh = await api.nodeContext(cfg.owner, polId, 1); } catch { fresh = null; }
        if (!fresh?.executed) { st.textContent = M.saveFail; return; }
        const rule0 = ((fresh.props || {}) as any).rule || {}, rule = { ...rule0, disallowed_tools: lines("tools"), capabilities: { ...(rule0.capabilities || {}), deny: lines("deny") } };
        const node: any = { id: polId, type: "decision", props_patch: { rule } };
        if (title && title !== String(fresh.title || "")) node.title = title;
        let res: any; try { res = await api.editNode(node, Number(fresh.rev)); } catch (e) { res = { executed: false, error: String(e) }; }
        if (/rev|revision|conflict/i.test(String(res?.error || ""))) { st.textContent = M.polStale; return; }
        if (res?.executed === false || (res?.warnings || []).length) { st.textContent = M.saveFail; return; }
        st.textContent = M.polSaved; invalidateAgentMap(); announceRolesChanged();
      })();
      return;
    }
  });
  chooseHook = (kind, id) => select(kind, id, true);
  if (picked?.kind === "policy") focusPolicy(picked.id);
  board.addEventListener("keydown", (e) => {
    const t = (e.target as HTMLElement).closest<HTMLElement>(".am-node");
    if (t && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); choose(t); }
  });
}
