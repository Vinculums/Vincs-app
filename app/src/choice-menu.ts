import { esc, wireOutsideDismiss } from "./components";
import { pushLayer } from "./keys";
import { placePopover } from "./topic-picker";

export type Choice = { value: string; label: string; hint?: string };
export type ChoiceMenuOpts = {
  label: string;
  choices: Choice[];
  current: string;
  choose: (value: string) => void;
  width?: number;
  cls?: string;
};
type Menu = { el: HTMLElement; anchor: HTMLElement; close: (refocus?: boolean) => void };
let current: Menu | null = null;

export function closeChoiceMenu(): void { current?.close(); }

export function toggleChoiceMenu(anchor: HTMLElement, o: ChoiceMenuOpts): void {
  if (current && current.anchor === anchor) { current.close(); return; }
  current?.close();
  openChoiceMenu(anchor, o);
}

export function openChoiceMenu(anchor: HTMLElement, o: ChoiceMenuOpts): HTMLElement {
  const el = document.createElement("div");
  el.className = `ctx-menu choice-menu${o.cls ? ` ${o.cls}` : ""}`;
  el.setAttribute("role", "menu");
  el.setAttribute("aria-label", o.label);
  const at = Math.max(0, o.choices.findIndex((c) => c.value === o.current));
  el.innerHTML = o.choices.map((c, i) => {
    const on = c.value === o.current;
    return `<button class="tb-mrow choice-row" type="button" role="menuitemradio" aria-checked="${on}"
      tabindex="${i === at ? 0 : -1}" data-value="${esc(c.value)}"><span class="choice-name">${esc(c.label)}${c.hint ? `<span class="choice-hint">${esc(c.hint)}</span>` : ""}</span><span
      class="tb-mtick" aria-hidden="true">${on ? "✓" : ""}</span></button>`;
  }).join("");
  const rows = (): HTMLElement[] => [...el.querySelectorAll<HTMLElement>(".choice-row")];

  function go(i: number): void {
    const list = rows();
    if (!list.length) return;
    const n = (i + list.length) % list.length;
    list.forEach((r, k) => r.setAttribute("tabindex", k === n ? "0" : "-1"));
    list[n].focus({ preventScroll: true });
  }
  const stop = (): number => rows().findIndex((r) => r.getAttribute("tabindex") === "0");

  const reflow = (): void => placePopover(el, anchor, o.width || 11);
  const onScroll = (e: Event): void => { if (!el.contains(e.target as Node)) reflow(); };
  let release = (): void => {};
  let unwire = (): void => {};
  function close(refocus = false): void {
    if (current?.el !== el) return;
    current = null;
    el.remove();
    anchor.setAttribute("aria-expanded", "false");
    release();
    unwire();
    removeEventListener("resize", reflow);
    removeEventListener("scroll", onScroll, true);
    if (refocus) anchor.focus();
  }

  el.addEventListener("click", (e) => {
    const row = (e.target as HTMLElement).closest<HTMLElement>(".choice-row");
    if (!row) return;
    close(true);
    o.choose(row.dataset.value || "");
  });
  el.addEventListener("keydown", (e) => {
    switch (e.key) {
      case "Escape":
        e.preventDefault(); e.stopPropagation(); close(true); return;
      case "Tab":
        close(); return;
      case "ArrowDown":
        e.preventDefault(); go(stop() + 1); return;
      case "ArrowUp":
        e.preventDefault(); go(stop() - 1); return;
      case "Home":
        e.preventDefault(); go(0); return;
      case "End":
        e.preventDefault(); go(-1); return;
    }
  });

  document.body.appendChild(el);
  reflow();
  anchor.setAttribute("aria-expanded", "true");
  current = { el, anchor, close };
  release = pushLayer({ alive: () => el.isConnected, escape: () => close(true), menu: true });
  unwire = wireOutsideDismiss(el, () => close(), anchor);
  addEventListener("resize", reflow);
  addEventListener("scroll", onScroll, true);
  go(at);
  return el;
}
