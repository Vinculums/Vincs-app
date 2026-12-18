import { api, cfg, type SearchOptions } from "../api";
import { COPY } from "../copy";
import { esc, header, armsNoticeBadge, searchTemporalText } from "../components";
import { renderBrowse } from "./records";
import { renderSearchError } from "../search-error";
import { loaderRows } from "../vinc-loaders.js";
import { navMode } from "../nav-state";
import { docTitle } from "../doc-title";
import { NO_CAPS, flatHits, groupHits, primaryOf, searchHash } from "../search-results";
import { groupsHtml } from "../search-view";
import { openHit } from "../search-open";

export function renderSearch(el: HTMLElement) {
  el.innerHTML = `
    ${header("search", COPY.ui.topbar.search, COPY.ui.meta.search)}
    <div class="search-tools">
      <label class="hint" for="search-scope">${COPY.search.modeLabel}</label>
      <select id="search-scope" class="btn" aria-label="${COPY.search.modeLabel}">
        ${[["general", COPY.search.modes.general], ["current", COPY.search.modes.current], ["historical", COPY.search.modes.historical]].map(([value, label]) =>
          `<option value="${value}">${esc(label)}</option>`).join("")}
      </select>
    </div>
    <div id="search-body"><p class="hint">${COPY.search.idle}</p></div>`;
  const body = el.querySelector<HTMLElement>("#search-body")!;

  const RECENT_KEY = "vinc.search.recent";
  let recent: string[] = [];
  try { recent = JSON.parse(localStorage.getItem(RECENT_KEY) || "[]"); } catch { recent = []; }
  let seq = 0;
  const scope = el.querySelector<HTMLSelectElement>("#search-scope")!;

  let pre = "";
  try { pre = decodeURIComponent(location.hash.replace(/^#search\/?/, "")).trim(); }
  catch { pre = ""; }

  scope.addEventListener("change", () => { if (pre) void run(pre); });

  function showEmpty() {
    body.innerHTML = `<div id="search-recent"></div><div id="search-list"></div>`;
    const rec = body.querySelector<HTMLElement>("#search-recent")!;
    if (recent.length)
      rec.innerHTML = recent.map((r) => `<a class="chip" data-recent href="${searchHash(r)}">${esc(r)}</a>`).join(" ");
    void renderBrowse(body.querySelector<HTMLElement>("#search-list")!);
  }

  if (pre) {
    const next = [pre, ...recent.filter((r) => r !== pre)].slice(0, 6);
    try { localStorage.setItem(RECENT_KEY, JSON.stringify(next)); } catch {} // catch-allow: localStorage unavailable or quota exceeded
    void run(pre);
  } else showEmpty();

  async function run(raw: string) {
    const mine = ++seq;
    body.innerHTML = loaderRows(COPY.search.searching, { count: 5 });
    try {
      const mode = scope.value as SearchOptions["mode"];
      const [res, docs, listed] = await Promise.all([
        api.search(raw, 20, { mode }),
        mode === "general" ? api.docTitleMatches(raw).catch(() => null) : Promise.resolve(null),
        api.docList(cfg.owner).catch(() => null),
      ]);
      if (mine !== seq) return;
      const groups = groupHits({ docs: docs?.docs || [], nodeHits: res.node_hits || [], chunkRows: res.rows || [] },
        navMode(), { caps: NO_CAPS, title: docTitle, temporal: searchTemporalText, primary: primaryOf(listed?.docs) });
      const hits = flatHits(groups);
      const show = (html: string) => {
        if (res.temporal_error) html = `<p class="hint">${COPY.search.temporalNotice}</p>` + html;
        body.innerHTML = armsNoticeBadge(res) + html;
      };
      if (hits.length === 0) {
        show(`<div class="empty"><p>${esc(COPY.search.empty(raw))}</p></div>`);
        return;
      }
      show(`<p class="hint">${COPY.search.matches(hits.length)}</p><div class="search-groups">${groupsHtml(groups, raw, "tb-row list-row")}</div>`);
      body.querySelectorAll<HTMLElement>("[data-hit]").forEach((r) =>
        r.addEventListener("click", () => openHit(hits[Number(r.dataset.hit)])));
    } catch (failure) {
      if (mine !== seq) return;
      renderSearchError(body, failure, () => void run(raw));
    }
  }
}
