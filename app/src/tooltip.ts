let box: HTMLElement | null = null;
let anchor: Element | null = null;
let closing = 0;

function ensure(): HTMLElement {
  if (box) return box;
  box = document.createElement("div");
  box.className = "tip";
  box.setAttribute("role", "tooltip");
  box.hidden = true;
  box.addEventListener("mouseenter", () => { clearTimeout(closing); });
  box.addEventListener("mouseleave", () => hide());
  document.body.appendChild(box);
  return box;
}

function place(el: HTMLElement, at: Element) {
  const r = at.getBoundingClientRect();
  const b = el.getBoundingClientRect();
  const GAP = 8;
  let x = r.left + r.width / 2 - b.width / 2;
  let y = r.top - b.height - GAP;
  if (y < 4) y = r.bottom + GAP;
  x = Math.max(6, Math.min(x, window.innerWidth - b.width - 6));
  el.style.transform = `translate(${Math.round(x)}px, ${Math.round(y)}px)`;
}

function show(at: Element, text: string) {
  clearTimeout(closing);
  const el = ensure();
  anchor = at;
  el.textContent = text;
  el.hidden = false;
  place(el, at);
}

function hide() {
  clearTimeout(closing);
  anchor = null;
  if (box) { box.hidden = true; box.textContent = ""; }
}

function hideSoon() {
  clearTimeout(closing);
  closing = window.setTimeout(hide, 120);
}

const tipOf = (t: EventTarget | null) =>
  (t instanceof Element ? t.closest("[data-tip]") : null) as HTMLElement | null;

export function installTooltip(): void {
  ensure();
  document.addEventListener("mouseover", (e) => {
    const t = tipOf(e.target);
    if (!t) { if (anchor) hideSoon(); return; }
    const text = t.dataset.tip || "";
    if (!text) { hideSoon(); return; }
    if (t !== anchor) show(t, text);
  });
  document.addEventListener("mouseout", (e) => {
    if (tipOf(e.target) && anchor) hideSoon();
  });
  document.addEventListener("focusin", (e) => {
    const t = tipOf(e.target);
    if (t && t.dataset.tip) show(t, t.dataset.tip);
  });
  document.addEventListener("focusout", () => { if (anchor) hideSoon(); });
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") hide(); });
  const onScroll = () => { if (anchor) hide(); };
  window.addEventListener("scroll", onScroll, { capture: true, passive: true });
  window.addEventListener("resize", () => {
    if (anchor && box && !box.hidden) place(box, anchor);
  });
}
