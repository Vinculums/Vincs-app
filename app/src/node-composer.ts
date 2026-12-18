import { api, cfg, messageOf } from "./api";
import { COPY } from "./copy";
import { esc, layerWhileShown, openSheet, sheetActions, showNotice } from "./components";
import { viewHooks } from "./view-hooks";
import {
  NODE_KINDS, RELS, edgeRefusal, fillTopicList, findNodes, forgetTopics, isWhen, nodeHitsHtml,
  relRefusal, slugOf, stampSlug, type NodeKind, type Rel,
} from "./authoring";

type Made = { id: string; title: string; domain: string };
type ComposerOpts = {
  kind?: NodeKind; title?: string; oneLiner?: string; topic?: string;
  sourceDoc?: string;
};

type Target = { id: string; title: string };
type RelRow = { rel: Rel; target: Target | null };

const today = (): string => {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
};

export function openComposer(o: ComposerOpts = {}): Promise<Made | null> {
  return new Promise((resolve) => {
    let first: Made | null = null;
    const done = (m: Made | null) => { if (!first && m) first = m; };
    const sheet = openSheet({ title: COPY.author.composerTitle, subtitle: COPY.author.composerSub,
                              onClose: () => resolve(first) });
    mount(sheet, o, done);
  });
}

function mount(sheet: ReturnType<typeof openSheet>, o: ComposerOpts, done: (m: Made) => void) {
  const A = COPY.author;
  let kind: NodeKind = o.kind || "concept";
  const stamp = stampSlug();
  const rels: RelRow[] = [];
  let idState: "" | "checking" | "new" | "exists" | "error" = "";
  let checkSeq = 0;
  let busy = false;

  sheet.body.innerHTML = `
    <div class="nc">
      <div class="ei-field"><span id="nc-kind-l">${esc(A.fKind)}</span>
        <div class="seg nc-kinds" role="radiogroup" aria-labelledby="nc-kind-l">${
          NODE_KINDS.map((k) => `<button type="button" class="chip" role="radio" data-kind="${k}"
            data-tip="${esc(A.kindHint[k])}">${esc(A.kinds[k])}</button>`).join("")}</div>
        <p class="hint nc-kind-hint" id="nc-kind-hint"></p>
      </div>
      <label class="ei-field"><span>${esc(A.fTitle)}</span>
        <input id="nc-title" type="text" autocomplete="off" value="${esc(o.title || "")}"/></label>
      <p class="hint nc-id"><span id="nc-id"></span> <span id="nc-id-state"></span>
        <button class="rail-x" type="button" id="nc-open-existing" hidden>${esc(A.openExisting)}</button></p>
      <label class="ei-field"><span>${esc(A.fOneLiner)}</span>
        <input id="nc-ol" type="text" autocomplete="off" value="${esc(o.oneLiner || "")}"/></label>
      <label class="ei-field"><span>${esc(A.fTopic)}</span>
        <input id="nc-topic" type="text" list="nc-topics" autocomplete="off" spellcheck="false"
               placeholder="${esc(A.topicHint)}" value="${esc(o.topic || "")}"/></label>
      <datalist id="nc-topics"></datalist>
      <details class="nc-more" id="nc-more"><summary id="nc-more-sum"></summary>
        <div id="nc-more-body"></div></details>
      <details class="nc-links" id="nc-links"><summary>${esc(A.linksSum)}</summary>
        <div id="nc-rels"></div>
        <button class="rail-x" type="button" id="nc-rel-add">+ ${esc(A.linkAdd)}</button>
      </details>
      <label class="nc-keep"><input type="checkbox" id="nc-keep"/> ${esc(A.keepCreating)}</label>
      <p class="hint nc-keys">${esc(A.keysHint)}</p>
    </div>`;
  sheet.foot.innerHTML = `<div id="nc-msg" class="nc-msg" role="status"></div>`
    + sheetActions({ id: "nc-create", label: A.create },
                   { id: "nc-create-open", label: A.createOpen });
  const $ = <T extends HTMLElement>(s: string) => sheet.el.querySelector<T>(s)!;
  const titleEl = $<HTMLInputElement>("#nc-title");
  const olEl = $<HTMLInputElement>("#nc-ol");
  const topicEl = $<HTMLInputElement>("#nc-topic");
  const msgEl = $<HTMLElement>("#nc-msg");
  void fillTopicList($<HTMLDataListElement>("#nc-topics"));

  const idOf = () => `${kind}:${slugOf(titleEl.value) || stamp}`;
  const msg = (html: string) => { msgEl.innerHTML = html; };

  function paintKind() {
    sheet.el.querySelectorAll<HTMLElement>(".nc-kinds .chip").forEach((b) => {
      const on = b.dataset.kind === kind;
      b.classList.toggle("active", on);
      b.setAttribute("aria-checked", String(on));
    });
    $("#nc-kind-hint").textContent = A.kindHint[kind];
    const more = $<HTMLDetailsElement>("#nc-more");
    const body = $("#nc-more-body");
    const field = (id: string, label: string, ph = "", area = false, val = "") => area
      ? `<label class="ei-field"><span>${esc(label)}</span><textarea id="${id}" rows="2">${esc(val)}</textarea></label>`
      : `<label class="ei-field"><span>${esc(label)}</span><input id="${id}" type="text"
           autocomplete="off" placeholder="${esc(ph)}" value="${esc(val)}"/></label>`;
    more.hidden = kind === "concept" || kind === "record";
    if (kind === "decision") {
      $("#nc-more-sum").textContent = A.moreDecision;
      body.innerHTML = field("nc-chosen", A.fChosen) + field("nc-why", A.fWhy, "", true);
    } else if (kind === "episode") {
      $("#nc-more-sum").textContent = A.moreEpisode;
      body.innerHTML = field("nc-date", A.fDate, A.datePh, false, today());
      more.open = true;
    } else body.innerHTML = "";
    paintRels();
    void checkId();
  }
  sheet.el.querySelector(".nc-kinds")!.addEventListener("click", (e) => {
    const b = (e.target as HTMLElement).closest<HTMLElement>("[data-kind]");
    if (!b) return;
    kind = b.dataset.kind as NodeKind;
    paintKind();
  });
  sheet.el.querySelector(".nc-kinds")!.addEventListener("keydown", (e) => {
    const k = (e as KeyboardEvent).key;
    if (k !== "ArrowRight" && k !== "ArrowLeft") return;
    e.preventDefault();
    const i = NODE_KINDS.indexOf(kind) + (k === "ArrowRight" ? 1 : -1);
    kind = NODE_KINDS[(i + NODE_KINDS.length) % NODE_KINDS.length];
    paintKind();
    sheet.el.querySelector<HTMLElement>(`.nc-kinds [data-kind="${kind}"]`)?.focus();
  });

  let checkTimer = 0;
  async function probe(id: string): Promise<"new" | "exists" | "error"> {
    try {
      const r = await api.nodeContext(cfg.owner, id, 1) as { executed: boolean; note?: string };
      if (r.executed) return "exists";
      return /^unknown node/.test(String(r.note || "")) ? "new" : "error";
    } catch { return "error"; }
  }
  function showState() {
    const label = idState === "checking" ? A.idChecking : idState === "exists" ? A.idExists
      : idState === "new" ? A.idNew : idState === "error" ? A.idCheckFail : "";
    $("#nc-id-state").textContent = label ? `· ${label}` : "";
    $("#nc-open-existing").hidden = idState !== "exists";
  }
  async function checkId() {
    const id = idOf();
    $("#nc-id").textContent = titleEl.value.trim() ? A.idPreview(id) : "";
    if (!titleEl.value.trim()) { idState = ""; showState(); return; }
    idState = "checking"; showState();
    const mine = ++checkSeq;
    const st = await probe(id);
    if (mine !== checkSeq) return;
    idState = st; showState();
  }
  titleEl.addEventListener("input", () => {
    ++checkSeq;
    idState = titleEl.value.trim() ? "checking" : "";
    $("#nc-id").textContent = titleEl.value.trim() ? A.idPreview(idOf()) : "";
    showState();
    window.clearTimeout(checkTimer);
    checkTimer = window.setTimeout(() => void checkId(), 250);
  });
  $("#nc-open-existing").addEventListener("click", () => {
    const id = idOf();
    sheet.close();
    const h = viewHooks();
    if (h?.openNodePane) void h.openNodePane(id);
    else location.hash = `#view/read/${encodeURIComponent(id)}`;
  });

  function paintRels() {
    const box = $("#nc-rels");
    box.innerHTML = rels.map((r, i) => {
      const why = r.target ? relRefusal(r.rel, idOf(), r.target.id) : null;
      return `<div class="nc-rel" data-i="${i}">
        <select class="nc-rel-type" aria-label="${esc(A.linksSum)}">${RELS.map((x) =>
          `<option value="${x}"${x === r.rel ? " selected" : ""}>${esc(A.rel[x])}</option>`).join("")}</select>
        <div class="nc-rel-target">
          <input type="text" autocomplete="off" spellcheck="false" placeholder="${esc(A.linkTargetPh)}"
                 value="${esc(r.target?.title || "")}" aria-label="${esc(A.linkTargetPh)}"/>
          <div class="cm-assist-menu nc-rel-hits" role="listbox" hidden></div>
        </div>
        <button class="rail-x nc-rel-x" type="button" aria-label="${esc(A.linkRemove)}"
                data-tip="${esc(A.linkRemove)}">✕</button>
        ${why ? `<p class="hint nc-rel-why">${esc(why)}</p>` : ""}
      </div>`;
    }).join("");
  }
  $("#nc-rel-add").addEventListener("click", () => {
    rels.push({ rel: "relates_to", target: null });
    paintRels();
    sheet.el.querySelector<HTMLInputElement>(`.nc-rel[data-i="${rels.length - 1}"] input`)?.focus();
  });
  const relsBox = $("#nc-rels");
  relsBox.addEventListener("change", (e) => {
    const sel = (e.target as HTMLElement).closest<HTMLSelectElement>(".nc-rel-type");
    if (!sel) return;
    rels[Number(sel.closest<HTMLElement>(".nc-rel")!.dataset.i)].rel = sel.value as Rel;
    paintRels();
  });
  relsBox.addEventListener("click", (e) => {
    const t = e.target as HTMLElement;
    const row = t.closest<HTMLElement>(".nc-rel");
    if (!row) return;
    const i = Number(row.dataset.i);
    if (t.closest(".nc-rel-x")) { rels.splice(i, 1); paintRels(); return; }
    const hit = t.closest<HTMLElement>("[data-id]");
    if (hit) {
      rels[i].target = { id: hit.dataset.id!, title: hit.dataset.title || hit.dataset.id! };
      paintRels();
    }
  });
  let relTimer = 0;
  relsBox.addEventListener("input", (e) => {
    const input = (e.target as HTMLElement).closest<HTMLInputElement>(".nc-rel-target input");
    if (!input) return;
    const row = input.closest<HTMLElement>(".nc-rel")!;
    const i = Number(row.dataset.i);
    rels[i].target = null;
    window.clearTimeout(relTimer);
    const q = input.value.trim();
    const list = row.querySelector<HTMLElement>(".nc-rel-hits")!;
    if (q.length < 2) { list.hidden = true; return; }
    relTimer = window.setTimeout(() => void (async () => {
      const { hits, note } = await findNodes(q);
      if (!row.isConnected) return;
      list.innerHTML = nodeHitsHtml(hits, note);
      list.hidden = false;
      layerWhileShown(list, () => { list.hidden = true; input.focus(); });
    })(), 200);
  });

  async function create(open: boolean) {
    if (busy) return;
    const title = titleEl.value.trim();
    const topic = topicEl.value.trim();
    const ol = olEl.value.trim();
    if (!title) { msg(esc(A.needTitle)); titleEl.focus(); return; }
    if (!topic) { msg(esc(A.needTopic)); topicEl.focus(); return; }
    const val = (s: string) => sheet.el.querySelector<HTMLInputElement | HTMLTextAreaElement>(s)?.value.trim() || "";
    const when = kind === "episode" ? val("#nc-date") : "";
    if (when && !isWhen(when)) { msg(esc(A.dateBad)); return; }
    const id = idOf();
    busy = true;
    ++checkSeq;
    idState = await probe(id);
    busy = false;
    showState();
    if (idOf() !== id) return;
    if (idState === "exists") { msg(esc(A.idTaken(id))); $("#nc-open-existing").focus(); return; }
    if (idState !== "new") { msg(`<span class="error-banner">${esc(A.idCheckFail)}</span>`); return; }
    const typedNoPick = [...sheet.el.querySelectorAll<HTMLElement>(".nc-rel")].some((row) =>
      !rels[Number(row.dataset.i)]?.target && !!row.querySelector("input")?.value.trim());
    if (typedNoPick) { msg(esc(A.linkNoTarget)); return; }

    const node: Record<string, unknown> = { id, type: kind, title, domain: topic };
    const props: Record<string, unknown> = {};
    if (ol) {
      if (kind === "concept") node.one_liner = ol;
      else if (kind === "episode") node.summary = ol;
      else props.note = ol;
    }
    if (kind === "decision") {
      if (val("#nc-chosen")) props.chosen = val("#nc-chosen");
      if (val("#nc-why")) props.why = val("#nc-why");
    }
    if (kind === "episode" && when) node.date = when;
    if (o.sourceDoc) props.source_doc = o.sourceDoc;
    if (Object.keys(props).length) node.props = props;
    const edges = rels.filter((r) => r.target && !relRefusal(r.rel, id, r.target.id))
      .map((r) => ({ type: r.rel, from: id, to: r.target!.id }));
    const refused = rels.filter((r) => r.target && relRefusal(r.rel, id, r.target.id));

    busy = true;
    const btns = [...sheet.foot.querySelectorAll<HTMLButtonElement>("button")];
    btns.forEach((b) => { b.disabled = true; });
    msg(esc(A.creating));
    let res: any;
    try {
      res = await api.ingestFragment({ nodes: [node], edges });
    } catch (e: any) {
      res = { executed: false, error: messageOf(e, "") };
    }
    busy = false;
    btns.forEach((b) => { b.disabled = false; });
    if (res?.executed === false) {
      msg(`<span class="error-banner">${esc(A.createFail)}</span>`
        + (res.error ? ` <span class="hint">${esc(String(res.error))}</span>` : ""));
      return;
    }
    if ((res?.id_conflicts || []).includes(id)) { msg(esc(A.conflict(id))); return; }
    const nodes = res?.merged?.nodes || {};
    if (nodes.matched) {
      idState = "exists"; showState();
      msg(`<span class="error-banner">${esc(A.matched(title))}</span>`);
      return;
    }
    if (!nodes.created) {
      msg(`<span class="error-banner">${esc(A.createFail)}</span>`); return;
    }
    const lines = [A.created(A.kinds[kind], title)];
    const madeEdges = Number(res?.merged?.edges?.created || 0);
    if (madeEdges) lines.push(A.linksMade(madeEdges));
    for (const r of refused) lines.push(A.linkRefused(r.target!.title, relRefusal(r.rel, id, r.target!.id)!));
    if (edges.length > madeEdges) {
      const sent = edges.map((e) => rels.find((r) => r.target?.id === e.to)?.target?.title || e.to);
      lines.push(A.linkRefused(sent.join(", "), edgeRefusal(res?.warnings)));
    }
    done({ id, title, domain: topic });
    forgetTopics();
    void import("./lnb").then((m) => m.refreshLnb({ quiet: true }));
    const h = viewHooks();
    if (open) {
      sheet.close();
      if (h?.openNodePane) void h.openNodePane(id, topic, title);
      else location.hash = `#view/read/${encodeURIComponent(id)}`;
      return;
    }
    if ($<HTMLInputElement>("#nc-keep").checked) {
      titleEl.value = ""; olEl.value = "";
      rels.length = 0;
      paintKind();
      msg(lines.map(esc).join("<br>"));
      titleEl.focus();
      if (h?.reveal) void h.reveal(id, topic, title);
      return;
    }
    sheet.close();
    if (h?.reveal) void h.reveal(id, topic, title);
    else location.hash = `#view/trace/${encodeURIComponent(id)}`;
    if (lines.length > 1 && (refused.length || edges.length > madeEdges))
      void showNotice(lines.join(" "), A.done);
  }

  sheet.foot.querySelector("#nc-create")!.addEventListener("click", () => void create(false));
  sheet.foot.querySelector("#nc-create-open")!.addEventListener("click", () => void create(true));
  sheet.el.addEventListener("keydown", (e) => {
    if (e.key !== "Enter" || e.isComposing || e.shiftKey) return;
    const t = e.target as HTMLElement;
    const relInput = t.closest<HTMLInputElement>(".nc-rel-target input");
    if (relInput && !(e.ctrlKey || e.metaKey)) {
      e.preventDefault();
      relInput.closest(".nc-rel")?.querySelector<HTMLElement>("[data-id]")?.click();
      return;
    }
    if (t instanceof HTMLTextAreaElement && !(e.ctrlKey || e.metaKey)) return;
    if (t.closest("button, summary, select")) return;
    e.preventDefault();
    void create(e.ctrlKey || e.metaKey);
  });

  paintKind();
  titleEl.focus();
  if (titleEl.value) titleEl.select();
}

