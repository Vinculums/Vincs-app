import { api, cfg } from "./api";
import { COPY } from "./copy";
import { esc } from "./components";

type Item = { kind: "node" | "relation"; id: string; title: string; at: string; checks: string[];
  node_kind?: string; type?: string; from?: string; to?: string };
type Group = { source: { key: string; kind: "run" | "none" }; items: Item[]; open: number };
export type AgentWrites = { executed: boolean; groups?: Group[]; total?: number; truncated?: boolean;
  days?: number; error?: string };

const KEPT_KEY = "vinc.agent-writes.kept";
function kept(): Record<string, string> {
  try { return JSON.parse(localStorage.getItem(KEPT_KEY) || "{}") || {}; } catch { return {}; }
}
function keep(scope: string, key: string, at: string): void {
  try {
    const all = kept();
    all[`${scope}|${key}`] = at;
    localStorage.setItem(KEPT_KEY, JSON.stringify(all));
  } catch {} // catch-allow: localStorage unavailable or quota exceeded
}

const latest = (g: Group) => g.items.reduce((m, i) => (i.at > m ? i.at : m), "");

export async function mountAgentWrites(box: HTMLElement, live: () => boolean): Promise<void> {
  const A = COPY.ui.agentWrites;
  box.innerHTML = `<p class="hint">${esc(A.loading)}</p>`;
  let res: AgentWrites;
  try { res = await api.agentWrites(cfg.owner); } catch { res = { executed: false }; }
  if (!live()) return;
  if (!res.executed) { box.innerHTML = `<p class="hint">${esc(A.failed)}</p>`; return; }
  const scope = cfg.team || cfg.owner;
  const paint = () => {
    const marks = kept();
    const groups = (res.groups || []).filter((g) => {
      const k = marks[`${scope}|${g.source.key}`];
      return !(g.open === 0 && k && k >= latest(g));
    });
    const label = (g: Group) => g.source.kind === "run" ? A.sourceRun(g.source.key) : A.sourceNone;
    const why = (c: string) => c === "evidence_is_an_id" ? A.checks.evidence_is_an_id
      : c === "evidence_missing" ? A.checks.evidence_missing
      : c === "decision_without_start" ? A.checks.decision_without_start
      : c === "props_shredded" ? A.checks.props_shredded : c;
    const go = (i: Item) => i.kind === "relation" ? i.from! : i.id;
    const row = (i: Item) => `<li class="aw-item">
        <button type="button" class="aw-go" data-go="${esc(go(i))}">${esc(i.kind === "relation"
          ? `${A.relation(i.type || "")} → ${i.title}` : i.title)}</button>
        <span class="hint">${esc(i.checks.map(why).join(" · "))}</span></li>`;
    box.innerHTML = `<header class="aw-head"><h2>${esc(A.title(res.days || 14))}</h2>
        <span class="hint">${esc(A.count(res.total || 0))}${res.truncated ? ` · ${esc(A.truncated)}` : ""}</span></header>
      ${groups.length ? groups.map((g, gi) => {
        const need = g.items.filter((i) => i.checks.length);
        const pass = g.items.length - need.length;
        return `<section class="aw-group" data-g="${gi}">
          <div class="aw-group-head"><b>${esc(label(g))}</b>
            <span class="hint">${esc(A.groupCount(g.items.length, need.length))}</span>
            ${need.length ? "" : `<button class="btn" type="button" data-keep="${gi}">${esc(A.keepAll)}</button>`}</div>
          ${need.length ? `<ul class="aw-list">${need.map(row).join("")}</ul>` : ""}
          ${pass && need.length ? `<p class="hint">${esc(A.passing(pass))}</p>` : ""}
        </section>`; }).join("")
      : `<p class="hint">${esc(A.none)}</p>`}`;
    box.querySelectorAll<HTMLElement>("[data-go]").forEach((b) => b.addEventListener("click", () => {
      location.hash = `#view/trace/${encodeURIComponent(b.dataset.go!)}`;
    }));
    box.querySelectorAll<HTMLElement>("[data-keep]").forEach((b) => b.addEventListener("click", () => {
      const g = groups[Number(b.dataset.keep)];
      if (g) { keep(scope, g.source.key, latest(g)); paint(); }
    }));
  };
  paint();
}
