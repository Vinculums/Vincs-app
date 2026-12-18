import { icon } from "./icons";

type FloatHandle = {
  el: HTMLElement;
  body: HTMLElement;
  setTitle(t: string): void;
  place(x: number, y: number): void;
  close(): void;
};

let live: { el: HTMLElement; onClose?: () => void } | null = null;
let lastPos: { x: number; y: number } | null = null;
let moved = false;

const MARGIN = 8;

export function floatCeiling(): number {
  const bar = document.getElementById("topbar");
  if (!bar || bar.hidden) return MARGIN;
  const b = bar.getBoundingClientRect();
  return b.height > 0 ? b.bottom + MARGIN : MARGIN;
}

function clamp(el: HTMLElement, x: number, y: number) {
  const r = el.getBoundingClientRect();
  const top = floatCeiling();
  const nx = Math.max(MARGIN, Math.min(x, window.innerWidth - r.width - MARGIN));
  const ny = Math.max(top, Math.min(y, Math.max(top, window.innerHeight - r.height - MARGIN)));
  el.style.left = `${Math.round(nx)}px`;
  el.style.top = `${Math.round(ny)}px`;
}

export function closeFloatPanel() {
  if (!live) return;
  const { el, onClose } = live;
  live = null;
  el.remove();
  onClose?.();
}

export function isFloatPanelOpen(): boolean {
  return live !== null;
}

export function openFloatPanel(opts: {
  title: string; x: number; y: number;
  closeLabel: string;
  onClose?: () => void;
  variant?: string;
}): FloatHandle {
  const swapping = live !== null;
  closeFloatPanel();
  const el = document.createElement("div");
  el.className = ["float-card", swapping ? "float-card--swap" : "", opts.variant || ""].filter(Boolean).join(" ");
  el.setAttribute("role", "dialog");
  el.setAttribute("aria-label", opts.title);
  el.innerHTML = `
    <div class="float-head">
      <span class="float-grip" aria-hidden="true">${icon("dot-grid", 13)}</span>
      <span class="float-title"></span>
      <button class="rail-x float-x" type="button"></button>
    </div>
    <div class="float-body"></div>`;
  document.body.appendChild(el);
  const titleEl = el.querySelector<HTMLElement>(".float-title")!;
  const body = el.querySelector<HTMLElement>(".float-body")!;
  const xBtn = el.querySelector<HTMLButtonElement>(".float-x")!;
  titleEl.textContent = opts.title;
  xBtn.textContent = "✕";
  xBtn.setAttribute("aria-label", opts.closeLabel);
  xBtn.setAttribute("data-tip", opts.closeLabel);

  const start = moved && lastPos ? lastPos : { x: opts.x, y: opts.y };
  clamp(el, start.x, start.y);

  live = { el, onClose: opts.onClose };
  xBtn.addEventListener("click", () => closeFloatPanel());

  const head = el.querySelector<HTMLElement>(".float-head")!;
  head.addEventListener("pointerdown", (e) => {
    if ((e.target as HTMLElement).closest(".float-x")) return;
    e.preventDefault();
    head.setPointerCapture(e.pointerId);
    const r = el.getBoundingClientRect();
    const dx = e.clientX - r.left, dy = e.clientY - r.top;
    const move = (ev: PointerEvent) => {
      moved = true;
      clamp(el, ev.clientX - dx, ev.clientY - dy);
    };
    const up = () => {
      head.removeEventListener("pointermove", move);
      head.removeEventListener("pointerup", up);
      const b = el.getBoundingClientRect();
      lastPos = { x: b.left, y: b.top };
    };
    head.addEventListener("pointermove", move);
    head.addEventListener("pointerup", up);
  });

  const onResize = () => { const b = el.getBoundingClientRect(); clamp(el, b.left, b.top); };
  window.addEventListener("resize", onResize);
  const grow = typeof ResizeObserver === "function" ? new ResizeObserver(onResize) : null;
  grow?.observe(el);
  const origClose = opts.onClose;
  live.onClose = () => { window.removeEventListener("resize", onResize); grow?.disconnect(); origClose?.(); };

  return {
    el, body,
    setTitle(t: string) { titleEl.textContent = t; el.setAttribute("aria-label", t); },
    place(x: number, y: number) { if (!moved) clamp(el, x, y); },
    close: closeFloatPanel,
  };
}
