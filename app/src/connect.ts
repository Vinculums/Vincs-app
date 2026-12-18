import { api, cfg, messageOf } from "./api";
import { COPY } from "./copy";
import { esc, layerWhileShown, openSheet, sheetActions } from "./components";
import { viewHooks } from "./view-hooks";
import { RELS, edgeRefusal, findNodes, nodeHitsHtml, relRefusal, relSentence, relStored,
         type Rel } from "./authoring";

type End = { id: string; title: string };

let bar: HTMLElement | null = null;
let unbind: (() => void) | null = null;

function stopPicking(): void {
  viewHooks()?.pickNode?.(null);
  unbind?.(); unbind = null;
  bar?.remove(); bar = null;
}

export function startConnect(a: End): void {
  const A = COPY.author;
  stopPicking();
  const host = document.getElementById("surface") || document.body;
  bar = document.createElement("div");
  bar.className = "pick-bar";
  bar.setAttribute("role", "dialog");
  bar.setAttribute("aria-label", A.pickLead(a.title));
  bar.innerHTML = `
    <div class="pick-head">
      <span class="pick-lead">${esc(A.pickLead(a.title))}</span>
      <button class="rail-x" type="button" data-pick="cancel">${esc(A.cancel)}</button>
    </div>
    <p class="hint pick-hint">${esc(A.pickHint)}</p>
    <input type="text" autocomplete="off" spellcheck="false" placeholder="${esc(A.pickSearchPh)}"
           aria-label="${esc(A.pickSearchPh)}"/>
    <div class="cm-assist-menu pick-hits" role="listbox" hidden></div>
    <p class="hint pick-msg" role="status"></p>`;
  host.appendChild(bar);
  const input = bar.querySelector<HTMLInputElement>("input")!;
  const list = bar.querySelector<HTMLElement>(".pick-hits")!;
  const note = bar.querySelector<HTMLElement>(".pick-msg")!;

  const arm = () => viewHooks()?.pickNode?.((id, title) => pick({ id, title }));
  const pick = (b: End) => {
    if (b.id === a.id) { note.textContent = A.relWhy.same; arm(); return; }
    stopPicking();
    openRelationPicker(a, b);
  };
  arm();

  let timer = 0, seq = 0;
  input.addEventListener("input", () => {
    window.clearTimeout(timer);
    const q = input.value.trim();
    if (q.length < 2) { list.hidden = true; return; }
    timer = window.setTimeout(() => void (async () => {
      const mine = ++seq;
      const { hits, note } = await findNodes(q);
      if (mine !== seq || !bar) return;
      list.innerHTML = nodeHitsHtml(hits, note);
      list.hidden = false;
      layerWhileShown(list, () => { list.hidden = true; input.focus(); });
    })(), 200);
  });
  list.addEventListener("mousedown", (e) => {
    const row = (e.target as HTMLElement).closest<HTMLElement>("[data-id]");
    if (!row) return;
    e.preventDefault();
    pick({ id: row.dataset.id!, title: row.dataset.title || row.dataset.id! });
  });
  input.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.isComposing) {
      e.preventDefault();
      const row = list.querySelector<HTMLElement>("[data-id]");
      if (row) pick({ id: row.dataset.id!, title: row.dataset.title || row.dataset.id! });
    }
  });
  bar.querySelector('[data-pick="cancel"]')!.addEventListener("click", stopPicking);
  const onKey = (e: KeyboardEvent) => {
    if (e.key !== "Escape" || !bar) return;
    const act = document.activeElement;
    const inBar = !!act && bar.contains(act);
    const idle = (!act || act === document.body)
      && !document.querySelector(".sheet-scrim, .ctx-menu");
    if (!inBar && !idle) return;
    e.stopPropagation();
    stopPicking();
  };
  document.addEventListener("keydown", onKey, true);
  const onGone = () => stopPicking();
  window.addEventListener("hashchange", onGone);
  window.addEventListener("vinc:pick-cancel", onGone);
  unbind = () => {
    document.removeEventListener("keydown", onKey, true);
    window.removeEventListener("hashchange", onGone);
    window.removeEventListener("vinc:pick-cancel", onGone);
  };
  input.focus();
}

async function alreadyLinked(from: string, to: string, rel: Rel): Promise<boolean> {
  try {
    const r = await api.nodeContext(cfg.owner, from, 1);
    const want = relStored(rel);
    return (r.links?.items || []).some((it) => it.id === to && it.type === want
      && (rel === "relates_to" || it.dir === "out"));
  } catch { return false; }
}

function openRelationPicker(a: End, b: End): void {
  const A = COPY.author;
  let from = a, to = b;
  const firstOk = () => RELS.find((r) => !relRefusal(r, from.id, to.id)) || RELS[0];
  let rel: Rel = firstOk();
  let connected = false;
  const sheet = openSheet({ title: A.connectTitle });
  sheet.foot.innerHTML = sheetActions({ id: "cx-go", label: A.connectCta });
  const go = sheet.foot.querySelector<HTMLButtonElement>("#cx-go")!;

  function paint() {
    const why = relRefusal(rel, from.id, to.id);
    if (why) rel = firstOk();
    sheet.body.innerHTML = `
      <div class="cx-arrow">
        <span class="cx-end">${esc(from.title)}</span>
        <span class="cx-dir" aria-hidden="true">→</span>
        <span class="cx-end">${esc(to.title)}</span>
        <button class="rail-x cx-swap" type="button" id="cx-swap">⇄ ${esc(A.swap)}</button>
      </div>
      <div class="cx-rels" role="radiogroup" aria-label="${esc(A.connectTitle)}">
        ${RELS.map((r) => {
          const no = relRefusal(r, from.id, to.id);
          const on = r === rel && !no;
          return `<button type="button" class="cx-rel${on ? " on" : ""}" role="radio"
              data-rel="${r}" aria-checked="${on}"${no ? ' aria-disabled="true"' : ""}>
            <span class="cx-rel-name">${esc(A.rel[r])}</span>
            <span class="hint cx-rel-sub">${esc(no || relSentence(r, from.title, to.title))}</span>
          </button>`;
        }).join("")}
      </div>
      <label class="ei-field"><span>${esc(A.evidence)}</span>
        <input id="cx-ev" type="text" autocomplete="off" placeholder="${esc(A.evidencePh)}"/></label>
      <div id="cx-msg" role="status"></div>`;
    const allNo = RELS.every((r) => relRefusal(r, from.id, to.id));
    go.disabled = allNo;
    if (allNo) {
      sheet.body.querySelector("#cx-msg")!.innerHTML =
        `<p class="hint">${esc(A.connectRefused(relRefusal(rel, from.id, to.id) || ""))}</p>`;
    }
  }
  sheet.body.addEventListener("click", (e) => {
    const t = e.target as HTMLElement;
    if (connected) return;
    if (t.closest("#cx-swap")) {
      const ev = sheet.body.querySelector<HTMLInputElement>("#cx-ev")?.value || "";
      [from, to] = [to, from];
      paint();
      sheet.body.querySelector<HTMLInputElement>("#cx-ev")!.value = ev;
      return;
    }
    const r = t.closest<HTMLElement>(".cx-rel");
    if (r && r.getAttribute("aria-disabled") !== "true") {
      const ev = sheet.body.querySelector<HTMLInputElement>("#cx-ev")?.value || "";
      rel = r.dataset.rel as Rel;
      paint();
      sheet.body.querySelector<HTMLInputElement>("#cx-ev")!.value = ev;
      sheet.body.querySelector<HTMLElement>(`.cx-rel[data-rel="${rel}"]`)?.focus();
    }
  });
  sheet.body.addEventListener("keydown", (e) => {
    const k = e.key;
    if ((k === "ArrowDown" || k === "ArrowUp") && (e.target as HTMLElement).closest(".cx-rels")) {
      e.preventDefault();
      const ok = RELS.filter((r) => !relRefusal(r, from.id, to.id));
      const i = ok.indexOf(rel) + (k === "ArrowDown" ? 1 : -1);
      rel = ok[(i + ok.length) % ok.length];
      paint();
      sheet.body.querySelector<HTMLElement>(`.cx-rel[data-rel="${rel}"]`)?.focus();
    }
  });
  sheet.el.addEventListener("keydown", (e) => {
    if (e.key !== "Enter" || e.isComposing) return;
    const t = e.target as HTMLElement;
    if (t.closest("#cx-swap, .sheet-x")) return;
    const r = t.closest<HTMLElement>(".cx-rel");
    if (r && r.getAttribute("aria-disabled") === "true") { e.preventDefault(); return; }
    e.preventDefault();
    if (r && !connected) rel = r.dataset.rel as Rel;
    go.click();
  });

  go.addEventListener("click", () => void (async () => {
    if (connected) { sheet.close(); return; }
    const msg = sheet.body.querySelector<HTMLElement>("#cx-msg")!;
    const why = relRefusal(rel, from.id, to.id);
    if (why) { msg.innerHTML = `<p class="hint">${esc(A.connectRefused(why))}</p>`; return; }
    const evidence = sheet.body.querySelector<HTMLInputElement>("#cx-ev")?.value.trim() || "";
    go.disabled = true;
    msg.innerHTML = `<p class="hint">${esc(A.connecting)}</p>`;
    if (await alreadyLinked(from.id, to.id, rel)) {
      go.disabled = false;
      msg.innerHTML = `<p class="hint">${esc(A.alreadyConnected(relSentence(rel, from.title, to.title)))}</p>`;
      return;
    }
    let res: any;
    try {
      res = await api.ingestFragment({ edges: [{ type: rel, from: from.id, to: to.id,
                                                 ...(evidence ? { evidence } : {}) }] });
    } catch (e: any) { res = { executed: false, error: messageOf(e, "") }; }
    go.disabled = false;
    if (res?.executed === false) {
      msg.innerHTML = `<span class="error-banner">${esc(A.connectFail)}</span>`
        + (res.error ? ` <span class="hint">${esc(String(res.error))}</span>` : "");
      return;
    }
    if (!Number(res?.merged?.edges?.created || 0)) {
      msg.innerHTML = Number(res?.merged?.edges?.skipped_duplicate || 0)
        ? `<p class="hint">${esc(A.alreadyConnected(relSentence(rel, from.title, to.title)))}</p>`
        : `<p class="hint">${esc(A.connectRefused(edgeRefusal(res?.warnings)))}</p>`;
      return;
    }
    connected = true;
    msg.innerHTML = `<p class="hint" role="status">${esc(A.connected(
      relSentence(rel, from.title, to.title)))}</p>`;
    go.textContent = A.done;
    go.focus();
    void viewHooks()?.reveal?.(a.id);
  })());

  paint();
  sheet.body.querySelector<HTMLElement>(`.cx-rel[data-rel="${rel}"]`)?.focus();
}
