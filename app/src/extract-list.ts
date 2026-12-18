import { api, messageOf } from "./api";
import { COPY } from "./copy";
import { esc } from "./components";
import { fillTopicList, forgetTopics } from "./authoring";

type Cand = NonNullable<Awaited<ReturnType<typeof api.docExtract>>["candidates"]>[number];
const candidateKey = (c: Cand) => c.candidate_id || c.slug || c.title;
let nextTopicList = 0;

const seenKey = (owner: string, docId: string) => `vinc.extract.seen.${owner}.${docId}`;
function loadSeen(owner: string, docId: string): Set<string> {
  try { return new Set(JSON.parse(localStorage.getItem(seenKey(owner, docId)) || "[]")); }
  catch { return new Set(); }
}
function saveSeen(owner: string, docId: string, add: string[]): void {
  try {
    const s = loadSeen(owner, docId);
    add.forEach((x) => s.add(x));
    localStorage.setItem(seenKey(owner, docId), JSON.stringify([...s].slice(-400)));
  } catch {} // catch-allow: localStorage unavailable or quota exceeded
}

export async function offerExtraction(box: HTMLElement, o: {
  owner: string; docId: string;
  setTopic: (topic: string) => Promise<boolean>;
  requireTopic?: boolean;
  onApplied?: (res: Awaited<ReturnType<typeof api.docExtract>>) => void;
}): Promise<void> {
  const A = COPY.author;
  let res: Awaited<ReturnType<typeof api.docExtract>>;
  try { res = await api.docExtract(o.owner, o.docId, false); }
  catch { box.innerHTML = ""; return; }
  if (!res.executed) { box.innerHTML = ""; return; }
  const seen = loadSeen(o.owner, o.docId);
  const cands: Cand[] = (res.candidates || []).filter((c) => !seen.has(candidateKey(c)));
  if (!cands.length) { box.innerHTML = ""; return; }
  let hasTopic = !!res.domain;
  let topicUnknown = res.domain === undefined;
  let applying = false;
  const shown = box.dataset.cands || "";
  const key = cands.map(candidateKey).join("|");
  if (shown === key && box.childElementCount) return;
  box.dataset.cands = key;

  const exists = await Promise.all(cands.map((c) => c.slug
    ? api.nodeContext(o.owner, `concept:${c.slug}`, 1).then((r) => !!r.executed).catch(() => false)
    : Promise.resolve(false)));

  const collapsed = () => {
    box.innerHTML = `<div class="ex-bar">
        <span class="hint">${esc(A.exFound(cands.length))}</span>
        <button class="rail-x" type="button" data-ex="open">${esc(A.exReview)}</button>
      </div>`;
    box.querySelector('[data-ex="open"]')!.addEventListener("click", expanded);
  };
  const msg = (html: string) => {
    const m = box.querySelector<HTMLElement>(".ex-msg");
    if (m) m.innerHTML = html;
  };
  const checkedCount = () => box.querySelectorAll<HTMLInputElement>(".ex-check:checked").length;
  const syncApply = () => {
    const b = box.querySelector<HTMLButtonElement>('[data-ex="apply"]');
    if (b) {
      b.textContent = A.exApply(checkedCount());
      b.hidden = !!o.requireTopic && !hasTopic;
    }
  };

  function expanded() {
    box.innerHTML = `
      <section class="ex-list" aria-label="${esc(A.exFound(cands.length))}">
        <div class="ex-bar">
          <span class="hint">${esc(A.exFound(cands.length))}</span>
          <button class="rail-x" type="button" data-ex="close">${esc(A.exHide)}</button>
        </div>
        ${cands.map((c, i) => `
          <div class="ex-row">
            <input class="ex-check" type="checkbox" data-i="${i}" ${exists[i] || c.source === "body" ? "" : "checked"}
                   aria-label="${esc(c.title)}">
            <div class="ex-main">
              <input class="ex-title" type="text" data-i="${i}" value="${esc(c.title)}"
                     spellcheck="false" data-tip="${esc(A.exEditTip)}" aria-label="${esc(A.fTitle)}">
              ${c.one_liner ? `<p class="hint ex-ol">${esc(c.one_liner)}</p>` : ""}
              ${c.source === "body" && c.spans ? `<blockquote>${c.spans.map((s) =>
                `${esc(s.text)} (${esc(String(s.char_start))}:${esc(String(s.char_end))})`).join("<br>")}</blockquote>` : ""}
            </div>
            ${exists[i] ? `<span class="ex-badge">${esc(A.exExists)}</span>` : ""}
          </div>`).join("")}
        <p class="hint ex-rest">${esc(A.exRestSkipped)}</p>
        <div class="ex-acts">
          <button class="btn" type="button" data-ex="skip">${esc(A.exSkipAll)}</button>
          <button class="btn btn-primary" type="button" data-ex="apply"></button>
        </div>
        <div class="ex-msg" role="status"></div>
      </section>`;
    syncApply();
    box.querySelector('[data-ex="close"]')!.addEventListener("click", collapsed);
    box.querySelectorAll(".ex-check").forEach((c) => c.addEventListener("change", syncApply));
    box.querySelector('[data-ex="skip"]')!.addEventListener("click", () => {
      saveSeen(o.owner, o.docId, cands.map(candidateKey));
      box.innerHTML = ""; box.dataset.cands = "";
    });
    box.querySelector('[data-ex="apply"]')!.addEventListener("click", () => void apply());
    if (o.requireTopic && !hasTopic) askTopic();
    box.querySelector(".ex-list")!.addEventListener("keydown", (e) => {
      const k = e as KeyboardEvent;
      if (k.key === "Enter" && !k.isComposing && (k.target as HTMLElement).closest(".ex-title")) {
        k.preventDefault(); void apply();
      }
    });
  }

  async function apply(): Promise<void> {
    if (applying) return;
    if (o.requireTopic && !hasTopic) { askTopic(); return; }
    const picked = [...box.querySelectorAll<HTMLInputElement>(".ex-check:checked")]
      .map((c) => Number(c.dataset.i));
    if (!picked.length) { msg(esc(A.exNothingChecked)); return; }
    const chosen = picked.map((i) => ({
      ...cands[i],
      title: (box.querySelector<HTMLInputElement>(`.ex-title[data-i="${i}"]`)?.value || cands[i].title).trim(),
      one_liner: cands[i].one_liner || "",
    })).filter((c) => c.title);
    const acts = [...box.querySelectorAll<HTMLButtonElement>(".ex-acts button")];
    acts.forEach((b) => { b.disabled = true; });
    applying = true;
    msg(esc(A.exApplying));
    let r: Awaited<ReturnType<typeof api.docExtract>>;
    try { r = await api.docExtract(o.owner, o.docId, true, chosen,
      chosen.some((c) => c.source === "body") ? chosen.map((c) => c.candidate_id || "") : undefined); }
    catch (e: any) {
      applying = false;
      acts.forEach((b) => { b.disabled = false; });
      msg(`<span class="error-banner">${esc(A.exRefused)} ${esc(messageOf(e, ""))}</span>`);
      return;
    }
    applying = false;
    if (!r.executed) {
      acts.forEach((b) => { b.disabled = false; });
      if (/^no topic/i.test(String(r.error || ""))) {
        hasTopic = false; topicUnknown = false; syncApply(); askTopic(); return;
      }
      msg(`<span class="error-banner">${esc(A.exRefused)}</span>`
        + (r.error ? ` <span class="hint">${esc(String(r.error))}</span>` : ""));
      return;
    }
    saveSeen(o.owner, o.docId, cands.map(candidateKey));
    box.dataset.cands = "";
    box.innerHTML = `<p class="hint ex-done" role="status">${esc(A.exDone(
      r.applied?.created || 0, r.applied?.matched || 0, r.mentions || 0))}</p>`;
    forgetTopics();
    o.onApplied?.(r);
    void import("./lnb").then((m) => m.refreshLnb({ quiet: true }));
  }

  function askTopic(): void {
    msg("");
    const acts = box.querySelector<HTMLElement>(".ex-acts");
    if (!acts || box.querySelector(".ex-topic")) return;
    const listId = `ex-topics-${++nextTopicList}`;
    acts.insertAdjacentHTML("beforebegin", `
      <div class="ex-topic">
        <p class="hint">${esc(topicUnknown ? A.needTopic : A.exNeedTopic)}</p>
        <div class="ex-topic-row">
          <input type="text" list="${listId}" autocomplete="off" spellcheck="false"
                 placeholder="${esc(A.topicHint)}" aria-label="${esc(A.topic)}">
          <datalist id="${listId}"></datalist>
          <button class="btn btn-primary" type="button">${esc(A.exSetTopic)}</button>
        </div>
      </div>`);
    const wrap = box.querySelector<HTMLElement>(".ex-topic")!;
    const input = wrap.querySelector<HTMLInputElement>("input")!;
    const button = wrap.querySelector<HTMLButtonElement>("button")!;
    void fillTopicList(wrap.querySelector<HTMLDataListElement>("datalist")!);
    const go = async () => {
      if (button.disabled) return;
      const t = input.value.trim();
      if (!t) { input.focus(); return; }
      button.disabled = true;
      if (!(await o.setTopic(t).catch(() => false))) {
        button.disabled = false;
        msg(`<span class="error-banner">${esc(A.exRefused)}</span>`); return;
      }
      if (!wrap.isConnected || !box.contains(wrap)) return;
      hasTopic = true; syncApply();
      wrap.remove();
      await apply();
    };
    button.addEventListener("click", () => void go());
    input.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && !e.isComposing) { e.preventDefault(); e.stopPropagation(); void go(); }
    });
    input.focus();
  }

  collapsed();
}
