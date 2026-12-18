import { COPY } from "./copy";
import { esc } from "./components";
import { icon } from "./icons";
import { pushLayer } from "./keys";

export const BAR_ORDER = ["bb-nav", "bb-agents", "bb-switch", "bb-search"];
export const BAR_AGENTS = "#home/agents";
export const BAR_NARROW = "(max-width: 900px)";

export type DrawerDeps = { open: () => boolean; close: () => void; focus: (id: string) => void };

export function drawerLayer(d: DrawerDeps): () => void {
  return pushLayer({ alive: d.open, escape: () => { d.close(); d.focus("bb-nav"); } });
}

export function agentsHash(hash: string): string | null {
  return /^#home\/agents(\/|$)/.test(hash) ? null : BAR_AGENTS;
}

function fill(id: string, glyph: string, name: string): HTMLElement | null {
  const b = document.getElementById(id);
  if (!b) return null;
  b.innerHTML = `${icon(glyph, 20)}<span class="bb-name">${esc(name)}</span>`;
  b.setAttribute("aria-label", name);
  return b;
}

let wired = false;
export function mountBottomBar(o: { toggleDrawer: () => void }): void {
  if (wired) return;
  const bar = document.getElementById("bbar");
  if (!bar) return;
  wired = true;
  const L = COPY.ui.lnb;
  bar.setAttribute("aria-label", L.bar);
  fill("bb-nav", "sidebar", L.nav)?.addEventListener("click", () => o.toggleDrawer());
  fill("bb-agents", "domains", L.kinds["agent.short"])?.addEventListener("click", () => {
    const next = agentsHash(location.hash);
    if (next !== null) location.hash = next;
  });
  const agents = document.getElementById("bb-agents");
  const mark = () => {
    if (agents && agentsHash(location.hash) === null) agents.setAttribute("aria-current", "page");
    else agents?.removeAttribute("aria-current");
  };
  window.addEventListener("hashchange", mark);
  mark();
  fill("bb-search", "search", L.search)?.addEventListener("click", () => {
    const q = document.getElementById("tb-q") as HTMLInputElement | null;
    q?.focus();
    q?.select();
  });
}
