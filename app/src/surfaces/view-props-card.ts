import { api, messageOf, isWriteConflict } from "../api";
import { COPY } from "../copy";
import { esc } from "../components";
import { renderMarkdown } from "../doc-editor";
import { refreshLnb } from "../lnb";
import { isAgentRoleId } from "../agent-roster";
import { PROP_KINDS, propsEditable, rowsFrom, propsFrom, convertText, sameProps, propsPatchOf,
         type PropRow, type PropKind } from "../props-edit";
import type { N3, ViewHost } from "./view-host";

const ROLE_PROP_ORDER = ["mission", "job_title", "team", "team_role", "tier", "rung",
  "delegate_rung", "never", "person_only", "reads", "gates", "test_command", "repos",
  "paths", "tools", "disallowed_tools", "isolation", "writes_graph"];

export type PropsMeta = { kind?: string; rev?: number; canEdit?: boolean };

export type PropsCard = {
  drawNodeProps(nd: N3, props?: Record<string, unknown>, meta?: PropsMeta): void;
};

export function createPropsCard(host: ViewHost): PropsCard {
  const { detail } = host;

  function drawNodeProps(nd: N3, props?: Record<string, unknown>, meta: PropsMeta = {}) {
    const box = detail.querySelector<HTMLElement>("#node-props");
    if (!box) return;
    const P = props || {};
    const keys = Object.keys(P);
    const editable = propsEditable(meta.kind) && meta.canEdit !== false;
    if (keys.length === 0 && !editable) { box.innerHTML = ""; return; }
    const role = isAgentRoleId(nd.id);
    const order = role
      ? [...ROLE_PROP_ORDER.filter((k) => k in P),
         ...keys.filter((k) => !ROLE_PROP_ORDER.includes(k))]
      : keys;
    const V = COPY.ui.viewx;
    box.innerHTML = `
      <section class="node-props">
        <div class="props-head">
          <h3 class="hint rail-sec">${esc(V.propsTitle)}</h3>
          ${editable ? `<button class="rail-x props-edit-btn" type="button"
              aria-label="${esc(V.propsEditTip)}" data-tip="${esc(V.propsEditTip)}">${
              esc(V.propsEdit)}</button>` : ""}
        </div>
        ${keys.length ? propsDl(P, order, 0) : `<p class="hint">${esc(V.propsEmpty)}</p>`}
      </section>`;
    const job = role && typeof P.job_title === "string" ? P.job_title.trim() : "";
    const h2 = detail.querySelector("h2");
    if (job && h2) h2.textContent = job;
    box.querySelector(".props-edit-btn")?.addEventListener("click",
      () => openPropsEditor(nd, P, order, meta));
  }

  function openPropsEditor(nd: N3, props: Record<string, unknown>, order: string[],
                           meta: PropsMeta) {
    const found = detail.querySelector<HTMLElement>("#node-props");
    if (!found || !meta.kind) return;
    const box: HTMLElement = found;
    const V = COPY.ui.viewx;
    let rows: PropRow[] = rowsFrom(props, order);
    if (rows.length === 0) rows = [{ key: "", kind: "text", text: "" }];

    const lines = (t: string) => Math.min(12, Math.max(2, t.split("\n").length));
    const valueHTML = (r: PropRow) => {
      if (r.kind === "bool") {
        const on = r.text.trim() === "true";
        return `<select class="props-val" aria-label="${esc(V.propsKinds.bool)}">
          <option value="true"${on ? " selected" : ""}>${esc(V.propsYes)}</option>
          <option value="false"${on ? "" : " selected"}>${esc(V.propsNo)}</option></select>`;
      }
      if (r.kind === "number")
        return `<input class="props-val" type="text" inputmode="decimal" spellcheck="false"
          value="${esc(r.text)}" aria-label="${esc(V.propsKinds.number)}">`;
      const ph = r.kind === "list" ? ` placeholder="${esc(V.propsListHint)}"` : "";
      const mono = r.kind === "json" ? " props-mono" : "";
      return `<textarea class="props-val${mono}" rows="${lines(r.text)}" spellcheck="${
        r.kind === "text"}"${ph} aria-label="${esc(V.propsKinds[r.kind])}">${esc(r.text)}</textarea>`;
    };
    const rowHTML = (r: PropRow, i: number) => `
      <div class="props-erow" data-i="${i}">
        <div class="props-erow-head">
          <input class="props-key" type="text" value="${esc(r.key)}" spellcheck="false"
                 autocomplete="off" placeholder="${esc(V.propsKeyPh)}" aria-label="${esc(V.propsKeyPh)}">
          <select class="props-kind" aria-label="${esc(V.propsKindLabel)}">${PROP_KINDS.map((k) =>
            `<option value="${k}"${k === r.kind ? " selected" : ""}>${esc(V.propsKinds[k])}</option>`)
            .join("")}</select>
          <button class="rail-x props-del" type="button" aria-label="${esc(V.propsRemove(r.key))}"
                  data-tip="${esc(V.propsRemove(r.key))}">✕</button>
        </div>
        ${valueHTML(r)}
        <p class="props-err" role="alert" hidden></p>
      </div>`;

    const collect = (): PropRow[] => [...box.querySelectorAll<HTMLElement>(".props-erow")]
      .map((row) => ({
        key: row.querySelector<HTMLInputElement>(".props-key")!.value,
        kind: row.querySelector<HTMLSelectElement>(".props-kind")!.value as PropKind,
        text: row.querySelector<HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement>(
          ".props-val")!.value,
      }));
    const paint = (focusRow?: number) => {
      box.innerHTML = `
        <section class="node-props props-editing">
          <div class="props-head"><h3 class="hint rail-sec">${esc(V.propsTitle)}</h3></div>
          <div class="props-rows">${rows.map(rowHTML).join("")}</div>
          <button class="rail-x props-add" type="button">+ ${esc(V.propsAdd)}</button>
          <p class="hint props-status" role="status"></p>
          <div class="props-acts">
            <button class="btn" type="button" data-props="cancel">${esc(V.propsCancel)}</button>
            <button class="btn btn-primary" type="button" data-props="save">${esc(V.propsSave)}</button>
          </div>
        </section>`;
      if (focusRow !== undefined)
        box.querySelector<HTMLElement>(`.props-erow[data-i="${focusRow}"] .props-key`)?.focus();
    };
    const status = (html: string) => {
      const el = box.querySelector<HTMLElement>(".props-status");
      if (el) el.innerHTML = html;
    };
    const release = () => {
      const fresh = box.cloneNode(false) as HTMLElement;
      box.replaceWith(fresh);
    };
    const cancel = () => { release(); drawNodeProps(nd, props, meta); };
    const reload = () => { release(); void host.reloadNode(nd); };

    async function save() {
      rows = collect();
      const { props: next, errors } = propsFrom(rows);
      box.querySelectorAll<HTMLElement>(".props-err").forEach((p) => { p.hidden = true; });
      box.querySelectorAll(".props-erow").forEach((r) => r.removeAttribute("aria-invalid"));
      if (errors.length) {
        for (const er of errors) {
          const row = box.querySelector<HTMLElement>(`.props-erow[data-i="${er.index}"]`);
          const p = row?.querySelector<HTMLElement>(".props-err");
          if (p) { p.textContent = V.propsErr[er.code]; p.hidden = false; }
          row?.setAttribute("aria-invalid", "true");
        }
        box.querySelector<HTMLElement>(`.props-erow[data-i="${errors[0].index}"] .props-key`)?.focus();
        return;
      }
      if (sameProps(next, props)) { status(esc(V.propsNoChange)); return; }
      const acts = [...box.querySelectorAll<HTMLButtonElement>("button")];
      acts.forEach((b) => { b.disabled = true; });
      status(esc(V.propsSaving));
      const conflict = () => {
        status(`${esc(V.propsConflict)} <button class="rail-x props-reload" type="button">${
          esc(V.propsReload)}</button>`);
        box.querySelector(".props-reload")?.addEventListener("click", reload);
        box.querySelector<HTMLButtonElement>('[data-props="cancel"]')!.disabled = false;
      };
      try {
        const patch = propsPatchOf(props, next);
        const res: any = await api.editNode({ id: nd.id, type: meta.kind!,
          ...(patch ? { props_patch: patch } : { props: next }) }, meta.rev ?? 0);
        if (isWriteConflict(res)) { conflict(); return; }
        if (res?.executed === false) throw new Error(res.error || "");
        const merged = (res?.merged?.nodes?.created || 0) + (res?.merged?.nodes?.matched || 0);
        if (!merged) throw new Error((res?.warnings || []).join(" · "));
        release();
        await host.reloadNode(nd);
        if (isAgentRoleId(nd.id)) void refreshLnb({ quiet: true });
      } catch (err: any) {
        if (isWriteConflict(err)) { conflict(); return; }
        acts.forEach((b) => { b.disabled = false; });
        const why = messageOf(err, "").trim();
        status(`<span class="error-banner">${esc(V.propsFail)}${why ? ` ${esc(why)}` : ""}</span>`);
      }
    }

    paint();
    box.addEventListener("click", (e) => {
      const t = e.target as HTMLElement;
      if (t.closest(".props-add")) {
        rows = [...collect(), { key: "", kind: "text", text: "" }];
        paint(rows.length - 1);
      } else if (t.closest(".props-del")) {
        const i = Number(t.closest<HTMLElement>(".props-erow")!.dataset.i);
        rows = collect().filter((_, j) => j !== i);
        paint();
        box.querySelector<HTMLElement>(".props-add")?.focus();
      } else if (t.closest('[data-props="cancel"]')) cancel();
      else if (t.closest('[data-props="save"]')) void save();
    });
    box.addEventListener("change", (e) => {
      const sel = (e.target as HTMLElement).closest<HTMLSelectElement>(".props-kind");
      if (!sel) return;
      const cur = collect();
      const i = Number(sel.closest<HTMLElement>(".props-erow")!.dataset.i);
      const prev = rows[i]?.kind ?? "text";
      cur[i] = { ...cur[i], text: convertText(cur[i].text, prev, cur[i].kind) };
      rows = cur;
      paint();
      box.querySelector<HTMLElement>(`.props-erow[data-i="${i}"] .props-val`)?.focus();
    });
    box.addEventListener("keydown", (e) => {
      if (e.key === "Escape") { e.stopPropagation(); cancel(); }
      else if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); void save(); }
    });
    box.querySelector<HTMLElement>(".props-key")?.focus();
  }

  return { drawNodeProps };
}

function propsDl(obj: Record<string, unknown>, keys: string[], depth: number): string {
  return `<dl class="props-dl">${keys.map((k) => `
    <div class="props-row"><dt>${esc(k)}</dt><dd>${propValueHTML(k, obj[k], depth)}</dd></div>`)
    .join("")}</dl>`;
}

function propValueHTML(key: string, v: unknown, depth: number): string {
  const none = `<span class="hint">${esc(COPY.ui.common.none)}</span>`;
  if (v === null || v === undefined || v === "") return none;
  if (typeof v === "string") {
    return v.includes("\n") || v.length > 160
      ? `<div class="doc-render">${renderMarkdown(v)}</div>` : inlineCode(v);
  }
  if (typeof v === "number" || typeof v === "boolean")
    return `<span class="props-scalar">${esc(String(v))}</span>`;
  if (Array.isArray(v)) {
    if (v.length === 0) return none;
    const tag = key === "reads" ? "ol" : "ul";
    return `<${tag} class="props-list">${v.map((x) => `<li>${
      typeof x === "object" && x !== null ? propValueHTML("", x, depth + 1)
        : inlineCode(String(x))}</li>`).join("")}</${tag}>`;
  }
  if (typeof v === "object") {
    const o = v as Record<string, unknown>;
    const ks = Object.keys(o);
    if (ks.length === 0) return none;
    return depth >= 2
      ? `<pre class="props-json">${esc(JSON.stringify(o, null, 2))}</pre>`
      : propsDl(o, ks, depth + 1);
  }
  return esc(String(v));
}

function inlineCode(s: string): string {
  return esc(s).replace(/`([^`]+)`/g, "<code>$1</code>");
}
