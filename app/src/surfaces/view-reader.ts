import { api, cfg, viewScope, canWriteHere, docMidWrite, type NodeContext, type NodeLinks } from "../api";
import { COPY } from "../copy";
import { bodyTitle, docTitle } from "../doc-title";
import { esc } from "../components";
import { renderMarkdown } from "../doc-editor";
import { hydrateRich } from "../rich-blocks";
import { loaderInline } from "../vinc-loaders.js";
import { detailState, detailFailure, type DetailState } from "../topic-detail";
import { wireAsk, askRowHTML, docAskItems } from "./view-ask";
import { detailErrorHTML } from "./view-cards";
import type { PropsCard } from "./view-props-card";
import type { N3, ViewHost } from "./view-host";

const READER_CHIPS = 6;

export type NodeSections = {
  drawNodeStats(nd: N3, links?: NodeLinks, kind?: string): void;
  drawNodeProps: PropsCard["drawNodeProps"];
  drawPaneLinks(nd: N3, links: NodeLinks): void;
  drawItemPage(nd: N3, res: NodeContext, canEdit: boolean): void;
};

export type Reader = {
  loadNodeSource(nd: N3): Promise<void>;
  openReader(docId: string, conceptId?: string, chunkIndex?: number): Promise<void>;
};

export function createReader(host: ViewHost, sections: NodeSections): Reader {
  const { detail } = host;
  const { drawNodeStats, drawNodeProps, drawPaneLinks, drawItemPage } = sections;

  async function loadNodeSource(nd: N3) {
    const box = detail.querySelector<HTMLElement>("#node-source");
    if (!box) return;
    const revision = host.railRevision();
    const scopeKey = viewScope().key;
    const current = () => host.isLive() && revision === host.railRevision() && detail.contains(box)
      && !detail.hidden && viewScope().key === scopeKey;
    const fail = (state: DetailState) => {
      box.innerHTML = detailErrorHTML(state);
      const stats = detail.querySelector("#node-stats");
      if (stats) stats.innerHTML = "";
      box.querySelector("[data-detail-retry]")?.addEventListener("click", () => {
        host.dropNodeContext(); void loadNodeSource(nd);
      });
    };
    box.innerHTML = `<p class="hint">${loaderInline(COPY.ui.viewx.sourceLoading)}</p>`;
    try {
      const res = await host.nodeContextOnce(nd.id);
      if (!current()) return;
      const state = detailState(res);
      if (state !== "ready") { fail(state); return; }
      host.noteTitle(nd.id, res.title || "");
      drawNodeStats(nd, res.links, res.node_kind);
      detail.querySelector("#node-stats [data-detail-retry]")?.addEventListener("click", () => {
        host.dropNodeContext(); void loadNodeSource(nd);
      });
      if (res.links?.executed) host.railAskCounts()?.(res.links.degree + res.links.attached,
                                               (res.excerpts || []).length);
      if (res.links?.executed && res.links.degree + res.links.attached === 0)
        void suggestTiesInto(nd);
      const canEdit = await canWriteHere();
      if (!detail.contains(box) || detail.hidden) return;
      drawNodeProps(nd, res.props, { kind: res.node_kind, rev: res.rev, canEdit });
      const h2 = detail.querySelector("h2");
      if (h2 && res.title && h2.textContent === nd.id.replace(/^[a-z]+:/, "")) h2.textContent = res.title;
      const basics = detail.querySelector<HTMLElement>("#node-basics");
      if (basics) void import("../node-basics").then((m) => m.drawBasics(basics, nd.id, res,
        (domain) => void host.go({ via: "pane-node", id: nd.id, domain: domain || undefined, open: true }), canEdit));
      if (res.links?.executed) drawPaneLinks(nd, res.links);
      if (host.railFull()) drawItemPage(nd, res, canEdit);
      const parts: string[] = [];
      if (res.one_liner) parts.push(`<div class="doc-render">${renderMarkdown(res.one_liner)}</div>`);
      const ex = res.excerpts || [];
      if (ex.length > 0) {
        const header = res.arm === "fts"
          ? COPY.ui.viewx.sourceRelated : COPY.ui.viewx.sourceHeader;
        const seen = new Set<string>();
        const rows = ex.filter((e) => !seen.has(e.doc_id) && seen.add(e.doc_id));
        parts.push(`<p class="hint" style="margin-bottom:.3rem">${header}</p>` +
          rows.map((e, i) => `
            <div class="list-row rdr-open" data-doc="${esc(e.doc_id)}" data-i="${i}"
                 style="display:block;cursor:pointer">
              <span class="title" style="font-size:.85em">${esc(e.doc_title)}${
                e.section && e.section.trim() !== (e.doc_title || "").trim()
                  ? `<span class="hint"> · ${esc(e.section)}</span>` : ""}</span>
            </div>`).join(""));
      } else if (!res.one_liner) {
        parts.push(`<p class="hint">${COPY.ui.viewx.sourceNone}</p>`);
      }
      box.innerHTML = parts.join("");
      hydrateRich(box);
      box.querySelectorAll<HTMLElement>(".rdr-open").forEach((row) =>
        row.addEventListener("click", () =>
          host.openDoc(row.dataset.doc!, nd.id)));
    } catch (error) {
      if (current()) fail(detailFailure(error));
    }
  }

  async function openReader(docId: string, conceptId?: string, chunkIndex?: number) {
    const revision = host.openRail();
    const current = () => revision === host.railRevision() && host.isLive() && !detail.hidden;
    detail.innerHTML = `<p class="hint">${loaderInline(COPY.ui.viewx.readerLoading)}</p>`;
    try {
      const [doc, hl, ctx, writable] = await Promise.all([
        api.docGet(cfg.owner, docId),
        conceptId
          ? api.docHighlights(cfg.owner, docId, conceptId).catch(() => ({ executed: false }))
          : Promise.resolve({ executed: false }),
        api.docContext(cfg.owner, docId).catch(() => ({ executed: false })),
        canWriteHere().catch(() => true),
      ]) as [Awaited<ReturnType<typeof api.docGet>>,
             Partial<Awaited<ReturnType<typeof api.docHighlights>>>,
             Partial<Awaited<ReturnType<typeof api.docContext>>>,
             boolean];
      if (!current()) return;
      if (!doc.executed || doc.text === undefined) {
        const busy = docMidWrite(doc);
        const gone = !busy && (doc as { error_code?: string }).error_code === "document_not_found";
        detail.innerHTML = `
          ${host.railHeadHTML(COPY.ui.viewx.readerTitle)}
          <p class="hint">${busy ? COPY.ui.viewx.readerMidWrite
            : gone ? COPY.ui.viewx.readerGone : COPY.ui.viewx.readerFail}</p>`
          + (busy ? `<button class="btn" id="rdr-retry">${esc(COPY.ui.viewx.readerRetry)}</button>` : "");
        host.wireRailHead();
        detail.querySelector("#rdr-retry")?.addEventListener("click",
          () => void openReader(docId, conceptId, chunkIndex));
        return;
      }
      const dupTitle = !!bodyTitle(doc.text);
      const badge = doc.verified
        ? "" : `<span class="hint">${COPY.ui.viewx.readerUnverified}</span>`;
      const cons = ctx.concepts || [];
      const chips = cons.slice(0, READER_CHIPS);
      const mentionsHTML = cons.length === 0 ? "" : `
        <p class="rdr-chips">
          <span class="hint">${COPY.ui.viewx.readerConcepts}</span>
          ${chips.map((c) => `<button class="chip" data-go="${esc(c.id)}"
             data-dom="${esc(c.domain)}">${esc(c.title || c.id)}</button>`).join("")}
          ${cons.length > chips.length
            ? `<span class="hint">${COPY.ui.viewx.relsMore(cons.length - chips.length)}</span>` : ""}
        </p>`;
      const secs = ctx.sections || [];
      const tocHTML = secs.length < 2 ? "" : `
        <details class="rdr-toc">
          <summary class="hint">${COPY.ui.viewx.readerOutline(secs.length)}</summary>
          ${secs.map((s) => `<button class="rdr-sec" data-at="${s.char_start}"
             style="padding-left:${Math.min(Math.max(s.level - 1, 0), 5) * 0.85}rem"
             >${esc(s.title)}</button>`).join("")}
        </details>`;
      detail.innerHTML = `
        ${host.railHeadHTML(COPY.ui.viewx.readerTitle)}
        <p class="rail-acts">
          <button class="btn" id="rdr-back">${COPY.ui.viewx.readerBack}</button>
          <button class="btn" id="rdr-expand">${COPY.ui.viewx.edExpand}</button>
          <button class="btn" id="rdr-copy">${COPY.ui.viewx.edCopy}</button>
        </p>
        <!-- 문서도 프롬프트를 나눠 준다(발주자 지시 2026-09-10). 노드 카드·노드 상세와
             같은 줄·같은 메뉴를 쓴다 — 세 자리가 같은 일을 다른 모양으로 하면 어느
             쪽이 맞는지 매번 다시 정해야 한다(askRowHTML 머리말과 같은 이유).
             ⚠ 이 주석은 템플릿 리터럴 **안**이다 — 백틱을 쓰면 문자열이 거기서 끊긴다. -->
        ${askRowHTML()}
        ${dupTitle ? "" : `<h2 id="rdr-title" style="margin-top:.4rem">${esc(docTitle(doc.title))}</h2>`}
        <p>${badge} <span class="hint" id="rdr-state"></span></p>
        ${writable ? "" : `<p class="hint" id="rdr-readonly">${esc(COPY.ui.settingsUi.readOnlySpace)}</p>`}
        ${mentionsHTML}
        ${tocHTML}
        <div id="rdr-host"></div>`;
      host.wireRailHead();
      detail.querySelectorAll<HTMLElement>(".rdr-chips [data-go]").forEach((b) =>
        b.addEventListener("click", () =>
          void host.go({ via: "reader-chip", id: b.dataset.go!, domain: b.dataset.dom || "", open: true })));
      host.dropRailAskCounts();
      wireAsk(detail, () => !detail.hidden, () => docAskItems(docId))(0, 0);
      detail.querySelector("#rdr-back")!.addEventListener("click", () => host.back());
      const { mountDocEditor, openDocSheet } = await import("../doc-editor");
      if (!current()) return;
      const state = detail.querySelector<HTMLElement>("#rdr-state")!;
      const rdrHost = detail.querySelector<HTMLElement>("#rdr-host")!;
      const titleEl = detail.querySelector<HTMLElement>("#rdr-title");
      const onSaved = (_id: string, t: string) => {
        if (titleEl && t) titleEl.textContent = docTitle(t);
        if (titleEl) titleEl.hidden = !!bodyTitle(handle.getText());
      };
      const handle = await mountDocEditor(rdrHost, {
        owner: cfg.owner, docId, initial: doc.text, title: doc.title,
        contentHash: doc.content_hash, contentTime: doc.content_time || "",
        hideBar: true, onSaved, readOnly: !writable, autoFocus: false,
        onStatus: (t) => { state.textContent = t; },
        highlights: hl.ranges || [],
        onDocLink: (id) => host.openDoc(id),
      });
      if (!current()) { await handle.dispose(); return; }
      detail.querySelector<HTMLElement>("#rdr-copy")?.addEventListener("click", (e) => {
        const btn = e.currentTarget as HTMLElement;
        const text = handle.getText();
        if (!text) return;
        const back = COPY.ui.viewx.edCopy;
        btn.textContent = COPY.ui.viewx.copyLinkDone;
        window.setTimeout(() => { btn.textContent = back; }, 1400);
        void navigator.clipboard.writeText(text)
          .catch(() => { btn.textContent = COPY.ui.viewx.copyLinkFail; });
      });
      detail.querySelectorAll<HTMLElement>(".rdr-sec").forEach((b) =>
        b.addEventListener("click", () => handle.scrollToOffset(Number(b.dataset.at) || 0)));
      const at = chunkIndex === undefined ? undefined
        : (ctx.chunks || []).find((c) => c.index === chunkIndex)?.char_start;
      if (at) requestAnimationFrame(() => handle.scrollToOffset(at));
      detail.querySelector("#rdr-expand")!.addEventListener("click", () => void (async () => {
        await handle.dispose();
        host.closePanel();
        await openDocSheet({ owner: cfg.owner, docId, readOnly: !writable });
      })());
    } catch {
      if (current()) detail.innerHTML = `<p class="hint">${COPY.ui.viewx.readerFail}</p>`;
    }
  }

  async function suggestTiesInto(nd: N3) {
    const box = detail.querySelector<HTMLElement>("#ties-suggest");
    if (!box) return;
    box.innerHTML = `<p class="hint">${COPY.ui.viewx.suggestLooking}</p>`;
    try {
      const res = await api.suggestTies(cfg.owner, nd.id);
      const sug: { id: string; title: string; domain: string; shared_tags: string[] }[] =
        res.suggestions || [];
      if (!res.executed || sug.length === 0) {
        box.innerHTML = `<p class="hint">${COPY.ui.viewx.suggestNone}</p>`;
        return;
      }
      box.innerHTML = `<p class="hint" style="margin-bottom:.3rem">${COPY.ui.viewx.suggestHeader}</p>` +
        sug.map((s, i) => `
          <div class="list-row">
            <span class="title" style="font-size:.9em">${esc(s.title)}
              ${s.shared_tags.length ? `<span class="hint">· ${esc(s.shared_tags.join(", "))}</span>` : ""}</span>
            <span class="actions" style="visibility:visible"><button data-bind="${i}">${COPY.ui.viewx.bind}</button></span>
          </div>`).join("");
      box.querySelectorAll<HTMLElement>("[data-bind]").forEach((b) =>
        b.addEventListener("click", async () => {
          const s = sug[Number(b.dataset.bind)];
          b.textContent = "…";
          try {
            await api.ingestFragment({
              nodes: [{ type: "concept", id: nd.id, title: nd.label },
                      { type: "concept", id: s.id, title: s.title }],
              edges: [{ type: "relates_to", from: nd.id, to: s.id }],
            });
            await host.showLevel();
            host.openRail();
            detail.innerHTML = `<h2>${esc(nd.label)}</h2>
              <p>${COPY.ui.viewx.bound(esc(s.title))}</p>`;
          } catch {
            b.textContent = "Bind";
            box.insertAdjacentHTML("beforeend",
              `<div class="error-banner">${COPY.ui.viewx.bindFail}</div>`);
          }
        }));
    } catch {
      box.innerHTML = `<p class="hint">${COPY.ui.viewx.unavailable}</p>`;
    }
  }

  return { loadNodeSource, openReader };
}
