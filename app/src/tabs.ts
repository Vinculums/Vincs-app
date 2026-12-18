import { esc } from "./components";

export type TabSpec<K extends string = string> = { key: K; label: string; count?: number };

export function readTab<K extends string>(raw: string | null | undefined, keys: readonly K[], fallback: K): K {
  return keys.includes(raw as K) ? raw as K : fallback;
}

export function storedTab<K extends string>(storageKey: string, keys: readonly K[], fallback: K): K {
  let raw: string | null = null;
  try { raw = localStorage.getItem(storageKey); } catch { raw = null; }
  return readTab(raw, keys, fallback);
}

export function storeTab(storageKey: string, key: string): void {
  try { localStorage.setItem(storageKey, key); } catch {} // catch-allow: localStorage unavailable or quota exceeded
}

export function stepTab<K extends string>(keys: readonly K[], current: K, key: string): K | null {
  const i = keys.indexOf(current);
  if (i < 0 || !keys.length) return null;
  if (key === "ArrowRight") return keys[(i + 1) % keys.length];
  if (key === "ArrowLeft") return keys[(i - 1 + keys.length) % keys.length];
  if (key === "Home") return keys[0];
  if (key === "End") return keys[keys.length - 1];
  return null;
}

export const tabId = (prefix: string, key: string): string => `${prefix}-tab-${key}`;
export const tabPanelId = (prefix: string, key: string): string => `${prefix}-panel-${key}`;

export function tabsHtml<K extends string>(prefix: string, label: string, specs: TabSpec<K>[], active: K): string {
  return `<div class="lg-tabs" role="tablist" aria-label="${esc(label)}">${specs.map((s) => {
    const on = s.key === active;
    return `<button class="lg-tab${on ? " active" : ""}" type="button" role="tab" id="${esc(tabId(prefix, s.key))}"
      aria-controls="${esc(tabPanelId(prefix, s.key))}" aria-selected="${on}" tabindex="${on ? 0 : -1}" data-tab="${esc(s.key)}"><span>${
      esc(s.label)}</span>${s.count === undefined ? "" : `<span class="lg-tab-count">${s.count}</span>`}</button>`; }).join("")}</div>`;
}

export function tabPanelAttrs(prefix: string, key: string, active: string): string {
  return `role="tabpanel" id="${esc(tabPanelId(prefix, key))}" aria-labelledby="${esc(tabId(prefix, key))}"${key === active ? "" : " hidden"}`;
}

export function showTab(root: ParentNode, key: string): void {
  root.querySelectorAll<HTMLElement>('[role="tab"][data-tab]').forEach((b) => {
    const on = b.dataset.tab === key;
    b.classList.toggle("active", on);
    b.setAttribute("aria-selected", String(on));
    b.setAttribute("tabindex", on ? "0" : "-1");
    const panel = b.getAttribute("aria-controls");
    const el = panel ? root.querySelector<HTMLElement>(`#${CSS.escape(panel)}`) : null;
    if (el) el.hidden = !on;
  });
}

export function wireTabs<K extends string>(list: HTMLElement, keys: readonly K[], current: () => K, pick: (key: K) => void): void {
  list.addEventListener("click", (e) => {
    const b = (e.target as HTMLElement).closest<HTMLElement>('[role="tab"][data-tab]');
    if (b && keys.includes(b.dataset.tab as K)) pick(b.dataset.tab as K);
  });
  list.addEventListener("keydown", (e) => {
    const next = stepTab(keys, current(), e.key);
    if (!next) return;
    e.preventDefault();
    pick(next);
    list.querySelector<HTMLElement>(`[role="tab"][data-tab="${CSS.escape(next)}"]`)?.focus();
  });
}
