import { api, cfg } from "./api";
import { COPY } from "./copy";
import { esc, openSheet, armsNotice } from "./components";
import { openNodeHere } from "./search-open";
import { loaderInline } from "./vinc-loaders.js";
import { propBody, pickBody as titleBody } from "./node-body";

const LOG_KEY = "vinc.ask.log";
const MAX_TURNS = 60;
const MAX_EXCERPTS = 3;
const MAX_RELATED = 6;

type Brief = { id: string; title: string; domain: string };
type Rel = { id: string; title: string; domain: string; type: string; dir: string;
             evidence: boolean; confidence: number };

type Card =
  | { kind: "answer"; id: string; title: string; domain: string; body: string;
      bodySrc: BodySrc; bodyCite: string;
      related: Rel[]; relatedTotal: number;
      degree: number; attached: number;
      asOf?: string; ended?: string }
  | { kind: "choose"; options: Brief[] }
  | { kind: "none"; query: string }
  | { kind: "error" };

type Turn = { role: "you"; at: number; text: string }
           | { role: "vinc"; at: number; card: Card; note?: string; validity?: string };

let turns: Turn[] = load();
let panel: HTMLElement | null = null;
let onClose: (() => void) | null = null;
let busy = false;
let asOf = "";
let lastNote: string | undefined;
let lastValidity: string | undefined;

function load(): Turn[] {
  try {
    const raw = JSON.parse(localStorage.getItem(LOG_KEY) || "[]");
    return Array.isArray(raw) ? (raw as Turn[]).slice(-MAX_TURNS) : [];
  } catch { return []; }
}

function save() {
  turns = turns.slice(-MAX_TURNS);
  try { localStorage.setItem(LOG_KEY, JSON.stringify(turns)); } catch {} // catch-allow: localStorage unavailable or quota exceeded
}

export function initAsk(el: HTMLElement, close: () => void) {
  panel = el;
  onClose = close;
}

export function askHasTurns(): boolean { return turns.length > 0; }

export function askOpen() {
  if (!panel) return;
  panel.hidden = false;
  render();
}

export function askClose() {
  if (panel) panel.hidden = true;
}

export async function askSubmit(raw: string) {
  const q = raw.trim();
  if (!q || busy) return;
  busy = true;
  turns.push({ role: "you", at: Date.now(), text: q });
  save();
  askOpen();
  render(true);
  let card: Card;
  lastNote = undefined;
  lastValidity = undefined;
  try {
    card = await resolve(q);
  } catch {
    card = { kind: "error" };
  }
  turns.push({ role: "vinc", at: Date.now(), card, note: lastNote, validity: lastValidity });
  save();
  busy = false;
  render();
}


async function resolve(q: string): Promise<Card> {
  const res: any = await api.brief(q, MAX_EXCERPTS, asOf ? { as_of: asOf } : {});
  lastNote = armsNotice(res)?.text;
  lastValidity = String(res?.validity_note || "").trim() || undefined;
  if (!res || res.executed === false) return { kind: "error" };
  if (res.status === "resolved" && res.node?.id) return answerFromBrief(res);
  if (res.status === "choose") {
    const options = (res.candidates || []).filter((h: any) => h && h.id).map(brief);
    if (options.length) return { kind: "choose", options };
  }
  return { kind: "none", query: q };
}

function brief(h: any): Brief {
  return { id: String(h.id || ""), title: String(h.title || h.id || ""),
           domain: String(h.domain || "") };
}

function relOf(it: any): Rel {
  return { id: String(it.id || ""), title: String(it.title || it.id || ""),
           domain: String(it.domain || ""), type: String(it.type || ""),
           dir: String(it.dir || ""), evidence: !!it.evidence,
           confidence: Number(it.confidence || 0) };
}

function answerFromBrief(res: any): Card {
  const node = res.node;
  const links = res.links || {};
  const all: Rel[] = (links.items || []).map(relOf).filter((r: Rel) => r.id);
  const src = String(res.body_src || "none");
  const until = String(node.valid_until || "");
  return {
    kind: "answer",
    asOf: asOf || undefined,
    ended: until || undefined,
    id: String(node.id),
    title: String(node.title || node.id),
    domain: String(node.domain || ""),
    body: String(res.one_liner || ""),
    bodySrc: (["one_liner", "props", "doc", "title"].includes(src) ? src : "none") as BodySrc,
    bodyCite: String(res.body_cite || ""),
    related: all.slice(0, MAX_RELATED),
    relatedTotal: all.length,
    degree: Number(links.degree || 0),
    attached: Number(links.attached || 0),
  };
}

async function answerFor(b: Brief): Promise<Card> {
  const ctx: any = await api.nodeContext(cfg.owner, b.id, MAX_EXCERPTS);
  const links = ctx?.links || {};
  const picked = pickBody(ctx);
  const all: Rel[] = (links.items || []).map(relOf).filter((r: Rel) => r.id);
  all.sort((x, y) => y.confidence - x.confidence ||
                     Number(y.evidence) - Number(x.evidence));
  const until = String(ctx?.valid_until || ctx?.props?.valid_until || "");
  return {
    kind: "answer",
    asOf: asOf || undefined,
    ended: until || undefined,
    id: b.id,
    title: String(ctx?.title || b.title),
    domain: b.domain,
    body: picked.text,
    bodySrc: picked.src,
    bodyCite: picked.cite,
    related: all.slice(0, MAX_RELATED),
    relatedTotal: all.length,
    degree: Number(links.degree || 0),
    attached: Number(links.attached || 0),
  };
}

type BodySrc = "one_liner" | "props" | "doc" | "title" | "none";

function pickBody(ctx: any): { text: string; src: BodySrc; cite: string } {
  const ol = String(ctx?.one_liner || "").trim();
  if (ol) return { text: ol, src: "one_liner", cite: "" };
  const fromProps = propBody(ctx?.props);
  if (fromProps.text) return { text: fromProps.text, src: "props", cite: "" };
  const ex = (ctx?.excerpts || []).find((e: any) => String(e?.excerpt || "").trim());
  if (ex) {
    const where = String(ex.doc_title || ex.doc_id || "");
    const sec = String(ex.section || "");
    return { text: String(ex.excerpt).trim(), src: "doc",
             cite: sec ? `${where} · ${sec}` : where };
  }
  const last = titleBody({}, ctx?.title);
  return { text: last.text, src: last.src === "title" ? "title" : "none", cite: "" };
}


function render(thinking = false) {
  if (!panel) return;
  const c = COPY.ui.ask;
  const head = `<div class="ask-head">
      <span class="ask-title">${esc(c.title)}</span>
      <label class="ask-asof"><span>${esc(c.asOf)}</span>
        <input type="date" id="ask-asof" value="${esc(asOf)}" max="${new Date().toISOString().slice(0, 10)}"
          aria-label="${esc(c.asOf)}"></label>
      ${asOf ? `<button class="ask-hbtn" id="ask-today">${esc(c.asOfToday)}</button>` : ""}
      <button class="ask-hbtn" id="ask-hist">${esc(c.history)}</button>
      <button class="ask-hbtn" id="ask-clear"${turns.length ? "" : " disabled"}>${esc(c.clear)}</button>
      <button class="ask-hbtn" id="ask-close">${esc(c.close)}</button>
    </div>`;
  const body = turns.length
    ? turns.map(bubble).join("") + (thinking
        ? `<div class="ask-turn vinc"><div class="ask-bubble">${loaderInline(c.thinking)}</div></div>`
        : "")
    : `<div class="ask-empty"><p>${esc(c.intro)}</p>
         <p class="hint">${esc(c.examplesHint)}: ${esc(c.forms)}</p></div>`;
  const note = turns.length >= MAX_TURNS
    ? `<p class="ask-empty hint" style="padding:.35rem">${esc(c.kept(MAX_TURNS))}</p>` : "";
  panel.innerHTML = head + `<div class="ask-log" id="ask-log">${body}${note}</div>`;
  wire();
  const log = panel.querySelector<HTMLElement>("#ask-log");
  if (log) toBottom(log);
}

function toBottom(log: HTMLElement) {
  log.scrollTop = log.scrollHeight;
  requestAnimationFrame(() => {
    if (log.isConnected) log.scrollTop = log.scrollHeight;
  });
}

function bubble(t: Turn): string {
  if (t.role === "you")
    return `<div class="ask-turn you"><div class="ask-bubble">${esc(t.text)}</div></div>`;
  return `<div class="ask-turn vinc"><div class="ask-bubble">${cardHtml(t.card)}${
    t.validity ? `<p class="ask-qmeta">${esc(t.validity)}</p>` : ""}${
    t.note ? `<p class="ask-qmeta">${esc(t.note)}</p>` : ""}</div></div>`;
}

function cardHtml(card: Card): string {
  const c = COPY.ui.ask;
  if (card.kind === "error") return `<span class="hint">${esc(c.failed)}</span>`;
  if (card.kind === "none")
    return `<p class="ask-body">${esc(c.notFound(card.query))}</p>
            <p class="hint" style="margin:0">${esc(c.notFoundHint)}</p>`;
  if (card.kind === "choose")
    return `<p class="ask-body">${esc(c.ambiguous)}</p>
      <div class="ask-chips">${card.options.map((o) =>
        `<button class="ask-chip" data-pick="${esc(o.id)}" data-title="${esc(o.title)}"
          >${esc(o.title)}${
          o.domain ? ` <span class="hint">${esc(o.domain)}</span>` : ""}</button>`).join("")}</div>`;

  const cite = card.bodySrc === "doc" && card.bodyCite
    ? `<p class="ask-qmeta pt">${esc(c.bodyFromDoc(card.bodyCite))}</p>` : "";
  const more = card.relatedTotal - card.related.length;
  const rel = card.related.length ? `<div class="ask-src">
      <span class="ask-src-h">${esc(c.evidence(card.relatedTotal))}</span>
      <div class="ask-chips">${card.related.map((r) => {
        const tag = c.relTag[`${r.type}:${r.dir}`] || r.type.toLowerCase();
        const conf = r.confidence > 0 ? ` <span class="hint">${Math.round(r.confidence * 100)}%</span>` : "";
        return `<button class="ask-chip" data-pick="${esc(r.id)}" data-title="${esc(r.title)}"
          ><span class="hint">${esc(tag)}</span> ${esc(r.title)}${conf}</button>`;
      }).join("")}${more > 0
        ? `<span class="hint">${esc(c.evidenceMore(more))}</span>` : ""}</div></div>`
    : `<p class="ask-stat">${esc(c.evidenceNone)}</p>`;
  const stat = (card.degree || card.attached)
    ? `<p class="ask-stat">${esc(c.stat(card.degree, card.attached))}</p>` : "";
  return `<div class="ask-ctitle"><b>${esc(card.title)}</b>${
      card.domain ? `<span class="ask-cdomain">${esc(card.domain)}</span>` : ""}</div>
    <p class="ask-body${card.body ? "" : " empty"}">${esc(card.body || c.noBody)}</p>
    ${cite}${card.asOf || card.ended ? `<p class="ask-qmeta">${[
      card.asOf ? c.asOfNote(card.asOf) : "", card.ended ? c.endedOn(card.ended) : ""]
      .filter(Boolean).map(esc).join(" · ")}</p>` : ""}${rel}${stat}
    <div class="ask-chips">
      <button class="ask-chip" data-go="${esc(card.id)}">${esc(c.openMap)}</button>
    </div>`;
}

function wire() {
  if (!panel) return;
  panel.querySelector("#ask-close")?.addEventListener("click", () => onClose?.());
  panel.querySelector("#ask-clear")?.addEventListener("click", () => {
    turns = []; save(); render();
  });
  panel.querySelector("#ask-hist")?.addEventListener("click", () => openHistory());
  const reask = (d: string) => {
    asOf = d;
    const last = [...turns].reverse().find((t) => t.role === "you");
    if (last && last.role === "you") void askSubmit(last.text); else render();
  };
  panel.querySelector<HTMLInputElement>("#ask-asof")?.addEventListener("change", (e) =>
    reask((e.target as HTMLInputElement).value));
  panel.querySelector("#ask-today")?.addEventListener("click", () => reask(""));
  panel.querySelectorAll<HTMLElement>("[data-go]").forEach((b) =>
    b.addEventListener("click", () => {
      openNodeHere(b.dataset.go!);
    }));
  panel.querySelectorAll<HTMLElement>("[data-pick]").forEach((b) =>
    b.addEventListener("click", async () => {
      if (busy) return;
      busy = true;
      const title = b.dataset.title || b.textContent?.trim() || "";
      turns.push({ role: "you", at: Date.now(), text: title });
      save(); render(true);
      let card: Card;
      try {
        card = await answerFor({ id: b.dataset.pick!, title, domain: "" });
      } catch { card = { kind: "error" }; }
      turns.push({ role: "vinc", at: Date.now(), card });
      save(); busy = false; render();
    }));
}

function openHistory() {
  const c = COPY.ui.ask;
  const sheet = openSheet({ title: c.historyTitle });
  const asked = turns.filter((t): t is Extract<Turn, { role: "you" }> => t.role === "you");
  if (!asked.length) {
    sheet.body.innerHTML = `<p class="hint">${esc(c.historyEmpty)}</p>`;
    return;
  }
  const day = (ms: number) => new Date(ms).toLocaleDateString();
  const time = (ms: number) =>
    new Date(ms).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  let html = "", last = "";
  for (const t of [...asked].reverse()) {
    const d = day(t.at);
    if (d !== last) { html += `<div class="ask-hday">${esc(d)}</div>`; last = d; }
    html += `<button class="ask-hrow" data-q="${esc(t.text)}">
        <span>${esc(t.text)}</span><span class="hint">${esc(time(t.at))}</span></button>`;
  }
  html += `<p class="hint" style="margin:.6rem .5rem 0">${esc(c.kept(MAX_TURNS))}</p>`;
  sheet.body.innerHTML = html;
  sheet.body.querySelectorAll<HTMLElement>("[data-q]").forEach((r) =>
    r.addEventListener("click", () => {
      sheet.close();
      void askSubmit(r.dataset.q!);
    }));
}
