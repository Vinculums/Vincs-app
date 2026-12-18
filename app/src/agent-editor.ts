import { rolesSaved } from "./role-sync";
import { RETIRED_TOOLS, retiredToolsHtml, retiredToolsRemoved, wireRetiredTools } from "./retired-tools";
import { api, cfg, isCommunitySpace, isWriteConflict, logError, messageOf, spaceName, WEB } from "./api";
import { COPY } from "./copy";
import { esc } from "./components";
import { pageTop } from "./page-top";
import { AGENTS_BOARD } from "./lnb";
import { absoluteViewUrl } from "./view-url";
import { loaderRows } from "./vinc-loaders.js";
import { listHosts, type HostRow } from "./role-sync";
import { EFFORTS, RUNGS, saveLayer, spaceLayer, type Adapter, type Field } from "./hosts";
import { actLines, fieldChanged, foldActPolicy, foldPersonOnly, isPersonAction, linesOf, listLines } from "./role-fields";
import { canon, declaredRepos, mountGateEditor, type GateEditor, type GateKind } from "./gate-editor";
import { writesHtml } from "./procedure-panel";
import { mountProcedureOrder } from "./procedure-order";
import { commonRulesFor, loadCommonRules } from "./common-rules";
import { buildAgentRoster, type AgentRole } from "./agent-roster";
import { evalCardsHtml, sharedEvalCardsHtml } from "./role-eval";


type Props = Record<string, unknown>;
export type Override = { model?: string; effort?: string; model_calls?: number };
export type Cell = { value: string; state: string };
export type HostLine = { id: string; label: string; model: Cell; effort: Cell; limit: Cell; states: string[]; differs: boolean; override: Override };
export type CatalogEntry = { id: string; label?: string; action: string | null; capabilities: string[]; tools?: string[] };
export type Check = { problems: string[]; notices: string[] };

export function agentEditorHash(id: string): string {
  return `${AGENTS_BOARD}/${encodeURIComponent(id)}`;
}

export function openAgentEditor(opts: { id?: string } = {}): void {
  if (opts.id) location.hash = agentEditorHash(opts.id);
  else void import("./agent-create").then((m) => m.openAgentCreate());
}

export function copyRolePrompt(id: string): Promise<void> {
  const url = absoluteViewUrl({ kind: "node", id }, { depth: 1, viewpoint: "compass" }, spaceName());
  return navigator.clipboard.writeText(`${COPY.ui.viewx.askRoleBody} ${url}`);
}

export function announceRolesChanged(): void {
  rolesSaved();
  void import("./lnb").then((m) => m.refreshLnb({ quiet: true }));
}

const str = (v: unknown): string => (typeof v === "string" ? v : "");
const isRec = (v: unknown): v is Record<string, unknown> => !!v && typeof v === "object" && !Array.isArray(v);
const mapOf = (f: Field | undefined): Record<string, unknown> => (f && isRec(f.map) ? f.map : {});
const stateOf = (f: Field | undefined): string => {
  if (!f) return "none";
  if (f.state === "unverified") return "unverified";
  if (f.state === "enforced" && f.resolves_as && f.resolves_as !== "enforced") return f.resolves_as;
  return f.state || "none";
};

export function enabledAdapters(adapters: Adapter[], desk: HostRow[] | null): Adapter[] {
  if (!desk) return adapters;
  const on = new Map(desk.map((d) => [d.id, d.enabled]));
  return adapters.filter((a) => on.has(a.id) ? on.get(a.id) : (a as any).delivery?.kind === "read");
}

export function hostLine(a: Adapter, agentId: string, props: Props): HostLine {
  const o: Override = (a.agents || {})[agentId] || {};
  const f = a.fields || {};
  const rung = str(props.rung), level = o.effort || str(props.effort);
  const budget = isRec(props.budget) ? props.budget : {};
  const calls = typeof o.model_calls === "number" ? o.model_calls : typeof budget.model_calls === "number" ? budget.model_calls : null;
  const ms = stateOf(f.model), es = stateOf(f.effort), ls = stateOf(f.limits);
  const model = ms === "none" ? "" : o.model || str(mapOf(f.model)[rung]);
  const effort = es === "none" || !level ? "" : str(mapOf(f.effort)[level]) || level;
  const key = str(mapOf(f.limits).model_calls);
  const limit = calls == null || ls === "none" ? "" : ls === "enforced" && key ? `${key} ${calls}` : String(calls);
  return { id: a.id, label: a.label, model: { value: model, state: ms }, effort: { value: effort, state: es },
    limit: { value: limit, state: ls }, states: [...new Set([ms, es, ls])], differs: Object.keys(o).length > 0, override: o };
}

export function allowAdds(base: Props, nextPolicy: Record<string, string> | undefined, catalog: CatalogEntry[]): string[] {
  const caps = isRec(base.capabilities) ? base.capabilities : {};
  const allow = Array.isArray(caps.allow) ? caps.allow.map(String) : [];
  if (!allow.length || !nextPolicy) return [];
  const was = isRec(base.act_policy) ? base.act_policy : {};
  const out: string[] = [];
  for (const [action, mode] of Object.entries(nextPolicy)) {
    if (mode !== "act" && mode !== "act_and_report") continue;
    if (was[action] === mode) continue;
    for (const e of catalog) if (e.action === action) for (const c of e.capabilities || [])
      if (!allow.includes(c) && !out.includes(c)) out.push(c);
  }
  return out;
}

export function precheck(draft: Props, lines: HostLine[], adapters: Adapter[], added: string[]): string[] {
  const E = COPY.ui.agentEditor;
  const out: string[] = [];
  const never = listLines(draft.never).length;
  for (const a of adapters) {
    const deny = stateOf(a.fields?.tools_deny);
    if (never && deny !== "enforced") out.push(E.noticeNever(a.label, never));
  }
  for (const l of lines) {
    if (l.effort.value && l.effort.state !== "enforced") out.push(E.noticeEffort(l.label, E.states[l.effort.state as keyof typeof E.states] || l.effort.state));
  }
  if (added.length) out.push(E.noticeAllow(added.join(", ")));
  return out;
}

export function setCommonRulesCount(host: HTMLElement, n: number | null): void {
  const slot = host.querySelector<HTMLElement>("[data-common-rules]");
  if (!slot) return;
  slot.hidden = n == null;
  slot.setAttribute("data-common-rules", n == null ? "" : String(n));
  slot.textContent = n == null ? "" : COPY.ui.agentEditor.commonRules(n);
}

export interface AgentCtx {
  id: string; title: string; props: Props; rev: number; readOnly: boolean;
  spaceVocabulary?: unknown; gateKinds?: GateKind[];
  onSaved?: (fresh: { props: Props; title: string; rev: number }) => void;
}

type Loaded = { adapters: Adapter[]; desk: HostRow[] | null; catalog: CatalogEntry[] };

async function loadHosts(): Promise<Loaded> {
  const [h, desk, r] = await Promise.all([
    api.roleHosts(cfg.owner).catch(() => null),
    WEB ? Promise.resolve(null) : listHosts().catch(() => null),
    api.roleRules(cfg.owner).catch(() => null),
  ]);
  const adapters: Adapter[] = h?.executed ? (h.hosts || []).filter(Boolean) : [];
  return { adapters, desk, catalog: Array.isArray(r?.catalog) ? r.catalog : [] };
}

const badge = (state: string) => {
  const E = COPY.ui.agentEditor;
  const tone = state === "enforced" ? "ok" : state === "unverified" ? "warn" : "plain";
  return `<span class="host-badge host-badge-${tone}" data-state="${esc(state)}">${esc(E.states[state as keyof typeof E.states] || state)}</span>`;
};

function tableHtml(lines: HostLine[], readOnly: boolean, web: boolean): string {
  const E = COPY.ui.agentEditor;
  if (!lines.length) return `<p class="hint">${esc(E.noHosts)}</p>`;
  const cell = (c: Cell) => `<td><code>${esc(c.value || E.hostDecides)}</code> ${badge(c.state)}</td>`;
  return `<div class="host-table-wrap"><table class="host-table ae-hosts">
    <thead><tr><th>${esc(E.colHost)}</th><th>${esc(E.colModel)}</th><th>${esc(E.colEffort)}</th><th>${esc(E.colLimit)}</th><th>${esc(E.colState)}</th><th></th></tr></thead>
    <tbody>${lines.map((l) => `<tr data-host-line="${esc(l.id)}">
      <th scope="row">${esc(l.label)}</th>${cell(l.model)}${cell(l.effort)}${cell(l.limit)}
      <td>${l.states.map(badge).join(" ")}${l.differs ? ` <span class="ae-differs">${esc(E.differs)}</span>` : ""}</td>
      <td>${readOnly ? "" : `<button type="button" class="btn btn-quiet" data-override="${esc(l.id)}">${esc(E.onlyThis)}</button>`}</td></tr>`).join("")}</tbody></table></div>
    ${web ? `<p class="hint">${esc(E.webHosts)}</p>` : ""}
    <div class="ae-override" hidden></div>`;
}

function overrideHtml(l: HostLine): string {
  const E = COPY.ui.agentEditor, o = l.override;
  return `<form class="ae-override-form" data-override-form="${esc(l.id)}">
    <p class="hint">${esc(E.overrideIntro(l.label))}</p>
    <label>${esc(E.colModel)}<input data-o="model" value="${esc(o.model || "")}" placeholder="${esc(l.model.value)}"></label>
    <label>${esc(E.colEffort)}<select data-o="effort"><option value="">${esc(E.sameAsAgent)}</option>${
      EFFORTS.map((e) => `<option value="${e}"${o.effort === e ? " selected" : ""}>${e}</option>`).join("")}</select></label>
    <label>${esc(E.colLimit)}<input data-o="calls" type="number" min="1" value="${o.model_calls ?? ""}"></label>
    <button type="submit" class="btn">${esc(E.overrideSave)}</button>
    <button type="button" class="btn btn-quiet" data-override-clear>${esc(E.overrideClear)}</button>
    <span class="ae-override-note" role="status"></span></form>`;
}

export function readOverride(form: HTMLElement): Override {
  const v = (s: string) => (form.querySelector<HTMLInputElement>(`[data-o="${s}"]`)?.value || "").trim();
  const out: Override = {};
  if (v("model")) out.model = v("model");
  if (v("effort")) out.effort = v("effort");
  const n = Number(v("calls"));
  if (v("calls") && Number.isInteger(n) && n > 0) out.model_calls = n;
  return out;
}

export function overrideLayer(a: Adapter, agentId: string, o: Override) {
  const layer = spaceLayer(a);
  const agents = { ...(layer.agents || {}) };
  if (Object.keys(o).length) agents[agentId] = o;
  else delete agents[agentId];
  if (Object.keys(agents).length) layer.agents = agents;
  else delete layer.agents;
  return layer;
}

export function mountAgentEditor(host: HTMLElement, ctx: AgentCtx): void {
  const E = COPY.ui.agentEditor, M = COPY.ui.procedure;
  const ro = ctx.readOnly ? " readonly" : "";
  const dis = ctx.readOnly ? " disabled" : "";
  let props: Props = ctx.props, rev = ctx.rev, title = ctx.title;
  let loaded: Loaded = { adapters: [], desk: null, catalog: [] };
  let pending = true;
  let commonCount: number | null = null;
  const budget = () => (isRec(props.budget) ? props.budget : {});
  const area = (key: string, text: string, label: string, rows = 3) => `<div class="pe-field"><label for="ae-${key}">${esc(label)}</label>
    <textarea id="ae-${key}" rows="${Math.min(12, Math.max(rows, text.split("\n").length + 1))}"${ro}>${esc(text)}</textarea></div>`;
  const opts = (keys: readonly string[], now: string, labels: Record<string, string>) =>
    [`<option value="">${esc(E.unset)}</option>`, ...keys.map((k) => `<option value="${k}"${k === now ? " selected" : ""}>${esc(labels[k] || k)}</option>`)].join("");
  const paint = () => {
    host.innerHTML = `<div class="pe-form ae-form">
      <section class="pe-group ae-basic"><h3 class="pe-group-h">${esc(E.secBasic)}</h3>
        <div class="pe-field"><label for="ae-title">${esc(M.fields.title)}</label><input id="ae-title" value="${esc(title)}"${ro}></div>
        <div class="pe-field"><label for="ae-mission">${esc(M.fields.mission)}</label><textarea id="ae-mission" rows="3"${ro}>${esc(str(props.mission))}</textarea></div></section>
      <section class="pe-group ae-run"><h3 class="pe-group-h">${esc(E.secRun)}</h3>
        <div class="ae-run-line">
          <label>${esc(E.rung)}<select id="ae-rung"${dis}>${opts(RUNGS, str(props.rung), E.rungs)}</select></label>
          <label>${esc(E.effort)}<select id="ae-effort"${dis}>${opts(EFFORTS, str(props.effort), {})}</select></label>
          <label>${esc(E.limit)}<input id="ae-calls" type="number" min="1" value="${typeof budget().model_calls === "number" ? budget().model_calls : ""}"${ro}></label>
        </div>
        <p class="hint">${esc(E.runHint)}</p>
        <div class="ae-table" aria-live="polite">${loaderRows(COPY.ui.common.loading, { count: 2 })}</div></section>
      <section class="pe-group ae-rules"><h3 class="pe-group-h">${esc(E.secRules)} <span class="ae-common" data-common-rules hidden></span></h3>
        ${area("never", listLines(props.never).join("\n"), M.fields.neverAgent, 4)}
        ${area("person_only", listLines(props.person_only).join("\n"), M.fields.person_only)}
        ${area("act", actLines(props.act_policy).join("\n"), E.actLines)}
        ${retiredToolsHtml("ae-disallowed_tools", props.disallowed_tools, M.fields.disallowed_tools, ctx.readOnly)}
        <div class="pe-field"><span class="pe-label">${esc(M.fields.never_checks)}</span><div class="ge" id="ae-never_checks"></div></div></section>
      <section class="pe-group ae-proc"><h3 class="pe-group-h">${esc(E.secProcedure)}</h3>
        <div class="ae-proc-order"></div>
        ${area("reads", listLines(props.reads).join("\n"), M.fields.reads, 3)}
        <div class="pe-field"><span class="pe-label">${esc(M.fields.gates)}</span><div class="ge" id="ae-gates"></div></div>
        ${writesHtml(listLines(props.writes_graph), esc(M.fields.writes_graph), ctx.readOnly)}</section>
    </div>
    ${ctx.readOnly ? "" : `<div class="pe-save-row"><div class="ae-check" role="status" aria-live="polite"></div>
      <button class="btn btn-primary" type="button" id="ae-save">${esc(M.save)}</button></div>`}`;
    editors.clear();
    for (const [key, kind] of [["never_checks", "checks"], ["gates", "gates"]] as const) {
      const el = host.querySelector<HTMLElement>(`#ae-${key}`);
      if (el) editors.set(key, mountGateEditor(el, { kind, value: props[key], readOnly: ctx.readOnly, onChange: () => {},
        repos: declaredRepos(props), vocabulary: [ctx.spaceVocabulary, props.vocabulary], kinds: ctx.gateKinds }));
    }
    const order = host.querySelector<HTMLElement>(".ae-proc-order");
    if (order) mountProcedureOrder(order, { agentId: ctx.id, readOnly: ctx.readOnly,
      onAgentChanged: (fresh) => { rev = fresh.rev; props = { ...props, procedures: fresh.props.procedures }; } });
    wireRetiredTools(host, "ae-disallowed_tools");
    host.querySelector("#ae-save")?.addEventListener("click", () => { void save(); });
    const onRun = (e: Event) => { if (!(e.target as HTMLElement).closest?.(".ae-override")) paintTable(); };
    host.querySelector(".ae-run")!.addEventListener("change", onRun);
    host.querySelector(".ae-run")!.addEventListener("input", onRun);
    paintTable();
    setCommonRulesCount(host, commonCount);
  };
  const editors = new Map<string, GateEditor>();
  const val = (k: string) => host.querySelector<HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement>(`#ae-${k}`)?.value ?? "";
  const shown = () => enabledAdapters(loaded.adapters, loaded.desk);
  const runProps = (): Props => {
    const n = Number(val("calls"));
    return { ...props, rung: val("rung") || undefined, effort: val("effort") || undefined,
      budget: { ...budget(), model_calls: val("calls") && Number.isInteger(n) && n > 0 ? n : undefined } };
  };
  function paintTable() {
    const box = host.querySelector<HTMLElement>(".ae-table");
    if (!box || pending) return;
    const p = runProps();
    box.innerHTML = tableHtml(shown().map((a) => hostLine(a, ctx.id, p)), ctx.readOnly, !loaded.desk);
  }
  host.addEventListener("click", (e) => {
    const t = e.target as HTMLElement;
    const b = t.closest<HTMLElement>("[data-override]");
    if (b) {
      const a = shown().find((x) => x.id === b.dataset.override);
      const slot = host.querySelector<HTMLElement>(".ae-override");
      if (!a || !slot) return;
      slot.hidden = false;
      slot.innerHTML = overrideHtml(hostLine(a, ctx.id, runProps()));
      return;
    }
    if (t.closest("[data-override-clear]")) {
      const form = t.closest<HTMLFormElement>("[data-override-form]");
      if (form) void saveOverride(form, true);
    }
  });
  host.addEventListener("submit", (e) => {
    const form = (e.target as HTMLElement).closest<HTMLFormElement>("[data-override-form]");
    if (!form) return;
    e.preventDefault();
    void saveOverride(form, false);
  });
  async function saveOverride(form: HTMLFormElement, clear: boolean) {
    const a = loaded.adapters.find((x) => x.id === form.dataset.overrideForm);
    const note = form.querySelector<HTMLElement>(".ae-override-note");
    if (!a) return;
    if (note) note.textContent = E.overrideSaving;
    const why = await saveLayer(a, overrideLayer(a, ctx.id, clear ? {} : readOverride(form)));
    if (why) { if (note) note.innerHTML = `<span class="error-banner">${esc(why)}</span>`; return; }
    loaded = await loadHosts();
    paintTable();
    const n = host.querySelector<HTMLElement>(".ae-table");
    if (n) n.insertAdjacentHTML("beforeend", `<p class="hint ae-override-done" role="status">${esc(E.overrideSaved(a.label))}</p>`);
  }
  const checkBox = (html: string) => { const x = host.querySelector<HTMLElement>(".ae-check"); if (x) x.innerHTML = html; };
  const listHtml = (head: string, items: string[], cls: string) => items.length
    ? `<p class="ae-check-h ${cls}">${esc(head)}</p><ul class="ae-check-list ${cls}">${items.map((i) => `<li>${esc(i)}</li>`).join("")}</ul>` : "";
  async function save() {
    const problems: string[] = [];
    const nextTitle = val("title").trim(), mission = val("mission").trim().replace(/\s+/g, " ");
    if (!nextTitle) problems.push(E.needTitle);
    if (!mission) problems.push(E.needMission);
    const n = Number(val("calls"));
    if (val("calls") && !(Number.isInteger(n) && n > 0)) problems.push(E.badLimit);
    const patch: Props = {};
    const pf = foldPersonOnly(linesOf(val("person_only")), props.person_only);
    if (!pf.ok) problems.push(M.badPersonOnly(pf.bad.join(", ")));
    else if (fieldChanged(val("person_only"), props.person_only)) patch.person_only = pf.value;
    const persons = (pf.ok && Array.isArray(pf.value) ? pf.value : []).filter(isPersonAction).map((p: any) => p.action);
    let policy: Record<string, string> | undefined;
    if (fieldChanged(val("act"), actLines(props.act_policy))) {
      const act = foldActPolicy(linesOf(val("act")), persons);
      if (!act.ok) problems.push(E.badAct(act.bad.join(", ")));
      else { policy = act.value; patch.act_policy = act.value ?? null; }
    }
    for (const e of editors.values()) problems.push(...e.get().errors.map(String));
    for (const k of ["never", "reads"]) if (fieldChanged(val(k), props[k])) patch[k] = linesOf(val(k));
    if (retiredToolsRemoved(host, "ae-disallowed_tools")) patch[RETIRED_TOOLS] = null;
    for (const [k, ed] of editors) { const v = ed.get().value; if (canon(v) !== canon(props[k])) patch[k] = v; }
    const fs = host.querySelector<HTMLElement>("#ae-writes_graph");
    if (fs) {
      const kinds = [...fs.querySelectorAll<HTMLInputElement>("input:checked")].map((x) => x.value).concat(linesOf(fs.dataset.extra || ""));
      if (JSON.stringify([...kinds].sort()) !== JSON.stringify(listLines(props.writes_graph).slice().sort())) patch.writes_graph = kinds;
    }
    if (mission && mission !== str(props.mission)) patch.mission = mission;
    for (const k of ["rung", "effort"]) if (val(k) !== str(props[k])) patch[k] = val(k) || null;
    const calls = val("calls") ? n : undefined;
    if (calls !== budget().model_calls && !problems.includes(E.badLimit)) {
      const b: Props = { ...budget() };
      if (calls === undefined) delete b.model_calls; else b.model_calls = calls;
      patch.budget = Object.keys(b).length ? b : null;
    }
    const added = allowAdds(props, policy, loaded.catalog);
    if (added.length) {
      const caps = props.capabilities as Record<string, unknown>;
      patch.capabilities = { ...caps, allow: [...(caps.allow as string[]), ...added] };
    }
    const draft = { ...props, ...patch };
    const notices = precheck(draft, shown().map((a) => hostLine(a, ctx.id, draft)), shown(), added);
    if (problems.length) { checkBox(listHtml(E.problems(problems.length), problems, "ae-problems") + listHtml(E.notices(notices.length), notices, "ae-notices")); return; }
    const titleChanged = nextTitle !== title;
    if (!Object.keys(patch).length && !titleChanged) { checkBox(listHtml(E.notices(notices.length), notices, "ae-notices") + `<p>${esc(M.noChange)}</p>`); return; }
    checkBox(listHtml(E.notices(notices.length), notices, "ae-notices") + `<p>${esc(E.saving)}</p>`);
    let res: any;
    try {
      res = await api.editNode({ id: ctx.id, type: "concept", ...(titleChanged ? { title: nextTitle } : {}),
        ...(patch.mission ? { one_liner: mission } : {}), ...(Object.keys(patch).length ? { props_patch: patch } : {}) }, rev);
    } catch (e) { res = { executed: false, error: messageOf(e, "") }; }
    if (isWriteConflict(res) || /rev|revision|conflict/i.test(String(res?.error || ""))) { checkBox(`<p class="error-banner">${esc(E.stale)}</p>`); return; }
    if (res?.executed === false) { checkBox(`<p class="error-banner">${esc(M.saveFail)}</p>${res?.error ? `<p class="hint">${esc(String(res.error))}</p>` : ""}`); return; }
    rolesSaved();
    const warned: string[] = (res?.warnings || []).map(String);
    let fresh: any = null;
    try { fresh = await api.nodeContext(cfg.owner, ctx.id, 1); } catch { fresh = null; }
    if (fresh?.executed) {
      props = (fresh.props || {}) as Props;
      rev = Number(fresh.rev);
      title = String(fresh.title || nextTitle || title);
      ctx.onSaved?.({ props, title, rev });
      paint();
    }
    checkBox(`<p>${esc(warned.length ? E.savedWithNotices : M.saved)}</p>` + listHtml(E.notices(notices.length + warned.length), [...notices, ...warned], "ae-notices"));
  }
  paint();
  void loadHosts().then((l) => {
    loaded = l;
    pending = false;
    paintTable();
  });
  void loadCommonRules().then((rules) => {
    if (!host.isConnected) return;
    commonCount = commonRulesFor(ctx.id, rules).length;
    setCommonRulesCount(host, commonCount);
  }).catch((e) => logError("agent-editor.common-rules", e));
}

export async function renderAgentPage(el: HTMLElement, live: () => boolean, id: string): Promise<void> {
  const E = COPY.ui.agentEditor;
  const crumbs = `<nav class="home-crumbs"><a class="home-back" href="${AGENTS_BOARD}">‹ ${esc(COPY.ui.home.agentsTitle)}</a></nav>`;
  el.innerHTML = `<div class="home agents role-page">${loaderRows(COPY.ui.common.loading, { count: 6 })}</div>`;
  pageTop(el, crumbs);
  let r: any = null;
  try { r = await api.nodeContext(cfg.owner, id, 1); } catch { r = null; }
  if (!live()) return;
  if (!r?.executed) {
    el.innerHTML = `<div class="home agents role-page"><p class="error-banner">${esc(E.loadFail)}</p>
      <div class="home-acts"><a class="btn btn-quiet" href="${AGENTS_BOARD}">${esc(E.backToBoard)}</a></div></div>`;
    pageTop(el, crumbs);
    return;
  }
  const R = COPY.author.role;
  const shared = sharedEvalCardsHtml((r.props || {}) as Props);
  el.innerHTML = `<div class="home agents role-page"><header class="home-head"><h1>${esc(String(r.title || id))}</h1></header>
    <div class="ae-host"></div>
    <section class="pe-group ae-aside"><h3 class="pe-group-h">${esc(R.relsTitle)}</h3><div class="ae-rels">${loaderRows(COPY.ui.common.loading, { count: 1 })}</div>
      <h3 class="pe-group-h">${esc(R.evalTitle)}</h3>${shared ? `<div class="role-eval">${shared}</div>` : ""}
      <div class="role-eval" id="ae-eval">${loaderRows(COPY.ui.common.loading, { count: 2 })}</div></section>
    <section class="pe-group ae-test"></section></div>`;
  pageTop(el, crumbs);
  const slot = (s: string) => el.querySelector<HTMLElement>(s);
  void api.roleRoster(cfg.owner).then(buildAgentRoster).catch(() => [] as AgentRole[]).then((roster) => {
    const box = slot(".ae-rels");
    if (!live() || !box) return;
    const self = roster.find((x) => x.id === id);
    const L = COPY.ui.lnb;
    const rel = (label: string, names: string[]) => names.length
      ? `<p class="agent-rel"><span class="agent-rel-k">${esc(label)}</span> ${esc(names.join(" · "))}</p>` : "";
    box.innerHTML = self && (self.rel.from.length || self.rel.then.length || self.rel.beside.length)
      ? `<div class="agent-rels">${rel(L.agentFrom, self.rel.from)}${rel(L.agentThen, self.rel.then)}${rel(L.agentBeside, self.rel.beside)}</div>`
      : `<p class="hint">${esc(R.noRels)}</p>`;
  });
  void api.evalCards(cfg.owner, id).then((x: any) => {
    if (!x?.executed || !Array.isArray(x.cards)) throw new Error(x?.error || "eval cards unavailable");
    const box = slot("#ae-eval");
    if (live() && box) box.innerHTML = evalCardsHtml(x.cards, id);
  }).catch(() => {
    const box = slot("#ae-eval");
    if (live() && box) box.innerHTML = `<p class="eval-note">${esc(R.evalFail)}</p>`;
  });
  void import("./agent-test").then((m) => {
    const box = slot(".ae-test");
    if (live() && box) m.mountAgentTest(box, id, (r.props || {}) as Props, live);
  });
  mountAgentEditor(el.querySelector<HTMLElement>(".ae-host")!, { id, title: String(r.title || ""), props: (r.props || {}) as Props,
    rev: Number(r.rev ?? 0), readOnly: isCommunitySpace(cfg.team),
    onSaved: (fresh) => { const h = el.querySelector("h1"); if (h) h.textContent = fresh.title; announceRolesChanged(); } });
}
