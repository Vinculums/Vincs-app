import { api, canAdminHere, logError } from "./api";
import { COPY } from "./copy";
import { esc } from "./components";
import { closeChoiceMenu, toggleChoiceMenu } from "./choice-menu";

export async function reviewRows(): Promise<any[]> {
  try {
    const review = await api.typeReview();
    if (Array.isArray(review?.rows)) return review.rows;
  } catch (e) { logError("type-review.rows", e); }
  const res = await api.types("proposed");
  return (res?.types || []).filter((t: any) => t?.provenance === "ingest_proposed");
}

export async function proposedTypes(): Promise<{ types: any[] }> {
  return { types: await reviewRows() };
}

export async function mountTypeReview(host: HTMLElement, opts: { admin?: boolean; onChange?: (n: number) => void } = {}) {
  const C = COPY.ui.conv;
  const admin = opts.admin ?? await canAdminHere().catch(() => false);
  let current: any[] = [];

  async function drawRatify() {
    const hostEl = host;
    if (!hostEl) return;
    closeChoiceMenu();
    let types: any[] = [];
    try {
      ({ types } = await proposedTypes());
    } catch { hostEl.innerHTML = ""; return; }
    opts.onChange?.(types.length);
    current = types;
    hostEl.innerHTML = `
      <details class="conv-fold"${types.length ? " open" : ""}>
      <summary>${C.pending(types.length)}</summary>
      ${types.length === 0 ? `<p class="hint">${C.noPending}</p>` : `
        ${admin ? "" : `<p class="hint">${C.adminOnly}</p>`}
        <div class="sheet-list conv-review">${types.map((t, i) => `
          <div class="conv-row" data-row="${i}" data-name="${esc(t.name)}">
            <div class="conv-main">
              <span class="conv-name">${esc(t.name)}</span>
              <span class="conv-kind">${esc(t.kind === "edge" ? C.kindEdge : C.kindNode)}${t.rejected_before ? ` · ${esc(C.rejectedBefore)}` : ""}</span>
              <span class="hint conv-facts">${esc(facts(t))}</span>
            </div>
            ${admin ? `<div class="conv-acts">
              <button class="btn conv-more" type="button" data-act="more" data-name="${esc(t.name)}" aria-haspopup="menu" aria-expanded="false" aria-label="${esc(C.more)}" title="${esc(C.more)}">⋯</button>
            </div>
            <div class="conv-form" hidden></div>
            <p class="conv-err" role="alert" hidden></p>` : ""}
          </div>`).join("")}</div>`}</details>`;
    hostEl.querySelectorAll<HTMLElement>("[data-act]").forEach((b) =>
      b.addEventListener("click", () => act(b.dataset.act!, b.dataset.name!, b)));
  }

  function facts(t: any): string {
    const label: Record<string, string> = { person: C.path.person, sync: C.path.sync, pack: C.path.pack,
      import: C.path.import, template: C.path.template };
    const paths = (t.created_by_path ? [t.created_by_path] : t.paths || []).map((p: string) => label[p.split(":")[0]] || p);
    const parts = [paths.length ? C.came([...new Set(paths)].join(", ")) : C.cameUnknown];
    if (t.first_seen) parts.push(C.firstSeen(String(t.first_seen).slice(0, 10)));
    parts.push(C.uses(Number(t.count ?? t.entities ?? 0)));
    const similar = similarTo(t);
    if (similar.length) parts.push(C.near(similar.join(", ")));
    return parts.join(" · ");
  }

  function similarTo(t: any): string[] {
    const s = t.similar_to ?? t.nearest ?? [];
    return (Array.isArray(s) ? s : [s]).map((x: any) => String(x?.name ?? x)).filter(Boolean);
  }

  function rowOf(btn: HTMLElement): HTMLElement | null {
    return btn.closest<HTMLElement>(".conv-row");
  }

  function showError(row: HTMLElement | null, e: unknown) {
    const err = row?.querySelector<HTMLElement>(".conv-err");
    if (!err) return;
    const detail = e instanceof Error && e.message ? ` (${e.message})` : "";
    err.textContent = C.failed + detail;
    err.hidden = false;
  }

  function busy(row: HTMLElement | null, on: boolean) {
    row?.querySelectorAll<HTMLButtonElement>(".conv-acts button, .conv-form button").forEach((b) => { b.disabled = on; });
  }

  async function run(row: HTMLElement | null, work: () => Promise<any>): Promise<any> {
    const err = row?.querySelector<HTMLElement>(".conv-err");
    if (err) err.hidden = true;
    busy(row, true);
    try {
      const res = await work();
      if (res && res.ok === false) throw new Error(res.error || "");
      await drawRatify();
      return res;
    } catch (e) {
      logError("type-review.action", e);
      busy(row, false);
      showError(row, e);
      return undefined;
    }
  }

  function openForm(row: HTMLElement, fields: { cls: string; label: string; value?: string }[],
                    submit: (values: string[]) => void, prompt = "", saveLabel = C.save) {
    const form = row.querySelector<HTMLElement>(".conv-form");
    const acts = row.querySelector<HTMLElement>(".conv-acts");
    if (!form) return;
    form.innerHTML = `${prompt ? `<span class="conv-ask">${esc(prompt)}</span>` : ""}${fields.map((f) => `<input class="conv-input ${f.cls}" value="${esc(f.value || "")}" placeholder="${esc(f.label)}" aria-label="${esc(f.label)}" />`).join("")}
      <button class="btn" type="button" data-form="cancel">${esc(C.cancel)}</button>
      <button class="btn btn-primary" type="button" data-form="save">${esc(saveLabel)}</button>`;
    form.hidden = false;
    if (acts) acts.hidden = true;
    const inputs = [...form.querySelectorAll<HTMLInputElement>(".conv-input")];
    const cancel = () => {
      form.hidden = true; form.innerHTML = "";
      if (acts) acts.hidden = false;
      row.querySelector<HTMLElement>(".conv-err")?.setAttribute("hidden", "");
    };
    const save = () => {
      const values = inputs.map((i) => i.value.trim());
      const empty = inputs.findIndex((_, k) => !values[k]);
      if (empty >= 0) { inputs[empty].focus(); showError(row, new Error(C.needValue)); return; }
      submit(values);
    };
    form.querySelector<HTMLElement>("[data-form=cancel]")!.addEventListener("click", cancel);
    form.querySelector<HTMLElement>("[data-form=save]")!.addEventListener("click", save);
    inputs.forEach((i) => i.addEventListener("keydown", (e) => {
      if (e.key === "Enter") { e.preventDefault(); save(); }
      if (e.key === "Escape") { e.preventDefault(); cancel(); }
    }));
    if (inputs[0]) { inputs[0].focus(); inputs[0].select(); }
    else form.querySelector<HTMLElement>("[data-form=cancel]")!.focus();
  }

  function startMerge(name: string, row: HTMLElement) {
    const near = similarTo(current.find((t) => t.name === name) || {})[0] || "";
    openForm(row, [{ cls: "conv-into", label: C.mergeAsk, value: near }, { cls: "conv-why", label: C.mergeWhy }],
      async ([into, why]) => {
        const res = await run(row, () => api.typeMerge(name, into, why));
        if (res !== undefined) mergeNote(res, name, into);
      });
  }

  function startRename(name: string, row: HTMLElement) {
    openForm(row, [{ cls: "conv-rename", label: C.renameAsk, value: name }], ([next]) => {
      if (next === name) { drawRatify(); return; }
      run(row, () => api.typeRename(name, next));
    });
  }

  function startUnmerge(decision: string, row: HTMLElement) {
    openForm(row, [{ cls: "conv-why", label: C.unmergeWhy }], ([why]) => {
      run(row, () => api.typeUnmerge(decision, why));
    });
  }

  function startRetire(name: string, row: HTMLElement) {
    openForm(row, [], () => {
      run(row, () => api.typeReject(name));
    }, C.retireAsk(name), C.retire);
  }

  function mergeNote(res: any, name: string, into: string) {
    const hostEl = host;
    if (!hostEl) return;
    const note = document.createElement("p");
    note.className = "hint conv-merged";
    note.setAttribute("role", "status");
    if (!res?.executed) { note.textContent = C.mergeFailed; hostEl.prepend(note); return; }
    note.textContent = C.merged(name, into) + " ";
    const undo = document.createElement("button");
    undo.className = "btn";
    undo.textContent = C.undo;
    undo.addEventListener("click", async () => {
      undo.setAttribute("disabled", "true");
      try {
        await api.typeUnmerge(res.decision, C.undoWhy);
        await drawRatify();
      } catch (e) {
        logError("type-review.unmerge", e);
        undo.removeAttribute("disabled");
        note.textContent = C.failed + (e instanceof Error && e.message ? ` (${e.message})` : "") + " ";
        note.appendChild(undo);
      }
    });
    note.appendChild(undo);
    hostEl.prepend(note);
  }

  function act(kind: string, name: string, btn: HTMLElement) {
    const row = rowOf(btn);
    if (!row) return;
    if (kind !== "more") return;
    const t = current.find((x) => x.name === name);
    const choices = [{ value: "rename", label: C.rename }];
    if (t?.kind !== "edge") choices.push({ value: "merge", label: C.merge });
    if (t?.merge_decision) choices.push({ value: "unmerge", label: C.unmerge });
    choices.push({ value: "retire", label: C.retire });
    toggleChoiceMenu(btn, { label: C.more, choices, current: "", width: 10, choose: (v) => {
      if (v === "rename") startRename(name, row);
      if (v === "merge") startMerge(name, row);
      if (v === "unmerge") startUnmerge(String(t.merge_decision), row);
      if (v === "retire") startRetire(name, row);
    } });
  }

  await drawRatify();
}
