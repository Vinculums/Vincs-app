import { api, cfg, isWriteConflict } from "./api";
import { COPY } from "./copy";
import { esc } from "./components";
import { AGENT_ID_PREFIX, POLICY_ID_PREFIX } from "./agent-ids";
import { idSlugOf } from "./agent-ontology";

export type RuleScope = { kind: "space" } | { kind: "agents"; agents: string[] };
export interface CommonRule { id: string; title: string; statement: string; scope: RuleScope; rule: Record<string, unknown> }
export interface RuleAgent { id: string; title: string }

export function scopeOf(v: unknown): RuleScope | null {
  if (!v || typeof v !== "object") return null;
  const o = v as Record<string, unknown>;
  if (o.kind === "space") return Array.isArray(o.agents) && o.agents.length ? null : { kind: "space" };
  if (o.kind !== "agents" || !Array.isArray(o.agents) || !o.agents.length) return null;
  if (!o.agents.every((a) => typeof a === "string" && a.startsWith(AGENT_ID_PREFIX))) return null;
  return { kind: "agents", agents: [...o.agents as string[]] };
}

export function ruleApplies(scope: RuleScope | null, agentId: string): boolean {
  return !!scope && (scope.kind === "space" || scope.agents.includes(agentId));
}

export const commonRulesFor = (agentId: string, rules: CommonRule[]): CommonRule[] =>
  rules.filter((r) => ruleApplies(r.scope, agentId));

export function commonRuleCountHtml(n: number): string {
  return `<span class="cr-count" data-common-rules="${n}">${esc(COPY.ui.commonRules.count(n))}</span>`;
}

export const scopeWire = (scope: RuleScope): Record<string, unknown> =>
  scope.kind === "space" ? { kind: "space", agents: [] } : { kind: "agents", agents: scope.agents };

export function rulesOf(listing: unknown): CommonRule[] {
  const rows = (listing as { policies?: unknown[] } | null)?.policies;
  if (!Array.isArray(rows)) return [];
  return rows.flatMap((r: any) => {
    const scope = scopeOf(r?.scope), id = String(r?.id || "");
    if (!scope || !id.startsWith(POLICY_ID_PREFIX)) return [];
    return [{ id, title: String(r.title || ""), statement: String(r.statement || ""), scope,
      rule: r.rule && typeof r.rule === "object" ? r.rule : {} }];
  });
}

export async function loadCommonRules(): Promise<CommonRule[]> {
  const got = await api.policies(cfg.owner);
  if (got?.executed === false) throw new Error(String(got?.error || "policies"));
  return rulesOf(got);
}

const linesOf = (t: string): string[] => t.split("\n").map((x) => x.trim()).filter(Boolean);
const refused = (r: any): boolean => r?.executed === false || (r?.warnings || []).some((w: unknown) => /refused/i.test(String(w)));

export interface CommonRulesCtx { agents: RuleAgent[]; readOnly: boolean; rules?: CommonRule[]; onChanged?: () => void }

export function scopeLabel(scope: RuleScope, agents: RuleAgent[]): string {
  const C = COPY.ui.commonRules;
  if (scope.kind === "space") return C.scopeAll;
  const name = new Map(agents.map((a) => [a.id, a.title]));
  return C.scopeSome(scope.agents.map((id) => name.get(id) || id).join(", "));
}

function formHtml(key: string, rule: CommonRule | null, agents: RuleAgent[]): string {
  const C = COPY.ui.commonRules, scope = rule?.scope || { kind: "space" as const };
  const chosen = new Set(scope.kind === "agents" ? scope.agents : []);
  const forbid = Array.isArray(rule?.rule.forbid) ? (rule!.rule.forbid as unknown[]).map(String) : [];
  const radio = (v: "space" | "agents", label: string) =>
    `<label class="cr-radio"><input type="radio" name="cr-scope-${esc(key)}" value="${v}"${scope.kind === v ? " checked" : ""}><span>${esc(label)}</span></label>`;
  return `<div class="pe-field"><label for="cr-t-${esc(key)}">${esc(C.fTitle)}</label><input id="cr-t-${esc(key)}" name="title" value="${esc(rule?.title || "")}"></div>
    <div class="pe-field"><label for="cr-s-${esc(key)}">${esc(C.fStatement)}</label><textarea id="cr-s-${esc(key)}" name="statement" rows="2">${esc(rule?.statement || "")}</textarea></div>
    <div class="pe-field"><label for="cr-f-${esc(key)}">${esc(C.fForbid)}</label><textarea id="cr-f-${esc(key)}" name="forbid" rows="${Math.max(2, forbid.length + 1)}">${esc(forbid.join("\n"))}</textarea></div>
    <fieldset class="pe-field cr-scope"><legend>${esc(C.fScope)}</legend>${radio("space", C.scopeSpace)}${radio("agents", C.scopeAgents)}
      <div class="cr-agents"${scope.kind === "agents" ? "" : " hidden"}>${agents.map((a) =>
        `<label class="cr-agent"><input type="checkbox" value="${esc(a.id)}"${chosen.has(a.id) ? " checked" : ""}><span>${esc(a.title)}</span></label>`).join("")}</div></fieldset>`;
}

function readForm(form: HTMLElement): { title: string; statement: string; forbid: string[]; scope: RuleScope | null } {
  const v = (n: string) => form.querySelector<HTMLInputElement | HTMLTextAreaElement>(`[name="${n}"]`)?.value || "";
  const kind = form.querySelector<HTMLInputElement>('.cr-scope input[type="radio"]:checked')?.value;
  const agents = [...form.querySelectorAll<HTMLInputElement>('.cr-agents input[type="checkbox"]:checked')].map((x) => x.value);
  const scope: RuleScope | null = kind === "agents" ? (agents.length ? { kind: "agents", agents } : null) : { kind: "space" };
  return { title: v("title").replace(/\s+/g, " ").trim(), statement: v("statement").trim(), forbid: linesOf(v("forbid")), scope };
}

export function commonRulesHtml(rules: CommonRule[], ctx: CommonRulesCtx): string {
  const C = COPY.ui.commonRules;
  const card = (r: CommonRule) => ctx.readOnly
    ? `<li class="cr-rule" data-rule="${esc(r.id)}"><h3>${esc(r.title)}</h3>${r.statement ? `<p>${esc(r.statement)}</p>` : ""}<p class="cr-scope-line">${esc(scopeLabel(r.scope, ctx.agents))}</p></li>`
    : `<li class="cr-rule" data-rule="${esc(r.id)}"><form class="cr-form" onsubmit="return false">${formHtml(r.id, r, ctx.agents)}
      <div class="am-pol-acts"><span class="cr-status pe-status" role="status"></span><button type="button" class="btn" data-cr="remove">${esc(C.remove)}</button>
      <button type="button" class="btn btn-primary" data-cr="save">${esc(C.save)}</button></div></form><p class="cr-scope-line hint">${esc(scopeLabel(r.scope, ctx.agents))}</p></li>`;
  return `<section class="common-rules">
    <div class="am-pol-head"><h2>${esc(C.title)}</h2><span class="am-dec-count">${rules.length}</span></div>
    <p class="hint">${esc(C.lead)}</p>
    ${ctx.readOnly ? "" : `<div class="cr-adds"><button type="button" class="btn" data-cr="add"><span aria-hidden="true">+</span><span>${esc(C.add)}</span></button>
      <form class="cr-form cr-new" onsubmit="return false" hidden></form></div>`}
    <p class="cr-top-status" role="status"></p>
    ${rules.length ? `<ul class="cr-list">${rules.map(card).join("")}</ul>` : `<p class="hint cr-empty">${esc(C.empty)}</p>`}
  </section>`;
}

export async function mountCommonRules(host: HTMLElement, ctx: CommonRulesCtx): Promise<void> {
  const C = COPY.ui.commonRules;
  let rules = ctx.rules;
  if (!rules) {
    try { rules = await loadCommonRules(); } catch { host.innerHTML = `<p class="error-banner">${esc(C.loadFail)}</p>`; return; }
  }
  const draw = (list: CommonRule[], note = "") => {
    host.innerHTML = commonRulesHtml(list, ctx);
    const top = host.querySelector(".cr-top-status"); if (top) top.textContent = note;
  };
  const reload = async (note: string) => {
    let fresh: CommonRule[]; try { fresh = await loadCommonRules(); } catch { fresh = rules || []; }
    rules = fresh; draw(fresh, note); ctx.onChanged?.();
  };
  draw(rules);
  if (ctx.readOnly) return;
  host.addEventListener("change", (e) => {
    const t = e.target as HTMLInputElement;
    if (t.type !== "radio" || !t.closest(".cr-scope")) return;
    const box = t.closest(".cr-scope")!.querySelector<HTMLElement>(".cr-agents");
    if (box) box.hidden = t.value !== "agents";
  });
  host.addEventListener("click", (e) => {
    const t = (e.target as HTMLElement).closest<HTMLElement>("[data-cr]");
    if (!t) return;
    const act = t.dataset.cr, form = t.closest<HTMLFormElement>(".cr-form");
    const status = (s: string) => { const el = form?.querySelector(".cr-status") || host.querySelector(".cr-top-status"); if (el) el.textContent = s; };
    if (act === "add") {
      const f = host.querySelector<HTMLFormElement>(".cr-new"); if (!f) return;
      f.hidden = false;
      f.innerHTML = formHtml("new", null, ctx.agents) + `<div class="am-pol-acts"><span class="cr-status pe-status" role="status"></span>
        <button type="button" class="btn" data-cr="cancel">${esc(C.cancel)}</button><button type="button" class="btn btn-primary" data-cr="create">${esc(C.create)}</button></div>`;
      f.querySelector<HTMLInputElement>('[name="title"]')?.focus();
      return;
    }
    if (act === "cancel" && form) { form.hidden = true; form.innerHTML = ""; return; }
    if (!form) return;
    const id = form.closest<HTMLElement>("[data-rule]")?.dataset.rule || "";
    if (act === "remove" && id) {
      if (!window.confirm(C.removeConfirm)) return;
      void (async () => {
        status(C.saving);
        try {
          const res = await api.deleteNode(cfg.owner, id, await api.previewDeleteNode(cfg.owner, id));
          if (res?.executed === false) { status(C.saveFail); return; }
        } catch { status(C.saveFail); return; }
        await reload(C.removed);
      })();
      return;
    }
    if (act !== "create" && act !== "save") return;
    const got = readForm(form);
    if (!got.title) { status(C.needTitle); return; }
    const scope = got.scope;
    if (!scope) { status(C.pickAgents); return; }
    void (async () => {
      status(C.saving);
      let res: any;
      try {
        if (act === "create") {
          const taken = new Set((rules || []).map((r) => r.id));
          const base = idSlugOf(got.title) || Date.now().toString(36);
          let nid = POLICY_ID_PREFIX + base, k = 2;
          while (taken.has(nid)) nid = `${POLICY_ID_PREFIX}${base}-${k++}`;
          res = await api.ingestFragment({ owner: cfg.owner, create_only: true, edges: [], nodes: [{ id: nid, type: "decision", title: got.title,
            domain: "vinc/agent/policies", props: { statement: got.statement, rule: { forbid: got.forbid }, scope: scopeWire(scope) } }] });
        } else {
          const fresh: any = await api.nodeContext(cfg.owner, id, 1);
          if (!fresh?.executed) { status(C.saveFail); return; }
          const rule0 = ((fresh.props || {}) as any).rule || {};
          const node: Record<string, unknown> = { id, type: "decision", props_patch: { statement: got.statement, rule: { ...rule0, forbid: got.forbid }, scope: scopeWire(scope) } };
          if (got.title !== String(fresh.title || "")) node.title = got.title;
          res = await api.editNode(node as { id: string; type: string }, Number(fresh.rev));
        }
      } catch (err) { res = { executed: false, error: String(err) }; }
      if (isWriteConflict(res) || /rev|revision|conflict|exists/i.test(String(res?.error || ""))) { status(C.stale); return; }
      if (refused(res)) { status(C.saveFail); return; }
      await reload(C.saved);
    })();
  });
}
