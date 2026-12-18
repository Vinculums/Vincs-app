import { api, cfg, WEB, teamsApi, viewScope, viewAccess, spaceKey, storeDownReason, isWriteConflict, storage, restartSidecar, type GraphEdge, type GraphNode,
         type NodeLinks, type NodeContext } from "../api";
import { COPY } from "../copy";
import { go, commit, plan, navState, seedNav, markLoaded, navLoading, escapeStep, scopeDomains, inScope, canGoBack, goBack,
         type NavState, type NavHost, type LoadResult } from "../nav-state";
import { setPageTitle, pageTitleOf } from "../page-title";
import { toN3, nodeStatsHTML } from "../view-n3";
import { viewSessionCache } from "../view-session-cache";
import { isDataLayer } from "../graph-layer";
import { createGraphLoader } from "../view-graph-loader";
import { retainedViews, restoreRetained } from "../view-retained";
import { mountDial, dialDataFrom, type DialHandle } from "./view-dial";
import { entityBrief } from "../entity-panel";
import { openShareSheet } from "../sheets";
import { sayings, statedStart, decisionSteps, type ItemLink, type Step } from "../item-page";
import { esc, openContextMenu, confirmDestructive } from "../components";
import { hostOf } from "../storage-mode";
import { shortcutsRest } from "../keys";
import { wireAsk, askRowHTML, nodeAskItems, SHARE_DEPTH } from "./view-ask";
import { disposeEditorsIn, docEditorOpen } from "../doc-editor";

import { dayOf, localStamp } from "../view-prefs";
import { isReservedScope } from "../graph-hide";
import { refreshGraphTools } from "../view-hooks";
import { refreshLnb } from "../lnb";
import { isAgentRoleId, stripRolePrefix } from "../agent-roster";
import { createPropsCard } from "./view-props-card";
import { createRail } from "./view-rail";
import { createCards, detailErrorHTML } from "./view-cards";
import { createEdgeDetail } from "./view-edge";
import { createReader } from "./view-reader";
import type { N3, ViewHost } from "./view-host";
import { closeFloatPanel, isFloatPanelOpen } from "../float-panel";
import { bindSurface } from "../surface-binding";
import { emptyInviteHtml } from "../empty-invite";
import { connectPanelHtml, wireConnectPanel } from "../connect-panel";
import { arrivedHTML, emptyKind, hasNodes } from "./view-dial-empty";
import { takePendingNewDoc } from "../authoring";
import { detailState, detailFailure, topicDetailHTML, type DetailState } from "../topic-detail";
import { bindTopicDescription, type TopicDraft } from "../topic-description";

import { type ThemeMode } from "../theme";
import { loaderBlock, loaderInline } from "../vinc-loaders.js";
import { openDocActHTML } from "../doc-node-card";
const curMode = (): ThemeMode =>
  document.documentElement.dataset.theme === "dark" ? "dark" : "light";

let liveGen = 0;
let disposeView: (() => void) | undefined;
let applyAddress: ((hash: string) => void) | null = null;
export function leaveView(): void { disposeView?.(); disposeView = undefined; applyAddress = null; ++liveGen; setPageTitle(null); }
export function applyViewUrl(hash: string): boolean {
  if (!applyAddress) return false;
  applyAddress(hash);
  return true;
}

let themeRepaint: (() => void) | null = null;
export function repaintView(): void { themeRepaint?.(); }

export async function renderView(el: HTMLElement, resume = false) {
  leaveView();
  const myGen = ++liveGen;
  const restoreEntryScope = resume && location.hash === "#view";
  const mountScope = viewScope();
  const accessJob = new AbortController();
  disposeView = () => accessJob.abort();
  const firstAccess = WEB ? viewAccess(mountScope, accessJob.signal).catch(() => null) : Promise.resolve(null);
  const holdsRetained = WEB && !viewSessionCache.count && !viewSessionCache.hasBookmark && retainedViews.has();
  const entryAccess = WEB && (viewSessionCache.count || viewSessionCache.hasBookmark || holdsRetained)
    ? await firstAccess : null;
  if (myGen !== liveGen || mountScope.key !== viewScope().key) { accessJob.abort(); return; }
  if (entryAccess) {
    viewSessionCache.activate(entryAccess.session, entryAccess.revision);
    if (holdsRetained) {
      await restoreRetained(entryAccess.session, entryAccess.revision);
      if (myGen !== liveGen || mountScope.key !== viewScope().key) { accessJob.abort(); return; }
    }
  }
  const bookmark = entryAccess && restoreEntryScope ? viewSessionCache.last(entryAccess.session) : undefined;
  el.innerHTML = `
    <div id="view-canvas"></div>
    <!-- 하단 바에는 **지표만** 남는다(D71). 렌즈는 상단 바로 올라갔고,
         지금은 그 바의 **오른쪽**에 있다(왼쪽은 설정·도구·규칙 = 앱을 다루는 일).
         하단 바의 남은 일은 "지금 화면이 무엇을 세고 있는가" 하나다. 지표는 여전히
         떠 있는 알약이 아니라 상태 표시줄이다(떠 있는 알약은 배너로 읽혀 무시된다
         — D65). -->
    <div id="view-chrome">
      <div id="view-metrics"></div>
    </div>
    <div id="view-detail" hidden></div>
    <!-- 폭 조절 그립은 패널의 **형제**다: 패널 내용은 화면마다 innerHTML 로 갈리는데
         (상세·관계·드릴다운·리더) 그 안에 두면 매번 다시 붙이고 다시 배선해야 한다. -->
    <div id="rail-grip" role="separator" aria-orientation="vertical"
         aria-controls="view-detail" tabindex="0" hidden></div>
    <!-- 인캔버스 크롬의 위치는 CSS 가 정한다. 문서 패널이 캔버스 위에 떠 있으므로
         패널 폭만큼 크롬을 밀지 않는다. 임베드 배치의 오프셋은 CSS 변수가 맡는다. -->
    <div id="view-msg"></div>
    <div id="view-tools"></div>
  `;
  const canvas = el.querySelector<HTMLElement>("#view-canvas")!;
  const detail = el.querySelector<HTMLElement>("#view-detail")!;
  const railGrip = el.querySelector<HTMLElement>("#rail-grip")!;
  const shell = document.getElementById("shell");
  const docpane = document.getElementById("docpane");
  document.getElementById("docpane-body")?.append(detail);
  if (docpane) docpane.append(railGrip);
  const msg = el.querySelector<HTMLElement>("#view-msg")!;
  const metricsBar = el.querySelector<HTMLElement>("#view-metrics")!;
  const host: ViewHost = {
    detail,
    reloadNode: (nd) => { ctxCache = null; return loadNodeSource(nd); },
    isLive: () => myGen === liveGen,
    dropPick,
    closeRail: () => rail.closeRail(),
    closePanel: () => void go({ via: "panel-close" }),
    openPanel: () => void go({ via: "panel-open" }),
    go,
    openEdgeDetail: (e) => { void go({ via: "edge" }); return openEdgeDetail(e); },
    homeCardPos,
    topicColour: (domain) => compass?.colour(domain),
    canBack: canGoBack,
    back: () => { if (!goBack()) void go({ via: "panel-close" }); },
    wireDetailBack,
    lastNode: () => lastNode,
    focusedId: () => navState().focus || "",
    nodeContextOnce: (id) => nodeContextOnce(id),
    dropNodeContext: () => { ctxCache = null; },
    showLevel: (opts) => reload(opts),
    afterDelete: () => { void commit({ ...navState(), focus: null, panel: "none" }); void reload(); },
    openRail: () => rail.openRail(),
    openInlineRail: (target) => rail.openInlineRail(target),
    railHeadHTML: (caption) => rail.railHeadHTML(caption),
    wireRailHead: () => rail.wireRailHead(),
    curNodes: () => curNodes,
    curEdges: () => curEdges,
    railRevision: () => rail.revision,
    railFull: () => rail.full,
    railAskCounts: () => railAskCounts,
    dropRailAskCounts: () => { railAskCounts = null; },
    openDoc: (docId, nodeId) => void go({ via: "reader", doc: docId, node: nodeId }),
    noteTitle,
  };
  const rail = createRail(host, { el, shell, docpane, railGrip, onInlineChange: (open) => compass?.setDetailOpen(open) });
  const { openRail, openInlineRail, railHeadHTML, wireRailHead } = rail;


  let compass: DialHandle | null = null;
  let compassDisposeWrapped = false;
  let lastNode: N3 | null = null;
  let pickTarget: ((id: string, title: string) => void) | null = null;
  let curEdges: GraphEdge[] = [];
  let curNodes: GraphNode[] = [];
  function setCurNodes(next: GraphNode[]): void {
    curNodes = next;
  }
  let paintedMode = curMode();
  function retheme(): void {
    const mode = curMode();
    if (mode === paintedMode) return;
    paintedMode = mode;
    compass?.retheme();
    document.querySelectorAll<HTMLElement>(".float-mark[data-domain]").forEach((mk) => {
      const t = compass?.colour(mk.dataset.domain || "");
      if (t) mk.style.color = t; else mk.style.removeProperty("color");
    });
  }
  themeRepaint = () => { if (myGen === liveGen && canvas.isConnected) retheme(); };
  const titles = new Map<string, string>();
  let shownPanel = "";
  let cardFor = "";
  let readerChunk: number | undefined;

  function setMsg(html: string) {
    msg.innerHTML = html;
    msg.style.display = html ? "grid" : "none";
    msg.querySelector("[data-import]")?.addEventListener("click", async () => {
      const { pickAndImport } = await import("../sheets");
      pickAndImport();
    });
    if (msg.querySelector("[data-invite]")) {
      void import("../empty-invite").then(({ wireEmptyInvite }) =>
        wireEmptyInvite(msg, async (nodeId) => {
          await reload();
          if (nodeId) void go({ via: "search", id: nodeId });
        }));
    }
    msg.querySelector("[data-ei-all]")?.addEventListener("click", () => {
      void go({ via: "crumb", topic: null });
    });
    msg.querySelector("[data-view-retry]")?.addEventListener("click", () => {
      void reload();
    });
    if (msg.querySelector("[data-connect-panel]")) wireConnectPanel(msg);
  }
  let spaceEmpty = false;
  function showSpaceEmpty() {
    spaceEmpty = true;
    setMsg(connectPanelHtml());
    void api.docList(cfg.owner).then((r) => {
      const docs = r.count ?? (r.docs || []).length;
      if (spaceEmpty && myGen === liveGen && emptyKind(false, docs) === "invite") setMsg(emptyInviteHtml(COPY.view.idle));
    }).catch(() => undefined);
  }
  function showArrived() {
    if (msg.querySelector("[data-view-arrived]")) return;
    msg.insertAdjacentHTML("beforeend", arrivedHTML());
    msg.querySelector("[data-view-arrived-go]")?.addEventListener("click", () => { spaceEmpty = false; void reload(); });
  }

  const readFailedBox = () => `<div class="empty" role="alert"><p>${COPY.view.error}</p>
      <p><button class="btn" type="button" data-view-retry>${esc(COPY.ui.lnb.retry)}</button></p></div>`;

  function emptyFor(domains: string[]): string {
    return domains.length
      ? emptyInviteHtml(COPY.view.scopeEmpty, { scoped: true })
      : emptyInviteHtml(COPY.view.idle);
  }


  function dropPick() {
    if (!pickTarget) return;
    pickTarget = null;
    dispatchEvent(new CustomEvent("vinc:pick-cancel"));
  }
  const onKey = (e: KeyboardEvent) => {
    if (myGen !== liveGen) { document.removeEventListener("keydown", onKey); return; }
    if (shortcutsRest("surface", e.target, document.activeElement, docEditorOpen())
        && e.key !== "Escape") return;
    if (e.key !== "Escape") return;
    const step = escapeStep(navState(), isFloatPanelOpen());
    if (!step) {
      if (!detail.hidden) { e.preventDefault(); rail.closeRail(); }
      return;
    }
    e.preventDefault();
    if ("card" in step) { closeFloatPanel(); return; }
    void commit(step.next, { push: step.push });
  };
  document.addEventListener("keydown", onKey);


  function drawMetrics(nodes: { degree?: number; ts?: string }[] | null, totalPool?: number) {
    if (!nodes || nodes.length === 0) {
      if (totalPool && totalPool > 0) {
        metricsBar.innerHTML = `<span class="a2-metric"><b class="pl-num">0/${totalPool}</b>${esc(COPY.ui.viewx.mFiltered)}</span>`;
      } else {
        metricsBar.innerHTML = "";
      }
      return;
    }
    const total = nodes.length;
    const linked = nodes.filter((n) => (n.degree || 0) > 0).length;
    const orphan = total - linked;
    const rawRate = total ? Math.round((linked / total) * 100) : 0;
    const rate = orphan > 0 ? Math.min(99, rawRate) : rawRate;
    const latest = nodes.map((n) => n.ts || "").filter(Boolean).sort().pop() || "";
    const cell = (label: string, value: string, act = false, tip = "") =>
      `<span class="a2-metric${act ? " metric-act" : ""}"${tip ? ` title="${esc(tip)}"` : ""}${act ? ' data-orphans="1" role="button" tabindex="0"' : ""}>`
      + `<b class="pl-num">${value}</b>${label}</span>`;
    const isFiltered = !!totalPool && total < totalPool;
    const countLabel = isFiltered ? esc(COPY.ui.viewx.mFiltered) : COPY.ui.viewx.mDocs;
    const countValue = isFiltered ? `${total}/${totalPool}` : String(total);
    metricsBar.innerHTML =
      cell(countLabel, countValue)
      + cell(COPY.ui.viewx.mLinked, `${linked}/${total} (${rate}%)`)
      + cell(COPY.ui.viewx.mOrphan, String(orphan), orphan > 0)
      + (latest ? cell(COPY.ui.viewx.mLatest, esc(dayOf(localStamp(latest))),
        false, `${COPY.ui.viewx.mDateTip} ${localStamp(latest).replace("T", " ")}`) : "");
    const openOrphans = () => {
      void go({ via: "edge" });
      void openDrilldown(scopeDomains(navState().scope)[0] || "", "orphan");
    };
    const orphansCell = metricsBar.querySelector<HTMLElement>("[data-orphans]");
    orphansCell?.addEventListener("click", openOrphans);
    orphansCell?.addEventListener("keydown", (e) => {
      if (e.key === "Enter" || e.key === " ") {
        e.preventDefault();
        openOrphans();
      }
    });
  }


  const n3Of = (id: string, scope: string | null): N3 => {
    const raw = curNodes.find((n) => n.id === id);
    if (raw) return toN3([raw], scope)[0];
    const lbl = compass?.has(id) ? compass.titleOf(id) : titles.get(id) || id.replace(/^[a-z]+:/, "");
    return { id, label: lbl, domain: "", degree: 0 } as N3;
  };
  const topicN3 = (scope: string): N3 => {
    const path = scopeDomains(scope)[0] || "";
    return { id: `domain:${path}`, label: path.split("/").pop() || path, domain: path, degree: 0 } as N3;
  };

  const loader = createGraphLoader({
    mountScope, accessJob, firstAccess,
    seq: () => showSeq,
    alive: () => myGen === liveGen && canvas.isConnected,
  });
  let displayedScene: { key: string; domains: string[] } | undefined;
  const markDisplayed = (domains: string[]) => {
    displayedScene = { key: loader.scopeKey!, domains: [...domains] };
  };
  const dispose = () => {
    const retained = loader.retained;
    if (retained && displayedScene?.key === retained.key
        && mountScope.key === viewScope().key && myGen === liveGen) {
      viewSessionCache.remember(retained.session, retained.key, retained.revision, displayedScene.domains);
    }
    accessJob.abort(); loader.abort();
    closeFloatPanel();
    if (!detail.hidden) rail.closeRail();
    shownPanel = "";
    removalObserver.disconnect(); swapSurface();
  };
  disposeView = dispose;
  const removalObserver = new MutationObserver(() => {
    if (canvas.isConnected && myGen === liveGen) return;
    dispose();
  });
  removalObserver.observe(document.body, { childList: true, subtree: true });
  let fullGraph: { key: string; nodes: GraphNode[]; edges: GraphEdge[] } | null = null;
  const scopeGraphs = new Map<string, { nodes: GraphNode[]; edges: GraphEdge[] }>();
  function clearGraphCache() {
    fullGraph = null;
    scopeGraphs.clear();
  }
  function filterGraphForScope(nodes: GraphNode[], edges: GraphEdge[], scope: string | null): { nodes: GraphNode[]; edges: GraphEdge[] } {
    if (scope === null) return { nodes, edges };
    const byId = new Map(nodes.map((n) => [n.id, n]));
    const isDl = (n: GraphNode | undefined) => !!n && isDataLayer(String(n.id), String(n.kind));
    const keep = new Set<string>();
    for (const n of nodes) if (!isDl(n) && inScope(scope, n.domain)) keep.add(n.id);
    let grew = true;
    while (grew) {
      grew = false;
      for (const e of edges) {
        if (keep.has(e.source) && !keep.has(e.target) && isDl(byId.get(e.target))) { keep.add(e.target); grew = true; }
        if (keep.has(e.target) && !keep.has(e.source) && isDl(byId.get(e.source))) { keep.add(e.source); grew = true; }
      }
      for (const id of [...keep]) {
        const n = byId.get(id);
        for (const ty of Array.isArray(n?.types) ? n.types : []) {
          const s = String(ty);
          const cid = s.startsWith("concept:type.") ? s : `concept:type.${s}`;
          if (byId.has(cid) && !keep.has(cid)) { keep.add(cid); grew = true; }
        }
      }
    }
    return {
      nodes: nodes.filter((n) => keep.has(n.id)),
      edges: edges.filter((e) => keep.has(e.source) && keep.has(e.target)),
    };
  }
  async function showGraphScope(scope: string | null): Promise<LoadResult> {
    const domains = scopeDomains(scope);
    if (isReservedScope(domains)) { swapSurface(); setMsg(emptyFor(domains)); return "failed"; }
    const scopeKeyStr = scope ?? "";
    let nodes: GraphNode[];
    let edges: GraphEdge[];
    const cachedFull = fullGraph && fullGraph.key === mountScope.key ? fullGraph : null;
    const cachedScope = scopeGraphs.get(`${mountScope.key}|${scopeKeyStr}`);
    if (cachedFull) {
      const sliced = filterGraphForScope(cachedFull.nodes, cachedFull.edges, scope);
      nodes = sliced.nodes;
      edges = sliced.edges;
      swapSurface();
    } else if (cachedScope) {
      nodes = cachedScope.nodes;
      edges = cachedScope.edges;
      swapSurface();
    } else {
      setMsg(loaderBlock("mark", COPY.view.loading(domains.length ? 1 : 0)));
      const res = await loader.fetchGraph({ domains });
      if (res.stale) return "stale";
      swapSurface();
      if (!res.executed) { setMsg(readFailedBox()); return "failed"; }
      nodes = (res.nodes || []).filter((n) => !n.topic_description && n.kind !== "domain" && n.kind !== "area");
      edges = res.edges || [];
      if (nodes.length > 0) {
        if (scope === null) fullGraph = { key: mountScope.key, nodes, edges };
        scopeGraphs.set(`${mountScope.key}|${scopeKeyStr}`, { nodes, edges });
      }
    }
    if (nodes.length === 0) {
      if (emptyKind(domains.length > 0, 0) === "scoped") setMsg(emptyFor(domains)); else showSpaceEmpty();
      return "failed";
    }
    spaceEmpty = false;
    setMsg("");
    curEdges = edges;
    setCurNodes(nodes);
    drawMetrics(nodes);
    compass = mountDial(canvas, dialDataFrom(nodes, curEdges), { store: spaceKey(),
      onOpen: compassOpen, onSelect: compassSelect,
      onDeselect: () => { if (navState().focus || navState().panel !== "none") void go({ via: "clear" }); },
      visit: { space: spaceKey() },
      visitScope: scope,
      onFilter: (visibleIds, totalCount) => {
        if (visibleIds.size >= totalCount) drawMetrics(curNodes, curNodes.length);
        else drawMetrics(curNodes.filter((n) => visibleIds.has(n.id)), curNodes.length);
      },
      brief: (id, asOf) => entityBrief(id, asOf) });
    if (!compassDisposeWrapped) {
      const prevDispose = disposeView; compassDisposeWrapped = true;
      disposeView = () => {
        prevDispose?.();
        if (compass) {
          if (detail.parentElement === compass.detailSlot) document.getElementById("docpane-body")?.append(detail);
          compass.destroy();
          compass = null;
        }
      };
    }
    markDisplayed(domains);
    return "ok";
  }

  const rawOf = (id: string) => curNodes.find((n) => n.id === id);
  const entryFor = (id: string) => {
    const raw = rawOf(id);
    const dl = isDataLayer(id, raw?.kind) || id === "type:none";
    return { id, domain: raw ? raw.domain || "" : dl ? "" : undefined, bridge: raw?.kind === "bridge" || (dl && !raw?.domain) };
  };
  function compassSelect(id: string) { void go({ via: "canvas-node", ...entryFor(id) }); }
  function compassOpen(id: string) {
    if (id.startsWith("topic:")) { void go({ via: "topic-open", topic: id.slice(6) }); return; }
    void go({ via: "canvas-open", ...entryFor(id) });
  }


  function homeCardPos(): { x: number; y: number } {
    const r = (el.querySelector("#view-canvas") ?? el).getBoundingClientRect();
    const step = parseFloat(getComputedStyle(document.documentElement)
      .getPropertyValue("--shell-gap")) * 16 || 8;
    const w = (parseFloat(getComputedStyle(document.documentElement).fontSize) || 16) * 19;
    if (compass && r.width >= 768) return { x: Math.round(r.right - w - step * 2), y: Math.round(r.top + step * 2) };
    return { x: Math.round(r.left + step * 2), y: Math.round(r.top + step * 2) };
  }

  function noteTitle(id: string, title: string) {
    if (!title || titles.get(id) === title) return;
    titles.set(id, title);
    if (navState().focus === id) navHost.title(navState());
  }
  const labelOf = (id: string): string => {
    const raw = rawOf(id);
    return titles.get(id) || (raw && raw.label !== raw.id ? raw.label : id.replace(/^[a-z]+:/, ""));
  };

  function centre(next: NavState, prev: NavState, fresh: boolean) {
    if (!compass) return;
    if (!fresh && next.focus === prev.focus && next.scope === prev.scope) return;
    const want = next.focus ?? null;
    if ((want || "") === compass.centre()) return;
    compass.focus(want);
  }

  function row(_next: NavState) { return; }

  function paintPanel(next: NavState, _prev: NavState, meta: { fresh: boolean; card: boolean }) {
    const known = !!next.focus && (!!rawOf(next.focus) || !!compass?.has(next.focus) || next.scope !== null);
    lastNode = next.focus && known ? n3Of(next.focus, next.scope) : null;
    if (next.panel === "none") {
      if (!detail.hidden) rail.closeRail();
      shownPanel = "";
      if (!compass && lastNode && (meta.card || isFloatPanelOpen())) {
        if (cardFor !== lastNode.id || !isFloatPanelOpen()) { cardFor = lastNode.id; void openRelsCard(lastNode); }
      } else { closeFloatPanel(); cardFor = ""; }
      return;
    }
    closeFloatPanel(); cardFor = "";
    if (next.panel === "edge") { shownPanel = "edge"; return; }
    if (typeof next.panel === "object") {
      const key = `doc:${next.panel.doc}|${next.focus || ""}`;
      if (shownPanel === key && !meta.fresh && readerChunk === undefined) return;
      shownPanel = key;
      const chunk = readerChunk; readerChunk = undefined;
      void openReader(next.panel.doc, next.focus || undefined, chunk);
      return;
    }
    const key = next.focus ? (known ? `detail:${next.focus}` : "") : next.scope ? `topic:${next.scope}` : "";
    if (!key) { if (!detail.hidden) rail.closeRail(); shownPanel = ""; return; }
    if (shownPanel === key && !meta.fresh) return;
    shownPanel = key;
    railFor(lastNode ?? topicN3(next.scope!));
  }

  async function loadScope(scope: string | null, current: () => boolean): Promise<LoadResult> {
    closeFloatPanel(); cardFor = "";
    if (!detail.hidden) rail.closeRail();
    shownPanel = "";
    const res = await show(scope);
    return current() ? res : "stale";
  }

  const navHost: NavHost = {
    domainOf: (id) => {
      const raw = rawOf(id);
      if (raw) return raw.domain || "";
      return (isDataLayer(id, undefined) || id === "type:none") ? "" : undefined;
    },
    fetchDomain: async (id) => {
      try { const res = await nodeContextOnce(id); return res.executed ? res.domain ?? "" : undefined; }
      catch { return undefined; }
    },
    cardOpen: isFloatPanelOpen,
    pick: (id) => {
      if (!pickTarget) return false;
      const done = pickTarget; pickTarget = null;
      done(id, labelOf(id));
      return true;
    },
    load: loadScope,
    cancelLoad: () => { ++showSeq; loader.abort(); setMsg(""); setBusy(false); drawMetrics(curNodes); },
    centre,
    chip: () => {},
    row,
    panel: paintPanel,
    title: (next) => setPageTitle(pageTitleOf({ focus: next.focus ? labelOf(next.focus) : null, scope: next.scope,
      graph: COPY.ui.topbar.graph })),
  };

  async function reload(opts?: { keepPanel?: boolean; keepCamera?: boolean }) {
    clearGraphCache();
    const res = await show(navState().scope, opts);
    if (res !== "ok" || myGen !== liveGen) return;
    if (!opts?.keepCamera) centre(navState(), navState(), true);
    row(navState());
  }

  function openDocAt(docId: string, nodeId?: string, domain?: string, chunkIndex?: number) {
    readerChunk = chunkIndex;
    return go({ via: "reader", doc: docId, node: nodeId, domain });
  }

  async function reveal(id: string, domain?: string, label?: string, open = false) {
    if (label) titles.set(id, label);
    if (domain === undefined || inScope(navState().scope, domain)) await reload({ keepPanel: true, keepCamera: true });
    if (myGen !== liveGen) return;
    await go({ via: "search", id, domain, open });
  }

  async function openWriter(topic?: string) {
    await disposeEditorsIn(detail);
    if (myGen !== liveGen) return;
    openRail();
    detail.innerHTML = `${railHeadHTML(COPY.ui.viewx.edNew)}<div id="wr-host"></div>`;
    wireRailHead();
    const { mountDocWriter } = await import("../authoring");
    const host = detail.querySelector<HTMLElement>("#wr-host");
    if (!host) return;
    await mountDocWriter(host, {
      topic,
      onCreated: (docId, tp) => {
        void refreshLnb();
        void reveal(`concept:doc.${docId}`, tp || undefined);
      },
      onTopicChanged: (tp, docId) => {
        void refreshLnb();
        void reveal(`concept:doc.${docId}`, tp);
      },
    });
  }

  let railAskCounts: ((deg: number, docs: number) => void) | null = null;

  let ctxCache: { id: string; scope: string; p: ReturnType<typeof api.nodeContext> } | null = null;
  const topicDrafts = new Map<string, TopicDraft>();
  const nodeContextOnce = (id: string) => {
    const scope = viewScope().key;
    if (ctxCache?.id !== id || ctxCache.scope !== scope)
      ctxCache = { id, scope, p: api.nodeContext(cfg.owner, id, 4, { team: cfg.team || null }, 0, true) };
    return ctxCache.p;
  };

  function wireDetailBack(scope: HTMLElement) {
    scope.querySelector("[data-detail-back]")?.addEventListener("click", () => host.back());
  }
  async function loadTopicDetail(box: HTMLElement, nd: N3, offset = 0) {
    const revision = rail.revision;
    const scopeKey = viewScope().key;
    const current = () => box.isConnected && myGen === liveGen
      && viewScope().key === scopeKey && revision === rail.revision && !detail.hidden;
    const scope = { team: cfg.team || null };
    const requestOwner = cfg.owner;
    box.innerHTML = `<p class="card-note">${loaderInline(COPY.ui.viewx.detailLoading)}</p>`;
    const fail = (state: DetailState) => {
      box.innerHTML = detailErrorHTML(state);
      box.querySelector("[data-detail-retry]")?.addEventListener("click", () => {
        ctxCache = null; void loadTopicDetail(box, nd, offset);
      });
    };
    try {
      const res = await (offset ? api.nodeContext(cfg.owner, nd.id, 4, scope, offset) : nodeContextOnce(nd.id));
      if (!current() || scope.team !== (cfg.team || null)) return;
      const state = detailState(res);
      if (state !== "ready") { fail(state); return; }
      if (!res.topic) { fail("unsupported"); return; }
      let canEdit = !scope.team;
      if (scope.team) {
        const teams = await teamsApi.list({ throwOnError: true }).catch(() => []);
        canEdit = teams.some(team => team.id === scope.team && ["editor", "admin"].includes(team.role));
      }
      if (!current()) return;
      box.innerHTML = topicDetailHTML(res.topic, COPY.ui.viewx, esc);
      bindTopicDescription({
        root: box.querySelector<HTMLElement>("[data-topic-description]")!,
        description: res.topic.description, copy: COPY.ui.viewx, esc,
        drafts: topicDrafts, key: JSON.stringify([scopeKey, nd.id]), canEdit, current,
        save: (text, hash) => api.topicDescription(requestOwner, nd.id, text, hash, scope),
        reload: () => { ctxCache = null; void loadTopicDetail(box, nd, offset); },
      });
      box.querySelectorAll<HTMLElement>("[data-topic-go]").forEach(b => b.addEventListener("click", () =>
        void go({ via: "topic-link", topic: b.dataset.dom || null })));
      box.querySelectorAll<HTMLElement>("[data-topic-more]").forEach(b => b.addEventListener("click", () =>
        void loadTopicDetail(box, nd, Number(b.dataset.topicMore))));
    } catch (error) { if (current()) fail(detailFailure(error)); }
  }

  const { openRelsCard, relsHTML, wireRels } = createCards(host);

  function railFor(nd: N3) {
    if (compass?.detailSlot) openInlineRail(compass.detailSlot);
    else openRail();
    if (nd.id.startsWith("domain:")) {
      railAskCounts = null;
      detail.innerHTML = `${railHeadHTML(COPY.ui.viewx.topicDetail)}
        ${canGoBack() ? `<button class="btn" type="button" data-detail-back>${esc(COPY.ui.viewx.readerBack)}</button>` : ""}
        <h2>${esc(nd.label)}</h2><div data-topic-body></div>`;
      wireRailHead(); wireDetailBack(detail);
      void loadTopicDetail(detail.querySelector<HTMLElement>("[data-topic-body]")!, nd);
      return;
    }
    if (nd.id === "type:none") {
      railAskCounts = null;
      const untypedCount = curNodes.filter((n) => n.kind === "entity" && !(n.types && n.types.length)).length;
      detail.innerHTML = `${railHeadHTML(COPY.ui.viewx.railTitle)}
        ${canGoBack() ? `<button class="btn" type="button" data-detail-back>${esc(COPY.ui.viewx.readerBack)}</button>` : ""}
        <h2>${esc(COPY.ui.dial.noType)}</h2>
        <p class="hint">${esc(COPY.ui.dial.field.entities)}: <b>${untypedCount}</b></p>`;
      wireRailHead(); wireDetailBack(detail);
      return;
    }
    detail.innerHTML = `
      ${railHeadHTML(COPY.ui.viewx.railTitle)}
      ${canGoBack() ? `<button class="btn" type="button" data-detail-back>${esc(COPY.ui.viewx.readerBack)}</button>` : ""}
      ${askRowHTML()}
      <h2>${esc(isAgentRoleId(nd.id) ? stripRolePrefix(nd.label) : nd.label)}</h2>
      <div id="node-stats"><p class="hint">${loaderInline(COPY.ui.viewx.sourceLoading)}</p></div>
      <p class="rail-acts">
        <button class="btn btn-primary" id="nd-share">${COPY.ui.viewx.shareCta}</button>
        <button class="btn" id="nd-connect" data-tip="${esc(COPY.author.connectTip)}">${
          esc(COPY.author.connect)}</button>
        ${openDocActHTML(nd.id)}
        <button class="btn btn-quiet" id="nd-del">${COPY.ui.viewx.del}</button>
      </p>
      <div id="node-item"></div>
      <div id="node-basics"></div>
      <div id="node-props"></div>
      <div id="node-links"></div>
      <div id="node-source"></div>
      <div id="ties-suggest"></div>`;
    wireRailHead();
    wireDetailBack(detail);
    railAskCounts = wireAsk(detail, () => !detail.hidden,
      (deg, docs) => nodeAskItems(nd, deg, docs));
    detail.querySelector("#nd-share")!.addEventListener("click", () =>
      openShareSheet({ seed: nd.id, depth: SHARE_DEPTH }));
    detail.querySelector("#nd-connect")!.addEventListener("click", () => void import("../connect")
      .then((m) => m.startConnect({ id: nd.id,
                                    title: detail.querySelector("h2")?.textContent || nd.label })));
    detail.querySelector<HTMLElement>("#nd-open-doc")?.addEventListener("click", (ev) =>
      host.openDoc((ev.currentTarget as HTMLElement).dataset.openDoc!, nd.id));
    detail.querySelector("#nd-del")!.addEventListener("click", async () => {
      const guard = api.previewDeleteNode(cfg.owner, nd.id);
      if (!await confirmDestructive(COPY.ui.viewx.delNodeAsk(nd.label),
            COPY.ui.viewx.delConfirm, COPY.ui.viewx.delCancel)) return;
      try {
        const res = await api.deleteNode(cfg.owner, nd.id, await guard);
        if (!res.executed) throw new Error(res.note || res.error || "delete failed");
        host.afterDelete();
      } catch {
        detail.querySelector("#nd-del")!.textContent = COPY.ui.viewx.delFail;
      }
    });
    void loadNodeSource(nd);
  }

  const { openEdgeDetail, openDrilldown } = createEdgeDetail(host);

  const { drawNodeProps } = createPropsCard(host);

  function drawItemPage(nd: N3, res: NodeContext, canEdit: boolean) {
    const box = detail.querySelector<HTMLElement>("#node-item");
    if (!box) return;
    const V = COPY.ui.viewx;
    const kind = res.node_kind || "";
    const links = (res.links?.items || []) as ItemLink[];
    const t = res.temporal || {};
    const validFrom = t.valid_from || "";
    const fix = canEdit && (kind === "decision" || kind === "record") ? statedStart(validFrom, res.props) : "";
    const steps = decisionSteps({ id: nd.id, title: res.title || nd.label, validFrom,
      validUntil: t.valid_until, createdAt: t.created_at }, links);
    const replacedBy = steps.filter((s) => s.rel === "replaced_by");
    const replaces = steps.filter((s) => s.rel === "replaces");
    const row = (k: string, v: string) => `<div class="stat-row"><span class="hint">${esc(k)}</span>${v}</div>`;
    const names = (ss: Step[]) => `<b>${ss.map((s) => esc(s.title)).join(", ")}</b>`;
    const facts = (kind === "decision" || kind === "record" ? row(V.itemInForce, validFrom
        ? `<b>${esc(validFrom)}</b>`
        : `<span class="item-fix"><span class="hint">${esc(V.itemNotSet)}</span>${fix
          ? `<button class="btn" type="button" data-item-fix="${esc(fix)}">${esc(V.itemSetOn(fix))}</button>` : ""}</span>`) : "")
      + (t.valid_until ? row(V.itemEnded, `<b>${esc(String(t.valid_until))}</b>`) : "")
      + (replacedBy.length ? row(V.itemReplacedBy, names(replacedBy)) : "")
      + (replaces.length ? row(V.itemReplaces, names(replaces)) : "");
    const says = sayings(res.props, links);
    const relName = (type: string, dir: string) => COPY.ui.ask.relTag[`${type}:${dir}`] || type.toLowerCase();
    const sayHTML = says.length ? says.map((s) => `<blockquote class="item-say">
        <p>${esc(s.text)}</p>
        <p class="hint">${s.from === "prop" ? esc(V.itemSayProp(COPY.author.kinds[kind] || kind, s.key))
          : `${esc(V.itemSayRel(relName(s.type, s.dir)))} <button type="button" class="link-btn" data-item-go="${
            esc(s.id)}">${esc(s.title)}</button>`}</p></blockquote>`).join("")
      : `<p class="hint">${esc(V.itemSaysNone)}</p>`;
    const status = (s: Step) => s.rel === "self" ? V.itemStepSelf : s.ended ? V.itemStepEnded(s.ended)
      : s.rel === "replaced_by" ? V.itemReplacedBy : s.rel === "replaces" ? V.itemReplaces : V.itemStepRelated;
    const list = steps.map((s) => `<div class="item-step${s.rel === "self" ? " is-self" : ""}">
        <span class="hint">${esc(s.date || V.itemNoDate)}</span>
        ${s.rel === "self" ? `<b>${esc(s.title)}</b>` : `<button type="button" class="link-btn" data-item-go="${
          esc(s.id)}">${esc(s.title)}</button>`}
        <span class="hint">${esc(status(s))}</span></div>`).join("");
    const map = `<div class="item-map">${steps.map((s, i) => `${i ? `<span class="item-arrow" aria-hidden="true">→</span>` : ""}
        <div class="item-cell${s.rel === "self" ? " is-self" : ""}"><span class="hint">${esc(status(s))}</span>
        <b>${esc(s.title)}</b><span class="hint">${esc(s.date || V.itemNoDate)}</span></div>`).join("")}</div>`;
    const decided = steps.length > 1;
    box.innerHTML = `${facts ? `<div class="item-facts">${facts}</div>` : ""}
      <section class="item-sec"><h3 class="hint rail-sec">${esc(V.itemSays)}</h3>${sayHTML}</section>
      ${decided ? `<section class="item-sec"><div class="item-sec-head"><h3 class="hint rail-sec">${esc(V.itemDecided)}</h3>
        <span class="seg" role="radiogroup" aria-label="${esc(V.itemDecided)}">
          <button type="button" role="radio" aria-checked="true" data-item-view="list">${esc(V.itemList)}</button>
          <button type="button" role="radio" aria-checked="false" data-item-view="map">${esc(V.itemMap)}</button>
        </span></div>
        <div data-item-pane="list">${list}</div><div data-item-pane="map" hidden>${map}</div></section>` : ""}`;
    box.querySelectorAll<HTMLButtonElement>("[data-item-view]").forEach((b) => b.addEventListener("click", () => {
      box.querySelectorAll<HTMLButtonElement>("[data-item-view]").forEach((o) =>
        o.setAttribute("aria-checked", String(o === b)));
      box.querySelectorAll<HTMLElement>("[data-item-pane]").forEach((p) => {
        p.hidden = p.dataset.itemPane !== b.dataset.itemView; });
    }));
    box.querySelectorAll<HTMLElement>("[data-item-go]").forEach((b) => b.addEventListener("click", () =>
      void go({ via: "pane-node", id: b.dataset.itemGo! })));
    box.querySelector<HTMLButtonElement>("[data-item-fix]")?.addEventListener("click", async (ev) => {
      const btn = ev.currentTarget as HTMLButtonElement;
      const day = btn.dataset.itemFix!;
      btn.disabled = true;
      try {
        const node = kind === "decision"
          ? { id: nd.id, type: kind, props_patch: { valid_from: day } }
          : { id: nd.id, type: kind, valid_from: day };
        const out: any = await api.editNode(node, res.rev ?? 0);
        if (isWriteConflict(out) || out?.executed === false) throw new Error(out?.error || "conflict");
        ctxCache = null;
        await loadNodeSource(nd);
      } catch {
        btn.disabled = false;
        btn.insertAdjacentHTML("afterend", `<span class="hint">${esc(V.itemFixFailed)}</span>`);
      }
    });
  }

  function drawPaneLinks(nd: N3, links: NodeLinks) {
    const box = detail.querySelector<HTMLElement>("#node-links");
    if (!box) return;
    box.innerHTML = `
      <section class="pane-links">
        <h3 class="hint rail-sec">${esc(COPY.ui.viewx.statLinks)}</h3>
        ${relsHTML(links)}
      </section>`;
    box.querySelector(".link-more")?.remove();
    wireRels(box, nd, links);
  }

  function drawNodeStats(nd: N3, links?: NodeLinks, kind?: string) {
    const box = detail.querySelector<HTMLElement>("#node-stats");
    if (!box) return;
    if (!links?.executed) { box.innerHTML = detailErrorHTML("failed"); return; }
    box.innerHTML = nodeStatsHTML(nd, links, kind);
  }

  const { loadNodeSource, openReader } = createReader(host,
    { drawNodeStats, drawNodeProps, drawPaneLinks, drawItemPage });

  let busyTimer: number | undefined;
  function setBusy(on: boolean, delay = 400) {
    window.clearTimeout(busyTimer);
    if (!on) { el.classList.remove("view-busy"); return; }
    busyTimer = window.setTimeout(() => el.classList.add("view-busy"), delay);
  }

  function swapSurface() {
    displayedScene = undefined;
    if (compass) {
      if (detail.parentElement === compass.detailSlot) document.getElementById("docpane-body")?.append(detail);
      compass.destroy();
      compass = null;
    }
    canvas.innerHTML = "";
    canvas.style.opacity = "0";
  }
  function revealSurface() {
    if (canvas.style.opacity !== "0") return;
    canvas.style.opacity = "";
    if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    canvas.animate([{ opacity: 0 }, { opacity: 1 }], { duration: 160, easing: "ease-out" });
  }
  let showSeq = 0;
  async function showDatabaseDown(seq: number) {
    if (WEB) return;
    const conf = await storage.config().catch(() => null);
    const loc = conf?.location;
    if (seq !== showSeq || loc?.kind !== "database") return;
    const L = COPY.ui.settingsUi.db;
    setMsg(`<div class="empty" role="alert"><p><strong>${esc(L.downTitle)}</strong></p>
      <p>${esc(L.downBody(hostOf(loc.uri)))}</p>
      <p><button class="btn btn-primary" type="button" data-db-retry>${esc(L.downRetry)}</button>
        <button class="btn" type="button" data-db-settings>${esc(L.downSettings)}</button></p></div>`);
    msg.querySelector<HTMLButtonElement>("[data-db-retry]")?.addEventListener("click", async (e) => {
      (e.currentTarget as HTMLButtonElement).disabled = true;
      await restartSidecar();
      location.reload();
    });
    msg.querySelector("[data-db-settings]")?.addEventListener("click", () => {
      void import("./settings").then((m) => m.openSettings("storage"));
    });
  }
  async function show(scope: string | null,
                      opts?: { keepPanel?: boolean; keepCamera?: boolean }): Promise<LoadResult> {
    const seq = ++showSeq;
    loader.abort();
    setBusy(true, opts?.keepPanel ? 120 : 400);
    ctxCache = null;
    dropPick();
    drawMetrics(null);
    refreshGraphTools();
    let out: LoadResult = "failed";
    try {
      out = await showGraphScope(scope);
      if (out === "ok") markLoaded(scope); else if (out === "failed") markLoaded(undefined);
    } catch (e) {
      if (seq !== showSeq) return "stale";
      const why = storeDownReason(e);
      if (import.meta.env.DEV) console.error("view show failed", e);
      if (why === null) {
        setMsg(readFailedBox());
      } else {
        setMsg(`<div class="empty"><p>${COPY.view.storeDown}</p>${
          why ? `<details><summary>${COPY.view.storeDownWhy}</summary><pre></pre></details>` : ""}</div>`);
        const pre = msg.querySelector("pre");
        if (pre) pre.textContent = why;
        void showDatabaseDown(seq);
      }
    } finally {
      if (seq === showSeq) {
        setBusy(false); revealSurface();
      }
    }
    return seq === showSeq ? out : "stale";
  }


  bindSurface({ navHost });
  applyAddress = (hash) => {
    const p = plan(navState(), { via: "address", hash });
    if (p && !("local" in p)) void commit(p.next, { push: false, card: p.card, centre: true });
  };
  bindSurface({ viewHooks: {
    share: () => {
      const dom = scopeDomains(navState().scope)[0];
      openShareSheet(dom ? { domain: dom } : {});
    },
    openNode: (id, dom) => void go({ via: "search", id, domain: dom }),
    openDoc: (docId, nodeId, dom, chunkIndex) => void openDocAt(docId, nodeId, dom, chunkIndex),
    newDoc: (topic) => void openWriter(topic),
    reveal: (id, dom, label) => reveal(id, dom, label),
    openNodePane: (id, dom, label) => reveal(id, dom, label, true),
    context: () => {
      const doms = scopeDomains(navState().scope);
      return { topic: lastNode?.domain || (doms.length === 1 ? doms[0] : ""), nodeId: lastNode?.id || "" };
    },
    pickNode: (cb) => { pickTarget = cb; },
  } });
  canvas.addEventListener("contextmenu", (ev) => {
    ev.preventDefault();
    window.setTimeout(() => {
      if (myGen !== liveGen || document.querySelector(".ctx-menu")) return;
      const doms = scopeDomains(navState().scope);
      const topic = doms.length === 1 ? doms[0] : "";
      void import("../authoring").then((m) => openContextMenu(ev.clientX, ev.clientY, [
        { label: COPY.author.hereNode, run: () => void m.startNewNode({ topic }) },
        { label: COPY.author.hereDoc, run: () => m.startNewDoc(topic) },
      ]));
    }, 0);
  }, true);
  bindSurface({ liveRefresher: async () => {
    if (myGen !== liveGen) return;
    if (isFloatPanelOpen() || !detail.hidden || pickTarget || navLoading()) return false;
    loader.reset();
    clearGraphCache();
    if (spaceEmpty) {
      const res = await loader.fetchGraph({ domains: scopeDomains(navState().scope) });
      if (!res.stale && spaceEmpty && hasNodes(res.nodes)) showArrived();
      return;
    }
    await show(navState().scope, { keepPanel: true, keepCamera: true });
  } });

  seedNav({ scope: null, focus: null, panel: "none" });
  const landing = plan(navState(), { via: "address", hash: location.hash, bookmark: bookmark?.domains });
  if (landing && !("local" in landing)) await commit(landing.next, { push: false, card: landing.card, centre: true });
  const pendingDoc = takePendingNewDoc();
  if (pendingDoc) void openWriter(pendingDoc.topic);
}
