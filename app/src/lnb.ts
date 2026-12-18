import { api, cfg, isCommunitySpace, spaceKey } from "./api";
import type { NavTreeRes } from "./api";
import { COPY } from "./copy";
import { icon } from "./icons";
import { ownKey } from "./lnb-tree";
import { addTopics, topicTint, TOPIC_TINTS_EVENT } from "./topic-tint-table";
import { esc } from "./components";
import { loaderRows } from "./vinc-loaders.js";
import { buildTopicTree } from "./nav-model";
import type { TopicTreeModel } from "./nav-model";
import { go, modeOf, navMode, navState, onNavCommit, selFromHash, selOf } from "./nav-state";
import type { Sel } from "./nav-state";
import { nodesKey, revealPaths, rowAct, topicClick, topicOfDoc, topicOfNode, treeHtml } from "./lnb-tree-view";
import type { RowHit } from "./lnb-tree-view";
import { $, dropOldKind, lnbTopic, st, themeMode, tintStyle } from "./lnb-state";
import { mountViewSwitch } from "./view-switch";
import { topicRingIcon } from "./view-tint";
import { BAR_NARROW, drawerLayer, mountBottomBar } from "./bottom-bar";

const KEY_OPEN = "vinc.shell.lnb";
const KEY_EXPANDED = "vinc.shell.lnb.groups";
export const AGENTS_BOARD = "#home/agents";

let tree: NavTreeRes | null = null;
let model: TopicTreeModel = { topics: [], unfiled: [], paths: [] };
let loading = false;
let failed = false;
let painting = false;
let dataSpace = "";
let wired = false;

function feedTints(domains: string[]): void {
  if (dataSpace !== spaceKey()) return;
  painting = true;
  try { addTopics(dataSpace, domains); } finally { painting = false; }
}
export function lnbTopicTint(domain: string): string { return topicTint(domain, themeMode()); }
window.addEventListener(TOPIC_TINTS_EVENT, () => { if (!painting) paint(); });

function isOpen(): boolean {
  return localStorage.getItem(KEY_OPEN) !== "closed";
}

const COMPACT = BAR_NARROW;
const compact = () => window.matchMedia(COMPACT).matches;
const drawerOpen = () => compact() && $("shell")?.dataset.lnb === "open";
const closeDrawer = () => { if (drawerOpen()) setOpen(false, false); };
let dropLayer: (() => void) | null = null;

function drawerFocus(open: boolean): void {
  dropLayer?.();
  dropLayer = null;
  if (!open || !compact()) return;
  dropLayer = drawerLayer({ open: drawerOpen, close: () => setOpen(false, false), focus: (id) => $(id)?.focus() });
  const first = $("lnb-body")?.querySelector<HTMLElement>(".lnb-group, .lnb-doc, .lnb-fold") ?? $("lnb-home-row") ?? $("lnb-agents-row");
  first?.focus({ preventScroll: true });
}

function setOpen(open: boolean, persist = true) {
  if (persist) localStorage.setItem(KEY_OPEN, open ? "open" : "closed");
  document.getElementById("shell")?.setAttribute("data-lnb", open ? "open" : "closed");
  $("bb-nav")?.setAttribute("aria-expanded", String(open && compact()));
  drawerFocus(open);
  const t = $("tb-shell-toggle");
  if (t) {
    t.setAttribute("aria-expanded", String(open));
    const label = open ? COPY.ui.lnb.close : COPY.ui.lnb.open;
    t.setAttribute("aria-label", label);
    t.setAttribute("data-tip", label);
    t.classList.toggle("on", open);
  }
}

export const agentsCurrent = (hash: string): boolean => /^#home\/agents(\/|$)/.test(hash);

function activeSel(): Sel | null {
  const m = modeOf(location.hash);
  if (m === "graph") return selOf(navState());
  if (m === "docs") return selFromHash(location.hash);
  return null;
}

function activeTopic(a: Sel | null): string {
  if (!a) return "";
  if (a.kind === "topic") return a.topic;
  if (a.kind === "doc") return a.topic || topicOfDoc(model, a.doc);
  if (a.kind === "node") return a.topic || topicOfNode(model, a.id);
  return "";
}

let lastReveal = "";
function reveal(a: Sel | null): void {
  const topic = activeTopic(a);
  const key = `${a?.kind || ""}:${topic}`;
  if (key === lastReveal) return;
  lastReveal = key;
  if (!topic || topic.includes(",")) return;
  for (const p of revealPaths(topic)) st.expanded.add(p);
  if (a?.kind === "doc") st.expanded.add(ownKey(topic));
  if (a?.kind === "node") st.expanded.add(nodesKey(topic));
}

function paintHomeRow(): void {
  const row = $("lnb-home-row");
  if (!row) return;
  if (!agentsCurrent(location.hash) && activeSel()?.kind === "all") row.setAttribute("aria-current", "page");
  else row.removeAttribute("aria-current");
}

function paintAgentsRow(): void {
  const row = $("lnb-agents-row");
  if (!row) return;
  if (agentsCurrent(location.hash)) row.setAttribute("aria-current", "page");
  else row.removeAttribute("aria-current");
}

let refreshSeq = 0;

export async function refreshLnb(opts: { quiet?: boolean } = {}): Promise<void> {
  const seq = ++refreshSeq, space = spaceKey();
  const stale = () => seq !== refreshSeq;
  if (!opts.quiet) {
    loading = true; failed = false;
    paint();
  }
  try {
    const next = await api.navTree(cfg.owner, { nodes: true });
    if (stale()) return;
    tree = next;
    model = buildTopicTree(tree);
    dataSpace = space;
    feedTints(model.paths);
    failed = !tree?.executed;
  } catch {
    if (stale()) return;
    if (opts.quiet) return;
    tree = null; model = buildTopicTree(null); failed = true;
  }
  loading = false;
  paint();
  window.dispatchEvent(new CustomEvent("vinc:agents-changed"));
}

const addTip = (): string => COPY.author.addTip;
function paintHead(n?: number): void {
  const h = $("lnb-head");
  if (!h) return;
  const ro = isCommunitySpace(cfg.team);
  h.innerHTML = n === undefined ? ""
    : `<div class="lnb-sec"><span class="lnb-sec-label">${esc(COPY.ui.lnb.documents)}</span>`
      + `<span class="lnb-sec-end${ro ? " no-add" : ""}"><span class="lnb-gcount">${n || "·"}</span>`
      + (ro ? "" : `<button class="rail-x lnb-add" type="button" aria-haspopup="menu"
           aria-label="${esc(addTip())}" data-tip="${esc(addTip())}">+</button>`) + `</span></div>`;
}

function paint() {
  paintHomeRow();
  paintAgentsRow();
  const body = $("lnb-body");
  if (!body) return;
  if (loading && !tree) {
    paintHead();
    body.innerHTML = loaderRows(COPY.ui.lnb.loading, { count: 5, compact: true });
    return;
  }
  if (failed) {
    paintHead();
    body.innerHTML = `<p class="lnb-none hint">${esc(COPY.ui.lnb.failed)}</p>`
      + `<button class="btn btn-quiet lnb-retry" id="lnb-retry">${esc(COPY.ui.lnb.retry)}</button>`;
    return;
  }
  painting = true;
  try { window.dispatchEvent(new Event(TOPIC_TINTS_EVENT)); } finally { painting = false; }
  paintHead(model.topics.length);
  if (!model.topics.length && !model.unfiled.length) {
    body.innerHTML = `<p class="lnb-none hint">${esc(COPY.ui.lnb.empty)}</p>`
      + `<button class="btn btn-quiet lnb-retry" id="lnb-add">${esc(COPY.ui.lnb.emptyCta)}</button>`;
    return;
  }
  const active = activeSel();
  reveal(active);
  body.innerHTML = treeHtml(model, { expanded: st.expanded, seen: st.seenDefault, active, tint: tintStyle, ring: topicRingIcon(11, 2) });
}

function spinCaret(row: HTMLElement, open: boolean): void {
  if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
  const caret = row.querySelector<HTMLElement>(":scope > .lnb-caret");
  if (!caret) return;
  caret.style.transition = "none";
  caret.style.transform = open ? "rotate(0deg)" : "rotate(90deg)";
  void caret.offsetWidth;
  caret.style.transition = "";
  caret.style.transform = "";
}

function rowFor(key: string): HTMLElement | null {
  const body = $("lnb-body");
  if (!body) return null;
  if (key.startsWith("nodes:")) return body.querySelector<HTMLElement>(`[data-nfold="${CSS.escape(key.slice(6))}"]`);
  return key.startsWith("own:")
    ? body.querySelector<HTMLElement>(`[data-fold="${CSS.escape(key.slice(4))}"]`)
    : body.querySelector<HTMLElement>(`.lnb-group[data-group="${CSS.escape(key)}"]`);
}

function toggleRow(key: string): void {
  const hadFocus = !!document.activeElement?.closest("#lnb-body");
  const set = st.expanded;
  if (set.has(key)) set.delete(key); else set.add(key);
  paint();
  const row = rowFor(key);
  if (!row) return;
  spinCaret(row, set.has(key));
  if (hadFocus) row.focus();
}

function act(hit: RowHit): void {
  const a = rowAct(modeOf(location.hash), navMode(), hit);
  if ("entry" in a) void go(a.entry);
  else if (location.hash !== a.hash) location.hash = a.hash;
  else closeDrawer();
}

const keyOf = (cur: HTMLElement): string | null =>
  cur.dataset.nfold !== undefined ? nodesKey(cur.dataset.nfold)
  : cur.dataset.fold !== undefined ? ownKey(cur.dataset.fold)
  : cur.classList.contains("lnb-group") ? (cur.dataset.group ?? "") : null;

export function repaintLnb(): void { paint(); }

export function mountLnb(opts: { deferLoad?: boolean } = {}) {
  if (wired) return;
  wired = true;
  const root = $("lnb");
  if (!root) return;
  st.expanded = new Set();
  try { localStorage.removeItem(KEY_EXPANDED); } catch {} // catch-allow: localStorage unavailable in restricted context
  dropOldKind(localStorage);

  $("lnb-head")?.addEventListener("click", (e) => {
    const b = (e.target as HTMLElement).closest<HTMLElement>(".lnb-add");
    if (!b) return;
    const r = b.getBoundingClientRect();
    const topic = lnbTopic() || undefined;
    void import("./authoring").then((m) => m.openCreateMenu(r.left, r.bottom + 4, topic));
  });
  const shellToggle = $("tb-shell-toggle");
  if (shellToggle) {
    shellToggle.innerHTML = icon("sidebar", 18);
    shellToggle.addEventListener("click", () =>
      setOpen($("shell")?.dataset.lnb !== "open", !compact()));
  }
  setOpen(isOpen() && !compact(), false);
  window.matchMedia(COMPACT).addEventListener("change", (e) =>
    setOpen(!e.matches && isOpen(), false));

  const homeRow = $("lnb-home-row");
  if (homeRow) {
    const name = COPY.ui.home.nav;
    const homeSvg = `<svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M3 10.5L12 3l9 7.5"/><path d="M5.5 9.5V20h13V9.5"/><path d="M9.5 20v-6h5v6"/></svg>`;
    homeRow.innerHTML = `<span class="lnb-mk" aria-hidden="true"><span class="icon" style="--icon-size:16px" aria-hidden="true">${homeSvg}</span></span><span class="rail-name">${esc(name)}</span>`;
    homeRow.setAttribute("aria-label", name);
    homeRow.setAttribute("data-tip", name);
    homeRow.addEventListener("click", () => act({ kind: "home" }));
  }

  const agents = $("lnb-agents-row");
  if (agents) {
    const name = COPY.ui.lnb.kinds["agent.short"];
    agents.innerHTML = `<span class="lnb-mk" aria-hidden="true">${icon("domains", 16)}</span><span class="rail-name">${esc(name)}</span>`;
    agents.setAttribute("aria-label", name);
    agents.setAttribute("data-tip", COPY.ui.lnb.kinds.agent);
    agents.addEventListener("click", () => {
      if (location.hash !== AGENTS_BOARD) location.hash = AGENTS_BOARD;
      else closeDrawer();
    });
  }
  const topicsMini = $("lnb-topics-mini");
  if (topicsMini) {
    topicsMini.innerHTML = icon("ring", 18);
    topicsMini.setAttribute("aria-label", COPY.ui.lnb.documents);
    topicsMini.setAttribute("data-tip", COPY.ui.lnb.documents);
    topicsMini.addEventListener("click", () => setOpen(true, !compact()));
  }
  const label = $("lnb-view-label");
  if (label) label.textContent = COPY.ui.lnb.view;
  mountViewSwitch();

  const settingsBtn = $("rail-settings");
  if (settingsBtn) {
    settingsBtn.setAttribute("aria-label", COPY.ui.topbar.settings);
    settingsBtn.setAttribute("data-tip", COPY.ui.topbar.settings);
    if (!settingsBtn.querySelector(".icon")) settingsBtn.insertAdjacentHTML("afterbegin", icon("settings", 18));
    if (!settingsBtn.querySelector(".rail-name"))
      settingsBtn.insertAdjacentHTML("beforeend", `<span class="rail-name">${esc(COPY.ui.topbar.settings)}</span>`);
  }
  settingsBtn?.addEventListener("click", () =>
    void import("./surfaces/settings").then((m) => m.openSettings("general", undefined, true)));

  const body = $("lnb-body")!;
  body.addEventListener("click", (e) => {
    const t = e.target as HTMLElement;
    const nd = t.closest<HTMLElement>(".lnb-node");
    if (nd) {
      const id = nd.dataset.nodeid || "";
      if (id) act({ kind: "node", id, topic: nd.dataset.dom || "" });
      return;
    }
    const doc = t.closest<HTMLElement>(".lnb-doc");
    if (doc) {
      const id = doc.dataset.doc || "";
      if (id) act({ kind: "doc", doc: id, node: doc.dataset.node || undefined, topic: doc.dataset.dom || "" });
      return;
    }
    const fold = t.closest<HTMLElement>(".lnb-fold");
    if (fold) { const k = keyOf(fold); if (k !== null) toggleRow(k); return; }
    const group = t.closest<HTMLElement>(".lnb-group");
    if (group) {
      const path = group.dataset.group ?? "";
      if (!path) { toggleRow(path); return; }
      if (topicClick(activeTopic(activeSel()) === path && activeSel()?.kind === "topic") === "toggle") { toggleRow(path); return; }
      st.expanded.add(path);
      act({ kind: "topic", topic: path });
      paint();
      return;
    }
    if (t.closest("#lnb-retry")) { void refreshLnb(); return; }
    if (t.closest("#lnb-add")) void import("./surfaces/settings").then((m) => m.openSettings("data"));
  });
  body.addEventListener("keydown", (e) => {
    const cur = (e.target as HTMLElement).closest<HTMLElement>(".lnb-group, .lnb-fold, .lnb-doc");
    if (!cur) return;
    const rows = [...body.querySelectorAll<HTMLElement>(".lnb-group, .lnb-fold, .lnb-doc")];
    const i = rows.indexOf(cur);
    const key = keyOf(cur);
    const open = key !== null && st.expanded.has(key);
    const to = (el: HTMLElement | null | undefined) => { e.preventDefault(); el?.focus(); };
    switch (e.key) {
      case "ArrowDown": to(rows[i + 1]); break;
      case "ArrowUp": to(rows[i - 1]); break;
      case "Home": to(rows[0]); break;
      case "End": to(rows[rows.length - 1]); break;
      case "ArrowRight":
        if (key === null) break;
        e.preventDefault();
        if (open) rows[i + 1]?.focus(); else toggleRow(key);
        break;
      case "ArrowLeft": {
        e.preventDefault();
        if (key !== null && open) { toggleRow(key); break; }
        const prev = cur.closest(".lnb-docs")?.previousElementSibling as HTMLElement | null;
        (prev?.classList.contains("lnb-grow") ? prev.querySelector<HTMLElement>(".lnb-group") : prev)?.focus();
        break;
      }
    }
  });
  body.addEventListener("contextmenu", (e) => {
    const group = (e.target as HTMLElement).closest<HTMLElement>(".lnb-group");
    const domain = group?.dataset.group;
    if (!domain) return;
    e.preventDefault();
    void domainMenu(domain, e as MouseEvent);
  });

  window.addEventListener("hashchange", closeDrawer);
  onNavCommit(closeDrawer);
  document.addEventListener("click", (e) => {
    const t = e.target as HTMLElement;
    if (drawerOpen() && t.isConnected && !t.closest("#lnb, #bb-nav, .ctx-menu, [role=menu], [role=dialog]")) closeDrawer();
  });
  mountBottomBar({ toggleDrawer: () => setOpen(!drawerOpen(), false) });

  window.addEventListener("hashchange", paint);
  onNavCommit(paint);
  if (opts.deferLoad) {
    loading = true;
    failed = false;
    paint();
  } else {
    void refreshLnb();
  }
}

async function domainMenu(domain: string, ev: MouseEvent) {
  const { openContextMenu, promptText } = await import("./components");
  const authoring = await import("./authoring");
  openContextMenu(ev.clientX, ev.clientY, [
    { label: COPY.author.hereDoc, run: () => authoring.startNewDoc(domain) },
    { label: COPY.author.hereNode, run: () => void authoring.startNewNode({ topic: domain }) },
    {
    label: COPY.ui.domains.rename,
    run: () => void (async () => {
      const next = await promptText(COPY.ui.domains.renameAsk(domain), domain,
        COPY.ui.domains.rename, COPY.ui.viewx.delCancel, COPY.ui.domains.unassign);
      if (next === null || next === domain) return;
      try {
        const r: any = await api.domainRename(cfg.owner, domain, next);
        if (!r.executed) throw new Error(r.error || "rename failed");
      } catch { return; }
      await refreshLnb();
      window.dispatchEvent(new HashChangeEvent("hashchange"));
    })(),
  }]);
}
