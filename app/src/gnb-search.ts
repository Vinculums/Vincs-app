import { api, cfg } from "./api";
import { COPY } from "./copy";
import { docTitle } from "./doc-title";
import { icon } from "./icons";
import { armsNotice, type ArmsNotice } from "./components";
import { pushLayer, shortcutsRest } from "./keys";
import { dayOf } from "./view-prefs";
import { renderSearchError } from "./search-error";
import { loaderInline } from "./vinc-loaders.js";
import { applyStoredDocPrefs } from "./doc-options";
import { modeOf, navMode } from "./nav-state";
import { enterAct, flatHits, groupHits, primaryOf, searchHash, type Group, type Hit } from "./search-results";
import { groupsHtml } from "./search-view";
import { hereOf, openHit, runAct } from "./search-open";
import { mountGnbFit } from "./gnb-fit";

const $ = <T extends HTMLElement>(id: string) => document.getElementById(id) as T | null;

type Mode = "find" | "ask";
const MODE_KEY = "vinc.search.mode";
const MODE_ICON: Record<Mode, string> = { find: "search", ask: "decide" };

function storedMode(): Mode {
  return localStorage.getItem(MODE_KEY) === "ask" ? "ask" : "find";
}

let wired = false;

export function mountGnbSearch() {
  if (wired) return;
  wired = true;
  applyStoredDocPrefs();
  const gnb = $("topbar");
  if (gnb) mountGnbFit(gnb);
  const qEl = $<HTMLInputElement>("tb-q");
  const boxEl = $("tb-results");
  const sicon = document.querySelector<HTMLElement>(".tb-sicon");
  const kbd = $("tb-kbd");
  if (!qEl || !boxEl) return;
  const q = qEl, box = boxEl;
  const bar = $("tb-search");
  const modeBtn = $<HTMLButtonElement>("tb-mode");
  const modeLabel = $("tb-mode-label");
  const modeMenu = $("tb-modemenu");
  const caret = document.querySelector<HTMLElement>(".tb-caret");
  const chatEl = $("tb-chat");
  if (caret) caret.innerHTML = icon("chevron-left", 12);
  if (kbd) kbd.textContent = /mac/i.test(navigator.platform) ? "⌘K" : "Ctrl K";

  let mode: Mode = storedMode();

  function applyMode(m: Mode, persist = true) {
    mode = m;
    if (persist) localStorage.setItem(MODE_KEY, m);
    bar?.setAttribute("data-mode", m);
    if (sicon) sicon.innerHTML = icon(MODE_ICON[m], 16);
    if (modeLabel)
      modeLabel.textContent = m === "ask" ? COPY.ui.topbar.modeAsk : COPY.ui.topbar.modeFind;
    modeBtn?.setAttribute("aria-label",
      `${COPY.ui.topbar.modeLabel}: ${modeLabel?.textContent || ""}`);
    q.placeholder = m === "ask" ? COPY.ui.topbar.askPh : COPY.ui.topbar.searchPh;
    q.setAttribute("aria-label", m === "ask" ? COPY.ui.topbar.askLabel : COPY.ui.topbar.searchLabel);
    close();
    if (m === "find") void closeChat();
    else if (chatEl) void openChatIfAny();
  }

  function drawModeMenu() {
    if (!modeMenu) return;
    const rows: { m: Mode; name: string; hint: string }[] = [
      { m: "find", name: COPY.ui.topbar.modeFind, hint: COPY.ui.topbar.modeFindHint },
      { m: "ask", name: COPY.ui.topbar.modeAsk, hint: COPY.ui.topbar.modeAskHint },
    ];
    modeMenu.innerHTML = rows.map((r) => `
      <button class="tb-mrow" role="menuitemradio" data-m="${r.m}"
              aria-checked="${r.m === mode}">
        ${icon(MODE_ICON[r.m], 15)}
        <span><span class="tb-mname">${r.name}</span>
          <span class="tb-mhint">${r.hint}</span></span>
        <span class="tb-mtick">${r.m === mode ? "✓" : ""}</span>
      </button>`).join("");
    modeMenu.querySelectorAll<HTMLElement>("[data-m]").forEach((b) =>
      b.addEventListener("click", () => {
        applyMode(b.dataset.m as Mode);
        closeModeMenu();
        q.focus();
      }));
  }
  let modeLayer: (() => void) | null = null;
  const closeModeMenu = () => {
    if (modeMenu) modeMenu.hidden = true;
    modeBtn?.setAttribute("aria-expanded", "false");
    modeLayer?.();
    modeLayer = null;
  };
  modeBtn?.addEventListener("click", (e) => {
    e.preventDefault();
    if (!modeMenu) return;
    const willOpen = modeMenu.hidden;
    close();
    drawModeMenu();
    if (!willOpen) { closeModeMenu(); return; }
    modeMenu.hidden = false;
    modeBtn.setAttribute("aria-expanded", "true");
    modeLayer ??= pushLayer({ menu: true,
      alive: () => !!modeMenu && !modeMenu.hidden && modeMenu.getClientRects().length > 0,
      escape: () => { closeModeMenu(); modeBtn?.focus(); } });
  });
  document.addEventListener("mousedown", (e) => {
    if (modeMenu?.hidden) return;
    const t = e.target as Node;
    if (modeMenu?.contains(t) || modeBtn?.contains(t)) return;
    closeModeMenu();
  });

  let askMod: typeof import("./ask") | null = null;
  async function ask() {
    if (!askMod && chatEl) {
      askMod = await import("./ask");
      askMod.initAsk(chatEl, () => { chatEl.hidden = true; });
    }
    return askMod;
  }
  async function openChatIfAny() {
    const a = await ask();
    if (a?.askHasTurns()) a.askOpen();
  }
  async function closeChat() { (await ask())?.askClose(); }

  let groups: Group[] = [];
  let hits: Hit[] = [];
  let notice: ArmsNotice | null = null;
  let timer: number | undefined;
  let seq = 0;

  const close = () => {
    box.hidden = true;
    q.setAttribute("aria-expanded", "false");
  };
  const open = () => {
    box.hidden = false;
    q.setAttribute("aria-expanded", "true");
  };

  applyMode(mode, false);

  function draw(loading = false) {
    const head = `<div class="tb-rhead"><span class="hint">${COPY.ui.topbar.results}</span>
      <span class="hint">${COPY.ui.topbar.enterHint}</span></div>`
      + (notice && !loading ? `<p class="hint tb-rnote">${notice.text}</p>` : "");
    if (loading) {
      box.innerHTML = head + `<p class="hint tb-rnote">${loaderInline(COPY.search.searching)}</p>`;
      open(); return;
    }
    if (hits.length === 0) {
      box.innerHTML = head
        + `<p class="hint tb-rnote">${COPY.ui.topbar.noResults}</p>`
        + `<p class="hint tb-rnote">${COPY.ui.topbar.firstSlow}</p>`
        + foot();
      wireAll(); open(); return;
    }
    box.innerHTML = head + groupsHtml(groups, q.value) + foot();
    box.querySelectorAll<HTMLElement>(".tb-row").forEach((r) => {
      r.addEventListener("mousedown", (e) => e.preventDefault());
      r.addEventListener("click", () => go(hits[Number(r.dataset.hit)]));
    });
    wireAll();
    open();
  }

  async function openAllDocs() {
    close(); q.blur();
    const [{ openSheet }, { renderBrowse }] = await Promise.all([
      import("./components"), import("./surfaces/records"),
    ]);
    const sheet = openSheet({ title: COPY.ui.topbar.browseAll, size: "browse" });
    void renderBrowse(sheet.body, { close: sheet.close });
  }

  function foot(): string {
    return `<div class="tb-foot"><button class="tb-all" id="tb-all">${COPY.ui.topbar.browseAll}</button>`
      + `<button class="tb-all" id="tb-inside">${COPY.ui.topbar.searchInside}</button></div>`;
  }

  function wireAll() {
    box.querySelector("#tb-all")?.addEventListener("mousedown", (e) => {
      e.preventDefault();
      void openAllDocs();
    });
    box.querySelector("#tb-inside")?.addEventListener("mousedown", (e) => {
      e.preventDefault();
      const raw = q.value.trim();
      close(); q.blur();
      location.hash = searchHash(raw);
    });
  }

  function go(h: Hit | undefined) {
    if (!h) return;
    close();
    q.blur();
    openHit(h);
  }

  async function run(raw: string): Promise<boolean> {
    const mine = ++seq;
    draw(true);
    try {
      const [res, docs, listed] = await Promise.all([
        api.search(raw), api.docTitleMatches(raw).catch(() => null), api.docList(cfg.owner).catch(() => null),
      ]);
      if (mine !== seq) return false;
      notice = armsNotice(res);
      const dates = (row: any): string => {
        const day = dayOf(String(row?.updated_at || row?.temporal?.updated_at || ""));
        return day ? COPY.ui.home.updated(day) : "";
      };
      groups = groupHits({ docs: docs?.docs || [], nodeHits: res.node_hits || [], chunkRows: res.rows || [] },
        hereOf(location.hash) || navMode(), { title: docTitle, temporal: dates, primary: primaryOf(listed?.docs) });
      hits = flatHits(groups);
      draw();
      return true;
    } catch (failure) {
      if (mine !== seq) return false;
      groups = [];
      hits = [];
      notice = null;
      renderSearchError(box, failure, () => void run(raw), true);
      box.insertAdjacentHTML("beforeend", foot());
      wireAll();
      open();
      return false;
    }
  }

  q.addEventListener("input", () => {
    ++seq;
    window.clearTimeout(timer);
    if (mode === "ask") return;
    const raw = q.value.trim();
    if (raw.length < 2) { groups = []; hits = []; close(); return; }
    timer = window.setTimeout(() => void run(raw), 250);
  });
  q.addEventListener("focus", () => { if (mode === "find" && hits.length) open(); });
  q.addEventListener("blur", () => window.setTimeout(() => {
    if (mode === "find" && !box.contains(document.activeElement)) close();
  }, 120));
  q.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      close(); closeModeMenu();
      if (mode === "ask") void closeChat();
      q.blur(); return;
    }
    if (e.key !== "Enter") return;
    e.preventDefault();
    const raw = q.value.trim();
    if (mode === "ask") {
      if (!raw) return;
      q.value = "";
      void (async () => { (await ask())?.askSubmit(raw); })();
      return;
    }
    void (async () => {
      window.clearTimeout(timer);
      timer = undefined;
      if (!raw) return;
      if (raw.length >= 2 && !await run(raw)) return;
      close(); q.blur();
      runAct(enterAct(raw.length >= 2 ? groups : [], raw, hereOf(location.hash), navMode()));
    })();
  });

  const fromHash = () => {
    if (modeOf(location.hash) !== null || !/^#search(\/|$)/.test(location.hash)) return;
    let v = "";
    try { v = decodeURIComponent(location.hash.replace(/^#search\/?/, "")); } catch { return; }
    if (mode === "ask") applyMode("find");
    q.value = v;
  };
  fromHash();
  window.addEventListener("hashchange", fromHash);

  document.addEventListener("keydown", (e) => {
    if (!(e.key === "k" && (e.metaKey || e.ctrlKey))) return;
    e.preventDefault();
    if (shortcutsRest("command", e.target, document.activeElement)) return;
    q.focus();
    q.select();
  }, true);
}
