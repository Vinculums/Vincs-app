import { api, cfg, WEB, messageOf, isWriteConflict } from "./api";
import { canAdminHere } from "./api-space";
import { COPY } from "./copy";
import { esc } from "./components";
import { listHosts, type HostRow } from "./role-sync";
import { isHistorical, localToday } from "./node-validity";

export const HOST_PREFIX = "concept:agent-host-";
export const MCP_CLIENTS: Record<string, string> = { "claude-code": "code", codex: "codex", cursor: "cursor" };
export const RUNGS = ["strongest", "strong", "fast", "cheapest"] as const;
export const EFFORTS = ["low", "medium", "high", "max"] as const;
export const EDITABLE = ["model", "effort", "hooks"] as const;

export type Field = { key: string | null; map: unknown; state: string; resolves_as?: string; source?: string;
  verified?: string | null; values?: string[]; space_keys?: string[]; space_verified?: string | null };
export type Adapter = { id: string; label: string; fields: Record<string, Field>;
  agents: Record<string, { model?: string; effort?: string; model_calls?: number }>; extra_deny: string[];
  space: { id: string; applied: boolean; problems?: string[] } | null };
export type Layer = { fields?: Record<string, { map: Record<string, unknown> }>;
  agents?: Adapter["agents"]; extra_deny?: string[]; verified?: Record<string, string> };
export type ListRow = { id: string; label: string; adapter: Adapter; desk: HostRow | null;
  mcp: string | null; unverified: number };

export const unverifiedCount = (a: Adapter): number =>
  Object.values(a.fields || {}).filter((f) => f?.state === "unverified").length;

export function listRows(adapters: Adapter[], desk: HostRow[] | null, mcp: Set<string>): ListRow[] {
  const byDesk = new Map((desk || []).map((d) => [d.id, d]));
  const rows: ListRow[] = adapters.map((a) => ({ id: a.id, label: a.label, adapter: a, desk: byDesk.get(a.id) || null,
    mcp: MCP_CLIENTS[a.id] ? (mcp.has(MCP_CLIENTS[a.id]) ? "on" : "off") : null, unverified: unverifiedCount(a) }));
  return rows;
}

export function showValue(v: unknown): string {
  if (v == null) return "";
  if (Array.isArray(v)) return v.map(showValue).join(", ");
  if (typeof v === "object") return Object.entries(v as Record<string, unknown>).map(([k, x]) => `${k} → ${showValue(x)}`).join(" · ");
  return String(v);
}

export function fieldCells(f: Field): { key: string; value: string; badge: string; tone: string } {
  const U = COPY.ui.settingsUi;
  const textOnly = f.state === "unverified" || f.resolves_as === "text_only";
  const badge = f.state === "unverified" ? U.hostStateUnverified
    : f.state === "enforced" ? U.hostStateEnforced : f.state === "global_only" ? U.hostStateGlobal
      : f.state === "none" ? U.hostStateNone : U.hostStateText;
  return { key: textOnly ? "" : (f.key || ""), value: showValue(f.map), badge,
    tone: f.state === "unverified" ? "warn" : f.state === "enforced" ? "ok" : "plain" };
}

export function spaceLayer(a: Adapter): Layer {
  const fields: Layer["fields"] = {};
  for (const name of EDITABLE) {
    const f = a.fields?.[name];
    const keys = f?.space_keys || [];
    if (!keys.length || !f || !f.map || typeof f.map !== "object") continue;
    fields[name] = { map: Object.fromEntries(keys.map((k) => [k, (f.map as Record<string, unknown>)[k]])) };
  }
  const out: Layer = {};
  if (Object.keys(fields).length) out.fields = fields;
  if (a.agents && Object.keys(a.agents).length) out.agents = a.agents;
  if (a.extra_deny?.length) out.extra_deny = a.extra_deny;
  const verified = spaceVerified(a);
  if (Object.keys(verified).length) out.verified = verified;
  return out;
}

export function spaceVerified(a: Adapter): Record<string, string> {
  return Object.fromEntries(Object.entries(a.fields || {})
    .filter(([, f]) => typeof f?.space_verified === "string" && f.space_verified)
    .map(([name, f]) => [name, String(f.space_verified)]));
}

export function withVerified(a: Adapter, field: string, day: string): Layer {
  return { ...spaceLayer(a), verified: { ...spaceVerified(a), [field]: day } };
}

export const today = (): string => new Date().toISOString().slice(0, 10);

export function readForm(form: HTMLElement, a: Adapter): Layer {
  const fields: NonNullable<Layer["fields"]> = {};
  const val = (sel: string) => (form.querySelector<HTMLInputElement>(sel)?.value || "").trim();
  for (const name of ["model", "effort"] as const) {
    const keys = name === "model" ? RUNGS : EFFORTS;
    const map: Record<string, string> = {};
    for (const k of keys) { const v = val(`[data-map="${name}"][data-k="${k}"]`); if (v) map[k] = v; }
    if (Object.keys(map).length) fields[name] = { map };
  }
  const hookMap = a.fields?.hooks?.map && typeof a.fields.hooks.map === "object" ? a.fields.hooks.map as Record<string, unknown> : {};
  const had = new Set(a.fields?.hooks?.space_keys || []);
  const hooks: Record<string, boolean> = {};
  for (const k of Object.keys(hookMap)) {
    const on = !!form.querySelector<HTMLInputElement>(`[data-hook="${k}"]`)?.checked;
    if (on || had.has(k)) hooks[k] = on;
  }
  if (Object.keys(hooks).length) fields.hooks = { map: hooks };
  const agents: NonNullable<Layer["agents"]> = {};
  form.querySelectorAll<HTMLElement>("[data-agent-row]").forEach((row) => {
    const id = row.querySelector<HTMLSelectElement>("[data-a='id']")?.value || "";
    if (!id) return;
    const model = (row.querySelector<HTMLInputElement>("[data-a='model']")?.value || "").trim();
    const effort = row.querySelector<HTMLSelectElement>("[data-a='effort']")?.value || "";
    const calls = Number(row.querySelector<HTMLInputElement>("[data-a='calls']")?.value || "");
    const v: { model?: string; effort?: string; model_calls?: number } = {};
    if (model) v.model = model;
    if (effort) v.effort = effort;
    if (Number.isInteger(calls) && calls > 0) v.model_calls = calls;
    if (Object.keys(v).length) agents[id] = v;
  });
  const deny = val("[data-deny]").split(/[\s,]+/).filter(Boolean);
  const out: Layer = {};
  if (Object.keys(fields).length) out.fields = fields;
  if (Object.keys(agents).length) out.agents = agents;
  if (deny.length) out.extra_deny = deny;
  const verified = spaceVerified(a);
  if (Object.keys(verified).length) out.verified = verified;
  return out;
}

export function refusal(res: any): string {
  if (!res) return "";
  if (isWriteConflict(res)) return COPY.ui.settingsUi.hostConflict;
  if (res.executed === false) return [res.error, res.note].filter(Boolean).map(String).join(": ");
  const merged = (res?.merged?.nodes?.created || 0) + (res?.merged?.nodes?.matched || 0);
  if (merged) return "";
  return (Array.isArray(res.warnings) && res.warnings.length ? res.warnings : [res.note || res.error || "not saved"]).map(String).join(" · ");
}

export async function saveLayer(a: Adapter, layer: Layer): Promise<string> {
  const nid = HOST_PREFIX + a.id;
  let res: any;
  try {
    const ctx: any = await api.nodeContext(cfg.owner, nid, 1);
    if (ctx?.found !== false && ctx?.executed === false) return String(ctx?.error || ctx?.note || "node context unavailable");
    if (ctx?.found !== false && typeof ctx?.rev === "number") res = await api.editNode({ id: nid, type: "concept", props: layer }, Number(ctx.rev ?? 0));
    else res = await api.ingestFragment({ owner: cfg.owner, create_only: true, edges: [],
      nodes: [{ id: nid, type: "concept", title: `${a.label} host adapter`, domain: "agent", props: layer }] });
  } catch (e) {
    if (isWriteConflict(e)) return COPY.ui.settingsUi.hostConflict;
    return messageOf(e);
  }
  return refusal(res);
}

function tableHtml(a: Adapter, admin = false): string {
  const U = COPY.ui.settingsUi;
  const rows = Object.entries(a.fields || {}).map(([name, f]) => {
    const c = fieldCells(f);
    const fromSpace = (f.space_keys || []).length ? ` <span class="host-space">${esc(U.hostFromSpace)}</span>` : "";
    const src = f.source ? (/^https?:\/\//.test(f.source)
      ? `<a href="${esc(f.source)}" target="_blank" rel="noopener">${esc(U.hostSourceDoc)}</a>` : esc(f.source)) : "";
    const when = f.state === "unverified" ? esc(U.hostTextOnly) + (admin
      ? ` <button type="button" class="btn btn-quiet" data-host-verify="${esc(name)}" title="${esc(U.hostVerifyHint)}">${esc(U.hostVerify)}</button>` : "")
      : f.verified ? esc(U.hostVerifiedOn(f.verified)) + (f.space_verified ? ` <span class="host-space">${esc(U.hostFromSpace)}</span>` : "") : "";
    return `<tr data-field="${esc(name)}" data-state="${esc(f.state)}">
      <th scope="row">${esc((U.hostFields as Record<string, string>)[name] || name)}</th>
      <td><code>${esc(c.key || "—")}</code></td>
      <td class="break-all">${esc(c.value || "—")}${fromSpace}</td>
      <td><span class="host-badge host-badge-${c.tone}">${c.tone === "warn" ? "⚠ " : ""}${esc(c.badge)}</span></td>
      <td class="host-src break-all">${src}</td>
      <td>${when}</td></tr>`;
  }).join("");
  return `<div class="host-table-wrap"><table class="host-table">
    <thead><tr><th>${esc(U.hostColField)}</th><th>${esc(U.hostColKey)}</th><th>${esc(U.hostColValue)}</th>
      <th>${esc(U.hostColState)}</th><th>${esc(U.hostColSource)}</th><th>${esc(U.hostColVerified)}</th></tr></thead>
    <tbody>${rows}</tbody></table></div>
    ${unverifiedCount(a) ? `<p class="set-row-desc host-warn">⚠ ${esc(U.hostUnverifiedNote)}</p>` : ""}
    ${a.space?.problems?.length ? `<p class="error-banner">${esc(U.hostLayerIgnored)} ${esc(a.space.problems.join(" · "))}</p>` : ""}`;
}

function agentRow(ids: { id: string; title: string }[], id = "", v: { model?: string; effort?: string; model_calls?: number } = {}): string {
  const U = COPY.ui.settingsUi;
  const opts = [`<option value="">${esc(U.hostAgentPick)}</option>`, ...ids.map((r) =>
    `<option value="${esc(r.id)}"${r.id === id ? " selected" : ""}>${esc(r.title)}</option>`)];
  if (id && !ids.some((r) => r.id === id)) opts.push(`<option value="${esc(id)}" selected>${esc(id)}</option>`);
  return `<div class="host-agent-row" data-agent-row>
    <select data-a="id" aria-label="${esc(U.hostAgentWho)}">${opts.join("")}</select>
    <input data-a="model" aria-label="${esc(U.hostAgentModel)}" placeholder="${esc(U.hostAgentModel)}" value="${esc(v.model || "")}">
    <select data-a="effort" aria-label="${esc(U.hostAgentEffort)}"><option value="">${esc(U.hostAgentEffort)}</option>${
      EFFORTS.map((e) => `<option value="${e}"${v.effort === e ? " selected" : ""}>${e}</option>`).join("")}</select>
    <input data-a="calls" type="number" min="1" aria-label="${esc(U.hostAgentCalls)}" placeholder="${esc(U.hostAgentCalls)}" value="${v.model_calls ?? ""}">
    <button type="button" class="btn btn-quiet" data-agent-reset>${esc(U.hostAgentReset)}</button></div>`;
}

function editHtml(a: Adapter, ids: { id: string; title: string }[]): string {
  const U = COPY.ui.settingsUi;
  const layer = spaceLayer(a);
  const mapInputs = (name: "model" | "effort", keys: readonly string[]) => {
    const f = a.fields?.[name];
    if (!f || f.state === "none") return "";
    const mine = (layer.fields?.[name]?.map || {}) as Record<string, unknown>;
    const now = (f.map && typeof f.map === "object" ? f.map : {}) as Record<string, unknown>;
    return `<fieldset class="host-map"><legend>${esc((U.hostFields as Record<string, string>)[name])}${
      f.state === "unverified" ? ` <span class="host-badge host-badge-warn">⚠ ${esc(U.hostStateUnverified)}</span>` : ""}</legend>${
      keys.map((k) => `<label>${esc((U.hostMapKeys as Record<string, string>)[k] || k)}
        <input data-map="${name}" data-k="${k}" value="${esc(String(mine[k] ?? ""))}" placeholder="${esc(String(now[k] ?? ""))}"></label>`).join("")}</fieldset>`;
  };
  const hooks = a.fields?.hooks && a.fields.hooks.state !== "none" && a.fields.hooks.map && typeof a.fields.hooks.map === "object"
    ? `<fieldset class="host-map"><legend>${esc(U.hostFields.hooks)}</legend>${Object.entries(a.fields.hooks.map as Record<string, unknown>)
      .map(([k, on]) => `<label class="host-check"><input type="checkbox" data-hook="${esc(k)}"${on === true ? " checked" : ""}> ${
        esc((U.hostHooks as Record<string, string>)[k] || k)}</label>`).join("")}</fieldset>` : "";
  return `<form class="host-edit" data-host-edit="${esc(a.id)}">
    <p class="set-row-desc">${esc(U.hostEditIntro)}</p>
    ${mapInputs("model", RUNGS)}${mapInputs("effort", EFFORTS)}${hooks}
    <fieldset class="host-map"><legend>${esc(U.hostAgents)}</legend>
      <div data-agent-list>${Object.entries(layer.agents || {}).map(([id, v]) => agentRow(ids, id, v)).join("")}</div>
      <button type="button" class="btn btn-quiet" data-agent-add>${esc(U.hostAgentAdd)}</button></fieldset>
    <label class="host-deny">${esc(U.hostExtraDeny)}<input data-deny value="${esc((layer.extra_deny || []).join(", "))}"></label>
    <div class="host-edit-foot"><button type="submit" class="btn">${esc(U.hostSave)}</button>
      <button type="button" class="btn btn-quiet" data-host-reset>${esc(U.hostResetAll)}</button>
      <span class="host-edit-note" role="status" aria-live="polite"></span></div></form>`;
}

export async function mountHostScreen(el: HTMLElement, opts: { mcp?: () => Set<string>; alive?: () => boolean } = {}): Promise<void> {
  const U = COPY.ui.settingsUi;
  const alive = () => el.isConnected && (!opts.alive || opts.alive());
  el.innerHTML = `<p class="set-lone">${esc(U.hostLoading)}</p>`;
  let res: any, desk: HostRow[] | null = null, admin = false, ids: { id: string; title: string }[] = [];
  try {
    [res, desk, admin] = await Promise.all([api.roleHosts(cfg.owner), WEB ? Promise.resolve(null) : listHosts(),
      canAdminHere(cfg.team)]);
  } catch (e) { res = { executed: false, error: messageOf(e) }; }
  if (admin) {
    const day = localToday();
    try { const g: any = await api.roleRoster(cfg.owner); ids = (g?.nodes || []).filter((n: any) => /^concept:agent-/.test(n.id) && !n.id.startsWith(HOST_PREFIX) && n.id !== "concept:agent-defaults" && !isHistorical(n, day))
      .map((n: any) => ({ id: String(n.id), title: String(n.title || n.id) })); } catch { ids = []; }
  }
  if (!alive()) return;
  if (!res?.executed) { el.innerHTML = `<p class="error-banner">${esc(U.hostLoadFail)} ${esc(String(res?.error || ""))}</p>`; return; }
  const adapters: Adapter[] = (res.hosts || []).filter(Boolean);
  const rows = listRows(adapters, desk, opts.mcp ? opts.mcp() : new Set());
  const stateText = (r: ListRow) => r.desk ? (r.desk.enabled ? U.roleHostOn(r.desk.dirs.join(", ")) : U.roleHostOff) : "";
  el.dataset.admin = admin ? "1" : "0";
  el.innerHTML = `<div class="host-list" role="list">${rows.map((r) => `<div class="host-list-row${r.id === "claude-code" ? " is-active" : ""}" role="listitem" data-host="${esc(r.id)}" tabindex="0">
      <div class="host-list-main">
        <span class="host-name">${esc(r.label)}</span>
        ${!WEB && r.desk ? `<span class="host-onoff break-all">${esc(stateText(r))}</span>` : ""}
      </div>
      <div class="host-list-meta">
        ${r.mcp ? `<span class="host-pill host-mcp${r.mcp === "on" ? " host-pill-on" : ""}">${esc(r.mcp === "on" ? U.hostMcpOn : U.hostMcpOff)}</span>` : ""}
        <span class="host-pill host-unv${r.unverified ? " host-pill-warn" : " host-pill-ok"}">${r.unverified ? `⚠ ${esc(U.hostUnverifiedCount(r.unverified))}` : esc(U.hostAllChecked)}</span>
      </div>
    </div>`).join("")}</div>
    ${admin ? "" : `<p class="set-row-desc host-readonly">${esc(U.hostReadOnly)}</p>`}
    ${adapters.map((a) => {
      const unv = unverifiedCount(a);
      return `<details class="host-detail" data-host-detail="${esc(a.id)}"${a.id === "claude-code" ? " open" : ""}>
      <summary><span class="host-detail-title">${esc(U.hostDetail(a.label))}</span><span class="host-pill${unv ? " host-pill-warn" : " host-pill-ok"}">${unv ? `⚠ ${esc(U.hostUnverifiedCount(unv))}` : esc(U.hostAllChecked)}</span></summary>
      <div class="host-detail-body">${tableHtml(a, admin)}${admin ? editHtml(a, ids) : ""}</div></details>`;
    }).join("")}`;
  const focusHost = (hid: string) => {
    el.querySelectorAll<HTMLElement>(".host-list-row").forEach((row) => {
      row.classList.toggle("is-active", row.dataset.host === hid);
    });
    const det = el.querySelector<HTMLDetailsElement>(`[data-host-detail="${CSS.escape(hid)}"]`);
    if (det) {
      det.open = true;
      det.scrollIntoView({ behavior: "smooth", block: "nearest" });
    }
  };
  el.onkeydown = (e) => {
    if (e.key !== "Enter" && e.key !== " ") return;
    const row = (e.target as HTMLElement).closest<HTMLElement>(".host-list-row[data-host]");
    if (!row || !row.dataset.host) return;
    e.preventDefault();
    focusHost(row.dataset.host);
  };
  el.onclick = (e) => {
    const t = e.target as HTMLElement;
    const row = t.closest<HTMLElement>(".host-list-row[data-host]");
    if (row && row.dataset.host) { focusHost(row.dataset.host); return; }
    const mark = t.closest<HTMLButtonElement>("[data-host-verify]");
    if (mark) { void verify(mark); return; }
    const form = t.closest<HTMLFormElement>("[data-host-edit]");
    if (!form) return;
    if (t.closest("[data-agent-add]")) { form.querySelector("[data-agent-list]")!.insertAdjacentHTML("beforeend", agentRow(ids)); return; }
    if (t.closest("[data-agent-reset]")) { t.closest("[data-agent-row]")?.remove(); return; }
    if (t.closest("[data-host-reset]")) void submit(form, true);
  };
  el.onsubmit = (e) => {
    const form = (e.target as HTMLElement).closest<HTMLFormElement>("[data-host-edit]");
    if (!form) return;
    e.preventDefault();
    void submit(form, false);
  };
  async function verify(b: HTMLButtonElement) {
    const id = b.closest<HTMLElement>("[data-host-detail]")?.dataset.hostDetail;
    const a = adapters.find((x) => x.id === id);
    if (!a || !b.dataset.hostVerify) return;
    b.disabled = true;
    const why = await saveLayer(a, withVerified(a, b.dataset.hostVerify, today()));
    if (!alive()) return;
    if (why) { b.disabled = false; b.insertAdjacentHTML("afterend", ` <span class="error-banner">${esc(U.hostRefused)} ${esc(why)}</span>`); return; }
    await mountHostScreen(el, opts);
    const again = el.querySelector<HTMLDetailsElement>(`[data-host-detail="${CSS.escape(a.id)}"]`);
    if (again) again.open = true;
  }
  async function submit(form: HTMLFormElement, reset: boolean) {
    const a = adapters.find((x) => x.id === form.dataset.hostEdit);
    const note = form.querySelector<HTMLElement>(".host-edit-note")!;
    if (!a) return;
    form.querySelectorAll<HTMLButtonElement>("button").forEach((b) => { b.disabled = true; });
    note.textContent = U.hostSaving;
    const why = await saveLayer(a, reset ? {} : readForm(form, a));
    if (!alive()) return;
    if (why) {
      form.querySelectorAll<HTMLButtonElement>("button").forEach((b) => { b.disabled = false; });
      note.innerHTML = `<span class="error-banner">${esc(U.hostRefused)} ${esc(why)}</span>`;
      return;
    }
    await mountHostScreen(el, opts);
    const again = el.querySelector<HTMLElement>(`[data-host-detail="${CSS.escape(a.id)}"]`);
    if (again) { (again as HTMLDetailsElement).open = true; const n = again.querySelector<HTMLElement>(".host-edit-note"); if (n) n.textContent = U.hostSaved; }
  }
}
