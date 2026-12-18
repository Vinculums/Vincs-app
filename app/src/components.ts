import { stateDot } from "./icons";
import { COPY } from "./copy";
import { temporalEntries } from "./search-temporal";
import { popIn, popOut, fadeIn, fadeOut } from "./motion";
import { loaderTrack } from "./vinc-loaders.js";
import { closeMenuLayers, escapeTop, pushLayer, restWhile } from "./keys";
import { LAYER_SELECTOR, MENU_OPENER_SELECTOR, menuOpenIn, openLayerIn, topLayerOf } from "./layers";
import { keywordOnly } from "./search-arms";

restWhile(() => openLayerIn(document));

window.addEventListener("keydown", (e) => {
  if (e.key !== "Escape" || !escapeTop()) return;
  e.preventDefault();
  e.stopImmediatePropagation();
}, true);

function inClientArea(el: HTMLElement, e: PointerEvent | MouseEvent): boolean {
  const r = el.getBoundingClientRect();
  return e.clientX - r.left < el.clientWidth && e.clientY - r.top < el.clientHeight;
}

export function wireScrimDismiss(scrim: HTMLElement, close: () => void): void {
  let armed = false;
  scrim.addEventListener("pointerdown", (e) => {
    armed = e.target === scrim && inClientArea(scrim, e);
  });
  scrim.addEventListener("click", (e) => {
    if (armed && e.target === scrim) close();
    armed = false;
  });
}

type Keep = Element | null | undefined | (() => Element | null | undefined);
export function wireOutsideDismiss(panel: HTMLElement, close: () => void,
                                   ...keep: Keep[]): () => void {
  const onDown = (e: PointerEvent) => {
    const t = e.target as Node | null;
    if (!t || panel.hidden) return;
    if (panel.contains(t)
        || keep.some((k) => (typeof k === "function" ? k() : k)?.contains(t))) return;
    close();
  };
  document.addEventListener("pointerdown", onDown, true);
  return () => document.removeEventListener("pointerdown", onDown, true);
}

export function header(_iconName: string, title: string, meta: string,
                       cta = ""): string {
  return `
    <header class="surface-header">
      <div class="surface-title">
        <div>
          <h1>${title}</h1>
          <p class="hint surface-meta">${meta}</p>
        </div>
      </div>
      ${cta}
    </header>`;
}

export type SheetHandle = {
  el: HTMLElement;
  body: HTMLElement;
  foot: HTMLElement;
  close: () => void;
  readonly closed?: boolean;
};

export const esc = (s: unknown): string => String(s ?? "").replace(/[&<>"]/g, (c) =>
  c === "&" ? "&amp;" : c === "<" ? "&lt;" : c === ">" ? "&gt;" : "&quot;");

const FOCUSABLE = "a[href], button:not([disabled]), input:not([disabled]):not([type=\"hidden\"]), "
  + "select:not([disabled]), textarea:not([disabled]), summary, [contenteditable=\"true\"], "
  + "[tabindex]:not([tabindex=\"-1\"])";

function focusablesIn(root: HTMLElement): HTMLElement[] {
  return [...root.querySelectorAll<HTMLElement>(FOCUSABLE)].filter((el) =>
    !el.closest("[inert]") && !el.closest("[hidden]") && el.getClientRects().length > 0);
}

function closeMenus(): void {
  closeMenuLayers();
  if (!menuOpenIn(document)) return;
  document.querySelectorAll<HTMLElement>(MENU_OPENER_SELECTOR).forEach((b) => b.click());
}

const shownLayers = new WeakMap<HTMLElement, { on: boolean }>();
export function layerWhileShown(el: HTMLElement, escape: () => void): void {
  const st = shownLayers.get(el) ?? { on: false };
  shownLayers.set(el, st);
  if (st.on) return;
  st.on = true;
  pushLayer({ menu: true, escape, alive: () => {
    const shown = el.isConnected && !el.hidden;
    if (!shown) st.on = false;
    return shown;
  } });
}

function trapFocus(scrim: HTMLElement, box: HTMLElement): () => void {
  const onKey = (e: KeyboardEvent) => {
    if (e.key !== "Tab") return;
    const top = topLayerOf(document.querySelectorAll<HTMLElement>(LAYER_SELECTOR));
    let within = box;
    if (top !== scrim) {
      const scrims = document.querySelectorAll(".sheet-scrim");
      if (!top || top.matches(".sheet-scrim") || scrims[scrims.length - 1] !== scrim) return;
      within = top;
    }
    const items = focusablesIn(within);
    const at = document.activeElement as HTMLElement | null;
    if (!items.length) { if (within === box) { e.preventDefault(); box.focus(); } return; }
    const first = items[0], last = items[items.length - 1];
    const inside = !!at && within.contains(at);
    if (e.shiftKey && (!inside || at === first || at === within)) { e.preventDefault(); last.focus(); }
    else if (!e.shiftKey && (!inside || at === last)) { e.preventDefault(); first.focus(); }
  };
  document.addEventListener("keydown", onKey, true);
  return () => document.removeEventListener("keydown", onKey, true);
}

function returnFocus(scrim: HTMLElement, to: Element | null): void {
  const at = document.activeElement;
  if (at && at !== document.body && !scrim.contains(at)) return;
  if (to instanceof HTMLElement && to.isConnected && !to.closest("[inert]")) to.focus({ preventScroll: true });
}

export function openSheet(opts: {
  title: string; subtitle?: string;
  size?: "action" | "write" | "browse" | "panel";
  onClose?: () => void;
  bare?: boolean;
  mustChoose?: boolean;
}): SheetHandle {
  closeMenus();
  const opener = document.activeElement;
  const el = document.createElement("div");
  el.className = "sheet-scrim";
  el.innerHTML = `
    <div class="sheet" role="dialog" aria-modal="true" tabindex="-1"
         aria-label="${esc(opts.title)}" data-size="${opts.size || "action"}">
      <div class="sheet-head">
        <div class="sheet-titles">
          ${opts.bare ? "" : `<h2>${esc(opts.title)}</h2>`}
          ${opts.subtitle ? `<p class="hint">${esc(opts.subtitle)}</p>` : ""}
        </div>
        <button class="rail-x sheet-x" aria-label="${esc(COPY.ui.settingsUi.close)}">✕</button>
      </div>
      <div class="sheet-body"></div>
      <div class="sheet-foot"></div>
    </div>`;
  document.body.appendChild(el);
  const sheetEl = el.querySelector<HTMLElement>(".sheet")!;
  fadeIn(el);
  popIn(sheetEl);
  sheetEl.focus({ preventScroll: true });
  const untrap = trapFocus(el, sheetEl);
  const release = pushLayer({ alive: () => el.isConnected, escape: opts.mustChoose ? undefined : () => close() });
  let closed = false;
  const close = () => {
    if (closed) return;
    closed = true;
    untrap();
    release();
    returnFocus(el, opener);
    void Promise.all([popOut(sheetEl), fadeOut(el)]).then(() => {
      el.remove();
      opts.onClose?.();
    });
  };
  if (!opts.mustChoose) {
    wireScrimDismiss(el, close);
    el.querySelector(".sheet-x")!.addEventListener("click", close);
  } else {
    el.querySelector<HTMLElement>(".sheet-x")!.hidden = true;
  }
  return {
    el,
    body: el.querySelector<HTMLElement>(".sheet-body")!,
    foot: el.querySelector<HTMLElement>(".sheet-foot")!,
    close,
    get closed() { return closed; },
  };
}


export function sheetProgress(label: string): string {
  return `<div class="sheet-progress">${loaderTrack(label)}</div>`;
}

export function sheetActions(primary: { id: string; label: string; danger?: boolean },
                             secondary?: { id: string; label: string },
                             extra?: { id: string; label: string }): string {
  return `${extra ? `<button class="btn sheet-extra" id="${extra.id}">${extra.label}</button>` : ""}
    <span class="sheet-gap"></span>
    ${secondary ? `<button class="btn" id="${secondary.id}">${secondary.label}</button>` : ""}
    <button class="btn ${primary.danger ? "btn-danger" : "btn-primary"}" id="${primary.id}">${primary.label}</button>`;
}

type MenuItem = { label: string; run: () => void; danger?: boolean };

let closeContextMenu: ((refocus: boolean) => void) | null = null;

export function openContextMenu(x: number, y: number, items: MenuItem[]) {
  closeContextMenu?.(false);
  const opener = document.activeElement;
  const el = document.createElement("div");
  el.className = "ctx-menu";
  el.setAttribute("role", "menu");
  el.innerHTML = items.map((it, i) =>
    `<button class="ctx-item${it.danger ? " ctx-danger" : ""}" role="menuitem" data-i="${i}">${esc(it.label)}</button>`).join("");
  document.body.appendChild(el);
  const r = el.getBoundingClientRect();
  el.style.left = `${Math.min(x, window.innerWidth - r.width - 8)}px`;
  el.style.top = `${Math.min(y, window.innerHeight - r.height - 8)}px`;
  const close = (refocus: boolean) => {
    if (closeContextMenu !== close) return;
    closeContextMenu = null;
    const inside = el.contains(document.activeElement);
    el.remove();
    release();
    document.removeEventListener("mousedown", onOut, true);
    if (refocus && (inside || document.activeElement === document.body)
        && opener instanceof HTMLElement && opener.isConnected) opener.focus({ preventScroll: true });
  };
  closeContextMenu = close;
  const release = pushLayer({ alive: () => el.isConnected, escape: () => close(true), menu: true });
  const onOut = (e: MouseEvent) => { if (!el.contains(e.target as Node)) close(false); };
  document.addEventListener("mousedown", onOut, true);
  el.querySelectorAll<HTMLElement>(".ctx-item").forEach((b) =>
    b.addEventListener("click", () => { const it = items[Number(b.dataset.i)]; close(true); it.run(); }));
  el.querySelector<HTMLElement>(".ctx-item")?.focus();
}

function wireDialogMotion(el: HTMLElement, dismiss: () => void): (then: () => void) => void {
  const sheetEl = el.querySelector<HTMLElement>(".sheet")!;
  closeMenus();
  const opener = document.activeElement;
  fadeIn(el);
  popIn(sheetEl);
  wireScrimDismiss(el, dismiss);
  sheetEl.tabIndex = -1;
  const untrap = trapFocus(el, sheetEl);
  const release = pushLayer({ alive: () => el.isConnected, escape: dismiss });
  let closed = false;
  return (then) => {
    if (closed) return;
    closed = true;
    untrap();
    release();
    returnFocus(el, opener);
    void Promise.all([popOut(sheetEl), fadeOut(el)]).then(() => { el.remove(); then(); });
  };
}

export function confirmDestructive(message: string, confirmLabel: string,
                                   cancelLabel: string): Promise<boolean> {
  return new Promise((resolve) => {
    const el = document.createElement("div");
    el.className = "sheet-scrim sheet-center";
    el.innerHTML = `
      <div class="sheet" role="alertdialog" aria-modal="true">
        <div class="sheet-body" style="padding-top:var(--space-4,1rem)">
          <p style="margin:0">${message}</p>
        </div>
        <div class="sheet-foot">
          <span class="sheet-gap"></span>
          <button class="btn" id="cd-no">${cancelLabel}</button>
          <button class="btn btn-danger" id="cd-yes">${confirmLabel}</button>
        </div>
      </div>`;
    document.body.appendChild(el);
    const close = wireDialogMotion(el, () => done(false));
    const done = (v: boolean) => close(() => resolve(v));
    el.querySelector("#cd-no")!.addEventListener("click", () => done(false));
    el.querySelector("#cd-yes")!.addEventListener("click", () => done(true));
    (el.querySelector("#cd-no") as HTMLButtonElement).focus();
  });
}

export function showNotice(message: string, okLabel: string): Promise<void> {
  return new Promise((resolve) => {
    const el = document.createElement("div");
    el.className = "sheet-scrim sheet-center";
    el.innerHTML = `
      <div class="sheet" role="alertdialog" aria-modal="true">
        <div class="sheet-body" style="padding-top:var(--space-4,1rem)">
          <p style="margin:0">${esc(message)}</p>
        </div>
        <div class="sheet-foot">
          <span class="sheet-gap"></span>
          <button class="btn" id="nt-ok">${esc(okLabel)}</button>
        </div>
      </div>`;
    document.body.appendChild(el);
    const close = wireDialogMotion(el, () => done());
    const done = () => close(() => resolve());
    el.querySelector("#nt-ok")!.addEventListener("click", () => done());
    (el.querySelector("#nt-ok") as HTMLButtonElement).focus();
  });
}

export function promptText(title: string, initial: string, confirmLabel: string,
                           cancelLabel: string,
                           extraLabel?: string): Promise<string | null> {
  return new Promise((resolve) => {
    const el = document.createElement("div");
    el.className = "sheet-scrim sheet-center";
    el.innerHTML = `
      <div class="sheet" role="dialog" aria-modal="true">
        <div class="sheet-body" style="padding-top:var(--space-4,1rem)">
          <p style="margin:0 0 .6rem">${esc(title)}</p>
          <input id="pt-in" class="rail-filter" style="margin:0" value="${esc(initial)}"/>
        </div>
        <div class="sheet-foot">
          ${extraLabel ? `<button class="btn" id="pt-x">${esc(extraLabel)}</button>` : ""}
          <span class="sheet-gap"></span>
          <button class="btn" id="pt-no">${esc(cancelLabel)}</button>
          <button class="btn btn-primary" id="pt-yes">${esc(confirmLabel)}</button>
        </div>
      </div>`;
    document.body.appendChild(el);
    const input = el.querySelector<HTMLInputElement>("#pt-in")!;
    const close = wireDialogMotion(el, () => done(null));
    const done = (v: string | null) => {
      document.removeEventListener("keydown", onKey);
      close(() => resolve(v));
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Enter" && document.activeElement === input) { e.preventDefault(); done(input.value.trim()); }
    };
    document.addEventListener("keydown", onKey);
    el.querySelector("#pt-no")!.addEventListener("click", () => done(null));
    el.querySelector("#pt-x")?.addEventListener("click", () => done(""));
    el.querySelector("#pt-yes")!.addEventListener("click", () => done(input.value.trim()));
    input.focus();
    input.select();
  });
}

export type ArmsNotice = { text: string; benign: boolean };

export function armsNotice(res: any): ArmsNotice | null {
  const pending = (res?.embed_migration || {}).pending;
  if (typeof pending === "number" && pending > 0)
    return { text: COPY.search.migrating(pending), benign: true };
  if (res?.vector_rebuilding) return { text: COPY.search.rebuilding, benign: true };
  if (res?.vector_note && keywordOnly(res?.arms))
    return { text: COPY.search.degraded, benign: false };
  if (res?.encoder_runtime_warning)
    return { text: COPY.search.runtimeMismatch, benign: false };
  if (res?.vector_note) return { text: COPY.search.degraded, benign: false };
  return null;
}

export function armsNoticeBadge(res: any): string {
  const n = armsNotice(res);
  if (!n) return "";
  const tone = n.benign ? "ring" : "danger";
  return `<div style="margin:0 0 var(--space-2,.5rem)"><span class="badge"
    style="border-color:hsl(var(--${tone}))">${
    stateDot(n.benign ? "half" : "empty", 12)} ${n.text}</span></div>`;
}


export function searchTemporalText(row: any): string {
  const labels: Record<string, string> = {
    created_at: COPY.search.temporal.created_at, updated_at: COPY.search.temporal.updated_at,
    valid_from: COPY.search.temporal.valid_from, valid_until: COPY.search.temporal.valid_until,
    superseded_by: COPY.search.temporal.superseded_by, validity: COPY.search.temporal.validity,
    claim_status: COPY.search.temporal.claim_status, conflicts: COPY.search.temporal.conflicts,
    supersession: COPY.search.temporal.supersession,
  };
  const states: Record<string, string> = {
    current: COPY.search.temporalValues.current, future: COPY.search.temporalValues.future,
    historical: COPY.search.temporalValues.historical, candidate: COPY.search.temporalValues.candidate,
    date_unknown: COPY.search.temporalValues.date_unknown, conflict: COPY.search.temporalValues.conflict,
    cycle: COPY.search.temporalValues.cycle, superseded: COPY.search.temporalValues.superseded,
    unknown: COPY.search.temporalValues.unknown,
  };
  return temporalEntries(row).map(([key, value]) => {
    const text = value === "unknown" && key !== "validity" && key !== "claim_status"
      ? COPY.search.unknownDate : states[value] || value;
    return `${labels[key]}: ${text}`;
  }).join(" · ");
}
