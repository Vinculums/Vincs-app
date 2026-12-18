import { api, cfg } from "../api";
import { COPY } from "../copy";
import { docTitle } from "../doc-title";
import { emptyInviteHtml, wireEmptyInvite } from "../empty-invite";
import { stateDot } from "../icons";
import { openHit } from "../search-open";
import { esc } from "../components";
import { dayOf } from "../view-prefs";
import { loaderRows } from "../vinc-loaders.js";

type Doc = { doc_id: string; title: string; updated_at?: string;
             topic?: string; topics?: string[]; primary_concept_id?: string };

type BrowseOpts = { close?: () => void };

function docMeta(d: Doc): string {
  const day = dayOf(d.updated_at || "");
  return day ? COPY.records.edited(day) : "";
}

export async function renderBrowse(body: HTMLElement, opts: BrowseOpts = {}) {
  body.innerHTML = loaderRows(COPY.ui.common.loading, { count: 6 });
  let docs: Doc[] = [];
  let topic: string | null = null;

  const NO_TOPIC = "\u0000";

  const load = async () => {
    const d = await api.docList(cfg.owner);
    docs = d.executed ? (d.docs as Doc[]) || [] : [];
  };

  const groups = (list: Doc[]) => {
    const m = new Map<string, Doc[]>();
    for (const d of list) {
      const k = d.topic || NO_TOPIC;
      (m.get(k) || m.set(k, []).get(k)!).push(d);
    }
    return [...m.entries()].sort((a, b) =>
      (a[0] === NO_TOPIC ? 1 : 0) - (b[0] === NO_TOPIC ? 1 : 0)
      || b[1].length - a[1].length
      || a[0].localeCompare(b[0]));
  };

  const head = () => `
    <div class="dl-head">
      <span class="hint" id="dl-count"></span>
    </div>`;

  function draw() {
    const list = docs;
    if (docs.length === 0) {
      body.innerHTML = emptyInviteHtml(COPY.records.idle);
      wireEmptyInvite(body, () => void load().then(draw));
      return;
    }
    if (topic !== null) {
      const inTopic = list.filter((d) => (d.topic || NO_TOPIC) === topic);
      const name = topic === NO_TOPIC ? COPY.records.noTopic : topic;
      body.innerHTML = head() + `
        <button class="dl-back" id="dl-back">‹ ${esc(COPY.records.allTopics)}</button>
        <p class="hint dl-sec">${esc(name)} · ${inTopic.length}</p>
        ${inTopic.map(row).join("") || `<p class="hint">${COPY.records.noMatch}</p>`}`;
      body.querySelector("#dl-back")!.addEventListener("click", () => { topic = null; draw(); });
    } else {
      const gs = groups(list);
      body.innerHTML = head() + (gs.length === 0
        ? `<p class="hint">${COPY.records.noMatch}</p>`
        : gs.map(([k, ds]) => `
          <div class="list-row dl-topic" data-topic="${esc(k)}" role="button" tabindex="0">
            <span class="title">${esc(k === NO_TOPIC ? COPY.records.noTopic : k)}</span>
            <span class="meta">${COPY.records.docsN(ds.length)}</span>
          </div>`).join(""));
      body.querySelectorAll<HTMLElement>(".dl-topic").forEach((r) => {
        const go = () => { topic = r.dataset.topic!; draw(); };
        r.addEventListener("click", go);
        r.addEventListener("keydown", (e) => {
          const k = (e as KeyboardEvent).key;
          if (k === "Enter" || k === " ") { e.preventDefault(); go(); }
        });
      });
    }
    const c = body.querySelector<HTMLElement>("#dl-count");
    if (c) c.textContent = COPY.records.docsN(list.length);
    body.querySelectorAll<HTMLElement>(".doc-row").forEach((r) =>
      r.addEventListener("click", () => {
        const doc = r.dataset.doc || "";
        if (!doc) return;
        opts.close?.();
        openHit({ kind: "docs", id: doc, doc, title: "", topic: r.dataset.topic || "",
          snippet: "", body: "", temporal: "", semantic: false });
      }));
  }

  const row = (d: Doc) => `
    <div class="list-row doc-row" data-doc="${esc(d.doc_id)}"
         data-topic="${esc(d.topic || "")}" style="cursor:pointer">
      ${stateDot("empty")}
      <span class="title">${esc(docTitle(d.title))}</span>
      <span class="meta">${esc(docMeta(d))}</span>
    </div>`;

  const start = async () => {
    try {
      await load();
      draw();
    } catch {
      body.innerHTML = `<div class="error-banner" role="alert">${COPY.records.error}
        <button class="btn btn-sm" type="button" data-dl-retry>${esc(COPY.ui.lnb.retry)}</button></div>`;
      body.querySelector<HTMLButtonElement>("[data-dl-retry]")?.addEventListener("click", () => {
        body.innerHTML = loaderRows(COPY.ui.common.loading, { count: 6 });
        void start();
      });
    }
  };
  await start();
}
