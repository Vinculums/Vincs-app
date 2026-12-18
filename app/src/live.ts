import { api, cfg, logError } from "./api";
import { docEditorOpen } from "./doc-editor";
import { isTypingTarget } from "./keys";
import { refreshLnb } from "./lnb";

const EVERY_MS = 12_000;
const BUSY_RETRY_MS = 3_000;

type Refresher = () => Promise<boolean | void> | boolean | void;
let surfaceRefresher: Refresher | null = null;

export function setLiveRefresher(fn: Refresher | null): void {
  surfaceRefresher = fn;
}

let baseline: string | null = null;
let baselineOf = "";
let pending = false;
let checking = false;
let applying = false;
let pointerDown = false;
let retryTimer = 0;
let mounted = false;

function busy(): boolean {
  if (pointerDown) return true;
  if (docEditorOpen()) return true;
  if (document.querySelector(".sheet-scrim, .ctx-menu, .space-menu")) return true;
  const pal = document.getElementById("palette");
  if (pal && !pal.hidden) return true;
  if (isTypingTarget(document.activeElement)) return true;
  const pane = document.getElementById("docpane");
  if (pane && !pane.hidden) return true;
  return false;
}

async function check(): Promise<void> {
  if (checking || document.hidden) return;
  checking = true;
  try {
    const of = `${cfg.owner}|${cfg.team}`;
    const r = await api.changes(cfg.owner);
    const m = String(r?.marker || "");
    if (!m) return;
    dispatchEvent(new CustomEvent("vinc:account-reachable"));
    if (baseline === null || of !== baselineOf) {
      baseline = m;
      baselineOf = of;
      return;
    }
    if (m !== baseline) {
      baseline = m;
      pending = true;
    }
  } catch (e) {
    logError("live.check", e);
  } finally {
    checking = false;
  }
  if (pending) void apply();
}

async function apply(): Promise<void> {
  if (!pending || applying || document.hidden) return;
  if (busy()) {
    clearTimeout(retryTimer);
    retryTimer = window.setTimeout(() => void apply(), BUSY_RETRY_MS);
    return;
  }
  pending = false;
  applying = true;
  try {
    const [surface] = await Promise.allSettled([
      Promise.resolve(surfaceRefresher?.()),
      refreshLnb({ quiet: true }),
    ]);
    if (surface.status === "fulfilled" && surface.value === false) {
      pending = true;
      clearTimeout(retryTimer);
      retryTimer = window.setTimeout(() => void apply(), BUSY_RETRY_MS);
    }
  } finally {
    applying = false;
  }
}

export function mountLiveRefresh(): void {
  if (mounted) return;
  mounted = true;
  void check();
  window.setInterval(() => void check(), EVERY_MS);
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden) void check();
  });
  addEventListener("focus", () => void check());
  addEventListener("pointerdown", () => { pointerDown = true; }, true);
  addEventListener("pointerup", () => { pointerDown = false; }, true);
  addEventListener("pointercancel", () => { pointerDown = false; }, true);
  addEventListener("blur", () => { pointerDown = false; });
}
