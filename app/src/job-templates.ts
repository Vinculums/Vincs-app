import { call } from "./api-transport";
import { cfg } from "./api-config";
import { COPY } from "./copy";
import { esc } from "./components";
import { addable, pick, readApply, readTemplates, type ApplyOutcome, type TemplateList } from "./job-templates-model";

export const templatesApi = {
  list: async (): Promise<TemplateList> => {
    try { return readTemplates(await call("/templates", undefined, undefined, { team: null })); }
    catch { return readTemplates(null); }
  },
  apply: async (template: string, team: string): Promise<ApplyOutcome> => {
    try { return readApply(await call("/template/apply", undefined, { owner: cfg.owner, template, lang: cfg.lang }, { team: team || null })); }
    catch { return { state: "failed" }; }
  },
};

export function outcomeText(o: ApplyOutcome): string {
  const U = COPY.ui.settingsUi;
  return o.state === "applied" ? U.templateApplied(o.created, o.skipped)
    : o.state === "present" ? U.templateAlreadyThere : U.templateApplyFailed;
}

export function templateOptions(list: TemplateList, chosen: string, name: string, disabled: boolean): string {
  return list.rows.map((t) => `<label class="tpl-opt">
      <input type="radio" name="${name}" value="${esc(t.id)}" ${t.id === chosen ? "checked" : ""} ${disabled ? "disabled" : ""}>
      <span class="tpl-opt-text"><span class="tpl-opt-label">${esc(pick(t.label, cfg.lang))}</span>
      <span class="tpl-opt-line">${esc(pick(t.line, cfg.lang))}</span></span></label>`).join("");
}

export function mountAddTemplate(el: HTMLElement, team: string): () => void {
  const U = COPY.ui.settingsUi;
  let alive = true, busy = false, chosen = "", said = "", bad = false;
  let list: TemplateList | null = null;
  function paint() {
    if (!alive || !el.isConnected) return;
    const ready = list?.ok === true;
    el.innerHTML = `<p class="set-row-title">${esc(U.templateAddTitle)}</p>
      <p class="hint">${esc(U.templateAddHint)}</p>
      ${!list ? `<p class="hint" id="tpl-add-loading">${esc(COPY.ui.lnb.loading)}</p>` : ready
        ? `<div class="tpl-opts" role="radiogroup" aria-label="${esc(U.templateLabel)}" id="tpl-add-list">${templateOptions(list, chosen, "tpl-add", busy)}</div>
           <p><button class="btn" id="tpl-add-go" type="button" ${busy || !chosen ? "disabled" : ""}>${esc(U.templateAdd)}</button></p>` : ""}
      <p class="hint" id="tpl-add-status" role="${bad ? "alert" : "status"}" aria-live="polite">${esc(said)}</p>`;
    el.querySelectorAll<HTMLInputElement>('input[name="tpl-add"]').forEach((r) => r.addEventListener("change", () => {
      chosen = r.value; said = ""; bad = false; paint();
    }));
    el.querySelector("#tpl-add-go")?.addEventListener("click", async () => {
      if (busy || !chosen) return;
      busy = true; said = U.templateApplying; bad = false; paint();
      const o = await templatesApi.apply(chosen, team);
      busy = false; said = outcomeText(o); bad = o.state === "failed"; paint();
    });
  }
  paint();
  void templatesApi.list().then((l) => {
    list = addable(l); chosen = "";
    if (!l.ok || !list.rows.length) { said = U.templateListFailedAdd; bad = true; }
    paint();
  });
  return () => { alive = false; };
}
