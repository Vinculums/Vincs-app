import "./app.css";
import { COPY } from "./copy";
import { icon } from "./icons";
import { loadView, loadedView } from "./lazy-view";
import { renderHome, leaveHome, homeEditorOpen } from "./surfaces/home";
import { connectSidecar, WEB, ensureWebAuth, cfg, IN_SHELL, decideDataMode, accountMode, accountTag,
         bindSpaceToAccount, onSpaceChangedElsewhere, adoptSpaceFromAddress, remote, chooseThisDevice,
         dataMode, logError, type SpaceAdoption } from "./api";
import { checkForUpdate } from "./update";
import { mountLiveRefresh } from "./live";
import { wireFileAssociations } from "./openfiles";
import { installTooltip } from "./tooltip";
import { loaderBlock } from "./vinc-loaders.js";
import { mountGnbSearch } from "./gnb-search";
import { mountLnb, refreshLnb } from "./lnb";
import { unbindSurface } from "./surface-binding";
import { applyTheme } from "./theme-apply";
import { mountSpaceSwitcher } from "./space-switcher";
import { SELF_HOSTED_BUILD, selfHosted } from "./self-hosted";
import { showNotice } from "./components";
import { pushLayer, shortcutsRest } from "./keys";
import { SURFACE_ORDER, shortcutList } from "./shortcuts";
import { keyMode, setMode } from "./view-switch";
import { disposeEditorsIn, docEditorOpen } from "./doc-editor";
import { mountAuthoringKeys, startNewDoc, startNewNode } from "./authoring";
import { setBaseTitle } from "./page-title";
import { appliedInPlace, noteSurface } from "./nav-state";
import { agentDeepLink } from "./agent-deeplink";

type Surface = "home" | "view" | "search";
const SURFACES: Record<Surface, true> = { home: true, view: true, search: true };
function openSettings(...args: Parameters<typeof import("./surfaces/settings").openSettings>): void {
  void import("./surfaces/settings").then((m) => m.openSettings(...args));
}
const ORDER: Surface[] = [...SURFACE_ORDER];
const SURFACE_LABEL: Record<Surface, string> = {
  home: COPY.ui.home.nav, view: COPY.ui.topbar.home, search: COPY.ui.topbar.search,
};
const ALIAS: Record<string, Surface> = {
  intake: "view", packs: "view", records: "search", atlas: "view",
};
const ALIAS_TOOLS: Record<string, "import" | "share"> = { intake: "import", packs: "share" };

const surfaceEl = document.getElementById("surface")!;
const shellEl = document.getElementById("shell")!;
const docpaneEl = document.getElementById("docpane")!;
const docpaneBodyEl = document.getElementById("docpane-body")!;

docpaneEl.setAttribute("aria-label", COPY.ui.lnb.paneTitle);

document.querySelectorAll<HTMLElement>("#shell [data-icon]").forEach((el) => {
  el.insertAdjacentHTML("afterbegin", icon(el.dataset.icon!, 18));
});
mountGnbSearch();
mountLnb({ deferLoad: true });
mountAuthoringKeys();

function current(): Surface {
  const h = location.hash.replace(/^#/, "").split("/")[0];
  if (h in SURFACES) return h as Surface;
  if (h in ALIAS) return ALIAS[h];
  return "home";
}

let activeSurface: Surface | undefined;
let routeGen = 0;

async function route() {
  const agentLink = agentDeepLink(location.hash);
  if (agentLink) { location.replace(agentLink); return; }
  const rawHead = location.hash.replace(/^#/, "").split("/")[0];
  if (rawHead in ALIAS) {
    const rest = location.hash.replace(/^#[^/]*/, "");
    location.hash = `#${ALIAS[rawHead]}${rest}`;
    if (rawHead in ALIAS_TOOLS) {
      openSettings("data", ALIAS_TOOLS[rawHead]);
    }
    return;
  }
  const s = current();
  noteSurface(location.hash);
  if (appliedInPlace(s, activeSurface, location.hash, loadedView()?.applyViewUrl)) return;
  const gen = ++routeGen;
  const resumeView = s === "view" && activeSurface === "search" && location.hash === "#view";
  activeSurface = s;
  loadedView()?.leaveView();
  leaveHome();
  disposeEditorsIn(surfaceEl);
  surfaceEl.innerHTML = "";
  disposeEditorsIn(docpaneBodyEl);
  docpaneBodyEl.innerHTML = "";
  docpaneEl.querySelector("#rail-grip")?.remove();
  docpaneEl.hidden = true;
  shellEl.dataset.doc = "closed";
  shellEl.dataset.docSize = "side";
  document.body.dataset.docSize = "side";
  unbindSurface();
  shellEl.dataset.surface = s;
  if (s === "home") return renderHome(surfaceEl);
  if (s === "view" && !loadedView()) surfaceEl.innerHTML = loaderBlock("mark", COPY.ui.common.loading, { fill: true });
  const next = s === "view" ? await loadView() : await import("./surfaces/search");
  if (gen !== routeGen) return;
  surfaceEl.innerHTML = "";
  if ("renderView" in next) await next.renderView(surfaceEl, resumeView);
  else next.renderSearch(surfaceEl);
}

window.addEventListener("hashchange", route);
setBaseTitle(`Vinc · ${COPY.tagline}`);


const palette = document.getElementById("palette")!;
let paletteReturnFocus: HTMLElement | null = null;
let paletteLayer: (() => void) | null = null;
function closePalette() {
  if (palette.hidden) return;
  palette.hidden = true;
  paletteLayer?.();
  paletteLayer = null;
  if (paletteReturnFocus?.isConnected) paletteReturnFocus.focus();
  paletteReturnFocus = null;
}
palette.addEventListener("click", (e) => { if (e.target === palette) closePalette(); });
type Cmd = { label: string; hint: string; run: () => void };
const COMMANDS: Cmd[] = [
  ...ORDER.map((s, i) => ({
    label: COPY.ui.palette.goTo(SURFACE_LABEL[s]), hint: `${i + 1}`,
    run: () => setMode(s === "home" ? "docs" : "graph"),
  })),
  { label: COPY.author.paletteDoc, hint: "⌘/Ctrl N", run: () => startNewDoc() },
  { label: COPY.author.paletteNode, hint: "⌘/Ctrl ⇧ N", run: () => void startNewNode() },
  { label: COPY.ui.palette.ingest, hint: COPY.ui.topbar.settings,
    run: () => openSettings("data", "import") },
  { label: COPY.ui.palette.share, hint: COPY.ui.topbar.settings,
    run: () => openSettings("data", "share") },
  { label: COPY.ui.palette.settings, hint: "", run: () => openSettings("general") },
];

function openPalette() {
  if (palette.hidden) {
    paletteReturnFocus = document.activeElement as HTMLElement | null;
    paletteLayer = pushLayer({ alive: () => !palette.hidden, escape: closePalette });
  }
  palette.hidden = false;
  palette.innerHTML = `
    <div class="palette-card" role="dialog" aria-label="Command palette">
      <input id="palette-q" placeholder="${COPY.ui.palette.typeCommand}" autocomplete="off" />
      <div id="palette-list"></div>
    </div>`;
  const q = palette.querySelector<HTMLInputElement>("#palette-q")!;
  const list = palette.querySelector<HTMLElement>("#palette-list")!;
  let sel = 0;
  const draw = () => {
    const t = q.value.toLowerCase();
    const hits = COMMANDS.filter((c) => c.label.toLowerCase().includes(t));
    sel = Math.min(sel, Math.max(hits.length - 1, 0));
    list.innerHTML = hits.map((c, i) => `
      <div class="palette-row${i === sel ? " sel" : ""}" data-i="${i}">
        <span>${c.label}</span><span class="hint">${c.hint}</span>
      </div>`).join("") || `<div class="hint" style="padding:.5rem">${COPY.ui.palette.noCommands}</div>`;
    list.querySelectorAll(".palette-row").forEach((row) =>
      row.addEventListener("click", () => { const c = hits[Number((row as HTMLElement).dataset.i)]; close(); c.run(); }));
    return hits;
  };
  let hits = draw();
  const close = closePalette;
  q.addEventListener("input", () => { sel = 0; hits = draw(); });
  q.addEventListener("keydown", (e) => {
    if (e.key === "ArrowDown") { sel = Math.min(sel + 1, hits.length - 1); hits = draw(); }
    if (e.key === "ArrowUp") { sel = Math.max(sel - 1, 0); hits = draw(); }
    if (e.key === "Enter" && hits[sel]) { e.preventDefault(); const c = hits[sel]; close(); c.run(); }
  });
  q.focus();
}

async function openCheatsheet() {
  const { openSheet } = await import("./components");
  const sheet = openSheet({ title: COPY.ui.palette.keyboard });
  sheet.body.innerHTML =
    shortcutList()
      .map(({ keys: k, label: v }) => `<div class="palette-row"><span>${v}</span><span class="hint">${k}</span></div>`)
      .join("");
}

document.addEventListener("keydown", (e) => {
  if (!((e.metaKey || e.ctrlKey) && e.shiftKey && e.key.toLowerCase() === "k")) return;
  if (!shortcutsRest("command", e.target, document.activeElement)) return;
  e.preventDefault();
  e.stopPropagation();
}, true);

document.addEventListener("keydown", (e) => {
  if ((e.metaKey || e.ctrlKey) && e.shiftKey && e.key.toLowerCase() === "k") {
    e.preventDefault();
    if (!shortcutsRest("command", e.target, document.activeElement)) openPalette();
    return;
  }
  if (shortcutsRest("surface", e.target, document.activeElement, docEditorOpen() || homeEditorOpen())) return;
  const n = Number(e.key);
  const m = n >= 1 && n <= ORDER.length ? keyMode(e.key) : null;
  if (m) setMode(m);
  if (e.key === "?") void openCheatsheet();
});

const skinOverride =
  new URLSearchParams(location.search).get("skin") || localStorage.getItem("vinc.skin");
document.documentElement.dataset.skin =
  skinOverride === "web" || skinOverride === "desktop"
    ? skinOverride
    : WEB ? "web" : "desktop";

if (!WEB && IN_SHELL) {
  void (async () => {
    try {
      const { getCurrentWindow } = await import("@tauri-apps/api/window");
      const appWin = getCurrentWindow();
      document.documentElement.dataset.shell = "";
      document.getElementById("tb-min")?.addEventListener("click", () => appWin.minimize());
      document.getElementById("tb-max")?.addEventListener("click", () => appWin.toggleMaximize());
      document.getElementById("tb-close")?.addEventListener("click", () => appWin.close());
    } catch (e) {
      logError("main.titlebar", e);
    }
  })();
}

if (document.documentElement.dataset.skin === "web" && !SELF_HOSTED_BUILD) {
  (window as unknown as { VINC_GNB: unknown }).VINC_GNB = {
    ctx: "app", active: "app", signedIn: true, lang: cfg.lang,
  };
  const g = document.createElement("script");
  g.src = "/assets/gnb.js";
  g.defer = true;
  document.head.appendChild(g);
}

window.matchMedia("(prefers-color-scheme: dark)").addEventListener("change", applyTheme);
window.addEventListener("vinc:theme", applyTheme);
applyTheme();
document.documentElement.lang = cfg.lang;

function spaceNotice(a: SpaceAdoption): string {
  const U = COPY.ui.settingsUi;
  if (a.refused === "local") return U.spaceLinkLocal;
  if (a.refused === "missing") return U.spaceMissing(a.name);
  if (a.refused === "failed") return U.spaceCheckFailed;
  return U.spaceLinkRefused;
}

(async () => {
  installTooltip();
  const bootSurface = document.getElementById("surface");
  if (bootSurface && !bootSurface.childElementCount)
    bootSurface.innerHTML = loaderBlock("mark", COPY.ui.common.starting, { fill: true });
  let offerMove = false;
  if (!WEB) {
    const sidecar = connectSidecar();
    const { needsSignIn, requireSignIn, settleChosenMode } = await import("./firstrun");
    await settleChosenMode(sidecar);
    if (needsSignIn()) await requireSignIn("first", sidecar);
    await sidecar;
    if (IN_SHELL) {
      let mode = await decideDataMode();
      while (mode === "account" && needsSignIn()) {
        await requireSignIn("first", sidecar);
        mode = await decideDataMode();
      }
      if (mode === "ask") {
        if (!(await chooseThisDevice())) dataMode.set("local");
        offerMove = true;
      }
      if (accountMode()) {
        const { accountMe } = await import("./account-connect");
        bindSpaceToAccount(await accountTag(accountMe()));
      }
      const { mountSignInChip } = await import("./signin-chip");
      mountSignInChip();
      const { mountAccountSignals } = await import("./account-signals");
      mountAccountSignals();
      const { mountIndexSignals } = await import("./index-signals");
      mountIndexSignals();
    }
  } else {
    if (!(await ensureWebAuth())) return;
  }
  const refusedSpace = await adoptSpaceFromAddress();
  if (remote() && !selfHosted()) mountSpaceSwitcher();
  void refreshLnb();
  mountLiveRefresh();
  route();
  if (offerMove) void import("./storage-mode").then((m) => m.offerAccountMove());
  if (refusedSpace.refused) void showNotice(spaceNotice(refusedSpace), COPY.ui.settingsUi.spaceLinkOk);
  let toldElsewhere = false;
  onSpaceChangedElsewhere(() => {
    if (toldElsewhere) return;
    toldElsewhere = true;
    void showNotice(COPY.ui.settingsUi.spaceChangedElsewhere, COPY.ui.settingsUi.spaceLinkOk)
      .then(() => { toldElsewhere = false; });
  });
  void checkForUpdate();
  wireFileAssociations();
})();
