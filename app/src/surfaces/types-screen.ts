import { api } from "../api";
import { COPY } from "../copy";
import { esc } from "../components";
import { loaderRows } from "../vinc-loaders.js";
import { mountTypeReview } from "../type-review";
import { writeUrl } from "../nav-state";
import { isPast, pickByName, relationList, relationsOf, today, typeTree, typesHash, typesPart, type RelationRow, type TypeExport, type TypePick,
  type TypeRow } from "../types-model";

let asOf = "";

const nodeHref = (id: string) => `#home/node/${encodeURIComponent(id)}`;

export async function renderTypesScreen(el: HTMLElement, live: () => boolean, part = typesPart(location.hash)): Promise<void> {
  const T = COPY.ui.types;
  const now = today();
  if (!asOf) asOf = now;
  el.innerHTML = `<div class="home types-screen">
    <div class="home-head">
      <h1>${esc(T.title)}</h1>
      <div class="types-asof">
        <label for="types-asof">${esc(T.asOf)}</label>
        <input type="date" id="types-asof" class="input" value="${esc(asOf)}" max="${esc(now)}" />
        <button type="button" class="btn btn-quiet" id="types-today"${asOf === now ? " hidden" : ""}>${esc(T.asOfReset)}</button>
      </div>
    </div>
    <div class="types-body" id="types-body">${loaderRows(T.loading, { count: 5 })}</div>
    <section class="types-review" id="types-review-box" aria-labelledby="types-review-head">
      <h2 id="types-review-head">${esc(T.review)} <span class="home-count" id="types-review-count"></span></h2>
      <div id="types-review"></div>
    </section>
  </div>`;

  const input = el.querySelector<HTMLInputElement>("#types-asof")!;
  const reset = el.querySelector<HTMLButtonElement>("#types-today")!;
  const body = el.querySelector<HTMLElement>("#types-body")!;
  let seq = 0;
  let want = part === "review" ? "" : part;
  let pick: TypePick | null = null;

  const load = async () => {
    const mine = ++seq;
    body.innerHTML = loaderRows(T.loading, { count: 5 });
    let data: TypeExport | null = null;
    let failed: "error" | "unavailable" | "" = "";
    try { data = await api.typeExport("json", asOf === now ? undefined : asOf); }
    catch (e: any) { failed = Number(e?.status) === 404 || Number(e?.status) === 403 ? "unavailable" : "error"; }
    if (!live() || mine !== seq) return;
    if (failed || !data) {
      body.innerHTML = `<div class="types-state"><p class="hint">${esc(failed === "unavailable" ? T.unavailable : T.loadFailed)}</p>
        ${failed === "unavailable" ? "" : `<button type="button" class="btn btn-quiet" id="types-retry">${esc(T.retry)}</button>`}</div>`;
      body.querySelector("#types-retry")?.addEventListener("click", () => void load());
      return;
    }
    draw(data);
  };

  const draw = (data: TypeExport) => {
    const lines = typeTree(data);
    const rels = relationList(data);
    const past = isPast(asOf);
    pick = pickByName(data, want);
    const unknown = want && !pick ? `<p class="hint types-note types-unknown" role="status">${esc(T.unknown(want))}</p>` : "";
    if (!lines.length && !rels.length) {
      body.innerHTML = `<div class="types-state">${unknown}<p class="hint">${esc(T.empty)}</p></div>`;
      return;
    }
    const row = (kind: "type" | "relation", r: TypeRow, depth = 0) => {
      const on = pick?.kind === kind && pick.name === r.name;
      const ended = r.status === "ended";
      return `<button type="button" class="types-row${ended ? " ended" : ""}" data-kind="${kind}" data-name="${esc(r.name)}"
        style="--depth:${depth}"${on ? ' aria-current="true"' : ""}>${esc(r.name)}${ended ? ` <span class="types-tag">${esc(T.ended)}</span>` : ""}</button>`;
    };
    body.innerHTML = `${unknown}
      <nav class="types-tree" aria-label="${esc(T.title)}">
        ${lines.length ? lines.map((l) => row("type", l.row, l.depth)).join("") : `<p class="hint">${esc(T.empty)}</p>`}
        <p class="types-sub">${esc(T.relations)}</p>
        ${rels.length ? rels.map((r) => row("relation", r, 1)).join("") : `<p class="hint">${esc(T.noRelations)}</p>`}
        ${past && lines.concat(rels.map((r) => ({ row: r, depth: 0 }))).some((l) => l.row.status === "ended")
          ? `<p class="hint types-note">${esc(T.endedNote)}</p>` : ""}
      </nav>
      <section class="types-detail" aria-live="polite">${detail(data)}</section>`;
    body.querySelectorAll<HTMLElement>(".types-row").forEach((b) => b.addEventListener("click", () => {
      want = b.dataset.name || "";
      writeUrl(typesHash(want), true);
      draw(data);
      body.querySelector<HTMLElement>(`.types-row[aria-current="true"]`)?.focus({ preventScroll: true });
      if (window.matchMedia("(max-width: 600px)").matches)
        body.querySelector<HTMLElement>(".types-detail")?.scrollIntoView({ block: "nearest" });
    }));
  };

  const chips = (names: string[] | undefined) => (names || []).map((n) => `<span class="chip types-chip">${esc(n)}</span>`).join(" ");

  const detail = (data: TypeExport): string => {
    if (!pick) return `<p class="hint">${esc(T.pick)}</p>`;
    if (pick.kind === "relation") {
      const r = (data.relations || []).find((x) => x.name === pick!.name) as RelationRow | undefined;
      if (!r) return `<p class="hint">${esc(T.pick)}</p>`;
      return `<h3>${esc(r.name)}${r.status === "ended" ? ` <span class="types-tag">${esc(T.ended)}</span>` : ""}</h3>
        <dl class="types-facts">
          <dt>${esc(T.domain)}</dt><dd>${chips(r.domain) || "—"}</dd>
          <dt>${esc(T.range)}</dt><dd>${chips(r.range) || "—"}</dd>
          <dt>${esc(T.inverse)}</dt><dd>${r.inverse ? chips([r.inverse]) : "—"}</dd>
          <dt>${esc(T.parents)}</dt><dd>${(r.parents || []).length ? chips(r.parents) : esc(T.noParents)}</dd>
        </dl>
        ${r.id ? `<p><a class="btn btn-quiet" href="${esc(nodeHref(r.id))}">${esc(T.openNode)}</a></p>` : ""}`;
    }
    const t = (data.types || []).find((x) => x.name === pick!.name);
    if (!t) return `<p class="hint">${esc(T.pick)}</p>`;
    const uses = relationsOf(data, t.name);
    return `<h3>${esc(t.name)}${t.status === "ended" ? ` <span class="types-tag">${esc(T.ended)}</span>` : ""}</h3>
      <dl class="types-facts">
        <dt>${esc(T.parents)}</dt><dd>${(t.parents || []).length ? chips(t.parents) : esc(T.noParents)}</dd>
        ${(t.disjoint || []).length ? `<dt>${esc(T.disjoint)}</dt><dd>${chips(t.disjoint)}</dd>` : ""}
      </dl>
      ${typeof t.entities === "number" ? `<p class="hint">${esc(T.entities(t.entities))}</p>` : ""}
      <p class="types-sub">${esc(T.usedBy)}</p>
      ${uses.length ? `<ul class="types-rels">${uses.map((r) => `<li>${chips(r.domain)} <b>${esc(r.name)}</b> ${chips(r.range)}</li>`).join("")}</ul>`
        : `<p class="hint">${esc(T.noUse)}</p>`}
      ${typeof t.decisions === "number" ? `<p class="types-sub">${esc(T.decisions(t.decisions))}</p>` : ""}
      ${t.id ? `<p><a class="btn btn-quiet" href="${esc(nodeHref(t.id))}">${esc(T.openNode)}</a></p>` : ""}`;
  };

  const setDay = (day: string) => {
    asOf = /^\d{4}-\d{2}-\d{2}$/.test(day) && day <= now ? day : now;
    input.value = asOf;
    reset.hidden = asOf === now;
    void load();
  };
  input.addEventListener("change", () => setDay(input.value));
  reset.addEventListener("click", () => setDay(now));

  const reviewHost = el.querySelector<HTMLElement>("#types-review")!;
  const count = el.querySelector<HTMLElement>("#types-review-count")!;
  const reviewed = mountTypeReview(reviewHost, { onChange: (n) => { count.textContent = String(n); } });
  await Promise.all([load(), reviewed]);
  if (live() && part === "review") el.querySelector("#types-review-box")?.scrollIntoView({ block: "start" });
}
