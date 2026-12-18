import { api, cfg, viewScope, spaceName, type NodeLinks } from "../api";
import { COPY } from "../copy";
import { esc, confirmDestructive } from "../components";
import { absoluteViewUrl } from "../view-url";
import { openShareSheet } from "../sheets";
import { wireAsk, askRowHTML, nodeAskItems, chev, SHARE_DEPTH } from "./view-ask";
import { openFloatPanel, closeFloatPanel } from "../float-panel";
import { icon } from "../icons";
import { loaderInline } from "../vinc-loaders.js";
import { detailState, detailFailure, detailMessage, type DetailState } from "../topic-detail";
import { docOfMirror } from "../doc-node-card";
import type { N3, ViewHost } from "./view-host";

function promptFor(url: string): string {
  return `${COPY.ui.viewx.promptLead} ${url}`;
}

function bindCopyLink(btn: Element | null, make: () => string): void {
  if (!btn) return;
  btn.addEventListener("keydown", (e) => {
    const k = (e as KeyboardEvent).key;
    if (k === "Enter" || k === " ") { e.preventDefault(); (btn as HTMLElement).click(); }
  });
  btn.addEventListener("click", (e) => {
    e.stopPropagation();
    const tip = COPY.ui.viewx;
    const el = btn as HTMLElement;
    const label = el.textContent || "";
    el.textContent = tip.copyLinkDone;
    window.setTimeout(() => { el.textContent = label; }, 1400);
    void navigator.clipboard.writeText(make()).catch(() => {
      el.textContent = tip.copyLinkFail;
    });
  });
}

export function detailErrorHTML(state: DetailState) {
  return `<p class="card-note" role="status">${esc(detailMessage(state, COPY.ui.viewx))}</p>`
    + (state === "failed" ? `<button type="button" class="btn" data-detail-retry>${esc(COPY.ui.viewx.detailRetry)}</button>` : "");
}

export type Cards = {
  openRelsCard(nd: N3): Promise<void>;
  relsHTML(links: NodeLinks): string;
  wireRels(box: HTMLElement, nd: N3, links: NodeLinks): void;
};

export function createCards(host: ViewHost): Cards {
  const { detail } = host;

  async function openRelsCard(nd: N3) {
    const home = host.homeCardPos();
    const V = COPY.ui.viewx;
    const card = openFloatPanel({
      title: nd.label, x: home.x, y: home.y, closeLabel: V.railClose,
    });
    const tint = nd.domain ? host.topicColour(nd.domain.trim()) || undefined : undefined;
    card.el.querySelector(".float-title")?.insertAdjacentHTML("beforebegin",
      `<span class="float-mark" aria-hidden="true"${
        nd.domain ? ` data-domain="${esc(nd.domain.trim())}"` : ""}${
        tint ? ` style="color:${tint}"` : ""}>${icon("dot", 11)}</span>`);

    card.body.innerHTML = `
      <div class="card-rows">
        ${host.canBack() ? `<button class="btn" type="button" data-detail-back>${esc(V.readerBack)}</button>` : ""}
        <button type="button" class="card-row" id="c-open">
          <span class="row-name">${V.cardOpen}</span>
          <span class="row-meta" id="c-docs"></span>
          ${chev("right")}
        </button>
        ${docOfMirror(nd.id) ? `<button type="button" class="card-row" id="c-open-doc">
          <span class="row-name">${esc(V.openDocument)}</span>
          ${chev("right")}
        </button>` : ""}
        <div class="card-sec">
          <button type="button" class="card-row" id="c-links" aria-expanded="false">
            <span class="row-name row-name--strong">${V.cardLinks}</span>
            <span class="row-meta" id="c-linkmeta"></span>
            ${chev("down")}
          </button>
          <div class="card-links" id="c-rels" hidden><p class="card-note">${loaderInline(V.sourceLoading)}</p></div>
        </div>
        ${askRowHTML()}
        <div class="card-util">
          <button type="button" id="c-copylink">${V.cardCopyLink}</button>
          <button type="button" id="c-share">${V.cardShare}</button>
          <button type="button" id="c-connect" data-tip="${esc(COPY.author.connectTip)}">${
            esc(COPY.author.connect)}</button>
          <button type="button" id="c-del" class="card-util-del">${V.cardDelete}</button>
        </div>
      </div>`;

    const q = <T extends HTMLElement>(s: string) => card.body.querySelector<T>(s);
    host.wireDetailBack(card.body);
    card.el.querySelector(".float-x")?.addEventListener("click", () => void host.go({ via: "clear" }));
    const url = (depth: number) =>
      absoluteViewUrl({ kind: "node", id: nd.id }, { depth }, spaceName());

    q("#c-open")!.addEventListener("click", () => {
      host.openPanel();
    });
    q("#c-open-doc")?.addEventListener("click", () => host.openDoc(docOfMirror(nd.id)));
    bindCopyLink(q("#c-copylink"), () => promptFor(url(1)));
    q("#c-share")!.addEventListener("click", () =>
      openShareSheet({ seed: nd.id, depth: SHARE_DEPTH }));
    q("#c-connect")!.addEventListener("click", () => void import("../connect")
      .then((m) => m.startConnect({ id: nd.id, title: nd.label })));
    q("#c-del")!.addEventListener("click", async () => {
      const guard = api.previewDeleteNode(cfg.owner, nd.id);
      if (!await confirmDestructive(V.delNodeAsk(nd.label), V.delConfirm, V.delCancel)) return;
      try {
        const res = await api.deleteNode(cfg.owner, nd.id, await guard);
        if (!res.executed) throw new Error(res.note || res.error || "delete failed");
        closeFloatPanel();
        host.afterDelete();
      } catch {
        let note = card.body.querySelector<HTMLElement>("[data-del-fail]");
        if (!note) {
          note = document.createElement("p");
          note.className = "card-note";
          note.dataset.delFail = "";
          note.setAttribute("role", "alert");
          card.body.querySelector(".card-rows")?.append(note);
        }
        note.textContent = V.delFail;
      }
    });
    const linksBox = q("#c-rels")!;
    q("#c-links")!.addEventListener("click", (e) => {
      const b = e.currentTarget as HTMLElement;
      const open = b.getAttribute("aria-expanded") !== "true";
      b.setAttribute("aria-expanded", String(open));
      linksBox.hidden = !open;
    });

    const setCounts = wireAsk(card.body, () => card.el.isConnected,
      (deg, docs) => nodeAskItems(nd, deg, docs));
    const scopeKey = viewScope().key;

    try {
      const res = await host.nodeContextOnce(nd.id);
      if (!card.el.isConnected || !host.isLive() || host.focusedId() !== nd.id || viewScope().key !== scopeKey) return;
      const state = detailState(res);
      if (state !== "ready") {
        linksBox.hidden = false; linksBox.innerHTML = detailErrorHTML(state);
        linksBox.querySelector("[data-detail-retry]")?.addEventListener("click", () => {
          host.dropNodeContext(); void openRelsCard(nd);
        });
        return;
      }
      card.setTitle(res.title || nd.label);
      host.noteTitle(nd.id, res.title || "");
      const docs = (res.excerpts || []).length;
      const dq = q("#c-docs");
      if (dq && docs) dq.textContent = V.cardDocs(docs);
      const links = res.links;
      if (!links?.executed) {
        linksBox.hidden = false; linksBox.innerHTML = detailErrorHTML("failed");
        linksBox.querySelector("[data-detail-retry]")?.addEventListener("click", () => {
          host.dropNodeContext(); void openRelsCard(nd);
        });
        return;
      }
      const mq = q("#c-linkmeta");
      if (mq) mq.textContent = V.cardLinkMeta(links.out, links.in);
      linksBox.innerHTML = relsHTML(links);
      wireRels(linksBox, nd, links);
      if (links.items.length === 0) void fillTopicMembers(linksBox, nd, scopeKey);
      setCounts(links.degree + links.attached, docs);
    } catch (error) {
      if (card.el.isConnected && host.isLive() && host.focusedId() === nd.id && viewScope().key === scopeKey) {
        linksBox.hidden = false; linksBox.innerHTML = detailErrorHTML(detailFailure(error));
        linksBox.querySelector("[data-detail-retry]")?.addEventListener("click", () => {
          host.dropNodeContext(); void openRelsCard(nd);
        });
      }
    }
  }

  async function fillTopicMembers(box: HTMLElement, nd: N3, scopeKey: string) {
    let g: any;
    try { g = await api.graph(cfg.owner, { seed: nd.id, depth: 1 }); } catch { return; }
    if (!box.isConnected || host.focusedId() !== nd.id || viewScope().key !== scopeKey) return;
    const tm = g?.topic_members;
    const rows = (Array.isArray(tm?.rows) ? tm.rows : []).filter((r: any) => r?.id && r.id !== nd.id);
    if (!rows.length) return;
    const V = COPY.ui.viewx;
    const rest = Number(tm.total || 0) - tm.rows.length;
    const sec = document.createElement("section");
    sec.className = "topic-members";
    sec.innerHTML = `<h4 class="hint rail-sec">${esc(V.topicMembersHead(String(tm.topic || "")))}</h4>
      <p class="card-note">${esc(V.topicMembersNote)}</p>`
      + rows.map((r: any, i: number) => `
        <button type="button" class="link-row link-row--topic" data-tm="${i}">
          <span class="link-dir" aria-hidden="true">#</span>
          <span class="link-title">${esc(String(r.title || r.id))}</span>
        </button>`).join("")
      + (rest > 0 ? `<p class="card-note">${esc(V.topicMembersMore(rest))}</p>` : "");
    sec.querySelectorAll<HTMLElement>("[data-tm]").forEach((b) =>
      b.addEventListener("click", () => {
        const r = rows[Number(b.dataset.tm)];
        void host.go({ via: detail.contains(box) ? "side-link" : "card-link", id: r.id, domain: r.domain || undefined });
      }));
    box.appendChild(sec);
  }

  function relsHTML(links: NodeLinks): string {
    const V = COPY.ui.viewx;
    if (links.items.length === 0) return `<p class="card-note">${V.relsNone}</p>`;
    const TAG = COPY.ui.ask.relTag;
    const arrow = (d: string) => (d === "out" ? "→" : d === "in" ? "←" : "·");
    const rest = links.degree + links.attached - links.items.length;
    return links.items.map((it, i) => {
      const ev = it.evidence && it.dir !== "att";
      const open = it.dir !== "att";
      return `
        <button type="button" class="link-row" data-i="${i}">
          <span class="link-dir" aria-hidden="true">${arrow(it.dir)}</span>
          <span class="link-title">${esc(it.title)}</span>
          <span class="link-tag${ev ? " link-tag--ev" : ""}${open ? " link-tag--open" : ""}"${
            open ? ` data-ev="${i}" data-tip="${ev ? V.relEvidence : esc(COPY.author.linkDetailTip)}"` : ""}>${
            esc(TAG[`${it.type}:${it.dir}`] || it.type.toLowerCase())}</span>
        </button>`;
    }).join("")
      + (links.truncated && rest > 0
        ? `<button type="button" class="link-more">${V.relsMore(rest)}</button>` : "");
  }

  function wireRels(box: HTMLElement, nd: N3, links: NodeLinks) {
    box.querySelectorAll<HTMLElement>(".link-row").forEach((r) =>
      r.addEventListener("click", (e) => {
        const it = links.items[Number(r.dataset.i)];
        if ((e.target as HTMLElement).closest<HTMLElement>(".link-tag--open")) {
          e.stopPropagation();
          const here = (detail.contains(box) && detail.querySelector("h2")?.textContent) || nd.label;
          void host.openEdgeDetail(it.dir === "out"
            ? { source: nd.id, target: it.id, type: it.type, srcTitle: here, dstTitle: it.title }
            : { source: it.id, target: nd.id, type: it.type, srcTitle: it.title, dstTitle: here });
          return;
        }
        void host.go({ via: detail.contains(box) ? "side-link" : "card-link", id: it.id, domain: it.domain || undefined });
      }));
    box.querySelector(".link-more")?.addEventListener("click", () => host.openPanel());
  }

  return { openRelsCard, relsHTML, wireRels };
}
