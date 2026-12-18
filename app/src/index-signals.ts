import { COPY } from "./copy";
import { esc } from "./components";
import { indexMigrating } from "./api";

let notice: HTMLElement | null = null;

function show(): void {
  if (notice) return;
  notice = document.createElement("div");
  notice.className = "index-notice";
  notice.setAttribute("role", "status");
  notice.innerHTML = `<span>${esc(COPY.searchIndex.migrating)}</span>`;
  document.body.appendChild(notice);
}

function hide(): void {
  notice?.remove();
  notice = null;
}

export function mountIndexSignals(): void {
  addEventListener("vinc:index-migrating", show);
  addEventListener("vinc:index-ready", hide);
  if (indexMigrating()) show();
}
