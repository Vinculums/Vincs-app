import { api, cfg } from "../api";
import { COPY } from "../copy";
import { esc, confirmDestructive } from "../components";
import { loaderInline } from "../vinc-loaders.js";
import type { ViewHost } from "./view-host";

export type EdgeDetail = {
  openEdgeDetail: ViewHost["openEdgeDetail"];
  openDrilldown(domain: string, mark: string, seed?: string): Promise<void>;
};

export function createEdgeDetail(host: ViewHost): EdgeDetail {
  const { detail } = host;

  async function openEdgeDetail(e: { id?: string; source: string; target: string; type: string;
                                     srcTitle?: string; dstTitle?: string }) {
    const rev = host.openRail();
    const headHtml = host.railHeadHTML(esc(COPY.author.linkDetailTip));
    detail.innerHTML = `${headHtml}<p class="hint">${loaderInline(COPY.ui.viewx.relLoading)}</p>`;
    host.wireRailHead();
    const graphAtOpen = host.curEdges();
    const isCurrent = () => host.isLive() && rev === host.railRevision() && !detail.hidden && host.curEdges() === graphAtOpen;
    const matches = graphAtOpen.filter(x => !x.presentation && x.source === e.source
      && x.target === e.target && x.type === e.type && (!e.id || x.id === e.id));
    const known = matches.length === 1 ? matches[0] : undefined;
    const showRelFail = () => {
      detail.innerHTML = `${headHtml}<div class="error-banner" role="alert">${esc(COPY.ui.viewx.relFail)}</div><p class="rail-acts"><button class="btn" type="button" id="edge-retry">${esc(COPY.ui.viewx.detailRetry)}</button></p>`;
      host.wireRailHead();
      detail.querySelector("#edge-retry")?.addEventListener("click", () => { void openEdgeDetail(e); });
    };
    try {
      let res: Awaited<ReturnType<typeof api.edgeContext>>;
      try { res = await api.edgeContext(cfg.owner, e.source, e.target, e.type); }
      catch (error) { if (!known) throw error; res = { executed: false }; }
      let guessed = false;
      if (!isCurrent()) return;
      if (!res.executed && known) res = { executed: true,
        confidence: known.confidence, evidence: known.evidence,
        src: { id: e.source, title: host.curNodes().find(n => n.id === e.source)?.label || e.srcTitle },
        dst: { id: e.target, title: host.curNodes().find(n => n.id === e.target)?.label || e.dstTitle } };
      if (!res.executed) {
        if (!e.srcTitle || !e.dstTitle) {
          showRelFail();
          return;
        }
        res = { executed: true };
        guessed = true;
      }
      const a = res.src?.title || e.srcTitle || e.source, b = res.dst?.title || e.dstTitle || e.target;
      const sentence = (COPY.ui.viewx.relSentence[e.type]
        || COPY.ui.viewx.relSentence.RELATED_TO)(a, b);
      const conf = res.confidence && res.confidence > 0
        ? ` <span class="hint">· ${COPY.ui.viewx.relConfidence(res.confidence)}</span>` : "";
      const side = (t: string, s?: { one_liner?: string }) => {
        const body = s?.one_liner || "";
        return body ? `
          <div class="list-row" style="display:block">
            <span class="title" style="font-size:.85em">${esc(t)}</span>
            <p class="hint" style="margin:.15rem 0 0">${esc(body)}</p>
          </div>` : "";
      };
      detail.innerHTML = `
        ${headHtml}
        ${host.focusedId() ? `<p class="rail-acts"><button class="btn" id="edge-back">${esc(COPY.ui.viewx.readerBack)}</button></p>` : ""}
        <h2>${esc(a)} → ${esc(b)}</h2>
        <p>${esc(sentence)}${conf}</p>
        ${guessed ? "" : `<p class="hint" style="margin-bottom:.3rem">${COPY.ui.viewx.relEvidence}</p>
        ${res.evidence
          ? `<p>${esc(res.evidence)}</p>`
          : `<p class="hint">${COPY.ui.viewx.relEvidenceNone}</p>`}`}
        ${side(a, res.src)}${side(b, res.dst)}
        <p class="rail-acts"><button class="btn btn-quiet" id="edge-del">${
          esc(COPY.author.edgeDel)}</button></p>
        <p class="hint" id="edge-del-msg" role="status"></p>`;
      host.wireRailHead();
      detail.querySelector("#edge-back")?.addEventListener("click", () => host.openPanel());
      detail.querySelector("#edge-del")!.addEventListener("click", async () => {
        const A = COPY.author;
        const say = (t: string) => { const m = detail.querySelector("#edge-del-msg"); if (m) m.textContent = t; };
        const guard = api.previewDeleteEdge(cfg.owner, e.source, e.target, e.type);
        if (!await confirmDestructive(esc(A.edgeDelAsk(a, b)), COPY.ui.viewx.delConfirm,
                                      COPY.ui.viewx.delCancel)) return;
        try {
          const r = await api.deleteEdge(cfg.owner, e.source, e.target, e.type, await guard);
          if (!r.executed) { say(A.edgeDelFail); return; }
          if (!r.deleted?.edges) { say(r.note ? A.edgeDelUnsupported : A.edgeDelFail); return; }
          host.closePanel();
          void host.showLevel({ keepPanel: true, keepCamera: true });
        } catch { say(A.edgeDelFail); }
      });
    } catch {
      if (isCurrent()) showRelFail();
    }
  }

  async function openDrilldown(domain: string, mark: string, seed?: string) {
    const rev = host.openRail();
    const segName = (COPY.ui.viewx.seg as Record<string, string>)[mark] || mark;
    const topicLabel = domain || COPY.ui.compass.rootTopic;
    const headHtml = host.railHeadHTML(esc(`${topicLabel} · ${segName}`));
    const isCurrent = () => host.isLive() && rev === host.railRevision() && !detail.hidden;
    const showFail = () => {
      detail.innerHTML = `${headHtml}<div class="error-banner" role="alert">${esc(COPY.ui.viewx.drillFail)}</div><p class="rail-acts"><button class="btn" type="button" id="drill-retry">${esc(COPY.ui.viewx.detailRetry)}</button></p>`;
      host.wireRailHead();
      detail.querySelector("#drill-retry")?.addEventListener("click", () => { void openDrilldown(domain, mark, seed); });
    };
    detail.innerHTML = `${headHtml}<p class="hint">${loaderInline(COPY.ui.viewx.drillLoading)}</p>`;
    host.wireRailHead();
    try {
      const res = await api.ledgerDrilldown(cfg.owner, domain, mark, seed, !!domain && !seed);
      if (!isCurrent()) return;
      if (!res.executed) { showFail(); return; }
      const items = [...(res.items || [])];
      if (mark === "orphan" && !seed) {
        const seen = new Set(items.map((it) => it.concept_id));
        const prefix = domain ? domain.replace(/\/+$/, "") + "/" : "";
        for (const n of host.curNodes()) {
          if (n.topic_description || n.kind === "domain" || n.kind === "area") continue;
          if ((n.degree || 0) > 0 || seen.has(n.id)) continue;
          const ndom = n.domain || "";
          if (domain && ndom !== domain && !ndom.startsWith(prefix)) continue;
          seen.add(n.id);
          items.push({ concept_id: n.id, title: n.label || n.id, one_liner: String((n as { one_liner?: string }).one_liner || ""), domain: ndom });
        }
      }
      const total = Math.max(res.total || 0, items.length);
      const head = `<h2>${esc(COPY.ui.viewx.drillHeader(topicLabel, segName, total))}</h2>`;
      if (items.length === 0) {
        detail.innerHTML = headHtml + head + `<p class="hint">${COPY.ui.viewx.drillEmpty}</p>`;
        host.wireRailHead();
        return;
      }
      const rowsHtml = (q: string) => items
        .filter((it) => !q || (it.title + " " + (it.one_liner || "")).toLowerCase().includes(q))
        .map((it) => `
        <div class="list-row drill-c" data-id="${esc(it.concept_id)}" data-lab="${esc(it.title)}"
             data-dom="${esc(it.domain || domain)}" style="display:block;cursor:pointer">
          <span class="title" style="font-size:.9em">${esc(it.title)}</span>
          ${it.one_liner ? `<p class="hint" style="margin:.1rem 0 0">${esc(it.one_liner)}</p>` : ""}
        </div>`).join("");
      const wireRows = () => detail.querySelectorAll<HTMLElement>(".drill-c").forEach((row) =>
        row.addEventListener("click", () => void host.go({
          via: "pane-node", id: row.dataset.id!, domain: row.dataset.dom || undefined, open: true })));
      detail.innerHTML = headHtml + head
        + (items.length > 8
          ? `<input id="drill-q" class="rail-filter" type="search" autocomplete="off"
               placeholder="${esc(COPY.ui.viewx.drillFilter)}" />` : "")
        + `<div id="drill-list">${rowsHtml("")}</div>`;
      host.wireRailHead();
      detail.querySelector<HTMLInputElement>("#drill-q")?.addEventListener("input", (e) => {
        const q = (e.target as HTMLInputElement).value.trim().toLowerCase();
        detail.querySelector<HTMLElement>("#drill-list")!.innerHTML = rowsHtml(q);
        wireRows();
      });
      wireRows();
      return;
    } catch {
      if (isCurrent()) showFail();
    }
  }

  return { openEdgeDetail, openDrilldown };
}
