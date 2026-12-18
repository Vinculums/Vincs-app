import { api, canWriteHere, cfg } from "./api";
import { proposedTypes } from "./type-review";
import { COPY } from "./copy";
import { esc, sheetActions } from "./components";

const GEN_START = /^<!--\s*vinc:generated start\b.*-->\s*$/;
const GEN_END = /^<!--\s*vinc:generated end\s*-->\s*$/;

function splitConventions(text: string): [string, string, string] | null {
  const lines = (text || "").replace(/\r\n/g, "\n").split("\n");
  const s = lines.findIndex((l) => GEN_START.test(l));
  const e = lines.findIndex((l) => GEN_END.test(l));
  if (s < 0 || e < 0 || e < s) return null;
  if (lines.filter((l) => GEN_START.test(l)).length !== 1) return null;
  return [lines.slice(0, s).join("\n"), lines.slice(s, e + 1).join("\n"),
          lines.slice(e + 1).join("\n")];
}

export const TYPES_REVIEW = "#home/types/review";

export function openConventions() {
  void import("./surfaces/settings").then((m) => m.openSettings("graphmd"));
}

export async function mountConventions(host: HTMLElement, sheet: { body: HTMLElement; foot: HTMLElement; close: () => void }) {
  const C = COPY.ui.conv;
  host.innerHTML = `<p class="hint">${C.loading}</p>`;

  let text = "";
  let docId = "";
  let savedText = "";
  let busy = false;
  const writable = await canWriteHere().catch(() => true);

  async function draw() {
    if (!host.isConnected) return;
    if (!writable) {
      host.innerHTML = `<p class="hint">${esc(COPY.ui.settingsUi.readOnlySpace)}</p>
        <pre class="conv-gen" aria-readonly="true">${esc(text)}</pre>
        <div id="conv-ratify"></div>`;
      sheet.foot.innerHTML = "";
      await drawReviewLink();
      return;
    }
    const parts = splitConventions(text);
    const broken = parts === null;
    const [head, gen, tail] = parts || [text, "", ""];
    host.innerHTML = `
      <div class="conv">
        ${broken ? `<p class="hint conv-warn">${C.broken}</p>` : ""}
        <label class="hint" for="conv-head">${C.prose}</label>
        <textarea id="conv-head" class="conv-ta conv-ta-main" spellcheck="false">${esc(head)}</textarea>
        ${broken ? "" : `
          <details class="conv-fold">
            <summary>${C.generated}</summary>
            <pre class="conv-gen" aria-readonly="true">${esc(gen)}</pre>
            <textarea id="conv-tail" class="conv-ta" spellcheck="false" aria-label="${esc(C.proseAfter)}">${esc(tail)}</textarea>
          </details>`}
        <div id="conv-ratify"></div>
      </div>`;
    sheet.foot.innerHTML = sheetActions(
      { id: "conv-save", label: C.save },
      { id: "conv-rebuild", label: C.rebuild })
      + '<span class="hint" id="conv-status" role="status" aria-live="polite"></span>';

    savedText = compose();
    host.querySelectorAll<HTMLTextAreaElement>(".conv-ta").forEach((input) =>
      input.addEventListener("input", () => status(compose() === savedText ? "" : C.unsaved)));

    sheet.foot.querySelector<HTMLElement>("#conv-save")!.addEventListener("click", save);
    sheet.foot.querySelector<HTMLElement>("#conv-rebuild")!.addEventListener("click", rebuild);
    await drawReviewLink();
  }

  function status(message: string) {
    if (!host.isConnected) return;
    const line = sheet.foot.querySelector<HTMLElement>("#conv-status");
    if (line) line.textContent = message;
  }

  function setBusy(value: boolean) {
    busy = value;
    if (!host.isConnected) return;
    sheet.foot.querySelectorAll<HTMLButtonElement>("#conv-save, #conv-rebuild")
      .forEach((button) => { button.disabled = value; });
  }

  function compose(): string {
    const head = host.querySelector<HTMLTextAreaElement>("#conv-head")?.value ?? "";
    const gen = host.querySelector<HTMLElement>(".conv-gen")?.textContent ?? "";
    const tail = host.querySelector<HTMLTextAreaElement>("#conv-tail")?.value ?? "";
    return gen ? `${head}\n${gen}\n${tail}`.replace(/\n{3,}/g, "\n\n") : head;
  }

  async function put(snapshot = compose()): Promise<boolean> {
    if (!docId) return false;
    const res = await api.docPut(cfg.owner, snapshot, docId, "GRAPH.md",
                                 undefined, "vinc:conventions");
    return !!res.executed;
  }

  async function save() {
    if (busy) return;
    const snapshot = compose();
    setBusy(true);
    status(C.saving);
    try {
      if (await put(snapshot)) {
        savedText = snapshot;
        status(compose() === savedText ? C.saved : C.unsaved);
      } else status(C.saveFailed);
    } catch { status(C.saveFailed); }
    finally { setBusy(false); }
  }

  async function rebuild() {
    if (busy) return;
    setBusy(true);
    status(C.saving);
    host.querySelectorAll<HTMLTextAreaElement>(".conv-ta").forEach((input) => { input.readOnly = true; });
    let didSave = false;
    try {
      if (!await put()) { status(C.saveFailed); return; }
      didSave = true;
      savedText = compose();
      const res = await api.conventionsBuild(cfg.owner);
      if (res?.executed && res.text) { text = res.text; await draw(); status(C.saved); }
      else status(C.rebuildFailed);
    } catch { status(didSave ? C.rebuildFailed : C.saveFailed); }
    finally {
      host.querySelectorAll<HTMLTextAreaElement>(".conv-ta").forEach((input) => { input.readOnly = false; });
      setBusy(false);
    }
  }

  async function drawReviewLink() {
    const hostEl = host.querySelector<HTMLElement>("#conv-ratify");
    if (!hostEl) return;
    let n = 0;
    try { n = (await proposedTypes()).types.length; } catch { hostEl.innerHTML = ""; return; }
    if (!host.isConnected) return;
    const T = COPY.ui.types;
    hostEl.innerHTML = `<p class="hint conv-review-link">${esc(C.pending(n))}
      <button type="button" class="btn btn-quiet" id="conv-open-types">${esc(T.openReview)}</button></p>`;
    hostEl.querySelector<HTMLElement>("#conv-open-types")!.addEventListener("click", () => {
      sheet.close();
      location.hash = TYPES_REVIEW;
    });
  }

  try {
    const res = await api.conventions(cfg.owner);
    text = res?.text || "";
    docId = res?.doc_id || "";
  } catch {
    host.innerHTML = `<p class="hint">${C.loadFailed}</p>`;
    return;
  }
  await draw();
}

