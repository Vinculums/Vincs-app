import { api, canWriteHere, cfg, isCommunitySpace, logError } from "../api";
import { COPY } from "../copy";
import { docTitle, splitTitle } from "../doc-title";
import { esc, confirmDestructive } from "../components";
import { icon } from "../icons";
import { dayOf } from "../view-prefs";
import type { DocEditorHandle } from "../doc-editor";
import { pageTop } from "../page-top";
import { HOME, commitDocs, enterDocs, hashFor, navState, scopeDomains, selFromHash, topicOf } from "../nav-state";
import { lnbTopicTint, refreshLnb } from "../lnb";
import { bindSurface } from "../surface-binding";
import { loaderRows } from "../vinc-loaders.js";
import { namedDecisions, docMirrorId } from "../doc-graph";
import { docGraphHash, openNodeCard } from "../doc-node-card";
import { isAgentKnowledgeId, isHiddenTopic } from "../agent-knowledge";
import { closeChoiceMenu, toggleChoiceMenu } from "../choice-menu";
import { connectPanelHtml, wireConnectPanel } from "../connect-panel";


type Doc = {
  doc_id: string; title: string; updated_at?: string; chunks?: number;
  topic?: string; topics?: string[]; primary_concept_id?: string; primary_concept_title?: string;
};
type Sort = "recent" | "name" | "topic";
const SORTS: Sort[] = ["recent", "name", "topic"];

const PAGE = 40;
const SORT_KEY = "vinc.home.sort";

let docsCache: Doc[] | null = null;
let shown = PAGE;
let sort: Sort = (() => {
  try {
    const v = localStorage.getItem(SORT_KEY);
    return v === "name" || v === "topic" ? v : "recent";
  } catch { return "recent"; }
})();

let liveGen = 0;
let editor: DocEditorHandle | null = null;

export function leaveHome(): void {
  ++liveGen;
  closeChoiceMenu();
  editor = null;
}

window.addEventListener("vinc:lnb-tints", () => {
  document.querySelectorAll<HTMLElement>(".home-dot[data-topic]").forEach((el) => {
    const c = lnbTopicTint(el.dataset.topic || "");
    if (c) el.style.setProperty("--tint", c); else el.style.removeProperty("--tint");
  });
});
const scopeNow = (): string[] => scopeDomains(navState().scope);
const topicNow = (): string => topicOf(navState().scope);
const inScope = (d: Doc, topics: string[]): boolean => !topics.length
  || topics.some((t) => !!d.topic && (d.topic === t || d.topic.startsWith(t + "/")));

async function loadDocs(): Promise<Doc[]> {
  if (docsCache) return docsCache;
  const r = await api.docList(cfg.owner);
  if (!r.executed) throw new Error("doc list failed");
  docsCache = (r.docs as Doc[]) || [];
  return docsCache;
}

export async function renderHome(el: HTMLElement): Promise<void> {
  leaveHome();
  const gen = ++liveGen;
  const live = () => gen === liveGen && el.isConnected;
  const parts = location.hash.replace(/^#/, "").split("/").map(decodeURIComponent);
  const mode = parts[1] === "doc" && parts[2] ? "doc" : parts[1] === "node" && parts[2] ? "node" : parts[1] === "new" ? "new"
    : parts[1] === "agents" ? "agents" : parts[1] === "types" ? "types" : parts[1] === "topic" ? "topic" : "list";
  const sel = selFromHash(location.hash);
  if (mode === "list" || mode === "topic") enterDocs({ ...HOME, scope: sel?.kind === "topic" ? sel.topic : null });
  else if (mode === "doc") enterDocs({ scope: navState().scope, focus: null, panel: { doc: parts[2] } });
  else if (mode === "node") enterDocs({ scope: navState().scope, focus: parts[2], panel: "none" });
  const listed = mode === "list" || mode === "topic";

  bindSurface({ viewHooks: {
    share: () => void import("./settings").then((m) => m.openSettings("data", "share")),
    openNode: (id) => { location.hash = hashFor("docs", { kind: "node", id }); },
    openDoc: (docId) => { location.hash = `#home/doc/${encodeURIComponent(docId)}`; },
    newDoc: (topic) => openWriter(topic),
    context: () => ({ topic: topicNow(), nodeId: "" }),
  } });
  bindSurface({ liveRefresher: async () => {
    if (!live()) return;
    docsCache = null;
    if (listed) await paintList(el, gen);
  } });

  if (mode === "types") {
    const { renderTypesScreen } = await import("./types-screen");
    await renderTypesScreen(el, live);
  } else if (mode === "agents" && parts[2] === "pick") {
    const { renderAgentsBoard } = await import("./agents-board");
    await renderAgentsBoard(el, live, parts[3] || "");
  } else if (mode === "agents" && parts[2] === "new") {
    const { renderAgentCreate } = await import("../agent-create");
    await renderAgentCreate(el, live, parts[3] || "");
  } else if (mode === "agents" && parts[2]) {
    const { renderAgentPage } = await import("../agent-editor");
    await renderAgentPage(el, live, parts[2]);
  } else if (mode === "agents") {
    const { renderAgentsBoard } = await import("./agents-board");
    await renderAgentsBoard(el, live);
  } else if (mode === "node") {
    const { renderNodePage } = await import("./node-page");
    await renderNodePage(el, parts[2], live);
  } else if (mode === "doc") await paintDoc(el, gen, parts[2]);
  else if (mode === "new") await paintWriter(el, gen, topicNow());
  else await paintList(el, gen);
}

let pendingTopic = "";
function openWriter(topic = ""): void {
  pendingTopic = topic;
  if (location.hash === "#home/new") window.dispatchEvent(new HashChangeEvent("hashchange"));
  else location.hash = "#home/new";
}

async function paintList(el: HTMLElement, gen: number): Promise<void> {
  const H = COPY.ui.home;
  if (!el.querySelector(".home")) {
    el.innerHTML = `<div class="home"><div class="home-read">${loaderRows(COPY.ui.common.loading, { count: 6 })}</div></div>`;
  }
  let docs: Doc[];
  try { docs = await loadDocs(); } catch {
    if (gen !== liveGen) return;
    el.innerHTML = `<div class="home"><p class="hint">${esc(H.loadFailed)}</p>
      <button class="btn btn-quiet" type="button" id="home-retry">${esc(H.retry)}</button></div>`;
    el.querySelector("#home-retry")?.addEventListener("click", () => { docsCache = null; void paintList(el, gen); });
    return;
  }
  if (gen !== liveGen) return;
  const scope = scopeNow();
  const pick = (t: string) => { shown = PAGE; commitDocs({ ...HOME, scope: t || null }); };
  const picked = docs.filter((d) => inScope(d, scope));
  const byName = (a: Doc, b: Doc) => docTitle(a.title).localeCompare(docTitle(b.title));
  const byRecent = (a: Doc, b: Doc) => (b.updated_at || "").localeCompare(a.updated_at || "") || byName(a, b);
  picked.sort(sort === "name" ? byName
    : sort === "topic" ? (a, b) => {
      const ta = a.topic || "￿", tb = b.topic || "￿";
      return ta.localeCompare(tb) || byRecent(a, b);
    } : byRecent);
  const page = picked.slice(0, shown);
  const here = topicNow();

  const row = (d: Doc) => {
    const t = d.topic || "";
    const tint = lnbTopicTint(t);
    const day = dayOf(d.updated_at || "");
    return `<a class="home-row" href="#home/doc/${encodeURIComponent(d.doc_id)}">
      <span class="home-dot" aria-hidden="true" data-topic="${esc(t)}"${tint ? ` style="--tint:${tint}"` : ""}></span>
      <span class="home-rtitle">${esc(docTitle(d.title))}</span>
      <span class="home-rmeta">${esc(t || H.noTopic)}${day ? ` · ${esc(H.updated(day))}` : ""}</span>
    </a>`;
  };
  let rows = "";
  if (sort === "topic") {
    let cur = "\u0000";
    for (const d of page) {
      const t = d.topic || "";
      if (t !== cur) { cur = t; rows += `<p class="home-group">${esc(t || H.noTopic)}</p>`; }
      rows += row(d);
    }
  } else rows = page.map(row).join("");

  const readOnly = isCommunitySpace(cfg.team);
  const empty = !docs.length
      ? connectPanelHtml()
    : !picked.length && here && scope.length === 1
      ? `<div class="home-empty"><p>${esc(H.topicEmpty)}</p></div>`
    : !picked.length
      ? `<div class="home-empty"><p>${esc(H.emptyFiltered)}</p>
          <button class="btn btn-quiet" type="button" data-act="clear">${esc(H.clearFilter)}</button></div>`
      : "";
  const more = picked.length > shown
    ? `<button class="btn btn-quiet home-more" type="button" data-act="more">${
      esc(H.more(Math.min(PAGE, picked.length - shown)))}</button>` : "";

  closeChoiceMenu();
  el.innerHTML = `<div class="home">
    <header class="home-head">
      <h1>${esc(H.title)} <span class="home-count">${esc(H.count(picked.length))}</span></h1>
      <div class="home-acts">
        ${readOnly ? "" : `<button class="btn btn-primary" type="button" data-act="new">${icon("doc", 15)}<span>${esc(H.newDoc)}</span></button>
        <button class="btn" type="button" data-act="import">${icon("pack-in", 15)}<span>${esc(H.import)}</span></button>`}
      </div>
    </header>
    ${here ? topicCrumbs(here) + subtopicChips(docs, here) : ""}
    <div class="home-toolbar">
      <div class="home-sort"><span class="hint" aria-hidden="true">${esc(H.sortLabel)}</span>
        <button class="home-tbtn" id="home-sort" type="button" aria-haspopup="menu" aria-expanded="false"
          aria-label="${esc(`${H.sortLabel}: ${H.sort[sort]}`)}">
          <span class="home-tseg">${esc(H.sort[sort])}</span>
          <span class="home-tcaret" aria-hidden="true">${icon("chevron-left", 14)}</span>
        </button>
      </div>
    </div>
    ${scope.length > 1 ? `<div class="home-scope"><span class="hint">${esc(H.scopeNote(scope.length))}</span>
      <button class="btn btn-quiet" type="button" data-topic="">${esc(H.clearFilter)}</button></div>` : ""}
    ${picked.length ? `<div class="home-list">${rows}</div>` : ""}
    ${empty}${more}
    ${here ? `<section class="home-nodes" hidden aria-labelledby="home-nodes-h"></section>` : ""}
  </div>`;
  if (here) void paintNodes(el, gen, here);

  const sortBtn = el.querySelector<HTMLButtonElement>("#home-sort")!;
  sortBtn.addEventListener("click", () => toggleChoiceMenu(sortBtn, {
    label: H.sortLabel, current: sort,
    choices: SORTS.map((k) => ({ value: k, label: H.sort[k] })),
    choose: (v) => {
      sort = SORTS.includes(v as Sort) ? v as Sort : "recent";
      try { localStorage.setItem(SORT_KEY, sort); } catch {} // catch-allow: localStorage unavailable or quota exceeded
      void paintList(el, gen).then(() => el.querySelector<HTMLButtonElement>("#home-sort")?.focus());
    },
  }));
  wireConnectPanel(el);
  el.querySelectorAll<HTMLElement>("[data-act]").forEach((b) => b.addEventListener("click", () => {
    const act = b.dataset.act;
    if (act === "new") openWriter(topicNow());
    else if (act === "import") void import("./settings").then((m) => m.openSettings("data", "import"));
    else if (act === "role") void import("../agent-editor").then((m) => m.openAgentEditor());
    else if (act === "clear") { pick(""); void paintList(el, gen); }
    else if (act === "more") { shown += PAGE; void paintList(el, gen); }
  }));
  el.querySelectorAll<HTMLElement>("[data-topic]").forEach((b) => b.addEventListener("click", () => {
    pick(b.dataset.topic || "");
    void paintList(el, gen);
  }));
}

function topicCrumbs(topic: string): string {
  const H = COPY.ui.home;
  const parts = topic.split("/");
  return `<nav class="home-crumbs home-tcrumbs" aria-label="${esc(H.metaTopic)}">
    <button class="home-crumb" type="button" data-topic="">${esc(H.allTopics)}</button>
    ${parts.map((s, i) => `<span class="home-sep" aria-hidden="true">›</span><button class="home-crumb" type="button"
      data-topic="${esc(parts.slice(0, i + 1).join("/"))}"${i === parts.length - 1 ? ' aria-current="page"' : ""}>${esc(s)}</button>`).join("")}
  </nav>`;
}

export function subtopicsOf(topics: string[], topic: string): string[] {
  const out = new Set<string>();
  const base = topic ? topic + "/" : "";
  for (const t of topics) {
    if (!t || !t.startsWith(base) || t === topic) continue;
    const kid = base + t.slice(base.length).split("/")[0];
    if (!isHiddenTopic(kid)) out.add(kid);
  }
  return [...out].sort((a, b) => a.localeCompare(b));
}

function subtopicChips(docs: Doc[], topic: string): string {
  const H = COPY.ui.home;
  const kids = subtopicsOf(docs.map((d) => d.topic || ""), topic);
  if (!kids.length) return "";
  return `<div class="home-subtopics" role="group" aria-label="${esc(H.subtopics)}">${kids.map((k) =>
    `<button class="ha-chip home-subtopic" type="button" data-topic="${esc(k)}">${esc(k.slice(topic.length + 1))}</button>`).join("")}</div>`;
}

export const NODE_PAGE = 8;
type TopicNode = { id: string; title: string; kind: string; depth: number };

export function topicNodes(groups: { domain: string; nodes?: TopicNode[] }[], topic: string): TopicNode[] {
  const seen = new Set<string>();
  const out: TopicNode[] = [];
  for (const g of groups) {
    if (g.domain !== topic && !g.domain.startsWith(topic + "/")) continue;
    for (const n of g.nodes || []) {
      if (isAgentKnowledgeId(n.id) || seen.has(n.id)) continue;
      seen.add(n.id);
      out.push(n);
    }
  }
  return out.sort((a, b) => (a.depth - b.depth) || (a.title || a.id).localeCompare(b.title || b.id));
}

async function paintNodes(el: HTMLElement, gen: number, topic: string, all = false): Promise<void> {
  const H = COPY.ui.home;
  const res = await api.navTree(cfg.owner, { nodes: true, domain: topic }).catch(() => null);
  if (gen !== liveGen || topicNow() !== topic) return;
  const box = el.querySelector<HTMLElement>(".home-nodes");
  if (!box || !res?.executed) return;
  const nodes = topicNodes(res.domains || [], topic);
  if (!nodes.length) { box.hidden = true; return; }
  const list = all ? nodes : nodes.slice(0, NODE_PAGE);
  box.hidden = false;
  box.innerHTML = `<h2 class="ha-h" id="home-nodes-h">${esc(H.nodesTitle(nodes.length))}</h2>
    <div class="home-nodes-list">${list.map((n) => `<a class="home-row home-node-row" href="${
      esc(hashFor("docs", { kind: "node", id: n.id }))}"><span class="home-rtitle">${esc(n.title || n.id)}</span></a>`).join("")}</div>
    ${list.length < nodes.length ? `<button class="btn btn-quiet home-more" type="button" data-nodes-more>${
      esc(H.nodesMore(nodes.length - list.length))}</button>` : ""}`;
  box.querySelector("[data-nodes-more]")?.addEventListener("click", () => void paintNodes(el, gen, topic, true));
}

type Sec = { title: string; level: number; at: number };
function sectionsOf(text: string): Sec[] {
  const out: Sec[] = [];
  const lines = text.split("\n");
  let pos = 0, fence = false, fm = lines[0]?.trim() === "---";
  lines.forEach((l, i) => {
    if (fm) { if (i > 0 && l.trim() === "---") fm = false; }
    else if (/^\s*(```|~~~)/.test(l)) fence = !fence;
    else if (!fence) {
      const m = /^(#{1,3})\s+(.+?)\s*#*\s*$/.exec(l);
      if (m) out.push({ level: m[1].length, title: m[2].replace(/[*_`]|\[\[|\]\]/g, ""), at: pos });
    }
    pos += l.length + 1;
  });
  return out;
}

async function paintDoc(el: HTMLElement, gen: number, docId: string): Promise<void> {
  const H = COPY.ui.home;
  const meta = await loadDocs().then((ds) => ds.find((d) => d.doc_id === docId)).catch(() => undefined);
  if (gen !== liveGen) return;
  const topic = meta?.topic || "";
  enterDocs({ ...navState(), focus: meta?.primary_concept_id || null, panel: { doc: docId } });
  const day = dayOf(meta?.updated_at || "");
  const node = meta?.primary_concept_id || "";
  const paintCrumbs = (tp: string) => {
    const parts = tp ? tp.split("/") : [];
    const lead = pageTop(el, `<nav class="home-crumbs" aria-label="${esc(H.metaTopic)}">
        <a class="home-back" href="#home">‹ ${esc(H.back)}</a>
        ${parts.map((s, i) => `<span class="home-sep" aria-hidden="true">›</span><button class="home-crumb" type="button"
          data-topic="${esc(parts.slice(0, i + 1).join("/"))}">${esc(s)}</button>`).join("")}
      </nav>`);
    lead?.querySelectorAll<HTMLElement>("[data-topic]").forEach((b) => b.addEventListener("click", () => {
      shown = PAGE;
      location.hash = hashFor("docs", { kind: "topic", topic: b.dataset.topic || "" });
    }));
  };
  el.innerHTML = `<div class="home home-read">
    <div class="home-read-grid">
      <article class="home-doc" id="home-ed"></article>
      <aside class="home-aside">
        <div class="ha-acts">
          <button class="btn ha-btn" type="button" data-act="graph">${icon("graph", 15)}<span>${esc(H.showInGraph)}</span></button>
          <button class="btn btn-quiet ha-btn" type="button" data-act="copy">${esc(H.copyText)}</button>
        </div>
        <section class="ha-sec ha-ed" id="ha-ed" hidden></section>
        <section class="ha-sec ha-node" id="ha-node" aria-live="polite" hidden></section>
        <section class="ha-sec" id="ha-graph" hidden>
          <h2 class="ha-h" id="ha-graph-h"></h2>
          <div class="ha-graph"></div>
        </section>
        <section class="ha-sec" id="ha-toc" hidden>
          <h2 class="ha-h" id="ha-toc-h"></h2>
          <ol class="ha-toc"></ol>
        </section>
        <section class="ha-sec" id="ha-concepts" hidden>
          <h2 class="ha-h">${esc(COPY.ui.viewx.readerConcepts)}</h2>
          <div class="ha-chips"></div>
        </section>
        <dl class="ha-meta">
          <dt>${esc(H.metaTopic)}</dt><dd id="ha-topic"></dd>
          ${day ? `<dt>${esc(H.metaUpdated)}</dt><dd>${esc(day)}</dd>` : ""}
          ${node === docMirrorId(docId) ? "" : `<dt>${esc(H.metaConcept)}</dt><dd>${node
            ? esc(meta?.primary_concept_title || node) : `<span class="hint">${esc(H.notInGraph)}</span>`}</dd>`}
        </dl>
        ${isCommunitySpace(cfg.team) ? "" : `<button class="ha-del" type="button" data-act="del">${esc(H.delDoc)}</button>`}
      </aside>
    </div>
  </div>`;
  paintCrumbs(topic);
  const { mountDocEditor } = await import("../doc-editor");
  if (gen !== liveGen) return;
  let tocTimer = 0;
  const handle = await mountDocEditor(el.querySelector<HTMLElement>("#home-ed")!, {
    owner: cfg.owner, docId, autoFocus: false, readOnly: isCommunitySpace(cfg.team),
    onSaved: () => { docsCache = null; void refreshLnb({ quiet: true }); },
    onDocLink: (id) => { location.hash = `#home/doc/${encodeURIComponent(id)}`; },
    onText: (text) => {
      window.clearTimeout(tocTimer);
      tocTimer = window.setTimeout(() => { if (gen === liveGen) { drawToc(text); void drawGraph(text); } }, 400);
    },
  });
  if (gen !== liveGen) { void handle.dispose(); return; }
  editor = handle;
  const edBar = el.querySelector<HTMLElement>("#home-ed .doc-ed-bar");
  const edBox = el.querySelector<HTMLElement>("#ha-ed")!;
  if (edBar) {
    edBar.removeAttribute("style");
    edBox.append(edBar);
    edBox.hidden = false;
  }

  const graphBox = el.querySelector<HTMLElement>("#ha-graph")!;
  const mirror = docMirrorId(docId);
  let linked: { id: string; title: string; until: string }[] | null = null;
  const named = new Map<string, { title: string; until: string } | null>();
  const canLink = !isCommunitySpace(cfg.team) && await canWriteHere().catch(() => false);
  const nodeBox = el.querySelector<HTMLElement>("#ha-node")!;
  const showNode = (id: string, domain?: string) => {
    el.querySelectorAll("[data-node].on, .ha-chip.is-open").forEach((x) => x.classList.remove("on", "is-open"));
    void openNodeCard(nodeBox, id, { canEdit: canLink, domain,
      onClose: () => {
        el.querySelectorAll(".ha-chip.is-open").forEach((x) => x.classList.remove("is-open"));
      } });
  };
  async function loadLinked(): Promise<void> {
    const ctx = await api.nodeContext(cfg.owner, mirror, 1, { team: cfg.team || null }).catch(() => null);
    linked = ((ctx?.links?.items || []) as any[]).filter((l) => String(l.id).startsWith("decision:"))
      .map((l) => ({ id: String(l.id), title: String(l.title || l.id),
        until: String(l.valid_until || l.temporal?.valid_until || "") }));
  }
  async function drawGraph(text: string): Promise<void> {
    if (linked === null) await loadLinked();
    if (gen !== liveGen || !linked) return;
    const have = new Set(linked.map((l) => l.id));
    const loose = namedDecisions(text).filter((n) => !have.has(n.id)).slice(0, 5);
    await Promise.all(loose.filter((n) => !named.has(n.id)).map(async (n) => {
      const c = await api.nodeContext(cfg.owner, n.id, 1, { team: cfg.team || null }).catch(() => null);
      named.set(n.id, c?.executed && c.found !== false
        ? { title: String(c.title || n.id), until: String(c.temporal?.valid_until || "") } : null);
    }));
    if (gen !== liveGen) return;
    const real = loose.filter((n) => named.get(n.id));
    graphBox.hidden = !linked.length && !real.length;
    if (graphBox.hidden) return;
    const kind = COPY.author.kinds.decision;
    const state = (until: string) => until ? H.graphEnded(until) : H.graphInForce;
    graphBox.querySelector("#ha-graph-h")!.textContent = H.graphTitle(linked.length + real.length);
    graphBox.querySelector(".ha-graph")!.innerHTML = linked.map((l) => `<button type="button" class="ha-graph-i" data-node="${
        esc(l.id)}"><span>${esc(l.title)}</span><span class="hint">${esc(`${kind} · ${state(l.until)} · ${H.graphAbout}`)}</span></button>`).join("")
      + real.map((n) => { const m = named.get(n.id)!; return `<button type="button" class="ha-graph-i is-loose" data-node="${
        esc(n.id)}"><span>${esc(m.title)}</span><span class="hint">${esc(`${H.graphNamed} · ${state(m.until)}`)}</span></button>`; }).join("")
      + (real.length && canLink ? `<div class="ha-graph-warn"><span>${esc(H.graphUnlinked(real.length))}</span>
          <button class="btn" type="button" data-act="link-named">${esc(H.graphLink)}</button></div>` : "");
    graphBox.querySelectorAll<HTMLElement>("[data-node]").forEach((b) => b.addEventListener("click", () => {
      showNode(b.dataset.node!);
      b.classList.add("on");
    }));
    graphBox.querySelector<HTMLButtonElement>("[data-act=link-named]")?.addEventListener("click", async (ev) => {
      const btn = ev.currentTarget as HTMLButtonElement;
      btn.disabled = true;
      const lines = new Map(namedDecisions(text).map((n) => [n.id, n.line]));
      try {
        const res: any = await api.ingestFragment({ nodes: [], edges: real.map((n) => ({
          type: "about", from: n.id, to: mirror, evidence: lines.get(n.id) || "" })) });
        if (res?.executed === false || !(res?.merged?.edges?.created || res?.merged?.edges?.matched))
          throw new Error(res?.error || (res?.warnings || []).join(" · "));
        linked = null;
        await drawGraph(text);
      } catch {
        btn.disabled = false;
        btn.insertAdjacentHTML("afterend", `<span class="hint">${esc(H.graphLinkFail)}</span>`);
      }
    });
  }

  let secs: Sec[] = [];
  const tocBox = el.querySelector<HTMLElement>("#ha-toc")!;
  const tocList = tocBox.querySelector<HTMLElement>(".ha-toc")!;
  function drawToc(text: string) {
    const head = splitTitle(text).line;
    const headAt = head < 0 ? -1 : text.split("\n").slice(0, head).reduce((n, l) => n + l.length + 1, 0);
    secs = sectionsOf(text).filter((x) => x.at !== headAt);
    tocBox.hidden = secs.length < 2;
    if (tocBox.hidden) return;
    const top = Math.min(...secs.map((x) => x.level));
    tocBox.querySelector("#ha-toc-h")!.textContent = COPY.ui.viewx.readerOutline(secs.length);
    tocList.innerHTML = secs.map((x, i) => `<li><button type="button" class="ha-toc-i" data-i="${i}"
      style="--lv:${x.level - top}">${esc(x.title)}</button></li>`).join("");
    tocList.querySelectorAll<HTMLElement>(".ha-toc-i").forEach((b) => b.addEventListener("click", () => {
      const x = secs[Number(b.dataset.i)];
      if (x) handle.scrollToOffset(x.at, "start");
    }));
    markActive();
  }
  let raf = 0;
  const scroller = (() => {
    for (let n: HTMLElement | null = el; n; n = n.parentElement) {
      const o = getComputedStyle(n).overflowY;
      if (o === "auto" || o === "scroll") return n;
    }
    return document.scrollingElement as HTMLElement | null;
  })();
  function markActive() {
    raf = 0;
    if (!secs.length || !handle.lineTop) return;
    const line = 150;
    const atEnd = !!scroller && scroller.scrollHeight - scroller.scrollTop - scroller.clientHeight < 4;
    let on = 0;
    secs.forEach((x, i) => {
      const top = handle.lineTop!(x.at);
      if (top <= line || (atEnd && top < window.innerHeight - 40)) on = i;
    });
    tocList.querySelectorAll<HTMLElement>(".ha-toc-i").forEach((b, i) => {
      b.classList.toggle("on", i === on);
      if (i === on) b.setAttribute("aria-current", "location"); else b.removeAttribute("aria-current");
    });
  }
  const onScroll = () => {
    if (gen !== liveGen) { document.removeEventListener("scroll", onScroll, true); return; }
    if (!raf) raf = requestAnimationFrame(markActive);
  };
  document.addEventListener("scroll", onScroll, { capture: true, passive: true });
  drawToc(handle.getText());
  void drawGraph(handle.getText());

  void api.docContext(cfg.owner, docId).then((ctx) => {
    if (gen !== liveGen || !ctx?.executed || !ctx.concepts?.length) return;
    const box = el.querySelector<HTMLElement>("#ha-concepts")!;
    const chips = box.querySelector<HTMLElement>(".ha-chips")!;
    const list = ctx.concepts.filter((c) => c.id !== mirror).sort((a, b) => b.count - a.count).slice(0, 16);
    if (!list.length) return;
    chips.innerHTML = list.map((c) => `<button type="button" class="ha-chip" data-cid="${esc(c.id)}"
      data-dom="${esc(c.domain || "")}" data-tip="${esc(H.conceptMark)}">${esc(c.title)}<span class="ha-chip-n">${c.count}</span></button>`).join("");
    box.hidden = false;
    chips.querySelectorAll<HTMLElement>(".ha-chip").forEach((b) => b.addEventListener("click", async () => {
      const on = !b.classList.contains("on");
      chips.querySelectorAll(".ha-chip.on").forEach((x) => x.classList.remove("on"));
      showNode(b.dataset.cid!, b.dataset.dom || undefined);
      b.classList.add("is-open");
      if (!on) { handle.highlight?.([]); return; }
      b.classList.add("on");
      const r = await api.docHighlights(cfg.owner, docId, b.dataset.cid!).catch(() => null);
      if (gen !== liveGen || !b.classList.contains("on")) return;
      handle.highlight?.(r?.executed ? r.ranges ?? [] : []);
    }));
  }).catch((e) => logError("home.highlight", e));
  el.querySelector('[data-act="graph"]')?.addEventListener("click", () => {
    location.hash = docGraphHash(docId, node || undefined);
  });
  void wireTopic();

  async function wireTopic(): Promise<void> {
    let curTopic = topic;
    const dd = el.querySelector<HTMLElement>("#ha-topic");
    if (!dd) return;
    const paint = (writable: boolean) => {
      dd.innerHTML = `<span>${curTopic
        ? esc(curTopic).replace(/\//g, "/<wbr>") : esc(H.noTopic)}</span>${writable
        ? ` <button class="ha-link" type="button" data-topic-edit>${esc(H.topicChange)}</button>` : ""}`;
      dd.querySelector("[data-topic-edit]")?.addEventListener("click", () => edit());
    };
    paint(false);
    const writable = !isCommunitySpace(cfg.team) && await canWriteHere();
    if (gen !== liveGen) return;
    paint(writable);
    function edit(): void {
      dd!.innerHTML = `<form class="ha-topic-form">
          <input class="home-filter ha-topic-in" list="ha-topics" value="${esc(curTopic)}"
            aria-label="${esc(H.metaTopic)}" autocomplete="off" spellcheck="false"/>
          <datalist id="ha-topics"></datalist>
          <div class="ha-topic-acts">
            <button class="btn btn-quiet" type="button" data-topic-cancel>${esc(COPY.ui.common.cancel)}</button>
            <button class="btn btn-primary" type="submit">${esc(H.topicSave)}</button>
          </div>
          <p class="hint ha-topic-msg" role="status"></p>
        </form>`;
      const form = dd!.querySelector<HTMLFormElement>("form")!;
      const input = form.querySelector<HTMLInputElement>("input")!;
      const msg = form.querySelector<HTMLElement>(".ha-topic-msg")!;
      const busy = (on: boolean) => form.querySelectorAll<HTMLInputElement | HTMLButtonElement>("input, button")
        .forEach((x) => { x.disabled = on; });
      void import("../authoring").then((m) => m.fillTopicList(form.querySelector<HTMLDataListElement>("datalist")!));
      input.focus();
      input.select();
      form.querySelector("[data-topic-cancel]")!.addEventListener("click", () => paint(true));
      form.addEventListener("keydown", (e) => { if (e.key === "Escape") { e.stopPropagation(); paint(true); } });
      form.addEventListener("submit", (e) => void (async () => {
        e.preventDefault();
        const next = input.value.trim().replace(/^\/+|\/+$/g, "");
        if (!next) { msg.textContent = H.topicNeed; input.focus(); return; }
        if (next === curTopic) { paint(true); return; }
        busy(true);
        msg.textContent = H.topicSaving;
        const ok = await (handle.saveTopic?.(next) ?? Promise.resolve(false)).catch(() => false);
        if (gen !== liveGen) return;
        if (!ok) { busy(false); msg.textContent = H.topicFail; return; }
        curTopic = next;
        docsCache = null;
        void import("../authoring").then((m) => m.forgetTopics());
        void refreshLnb({ quiet: true });
        paintCrumbs(curTopic);
        paint(true);
      })());
    }
  }
  el.querySelector<HTMLButtonElement>('[data-act="copy"]')?.addEventListener("click", async (e) => {
    const b = e.currentTarget as HTMLButtonElement;
    try {
      await navigator.clipboard.writeText(handle.getText());
      b.textContent = H.copied;
      window.setTimeout(() => { if (b.isConnected) b.textContent = H.copyText; }, 1600);
    } catch (e) { logError("home.copy", e); }
  });
  el.querySelector<HTMLButtonElement>('[data-act="del"]')?.addEventListener("click", async (e) => {
    const b = e.currentTarget as HTMLButtonElement;
    const V = COPY.ui.viewx;
    const title = docTitle(handle.getTitle?.() || meta?.title);
    if (!await confirmDestructive(V.delDocAsk(title), V.delConfirm, V.delCancel)) return;
    if (gen !== liveGen) return;
    b.disabled = true;
    await handle.pauseSaving(true);
    const { deleteDocument } = await import("../doc-delete");
    const outcome = await deleteDocument(cfg.owner, docId, { team: cfg.team || null });
    docsCache = null;
    void refreshLnb({ quiet: true });
    if (outcome === "deleted") {
      await handle.dispose(true);
      if (gen === liveGen) location.hash = "#home";
      return;
    }
    b.disabled = false;
    b.textContent = outcome === "present" ? V.delDocPresent : V.delDocUnknown;
    if (outcome === "present") await handle.pauseSaving(false);
  });
}

async function paintWriter(el: HTMLElement, gen: number, fallbackTopic: string): Promise<void> {
  const H = COPY.ui.home;
  const topic = pendingTopic || fallbackTopic;
  pendingTopic = "";
  if (isCommunitySpace(cfg.team)) { location.hash = "#home"; return; }
  el.innerHTML = `<div class="home home-read">
    <div class="home-read-grid home-write"><article class="home-doc" id="home-wr"></article></div>
  </div>`;
  pageTop(el, `<nav class="home-crumbs"><a class="home-back" href="#home">‹ ${esc(H.back)}</a></nav>`);
  const { mountDocWriter } = await import("../authoring");
  if (gen !== liveGen) return;
  const handle = await mountDocWriter(el.querySelector<HTMLElement>("#home-wr")!, {
    topic,
    onCreated: (docId) => {
      docsCache = null;
      void refreshLnb({ quiet: true });
      history.replaceState(null, "", `#home/doc/${encodeURIComponent(docId)}`);
    },
    onTopicChanged: () => { docsCache = null; void refreshLnb({ quiet: true }); },
  });
  if (gen !== liveGen) { void handle.dispose(); return; }
  editor = handle;
}

export function homeEditorOpen(): boolean {
  return !!editor && !!document.querySelector("#surface .home .cm-content");
}
