import { COPY } from "./copy";
import { esc } from "./components";
import { listLines } from "./role-fields";

export const RETIRED_TOOLS = "disallowed_tools";

export function retiredToolsHtml(id: string, stored: unknown, label: string, readOnly: boolean): string {
  const tools = listLines(stored);
  if (!tools.length) return "";
  const M = COPY.ui.procedure;
  return `<div class="pe-field pe-retired" id="${id}"><span class="pe-label">${esc(label)}</span>
    <ul class="pe-retired-list">${tools.map((t) => `<li><code>${esc(t)}</code></li>`).join("")}</ul>
    <p class="hint">${esc(M.retiredTools)}</p>
    ${readOnly ? "" : `<button class="btn btn-ghost" type="button" data-retire>${esc(M.retiredToolsRemove)}</button>`}
    <p class="hint pe-retired-gone" hidden>${esc(M.retiredToolsRemoved)}</p></div>`;
}

export function wireRetiredTools(host: HTMLElement, id: string, onChange?: () => void): void {
  const box = host.querySelector<HTMLElement>(`#${id}`);
  box?.querySelector("[data-retire]")?.addEventListener("click", () => {
    box.dataset.removed = "1";
    box.querySelector<HTMLElement>(".pe-retired-list")!.hidden = true;
    box.querySelector<HTMLElement>("[data-retire]")!.hidden = true;
    box.querySelector<HTMLElement>(".pe-retired-gone")!.hidden = false;
    onChange?.();
  });
}

export const retiredToolsRemoved = (host: HTMLElement, id: string): boolean =>
  host.querySelector<HTMLElement>(`#${id}`)?.dataset.removed === "1";
