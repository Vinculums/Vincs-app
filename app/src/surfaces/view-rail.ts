import { COPY } from "../copy";
import { disposeEditorsIn } from "../doc-editor";
import { closeFloatPanel } from "../float-panel";
import { RAIL_MIN, RAIL_MAX, loadPrefs, savePrefs } from "../view-prefs";
import type { ViewHost } from "./view-host";

export type RailFrame = {
  el: HTMLElement;
  shell: HTMLElement | null;
  docpane: HTMLElement | null;
  railGrip: HTMLElement;
  onInlineChange?: (open: boolean) => void;
};

export type Rail = {
  openRail(): number;
  openInlineRail(target: HTMLElement): number;
  closeRail(): void;
  railHeadHTML(caption: string): string;
  wireRailHead(): void;
  full: boolean;
  revision: number;
};

export function createRail(host: ViewHost, frame: RailFrame): Rail {
  const { detail } = host;
  const { el, shell, docpane, railGrip, onInlineChange } = frame;
  const docpaneBody = docpane?.querySelector<HTMLElement>("#docpane-body") ?? detail.parentElement;
  let inlineHost: HTMLElement | null = null;

  function setRailWidth(rem: number) {
    const w = Math.min(RAIL_MAX, Math.max(RAIL_MIN, rem));
    (shell ?? el).style.setProperty("--rail-size", `${w}rem`);
    updateRailGrip();
    return w;
  }
  let railFull = false;
  let railRevision = 0;
  function setRailFull(full: boolean) {
    railFull = full;
    if (!detail.hidden) railChrome(true);
    const b = detail.querySelector<HTMLElement>("#rail-size");
    if (b) {
      const label = full ? COPY.ui.viewx.railSide : COPY.ui.viewx.railFull;
      b.textContent = label;
      b.setAttribute("aria-pressed", String(full));
    }
  }
  function railHeadHTML(caption: string): string {
    const V = COPY.ui.viewx;
    const sizeBtn = inlineHost ? "" : `<button class="rail-x rail-size" id="rail-size" type="button"
                  aria-pressed="${railFull}">${railFull ? V.railSide : V.railFull}</button>`;
    return `
      <div class="rail-head">
        <span class="hint">${caption}</span>
        <span class="rail-head-acts">
          ${sizeBtn}
          <button class="rail-x" id="rail-close" type="button" aria-label="${V.railClose}"
                  data-tip="${V.railClose}">✕</button>
        </span>
      </div>`;
  }
  function wireRailHead() {
    detail.querySelector("#rail-close")?.addEventListener("click", () => host.closePanel());
    detail.querySelector("#rail-size")?.addEventListener("click", () => setRailFull(!railFull));
  }
  function railChrome(open: boolean) {
    if (shell) {
      shell.dataset.doc = open ? "open" : "closed";
      shell.dataset.docSize = open && railFull ? "full" : "side";
    }
    document.body.dataset.docSize = open && railFull ? "full" : "side";
    if (docpane) docpane.hidden = !open;
    railGrip.hidden = !open || railFull;
    updateRailGrip();
  }
  function closeRail() {
    ++railRevision;
    host.dropPick();
    detail.hidden = true;
    disposeEditorsIn(detail);
    detail.innerHTML = "";
    railFull = false;
    if (inlineHost) {
      inlineHost = null;
      onInlineChange?.(false);
    }
    if (docpaneBody && detail.parentElement !== docpaneBody) docpaneBody.append(detail);
    railChrome(false);
    closeFloatPanel();
  }
  function openInlineRail(target: HTMLElement) {
    ++railRevision;
    host.dropPick();
    disposeEditorsIn(detail);
    inlineHost = target;
    if (detail.parentElement !== target) target.append(detail);
    detail.hidden = false;
    railFull = false;
    railChrome(false);
    onInlineChange?.(true);
    return railRevision;
  }
  function openRail() {
    ++railRevision;
    host.dropPick();
    disposeEditorsIn(detail);
    if (inlineHost) {
      inlineHost = null;
      onInlineChange?.(false);
    }
    if (docpaneBody && detail.parentElement !== docpaneBody) docpaneBody.append(detail);
    detail.hidden = false;
    railChrome(true);
    return railRevision;
  }
  function railBounds() {
    const root = parseFloat(getComputedStyle(document.documentElement).fontSize) || 16;
    const pane = docpane ?? detail;
    const gap = parseFloat(getComputedStyle(pane).right) || 0;
    const max = Math.max(0, Math.min(RAIL_MAX,
      ((pane.parentElement?.clientWidth ?? window.innerWidth) - gap * 2) / root));
    return { root, min: Math.min(RAIL_MIN, max), max };
  }
  function updateRailGrip() {
    if (railGrip.hidden) return;
    const { root, min, max } = railBounds();
    const now = (docpane ?? detail).getBoundingClientRect().width / root;
    railGrip.setAttribute("aria-label", COPY.ui.viewx.railResize);
    railGrip.setAttribute("aria-valuemin", String(min));
    railGrip.setAttribute("aria-valuemax", String(max));
    railGrip.setAttribute("aria-valuenow", String(Math.min(max, Math.max(min, now))));
  }
  function wireRailGrip(grip: HTMLElement) {
    grip.addEventListener("keydown", (e) => {
      if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(e.key)) return;
      e.preventDefault();
      e.stopPropagation();
      const { root, min, max } = railBounds();
      const now = (docpane ?? detail).getBoundingClientRect().width / root;
      const next = e.key === "Home" ? min : e.key === "End" ? max
        : now + (e.key === "ArrowLeft" ? 1 : -1) * (e.shiftKey ? 4 : 1);
      const w = setRailWidth(Math.min(max, Math.max(min, next)));
      savePrefs({ ...loadPrefs(), railW: w });
    });
    grip.addEventListener("pointerdown", (e) => {
      if (e.button !== 0 || !e.isPrimary) return;
      e.preventDefault();
      grip.setPointerCapture(e.pointerId);
      const root = parseFloat(getComputedStyle(document.documentElement).fontSize) || 16;
      const startX = e.clientX;
      const startW = (docpane ?? detail).getBoundingClientRect().width / root;
      let live = startW;
      const move = (ev: PointerEvent) => {
        live = setRailWidth(startW - (ev.clientX - startX) / root);
      };
      const up = () => {
        grip.removeEventListener("pointermove", move);
        grip.removeEventListener("pointerup", up);
        grip.removeEventListener("pointercancel", up);
        grip.removeEventListener("lostpointercapture", up);
        savePrefs({ ...loadPrefs(), railW: live });
      };
      grip.addEventListener("pointermove", move);
      grip.addEventListener("pointerup", up);
      grip.addEventListener("pointercancel", up);
      grip.addEventListener("lostpointercapture", up);
    });
    const observer = new ResizeObserver(() => {
      if (!host.isLive() || !grip.isConnected) { observer.disconnect(); return; }
      updateRailGrip();
    });
    observer.observe(docpane ?? detail);
    observer.observe((docpane ?? detail).parentElement!);
  }
  const savedW = loadPrefs().railW;
  if (savedW !== null) setRailWidth(savedW);
  railChrome(false);
  wireRailGrip(railGrip);

  return {
    openRail, openInlineRail, closeRail, railHeadHTML, wireRailHead,
    get full() { return railFull; },
    set full(v: boolean) { railFull = v; },
    get revision() { return railRevision; },
    set revision(v: number) { railRevision = v; },
  };
}
