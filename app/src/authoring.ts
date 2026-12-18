import { api, cfg, docMidWrite, logError, messageOf } from "./api";
import { COPY } from "./copy";
import { armsNotice, esc, openContextMenu } from "./components";
import { shortcutsRest } from "./keys";
import { viewHooks } from "./view-hooks";
import type { DocEditorHandle } from "./doc-editor";
import { bodyTitle } from "./doc-title";

export type NodeKind = "concept" | "record" | "decision" | "episode";
export const NODE_KINDS: readonly NodeKind[] = ["concept", "record", "decision", "episode"];

export function slugOf(title: string): string {
  return title.normalize("NFKC").toLowerCase()
    .replace(/[^\p{L}\p{N}]+/gu, "-").replace(/^-+|-+$/g, "")
    .slice(0, 60).replace(/-+$/, "");
}

export const stampSlug = (): string => `note-${Date.now().toString(36)}`;

function kindOfId(id: string): NodeKind | "other" {
  const p = id.slice(0, id.indexOf(":"));
  return (NODE_KINDS as readonly string[]).includes(p) ? p as NodeKind : "other";
}

export const isWhen = (s: string): boolean => /^\d{4}(-\d{2}(-\d{2})?)?$/.test(s);

export const RELS = ["relates_to", "prerequisite_of", "derives_from", "inherits_from"] as const;
export type Rel = typeof RELS[number];
const REL_STORED: Record<Rel, string> = {
  relates_to: "RELATED_TO", prerequisite_of: "PREREQUISITE_OF",
  derives_from: "DERIVES_FROM", inherits_from: "INHERITS_FROM",
};
export const relStored = (rel: Rel): string => REL_STORED[rel];

export function relRefusal(rel: Rel, src: string, dst: string): string | null {
  const W = COPY.author.relWhy;
  const s = kindOfId(src), d = kindOfId(dst);
  if (src === dst) return W.same;
  if (s === "other" || d === "other") return W.other;
  if (s === "episode" || d === "episode") return W.episode;
  if (d === "record") return W.recordTarget;
  if (s === "record") return null;
  if (rel === "relates_to") return s === "concept" && d === "concept" ? null : W.relatesConcept;
  return null;
}

export function relSentence(rel: Rel, a: string, b: string): string {
  const f = COPY.ui.viewx.relSentence[REL_STORED[rel]] || COPY.ui.viewx.relSentence.RELATED_TO;
  return f(a, b);
}

export function edgeRefusal(warnings: unknown): string {
  const w = Array.isArray(warnings) ? warnings.map(String) : [];
  return w.some((x) => x.includes("edge_disallowed_pair"))
    ? COPY.author.serverRefused : COPY.author.createFail;
}

type NodeHit = { id: string; title: string; domain: string };
export async function findNodes(q: string): Promise<{ hits: NodeHit[]; note: string }> {
  const r: any = await api.search(q, 12).catch(() => null);
  const hits = (r?.node_hits || []).slice(0, 6).map((n: any) => ({
    id: String(n.id || ""), title: String(n.title || n.id || ""), domain: String(n.domain || ""),
  })).filter((h: NodeHit) => h.id);
  return { hits, note: armsNotice(r)?.text || "" };
}
export function nodeHitsHtml(hits: NodeHit[], note: string): string {
  return (note ? `<p class="cm-assist-note">${esc(note)}</p>` : "")
    + (hits.length ? hits.map((h) =>
      `<div class="cm-assist-row" role="option" data-id="${esc(h.id)}" data-title="${esc(h.title)}">
         <span class="cm-assist-name">${esc(h.title)}</span>
         <span class="cm-assist-sub">${esc(h.domain)}</span></div>`).join("")
      : `<p class="cm-assist-note">${esc(COPY.author.pickNone)}</p>`);
}

let topicsCache: { at: number; list: string[] } | null = null;
async function topicOptions(): Promise<string[]> {
  if (topicsCache && Date.now() - topicsCache.at < 30_000) return topicsCache.list;
  const list: string[] = await api.domains(cfg.owner)
    .then((r: any) => (r?.rows || r?.domains || [])
      .map((d: any) => d?.domain || d?.name || d)
      .filter((s: unknown): s is string => typeof s === "string" && !!s))
    .catch(() => []);
  topicsCache = { at: Date.now(), list };
  return list;
}
export const forgetTopics = (): void => { topicsCache = null; };

export async function fillTopicList(dl: HTMLDataListElement): Promise<void> {
  const list = await topicOptions();
  dl.innerHTML = list.map((d) => `<option value="${esc(d)}"></option>`).join("");
}

function contextTopic(): string {
  return viewHooks()?.context?.().topic || "";
}

let pendingNewDoc: { topic: string } | null = null;
export function takePendingNewDoc(): { topic: string } | null {
  const p = pendingNewDoc; pendingNewDoc = null; return p;
}

export function startNewDoc(topic = contextTopic()): void {
  const h = viewHooks();
  if (h?.newDoc) { h.newDoc(topic); return; }
  pendingNewDoc = { topic };
  location.hash = "#view";
}

export async function startNewNode(opts: { topic?: string; kind?: NodeKind; title?: string } = {}) {
  const { openComposer } = await import("./node-composer");
  return openComposer({ topic: opts.topic ?? contextTopic(), kind: opts.kind, title: opts.title });
}

export function openCreateMenu(x: number, y: number, topic = contextTopic()): void {
  const A = COPY.author;
  openContextMenu(x, y, [
    { label: A.menuWrite, run: () => startNewDoc(topic) },
    { label: A.menuNode, run: () => void startNewNode({ topic }) },
    { label: A.menuImport, run: () => void import("./surfaces/settings")
        .then((m) => m.openSettings("data", "import")) },
  ]);
}

let keysMounted = false;
export function mountAuthoringKeys(): void {
  if (keysMounted) return;
  keysMounted = true;
  document.addEventListener("keydown", (e) => {
    if (!(e.ctrlKey || e.metaKey) || e.altKey || e.key.toLowerCase() !== "n") return;
    if (shortcutsRest("command", e.target, document.activeElement)) return;
    e.preventDefault();
    if (e.shiftKey) void startNewNode();
    else startNewDoc();
  }, true);
}

export async function freeDocId(title: string, stamp: string, skip: string[]): Promise<string> {
  const base = slugOf(title) || stamp;
  for (let i = 1; i <= 20; i++) {
    const cand = i === 1 ? base : `${base}-${i}`;
    if (skip.includes(cand)) continue;
    try {
      const d = await api.docGet(cfg.owner, cand);
      if (d.executed || docMidWrite(d)) continue;
    } catch {
      continue;
    }
    return cand;
  }
  throw new Error("no free document id");
}

let draft: { title: string; text: string; contentTime: string; topic: string } | null = null;

export async function mountDocWriter(host: HTMLElement, opts: {
  topic?: string;
  onCreated: (docId: string, topic: string) => void;
  onTopicChanged?: (topic: string, docId: string) => void;
}): Promise<DocEditorHandle> {
  const A = COPY.author;
  const restored = draft;
  draft = null;
  let dropped = false;
  const startTopic = restored?.topic || opts.topic || "";
  host.innerHTML = `
    <div class="writer-meta">
      <label class="writer-topic"><span>${esc(A.topic)}</span>
        <input id="wr-topic" type="text" list="wr-topics" autocomplete="off" spellcheck="false"
               placeholder="${esc(A.topicHint)}" value="${esc(startTopic)}"/>
      </label>
      <datalist id="wr-topics"></datalist>
      <span class="hint writer-id" id="wr-id"></span>
    </div>
    <div id="wr-ed"></div>
    <p class="hint writer-note" id="wr-note" role="status"></p>`;
  const topicEl = host.querySelector<HTMLInputElement>("#wr-topic")!;
  const idEl = host.querySelector<HTMLElement>("#wr-id")!;
  const noteEl = host.querySelector<HTMLElement>("#wr-note")!;
  void fillTopicList(host.querySelector<HTMLDataListElement>("#wr-topics")!);
  const stamp = stampSlug();
  let created = "";
  let sentTopic = "";
  const preview = (title: string) => {
    if (!created) idEl.textContent = title.trim() ? A.idPreview(slugOf(title) || stamp) : "";
  };
  preview(restored?.title || "");

  const { mountDocEditor } = await import("./doc-editor");
  const handle = await mountDocEditor(host.querySelector<HTMLElement>("#wr-ed")!, {
    owner: cfg.owner, initial: restored?.text || "", title: restored?.title || "",
    contentTime: restored?.contentTime || "",
    topic: () => topicEl.value.trim(),
    onText: (text) => preview(bodyTitle(text)),
    declareId: (title, skip) => freeDocId(title, stamp, skip),
    onUnsaved: (d) => { if (!dropped) draft = { ...d, topic: topicEl.value.trim() }; },
    onCreated: (docId, topic) => {
      created = docId; sentTopic = topic;
      idEl.textContent = A.idFixed(docId);
      const wanted = slugOf(noteTitle()) || stamp;
      noteEl.textContent = docId === wanted ? A.docSavedAs(docId, topic)
        : `${A.docIdTaken(wanted, docId)} ${A.docSavedAs(docId, topic)}`;
      opts.onCreated(docId, topic);
    },
  });
  const noteTitle = () => handle.getTitle?.() || "";
  topicEl.addEventListener("change", () => void (async () => {
    const t = topicEl.value.trim();
    if (!created) { if (t) await handle.saveNow?.(); return; }
    if (!t || t === sentTopic) return;
    try {
      if (!(await handle.saveTopic?.(t))) return;
      sentTopic = t;
      noteEl.textContent = A.docSavedAs(created, t);
      opts.onTopicChanged?.(t, created);
    } catch (e) {
      logError("authoring.save-topic", e);
      noteEl.textContent = messageOf(e, COPY.ui.conv.saveFailed);
    }
  })());
  if (restored) {
    noteEl.innerHTML = `${esc(A.draftRestored)} <button class="rail-x" type="button" id="wr-discard">${
      esc(A.draftDiscard)}</button>`;
    noteEl.querySelector("#wr-discard")?.addEventListener("click", () => {
      dropped = true;
      startNewDoc(startTopic);
    });
  }
  return handle;
}
