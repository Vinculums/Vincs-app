export type Box = { left: number; right: number };
export type Fit = { pl: number; w: number };

export const GNB_NARROW = 900;
export const GNB_ANCHORS = ["[data-gnb-col]", ".home-doc", ".am-main", ".home"];

export function fitGnb(gnb: Box, anchor: Box | null, viewport: number): Fit | null {
  if (viewport <= GNB_NARROW || !anchor) return null;
  const left = Math.max(gnb.left, anchor.left);
  const right = Math.min(gnb.right, anchor.right);
  if (right - left < 160) return null;
  return { pl: Math.round(left - gnb.left), w: Math.round(right - left) };
}

function px(v: string): number {
  return parseFloat(v) || 0;
}

function contentBox(el: Element): Box | null {
  const r = el.getBoundingClientRect();
  if (r.width <= 0) return null;
  const cs = getComputedStyle(el);
  return {
    left: r.left + px(cs.borderLeftWidth) + px(cs.paddingLeft),
    right: r.right - px(cs.borderRightWidth) - px(cs.paddingRight),
  };
}

function graphAnchor(surface: HTMLElement): Box | null {
  const loc = surface.querySelector("#view-canvas .dial-bar-start");
  const canvas = surface.querySelector("#view-canvas") ?? surface;
  const c = canvas.getBoundingClientRect();
  if (c.width <= 0) return null;
  const left = loc ? loc.getBoundingClientRect().left : c.left + 16;
  const pane = document.getElementById("docpane");
  const open = pane && !pane.hidden && pane.getBoundingClientRect().width > 0;
  const pr = open ? pane!.getBoundingClientRect() : null;
  const edge = pr && pr.left > left ? Math.min(c.right, pr.left) : c.right;
  return { left, right: edge - 16 };
}

export function gnbAnchor(surface: HTMLElement): Box | null {
  if (document.getElementById("shell")?.dataset.surface === "view") return graphAnchor(surface);
  for (const sel of GNB_ANCHORS) {
    const el = surface.querySelector(sel);
    if (el) { const b = contentBox(el); if (b) return b; }
  }
  return null;
}

export function mountGnbFit(gnb: HTMLElement) {
  const surface = document.getElementById("surface");
  if (!surface) return;
  let frame = 0;
  const apply = () => {
    frame = 0;
    const g = gnb.getBoundingClientRect();
    const fit = fitGnb({ left: g.left + gnb.clientLeft, right: g.left + gnb.clientLeft + gnb.clientWidth }, gnbAnchor(surface), window.innerWidth);
    if (!fit) {
      delete gnb.dataset.fitted;
      gnb.style.removeProperty("--gnb-pl");
      gnb.style.removeProperty("--gnb-w");
      return;
    }
    gnb.dataset.fitted = "";
    gnb.style.setProperty("--gnb-pl", `${fit.pl}px`);
    gnb.style.setProperty("--gnb-w", `${fit.w}px`);
  };
  const schedule = () => { if (!frame) frame = requestAnimationFrame(apply); };
  window.addEventListener("resize", schedule);
  window.addEventListener("hashchange", schedule);
  if (typeof ResizeObserver !== "undefined") {
    const ro = new ResizeObserver(schedule);
    for (const id of ["surface", "lnb", "docpane", "topbar"]) { const n = document.getElementById(id); if (n) ro.observe(n); }
  }
  if (typeof MutationObserver !== "undefined") {
    new MutationObserver(schedule).observe(surface, { childList: true, subtree: true });
    const pane = document.getElementById("docpane");
    if (pane) new MutationObserver(schedule).observe(pane, { attributes: true, attributeFilter: ["hidden", "style", "class"] });
    const shell = document.getElementById("shell");
    if (shell) new MutationObserver(schedule).observe(shell, { attributes: true });
  }
  schedule();
}
