import { COPY } from "./copy";
import { esc } from "./components";
import { icon } from "./icons";
import { lastSel, modeOf, navMode, onNavCommit, switchHash, switchHashFor } from "./nav-state";
import type { Mode, Sel } from "./nav-state";

export type SegLook = "on" | "off" | "remembered";

export function switchLook(hash: string, remembered: Mode): Record<Mode, SegLook> {
  const here = modeOf(hash);
  if (here === "docs" || here === "graph") return { docs: here === "docs" ? "on" : "off", graph: here === "graph" ? "on" : "off" };
  return { docs: remembered === "docs" ? "remembered" : "off", graph: remembered === "graph" ? "remembered" : "off" };
}

export function switchTarget(target: Mode, hash: string, last: Sel, current: (m: Mode) => string): string | null {
  const here = modeOf(hash);
  if (here === target) return null;
  if (here === "docs" || here === "graph") return current(target);
  return switchHashFor(target, last);
}

export function keyMode(key: string): Mode | null {
  return key === "1" ? "docs" : key === "2" ? "graph" : null;
}

export function setMode(target: Mode): void {
  const next = switchTarget(target, location.hash, lastSel(), switchHash);
  if (next !== null) location.hash = next;
}

const DRAWER: Record<Mode, string> = { docs: "tb-to-docs", graph: "tb-to-graph" };
export const SWITCH_GROUPS = ["tb-switch", "bb-switch"];

type Seg = { dataset: { mode?: string }; setAttribute(k: string, v: string): void; removeAttribute(k: string): void };

export function paintSegs(segs: Iterable<Seg>, look: Record<Mode, SegLook>): void {
  for (const b of segs) {
    const m = b.dataset.mode as Mode | undefined;
    if (m !== "docs" && m !== "graph") continue;
    b.setAttribute("aria-pressed", String(look[m] === "on"));
    if (look[m] === "remembered") b.setAttribute("data-remembered", ""); else b.removeAttribute("data-remembered");
  }
}

const segs = (): HTMLElement[] =>
  SWITCH_GROUPS.flatMap((g) => [...(document.getElementById(g)?.querySelectorAll<HTMLElement>(".tb-seg[data-mode]") ?? [])]);

function paint(): void {
  paintSegs(segs(), switchLook(location.hash, navMode()));
}

let wired = false;
export function mountViewSwitch(): void {
  if (wired) return;
  const all = segs();
  if (!document.getElementById(DRAWER.docs) || !document.getElementById(DRAWER.graph)) return;
  wired = true;
  const T = COPY.ui.topbar;
  const look = { docs: { icon: "doc", name: T.docs, tip: T.graphOffTip }, graph: { icon: "graph", name: T.graph, tip: T.graphTip } };
  for (const b of all) {
    const m = b.dataset.mode as Mode, l = look[m];
    b.innerHTML = `${icon(l.icon, 16)}<span class="tb-seg-name">${esc(l.name)}</span>`;
    b.setAttribute("data-tip", l.tip);
    b.setAttribute("aria-label", l.name);
    b.addEventListener("click", () => setMode(m));
  }
  for (const g of SWITCH_GROUPS) document.getElementById(g)?.setAttribute("aria-label", T.switchLabel);
  window.addEventListener("hashchange", paint);
  onNavCommit(paint);
  paint();
}
