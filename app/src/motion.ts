const EASE_IN_FALLBACK = "cubic-bezier(.16, 1, .3, 1)";
const EASE_OUT_FALLBACK = "cubic-bezier(.22, 1, .36, 1)";
const IN_MS_FALLBACK = 400;
const OUT_MS_FALLBACK = 240;
const REDUCED_FADE_MS = 120;
const FROM_SCALE = 0.98;

function cssVar(name: string): string {
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim();
}
function cssMs(name: string, fallback: number): number {
  const v = cssVar(name);
  const n = parseFloat(v);
  if (!v || Number.isNaN(n)) return fallback;
  return /ms$/.test(v) ? n : n * 1000;
}
const easeIn = () => cssVar("--ease-settle") || EASE_IN_FALLBACK;
const easeOut = () => cssVar("--ease-out") || EASE_OUT_FALLBACK;
const inMs = () => cssMs("--dur-in", IN_MS_FALLBACK);
const outMs = () => cssMs("--dur-out", OUT_MS_FALLBACK);

const inflight = new WeakMap<HTMLElement, Animation>();
async function reverseInflight(el: HTMLElement): Promise<boolean> {
  const a = inflight.get(el);
  if (!a || a.playState !== "running") return false;
  a.reverse();
  try { await a.finished; } catch {} // catch-allow: Web Animation rejects on cancel
  a.cancel();
  inflight.delete(el);
  return true;
}

function reduced(): boolean {
  return window.matchMedia("(prefers-reduced-motion: reduce)").matches;
}

export function popIn(panel: HTMLElement): Animation | null {
  if (reduced()) {
    panel.style.opacity = "0";
    const a = panel.animate([{ opacity: 0 }, { opacity: 1 }],
      { duration: REDUCED_FADE_MS, easing: "ease-out", fill: "both" });
    void a.finished.then(() => { a.cancel(); panel.style.opacity = ""; }).catch(() => {}); // catch-allow: Web Animation rejects on cancel
    return a;
  }
  panel.style.transformOrigin = "center";
  panel.style.opacity = "0";
  const anim = panel.animate(
    [{ opacity: 0, transform: `scale(${FROM_SCALE})` },
     { opacity: 1, transform: "scale(1)" }],
    { duration: inMs(), easing: easeIn(), fill: "both" },
  );
  inflight.set(panel, anim);
  void anim.finished.then(() => {
    if (anim.playbackRate < 0) return;
    inflight.delete(panel);
    anim.cancel();
    panel.style.opacity = "";
    panel.style.transform = "";
  }).catch(() => {}); // catch-allow: Web Animation rejects on cancel
  return anim;
}

export async function popOut(panel: HTMLElement): Promise<void> {
  if (await reverseInflight(panel)) { panel.style.opacity = "0"; return; }
  if (reduced()) {
    const a = panel.animate([{ opacity: 1 }, { opacity: 0 }],
      { duration: REDUCED_FADE_MS, easing: "ease-out", fill: "both" });
    try { await a.finished; } catch {} // catch-allow: Web Animation rejects on cancel
    a.cancel(); panel.style.opacity = "0";
    return;
  }
  panel.style.transformOrigin = "center";
  const anim = panel.animate(
    [{ opacity: 1, transform: "scale(1)" },
     { opacity: 0, transform: `scale(${FROM_SCALE})` }],
    { duration: outMs(), easing: easeOut(), fill: "both" },
  );
  try { await anim.finished; } catch {} // catch-allow: Web Animation rejects on cancel
  anim.cancel();
  panel.style.opacity = "0";
}

export function fadeIn(el: HTMLElement): void {
  el.style.opacity = "0";
  const anim = el.animate([{ opacity: 0 }, { opacity: 1 }],
    { duration: reduced() ? REDUCED_FADE_MS : scrimInMs(), easing: "ease-out", fill: "both" });
  inflight.set(el, anim);
  void anim.finished.then(() => {
    if (anim.playbackRate < 0) return;
    inflight.delete(el); anim.cancel(); el.style.opacity = "";
  }).catch(() => {}); // catch-allow: Web Animation rejects on cancel
}

export async function fadeOut(el: HTMLElement): Promise<void> {
  if (await reverseInflight(el)) { el.style.opacity = "0"; return; }
  const anim = el.animate([{ opacity: 1 }, { opacity: 0 }],
    { duration: reduced() ? REDUCED_FADE_MS : outMs(), easing: "ease-in", fill: "both" });
  try { await anim.finished; } catch {} // catch-allow: Web Animation rejects on cancel
  anim.cancel();
  el.style.opacity = "0";
}

const scrimInMs = () => Math.round(inMs() * .6);
