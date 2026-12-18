import { rolesSaved } from "./role-sync";
import { api, cfg, isWriteConflict, messageOf } from "./api";
import { COPY } from "./copy";
import { esc } from "./components";
import { compose, policySlug, repeatedInField, type Item, type Kind, type PolicyRule, type Props } from "./agent-ontology";
import { fieldChanged, foldPersonOnly, linesOf, listLines } from "./role-fields";
import { canon, declaredRepos, mountGateEditor, type GateEditor, type GateKind } from "./gate-editor";
import { kindMark } from "./surfaces/view-compass-shapes";
import { RETIRED_TOOLS, retiredToolsHtml, retiredToolsRemoved, wireRetiredTools } from "./retired-tools";

type Field = { key: string; kind?: Kind; read: (p: Props) => string; write: (text: string, p: Props) => unknown; rows?: number; editor?: "gates" | "checks" };

const list = (k: string): Field => ({ key: k, read: (p) => listLines(p[k]).join("\n"), write: (t) => linesOf(t) });

const testCommand: Field = {
  key: "test_command", rows: 2,
  read: (p) => { const v = p.test_command as unknown; if (!v) return ""; if (typeof v === "string") return v;
    return typeof v === "object" ? Object.entries(v as Record<string, unknown>).map(([k, c]) => `${k}: ${String(c)}`).join("\n") : String(v); },
  write: (t, p) => { const ls = linesOf(t); if (!ls.length) return null; const was = p.test_command;
    if (was && typeof was === "object" && !Array.isArray(was)) { const o: Record<string, string> = {};
      for (const l of ls) { const i = l.indexOf(": "); if (i > 0) o[l.slice(0, i).trim()] = l.slice(i + 2).trim(); else o[`${Object.keys(o).length + 1}`] = l; } return o; }
    return ls.length === 1 ? ls[0] : ls.join(" && "); },
};
export const WRITE_KINDS = ["episode", "record", "decision", "concept"] as const;
const structured = (key: "gates" | "never_checks", editor: "gates" | "checks"): Field =>
  ({ key, editor, read: (p) => canon(p[key]), write: (t) => JSON.parse(t) });
const writesGraph: Field = { key: "writes_graph", read: (p) => listLines(p.writes_graph).join("\n"), write: (t) => linesOf(t) };
const isWriteKind = (k: string): boolean => (WRITE_KINDS as readonly string[]).includes(k);
const extraShape = (k: string): string => k === "doc" || k === "document" ? "doc" : "concept";
export function writesHtml(kinds: string[], legend: string, readOnly: boolean): string {
  const M = COPY.ui.procedure, on = new Set(kinds), extra = [...on].filter((k) => !isWriteKind(k));
  const own = WRITE_KINDS.map((k) => { const lit = on.has(k), tag = readOnly ? "span" : "label";
    return `<${tag} class="cmp-lk pe-kind${lit ? "" : " off"}" data-kind="${k}">${readOnly ? "" : `<input type="checkbox" value="${k}"${lit ? " checked" : ""}>`}${kindMark(k, !lit)}<span>${esc(M.kinds[k])}</span></${tag}>`; });
  const kept = extra.map((k) => `<span class="cmp-lk pe-kind pe-kind-kept">${kindMark(extraShape(k))}<span>${esc(extraShape(k) === "doc" ? COPY.ui.compass.kinds.doc : k)}</span></span>`);
  return `<fieldset class="pe-field pe-checks" id="pe-writes_graph" data-extra="${esc(extra.join("\n"))}"><legend>${legend}</legend><div class="cmp-kinds">${own.concat(kept).join("")}</div></fieldset>`;
}

export const stepsOf = (v: unknown): string[] => listLines(v).map((x) => x.trim()).filter(Boolean);
export const stepsHtml = (steps: string[]): string => steps.length ? `<ol class="pe-steps">${steps.map((s) => `<li>${esc(s)}</li>`).join("")}</ol>` : "";
const steps: Field = { key: "steps", rows: 5, read: (p) => stepsOf(p.steps).join("\n"), write: (t) => linesOf(t) };

type Group = { id: "steps" | "reads" | "limits" | "checks" | "code" | "writes"; fields: Field[] };
const GROUPS: Group[] = [
  { id: "steps", fields: [steps] },
  { id: "reads", fields: [{ ...list("reads"), rows: 4 }] },
  { id: "limits", fields: [
    { ...list("never"), kind: "never", rows: 4 },
    { key: "person_only", kind: "person_only", rows: 3, read: (p) => listLines(p.person_only).join("\n"),
      write: (t, p) => { const f = foldPersonOnly(linesOf(t), p.person_only); return f.ok ? f.value : undefined; } },
    { key: RETIRED_TOOLS, kind: "tool", read: (p) => listLines(p[RETIRED_TOOLS]).join("\n"), write: (t) => linesOf(t).length ? undefined : null },
    { key: "capabilities", kind: "capability", rows: 3, read: (p) => listLines((p.capabilities as any)?.deny).join("\n"),
      write: (t, p) => ({ ...((p.capabilities as object) || {}), deny: linesOf(t) }) },
    structured("never_checks", "checks"),
  ] },
  { id: "checks", fields: [structured("gates", "gates")] },
  { id: "code", fields: [{ ...list("repos"), rows: 2 }, { ...list("paths"), rows: 4 }, testCommand] },
  { id: "writes", fields: [writesGraph] },
];

export interface ProcedureCtx {
  id: string; title: string; oneLiner: string; props: Props; rev: number;
  agentTitle: string; agentProps: Props; policies: PolicyRule[]; policyNames: Map<string, string>;
  readOnly: boolean;
  spaceVocabulary?: unknown;
  gateKinds?: GateKind[];
  onSaved: (fresh: { props: Props; oneLiner: string; rev: number; title: string }) => void;
}

export function mountProcedurePanel(host: HTMLElement, ctx: ProcedureCtx): void {
  const M = COPY.ui.procedure, A = COPY.ui.agentMap;
  const props = ctx.props;
  const ro = ctx.readOnly ? " readonly" : "";
  const groups = GROUPS;
  const FIELDS = groups.flatMap((g) => g.fields);
  const descOf = () => ctx.oneLiner || String(props.description || "");
  const rowsFor = (f: Field, text: string) => Math.min(12, Math.max(f.rows || 3, text.split("\n").length + 1));
  const fieldHtml = (f: Field) => {
    const text = f.read(props), label = esc(M.fields[f.key as keyof typeof M.fields] || f.key);
    if (f.editor) return `<div class="pe-field"><span class="pe-label">${label}</span><div class="ge" id="pe-${f.key}"></div></div>`;
    if (f.key === RETIRED_TOOLS) return retiredToolsHtml("pe-disallowed_tools", props[RETIRED_TOOLS], M.fields.disallowed_tools, ctx.readOnly);
    if (f.key === "writes_graph") return writesHtml(linesOf(text), label, ctx.readOnly);
    if (f.key === "steps") return `<div class="pe-field"><label for="pe-steps">${label}</label><p class="hint">${esc(M.stepsHint)}</p>
      <div class="pe-steps-view" aria-live="polite">${stepsHtml(linesOf(text))}</div>
      <textarea id="pe-steps" rows="${rowsFor(f, text)}"${ro}${ctx.readOnly ? " hidden" : ""}>${esc(text)}</textarea></div>`;
    return `<div class="pe-field"><label for="pe-${f.key}">${label}</label>
      <textarea id="pe-${f.key}" rows="${rowsFor(f, text)}"${ro}>${esc(text)}</textarea>
      ${f.kind ? `<p class="pe-repeat" data-repeat="${f.key}" hidden></p>` : ""}</div>`; };
  const codeOpen = GROUPS.find((g) => g.id === "code")!.fields.some((f) => f.read(props).trim());
  const groupHtml = (g: Group) => g.id === "code"
    ? `<details class="pe-group pe-code"${codeOpen ? " open" : ""}><summary class="pe-group-h">${esc(M.groups.code)}</summary><p class="hint">${esc(M.codeHint)}</p>${g.fields.map(fieldHtml).join("")}</details>`
    : `<section class="pe-group"><h3 class="pe-group-h">${esc(M.groups[g.id])}</h3>${g.fields.map(fieldHtml).join("")}</section>`;
  host.innerHTML = `<form class="pe-form" onsubmit="return false">
      <section class="pe-group"><h3 class="pe-group-h">${esc(M.groups.what)}</h3>
        <div class="pe-field"><label for="pe-title">${esc(M.fields.title)}</label><input id="pe-title" value="${esc(ctx.title)}"${ro}></div>
        <div class="pe-field"><label for="pe-desc">${esc(M.fields.description)}</label>
          <textarea id="pe-desc" rows="${Math.min(10, Math.max(4, descOf().length / 48 + 1 | 0))}"${ro}>${esc(descOf())}</textarea></div></section>
      ${groups.map(groupHtml).join("")}
    </form>
    <div class="pe-eff" aria-live="polite"></div>
    ${ctx.readOnly ? "" : `<div class="pe-save-row"><span class="pe-status" role="status"></span>
      <button class="btn btn-primary" type="button" id="pe-save">${esc(M.save)}</button></div>`}`;

  const editors = new Map<string, GateEditor>();
  for (const f of FIELDS) if (f.editor) { const el = host.querySelector<HTMLElement>(`#pe-${f.key}`);
    if (el) editors.set(f.key, mountGateEditor(el, { kind: f.editor, value: props[f.key], readOnly: ctx.readOnly, onChange: () => paint(), repos: declaredRepos(props), vocabulary: [ctx.spaceVocabulary, props.vocabulary], kinds: ctx.gateKinds })); }
  const val = (k: string) => {
    const ed = editors.get(k); if (ed) return canon(ed.get().value);
    if (k === RETIRED_TOOLS) return retiredToolsRemoved(host, "pe-disallowed_tools") ? "" : listLines(props[RETIRED_TOOLS]).join("\n");
    if (k === "writes_graph") { const fs = host.querySelector<HTMLElement>("#pe-writes_graph"); if (!fs) return "";
      return [...fs.querySelectorAll<HTMLElement>("[data-kind]:not(.off)")].map((x) => x.dataset.kind || "").concat(linesOf(fs.dataset.extra || "")).join("\n"); }
    return host.querySelector<HTMLInputElement | HTMLTextAreaElement>(`#pe-${k}`)?.value ?? ""; };
  const draft = (): Props => {
    const out: Props = { ...props };
    for (const f of FIELDS) {
      const text = val(f.key);
      const changed = f.editor ? text !== f.read(props) : f.key === "test_command" ? text.trim() !== f.read(props).trim()
        : f.key === "writes_graph" ? JSON.stringify(linesOf(text).sort()) !== JSON.stringify(listLines(props.writes_graph).slice().sort())
        : fieldChanged(text, f.key === "capabilities" ? (props.capabilities as any)?.deny : props[f.key]);
      if (changed) { const v = f.write(text, props); if (v !== undefined) out[f.key] = v; }
    }
    return out;
  };
  const originLabel = (o: string) => o === "agent" ? A.originAgent : o === "procedure" ? A.originProcedure : A.originPolicy(policySlug(o));
  const paint = () => {
    host.querySelectorAll<HTMLInputElement>("#pe-writes_graph input").forEach((x) => { const it = x.closest<HTMLElement>(".pe-kind"), mk = it?.querySelector("svg");
      if (it && mk && it.classList.contains("off") === x.checked) { it.classList.toggle("off", !x.checked); mk.outerHTML = kindMark(x.value, !x.checked); } });
    const view = host.querySelector<HTMLElement>(".pe-steps-view"), typed = host.querySelector<HTMLTextAreaElement>("#pe-steps");
    if (view && typed) view.innerHTML = stepsHtml(linesOf(typed.value));
    const eff: Item[] = compose(ctx.agentProps, draft(), ctx.policies);
    const group = (kinds: Kind[], title: string) => {
      const rows = eff.filter((x) => kinds.includes(x.kind));
      return rows.length ? `<h3>${esc(title)}</h3><ul class="pe-eff-list">${rows.map((x) =>
        `<li><code>${esc(x.item)}</code><span title="${esc(x.origin.startsWith("decision:") ? ctx.policyNames.get(x.origin) || x.origin : "")}" class="pe-origin pe-origin-${
          x.origin === "agent" || x.origin === "procedure" ? x.origin : "policy"}">${esc(originLabel(x.origin))}</span></li>`).join("")}</ul>` : "";
    };
    host.querySelector(".pe-eff")!.innerHTML = `<h3 class="pe-eff-h">${esc(A.effective)}</h3><p class="hint">${esc(A.effectiveHint)}</p>
      ${group(["tool", "capability"], M.effBlocked)}${group(["person_only"], M.effAsk)}${group(["never"], M.effNever)}`;
    for (const f of FIELDS) {
      if (!f.kind) continue;
      const box = host.querySelector<HTMLElement>(`[data-repeat="${f.key}"]`);
      const values = f.kind === "person_only" ? linesOf(val(f.key)).map((l) => l.split(":")[0]) : linesOf(val(f.key));
      const dup = repeatedInField(ctx.agentProps, f.kind, values);
      if (box) { box.hidden = !dup.length; box.textContent = dup.length ? M.repeat(dup.join(", "), ctx.agentTitle || "Agent") : ""; }
    }
  };
  paint();
  wireRetiredTools(host, "pe-disallowed_tools", paint);
  host.querySelector(".pe-form")!.addEventListener("input", paint);
  host.querySelector(".pe-form")!.addEventListener("change", paint);

  const status = (s: string) => { const x = host.querySelector(".pe-status"); if (x) x.textContent = s; };
  host.querySelector("#pe-save")?.addEventListener("click", async () => {
    const gateErr = [...editors.values()].flatMap((e) => e.get().errors);
    if (gateErr.length) { status(M.gate.saveBlocked); return; }
    const next = draft();
    const pf = foldPersonOnly(linesOf(val("person_only")), props.person_only);
    if (!pf.ok) { status(M.badPersonOnly(pf.bad.join(", "))); return; }
    const patch: Props = {};
    for (const f of FIELDS) if (JSON.stringify(next[f.key]) !== JSON.stringify(props[f.key])) patch[f.key] = next[f.key];
    const desc = val("desc").trim(), title = val("title").trim();
    const descChanged = desc !== descOf(), titleChanged = !!title && title !== ctx.title;
    if (descChanged) patch.description = desc;
    if (!Object.keys(patch).length && !titleChanged) { status(M.noChange); return; }
    status(A.saving);
    let res: any;
    try { res = await api.editNode({ id: ctx.id, type: "concept", ...(titleChanged ? { title } : {}), ...(descChanged ? { one_liner: desc } : {}),
      ...(Object.keys(patch).length ? { props_patch: patch } : {}) }, ctx.rev); }
    catch (e) { res = { executed: false, error: messageOf(e, "") }; }
    if (isWriteConflict(res) || /rev|revision|conflict/i.test(String(res?.error || ""))) { status(M.stale); return; }
    if (res?.executed === false || (res?.warnings || []).length) { status(M.saveFail); return; }
    rolesSaved();
    let fresh: any = null;
    try { fresh = await api.nodeContext(cfg.owner, ctx.id, 1); } catch { fresh = null; }
    if (!fresh?.executed) { status(M.saved); return; }
    const nt = String(fresh.title || title || ctx.title);
    ctx.onSaved({ props: (fresh.props || {}) as Props, oneLiner: String(fresh.one_liner || ""), rev: Number(fresh.rev), title: nt });
    mountProcedurePanel(host, { ...ctx, title: nt, props: (fresh.props || {}) as Props, oneLiner: String(fresh.one_liner || ""), rev: Number(fresh.rev) });
    const s = host.querySelector(".pe-status"); if (s) s.textContent = M.saved;
  });
}
