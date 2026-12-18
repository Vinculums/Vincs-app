import { api, canWriteHere } from "./api";
import { COPY } from "./copy";
import { esc } from "./components";
import { createdByExtract } from "./doc-import";
import { conceptIds, gatherTies, tieFragment, type TiePair } from "./import-ties";

export type TiesInput = { owner: string; ids: readonly unknown[]; titles?: Record<string, string> };

function whyText(p: TiePair): string {
  const U = COPY.ui.sheet;
  return U.tiesReason(p.reason, p.sharedTags.join(", "));
}

export function tiesHtml(pairs: readonly TiePair[], linked: ReadonlySet<number>, busy: boolean): string {
  const U = COPY.ui.sheet;
  const open = pairs.length - linked.size;
  return `<section class="imp-ties" aria-label="${esc(U.tiesTitle)}">
    <div class="ex-bar"><b>${esc(U.tiesTitle)}</b><span class="hint">${pairs.length}</span></div>
    <p class="hint">${esc(U.tiesHow)}</p>
    <div class="tie-list">${pairs.map((p, i) => {
      const done = linked.has(i);
      const why = whyText(p);
      return `<div class="tie-row" data-tie-row="${i}" data-state="${done ? "linked" : "open"}">
        <div class="tie-main"><span class="title">${esc(p.fromTitle)} · ${esc(p.toTitle)}</span>
          ${why ? `<p class="hint tie-why">${esc(why)}</p>` : ""}</div>
        ${done ? `<span class="hint">${esc(U.tiesRowLinked)}</span>`
          : `<button class="btn" type="button" data-tie="${i}" aria-label="${esc(`${U.tiesLinkOne}: ${p.fromTitle} · ${p.toTitle}`)}"${busy ? " disabled" : ""}>${esc(U.tiesLinkOne)}</button>`}
      </div>`;
    }).join("")}</div>
    ${open > 0 ? `<div class="tie-acts"><button class="btn btn-primary" type="button" data-tie-all${busy ? " disabled" : ""}>${esc(U.tiesLinkAll(open))}</button></div>` : ""}
    <div class="tie-msg" role="status"></div>
  </section>`;
}

const quiet = (text: string, state: string): string =>
  `<p class="hint imp-quiet" data-ties="${state}" role="status">${esc(text)}</p>`;

export async function mountTies(slot: HTMLElement, input: TiesInput): Promise<void> {
  const U = COPY.ui.sheet;
  if (!conceptIds(input.ids).length) return;
  if (!(await canWriteHere().catch(() => true))) return;
  if (!slot.isConnected) return;
  slot.innerHTML = quiet(U.tiesLooking, "looking");
  const outcome = await gatherTies(input.ids, (id) => api.suggestTies(input.owner, id),
    { titles: input.titles, cancelled: () => !slot.isConnected });
  if (!slot.isConnected) return;
  if (!outcome.pairs.length) {
    slot.innerHTML = outcome.failed > 0 && outcome.failed === outcome.asked
      ? quiet(U.tiesUnavailable, "unavailable") : quiet(U.tiesNone, "none");
    return;
  }
  const pairs = outcome.pairs;
  const linked = new Set<number>();
  let busy = false;

  const paint = (message = "") => {
    slot.innerHTML = tiesHtml(pairs, linked, busy);
    const msg = slot.querySelector<HTMLElement>(".tie-msg");
    if (msg && message) msg.innerHTML = message;
    slot.querySelectorAll<HTMLButtonElement>("[data-tie]").forEach((b) =>
      b.addEventListener("click", () => void write([Number(b.dataset.tie)])));
    slot.querySelector<HTMLButtonElement>("[data-tie-all]")?.addEventListener("click", () =>
      void write(pairs.map((_, i) => i).filter((i) => !linked.has(i))));
  };

  const write = async (picked: number[]) => {
    if (busy || !picked.length) return;
    busy = true;
    paint();
    let ok = false;
    try {
      const res: any = await api.ingestFragment(tieFragment(picked.map((i) => pairs[i]!), input.owner));
      ok = !!res && res.executed !== false && !res.error;
    } catch { ok = false; }
    busy = false;
    if (!slot.isConnected) return;
    if (ok) {
      picked.forEach((i) => linked.add(i));
      paint(`<span class="hint">${esc(U.tiesAdded(picked.length))}</span>`);
    } else {
      paint(`<span class="error-banner">${esc(COPY.ui.viewx.bindFail)}</span>`);
    }
  };

  paint();
}

export function mountExtractTies(slot: HTMLElement, owner: string,
                                 res: Parameters<typeof createdByExtract>[0]): void {
  const found = createdByExtract(res);
  if (found.ids.length) void mountTies(slot, { owner, ids: found.ids, titles: found.titles });
}
