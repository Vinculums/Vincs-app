import { spaceName } from "../api";
import { COPY } from "../copy";
import { esc } from "../components";
import { icon } from "../icons";
import { pushLayer } from "../keys";
import { isAgentRoleId } from "../agent-roster";
import { absoluteViewUrl } from "../view-url";
import type { N3 } from "./view-host";

export type AskItem = { name: string; sub: string; body: string; url: string };

export const SHARE_DEPTH = 2;

export const chev = (dir: "down" | "right") =>
  `<span class="row-chev row-chev--${dir}" aria-hidden="true">${icon("chevron-left", 12)}</span>`;

export function askRowHTML(): string {
  const V = COPY.ui.viewx;
  return `<div class="card-row card-row--static ask-row">
        <span class="row-name">${V.cardAsk}</span>
        <button type="button" class="card-ctl js-ask" aria-expanded="false"
                aria-haspopup="menu">${V.cardAskCopy}${chev("down")}</button>
      </div>`;
}
export function nodeAskItems(nd: N3, deg: number, docs: number): AskItem[] {
  const V = COPY.ui.viewx;
  const at = (depth: number) => absoluteViewUrl({ kind: "node", id: nd.id }, { depth }, spaceName());
  const items: AskItem[] = [
    { name: V.askExplain, sub: V.askExplainSub, body: V.askExplainBody, url: at(1) },
    { name: V.askCompare, sub: V.askCompareSub(deg), body: V.askCompareBody, url: at(SHARE_DEPTH) },
    { name: V.askDocs, sub: V.askDocsSub(docs), body: V.askDocsBody, url: at(1) },
  ];
  if (isAgentRoleId(nd.id)) {
    items.unshift({ name: V.askRole, sub: V.askRoleSub, body: V.askRoleBody, url: at(1) });
  }
  return items;
}
export function docAskItems(docId: string): AskItem[] {
  const V = COPY.ui.viewx;
  const url = absoluteViewUrl({ kind: "doc", id: docId }, {}, spaceName());
  return [
    { name: V.askDocSum, sub: V.askDocSumSub, body: V.askDocSumBody, url },
    { name: V.askDocConcepts, sub: V.askDocConceptsSub, body: V.askDocConceptsBody, url },
    { name: V.askDocCheck, sub: V.askDocCheckSub, body: V.askDocCheckBody, url },
  ];
}

let current: AbortController | null = null;

export function wireAsk(scope: HTMLElement, alive: () => boolean,
                        build: (deg: number, docs: number) => AskItem[]):
                        (deg: number, docs: number) => void {
  const V = COPY.ui.viewx;
  const trigger = scope.querySelector<HTMLButtonElement>(".js-ask");
  if (!trigger) return () => {};
  current?.abort();
  document.getElementById("ask-menu-live")?.remove();
  const owner = new AbortController();
  current = owner;
  const menu = document.createElement("div");
  menu.id = "ask-menu-live";
  menu.className = "card-menu";
  menu.setAttribute("role", "menu");
  menu.hidden = true;
  document.body.appendChild(menu);

  const label = (s: string) => {
    if (trigger.firstChild) trigger.replaceChild(document.createTextNode(s), trigger.firstChild);
  };
  let layer: (() => void) | null = null;
  let outside: AbortController | null = null;
  const close = () => {
    menu.hidden = true; trigger.setAttribute("aria-expanded", "false");
    outside?.abort(); outside = null;
    layer?.(); layer = null;
  };
  owner.signal.addEventListener("abort", () => { close(); menu.remove(); });
  const onDocClick = (e: Event) => {
    if (!alive()) { owner.abort(); return; }
    if (!(e.target as HTMLElement).closest(".js-ask,#ask-menu-live")) close();
  };
  const place = () => {
    const r = trigger.getBoundingClientRect();
    const w = 246, gap = 6;
    menu.style.left = `${Math.max(8, Math.min(r.right - w, window.innerWidth - w - 8))}px`;
    const below = window.innerHeight - r.bottom;
    menu.style.top = below > 160 || r.top < 170
      ? `${r.bottom + gap}px` : `${Math.max(8, r.top - gap - menu.offsetHeight)}px`;
  };
  trigger.addEventListener("click", () => {
    if (!menu.hidden) { close(); return; }
    menu.hidden = false;
    place();
    trigger.setAttribute("aria-expanded", "true");
    layer ??= pushLayer({ menu: true, alive: () => menu.isConnected && !menu.hidden && trigger.isConnected,
      escape: () => { close(); trigger.focus(); } });
    if (!outside) {
      outside = new AbortController();
      document.addEventListener("click", onDocClick, { signal: outside.signal });
    }
  }, { signal: owner.signal });

  return (deg: number, docs: number) => {
    const items = build(deg, docs);
    menu.innerHTML = items.map((it, i) => `
      <button type="button" role="menuitem" class="menu-item" data-i="${i}">
        <span class="menu-name">${esc(it.name)}</span>
        <span class="menu-sub">${esc(it.sub)}</span>
      </button>`).join("");
    menu.querySelectorAll<HTMLElement>(".menu-item").forEach((b) =>
      b.addEventListener("click", () => {
        const it = items[Number(b.dataset.i)];
        label(V.copyLinkDone);
        window.setTimeout(() => label(V.cardAskCopy), 1400);
        close();
        void navigator.clipboard.writeText(`${it.body} ${it.url}`)
          .catch(() => label(V.copyLinkFail));
      }));
  };
}
