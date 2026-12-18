import { api, cfg, docMidWrite, logError, storeDownReason, shellInvoke } from "./api";
import { COPY } from "./copy";
import { bodyTitle, docTitle, newDocText, retitle, splitTitle } from "./doc-title";
import { hydrateRich } from "./rich-blocks";
import { esc } from "./components";
import { loaderRows } from "./vinc-loaders.js";
import { tableCaret, tableMarkdown, type InsertOpts } from "./cm-insert";

export function renderMarkdown(src: string): string {
  const inline = (s: string) => s
    .replace(/`([^`]+)`/g, (_m, c) => `<code>${c}</code>`)
    .replace(/\[\[([^\]\n]+)\]\]/g, (_m, c) => `<u class="md-doclink">${c}</u>`)
    .replace(/\*\*([^*]+)\*\*/g, "<b>$1</b>")
    .replace(/\*([^*]+)\*/g, "<i>$1</i>")
    .replace(/\[([^\]]+)\]\(([^)]+)\)/g, "<u>$1</u>");
  const isDelim = (t: string) => /^\|?[\s:|-]+\|?$/.test(t) && t.includes("-");
  const cells = (t: string) => t.replace(/^\||\|$/g, "").split("|").map((c) => c.trim());
  const out: string[] = [];
  const lines = src.split("\n");
  let i = 0, list: "ul" | "ol" | null = null;
  const closeList = () => { if (list) { out.push(`</${list}>`); list = null; } };
  while (i < lines.length) {
    const raw = lines[i]; const t = raw.trim();
    if (t.startsWith("```")) {
      closeList();
      const lang = t.slice(3).trim().toLowerCase();
      const buf: string[] = []; i++;
      while (i < lines.length && !lines[i].trim().startsWith("```")) buf.push(lines[i++]);
      i++;
      const body = buf.join("\n");
      if (lang === "mermaid") {
        out.push(`<div class="md-mermaid" data-rich="mermaid" data-src="${esc(body)}"></div>`);
        continue;
      }
      out.push(`<pre style="overflow-x:auto"><code>${esc(body)}</code></pre>`); continue;
    }
    if (t.startsWith("$$")) {
      closeList();
      const one = /^[$][$](.+)[$][$]$/.exec(t);
      let tex: string;
      if (one) { tex = one[1]; i++; }
      else {
        const buf: string[] = []; i++;
        while (i < lines.length && !lines[i].trim().endsWith("$$")) buf.push(lines[i++]);
        if (i < lines.length) { buf.push(lines[i].trim().replace(/[$][$]$/, "")); i++; }
        tex = (t.slice(2) + "\n" + buf.join("\n")).trim();
      }
      out.push(`<div class="md-math" data-rich="math" data-src="${esc(tex)}"></div>`);
      continue;
    }
    if (t.includes("|") && i + 1 < lines.length && isDelim(lines[i + 1].trim())) {
      closeList();
      const head = cells(t);
      i += 2;
      const rows: string[][] = [];
      while (i < lines.length && lines[i].trim().includes("|")) rows.push(cells(lines[i++].trim()));
      out.push(`<table class="md-tbl"><thead><tr>${
        head.map((c) => `<th>${inline(esc(c))}</th>`).join("")}</tr></thead><tbody>${
        rows.map((r) => `<tr>${r.map((c) => `<td>${inline(esc(c))}</td>`).join("")}</tr>`).join("")
      }</tbody></table>`);
      continue;
    }
    const h = /^(#{1,6})\s+(.*)$/.exec(t);
    if (h) { closeList(); const lv = Math.min(h[1].length, 6);
      out.push(`<h${lv}>${inline(esc(h[2]))}</h${lv}>`); i++; continue; }
    if (/^(-{3,}|\*{3,})$/.test(t)) { closeList(); out.push("<hr/>"); i++; continue; }
    if (t.startsWith("> ")) { closeList();
      out.push(`<blockquote class="hint">${inline(esc(t.slice(2)))}</blockquote>`); i++; continue; }
    const li = /^[-*]\s+(.*)$/.exec(t);
    if (li) { if (list !== "ul") { closeList(); out.push("<ul>"); list = "ul"; }
      out.push(`<li>${inline(esc(li[1]))}</li>`); i++; continue; }
    const oli = /^\d+\.\s+(.*)$/.exec(t);
    if (oli) { if (list !== "ol") { closeList(); out.push("<ol>"); list = "ol"; }
      out.push(`<li>${inline(esc(oli[1]))}</li>`); i++; continue; }
    closeList();
    if (t) out.push(`<p>${inline(esc(raw))}</p>`);
    i++;
  }
  closeList();
  return out.join("");
}

export type DocEditorHandle = {
  dispose: (discard?: boolean) => Promise<void>;
  pauseSaving: (pause: boolean) => Promise<void>;
  scrollToOffset: (pos: number, align?: "center" | "start") => void;
  lineTop?: (pos: number) => number;
  highlight?: (ranges: { char_start: number; char_end: number }[]) => void;
  getText: () => string;
  saveTopic?: (topic: string) => Promise<boolean>;
  saveNow?: () => Promise<boolean>;
  getTitle?: () => string;
};

const LIVE = new Map<HTMLElement, DocEditorHandle>();

export function disposeEditorsIn(root: HTMLElement): Promise<void> {
  const done: Promise<void>[] = [];
  for (const [host, h] of [...LIVE]) {
    if (root === host || root.contains(host)) done.push(h.dispose());
  }
  return Promise.all(done).then(() => undefined);
}

export function docEditorOpen(): boolean {
  const pane = document.getElementById("docpane");
  return !!pane && !pane.hidden && !!pane.querySelector(".cm-content");
}

type DocEditorOpts = {
  owner: string;
  docId?: string;
  title?: string;
  initial?: string;
  contentHash?: string;
  onSaved?: (docId: string, title: string, contentHash: string) => void;
  onClose?: () => void;
  readOnly?: boolean;
  highlights?: { char_start: number; char_end: number }[];
  hideBar?: boolean;
  autoFocus?: boolean;
  onStatus?: (text: string) => void;
  contentTime?: string;
  onDocLink?: (docId: string) => void;
  topic?: () => string;
  declareId?: (title: string, skip: string[]) => Promise<string>;
  onCreated?: (docId: string, topic: string) => void;
  onUnsaved?: (draft: { title: string; text: string; contentTime: string }) => void;
  manualSave?: boolean;
  onText?: (text: string) => void;
};

export function insertOpts(): InsertOpts {
  const S = COPY.ui.viewx.slash;
  const I = COPY.ui.viewx.ins;
  const head = (i: number) => I.column(i);
  const mermaid = "```mermaid\ngraph TD\n  A --> B\n```";
  return {
    blocks: [
      { key: "h1", label: S.h1, glyph: "H1", hint: "#", text: "# ", prefix: true, aliases: "heading title" },
      { key: "h2", label: S.h2, glyph: "H2", hint: "##", text: "## ", prefix: true, aliases: "heading" },
      { key: "h3", label: S.h3, glyph: "H3", hint: "###", text: "### ", prefix: true, aliases: "heading" },
      { key: "bullet", label: S.bullet, glyph: "•", hint: "-", text: "- ", prefix: true, aliases: "list ul" },
      { key: "number", label: S.number, glyph: "1.", hint: "1.", text: "1. ", prefix: true, aliases: "list ol" },
      { key: "task", label: S.task, glyph: "☐", hint: "- [ ]", text: "- [ ] ", prefix: true, aliases: "todo check" },
      { key: "quote", label: S.quote, glyph: "“", hint: ">", text: "> ", prefix: true, aliases: "blockquote" },
      { key: "table", label: S.table, glyph: "▦", hint: "|", table: true, spaced: true, aliases: "grid",
        text: (r, c) => tableMarkdown(r, c, head), caret: (r, c) => tableCaret(r, c, head) },
      { key: "code", label: S.code, glyph: "</>", hint: "```", text: "```\n\n```", caret: 4, spaced: true },
      { key: "math", label: S.math, glyph: "∑", hint: "$$", text: "$$\n\n$$", caret: 3, spaced: true,
        aliases: "equation latex tex formula" },
      { key: "diagram", label: S.diagram, glyph: "◇", hint: "mermaid", text: mermaid,
        caret: mermaid.length - 4, spaced: true, aliases: "mermaid chart flow" },
      { key: "hr", label: S.hr, glyph: "─", hint: "---", text: "---", spaced: true, aliases: "divider line" },
    ],
    labels: {
      blocks: I.blocks, format: I.format,
      cut: I.cut, copy: I.copy, paste: I.paste,
      formats: { bold: I.bold, italic: I.italic, strike: I.strike, code: I.code, link: I.link },
      tableSize: I.tableSize, linkText: I.linkText,
    },
  };
}

export async function mountDocEditor(host: HTMLElement, opts: DocEditorOpts): Promise<DocEditorHandle> {
  let docId = opts.docId;
  let title = (opts.title || "").trim();
  let initial = opts.initial ?? "";
  let hash = opts.contentHash || "";
  let contentTime = opts.contentTime || "";
  let caret: number | undefined;

  if (docId && opts.initial === undefined) {
    host.innerHTML = loaderRows(COPY.ui.viewx.readerLoading, { count: 6, compact: true });
    let doc: any = null;
    let storeDown: string | null = null;
    try {
      doc = await api.docGet(opts.owner, docId);
    } catch (e) {
      storeDown = storeDownReason(e);
    }
    if (!doc?.executed || doc.text === undefined) {
      const busy = !!doc && docMidWrite(doc);
      host.innerHTML = `<p class="hint">${busy ? COPY.ui.viewx.readerMidWrite
        : storeDown === null ? COPY.ui.viewx.readerFail : COPY.view.storeDown}</p>`
        + (busy ? `<button class="btn" id="ed-retry">${esc(COPY.ui.viewx.readerRetry)}</button>` : "");
      let again: DocEditorHandle | null = null;
      let closed = false;
      host.querySelector("#ed-retry")?.addEventListener("click", () => {
        void mountDocEditor(host, opts).then((h) => { closed ? h.dispose() : (again = h); });
      });
      const stub: DocEditorHandle = {
        dispose: async (discard) => { closed = true; LIVE.delete(host); await again?.dispose(discard); },
        pauseSaving: async (pause) => { await again?.pauseSaving(pause); },
        scrollToOffset: (pos, align) => again?.scrollToOffset(pos, align),
        lineTop: (pos) => again?.lineTop?.(pos) ?? 0,
        highlight: (ranges) => again?.highlight?.(ranges),
        getText: () => again?.getText() ?? "",
      };
      LIVE.set(host, stub);
      return stub;
    }
    initial = doc.text; title = (doc.title ?? title).trim(); hash = doc.content_hash || "";
    contentTime = doc.content_time || "";
  }
  if (!docId && !opts.readOnly && !initial.trim()) {
    initial = newDocText(title);
    caret = initial.length;
  }

  host.classList.add("doc-render");
  host.innerHTML = `
    <div class="doc-ed-bar" ${opts.hideBar ? "hidden" : ""} style="display:flex;gap:.5rem;align-items:center">
      <input id="ed-ctime" placeholder="${esc(COPY.ui.viewx.edContentTimePh)}"
        value="${esc(contentTime)}" inputmode="numeric" maxlength="10"
        data-tip="${esc(COPY.ui.viewx.edContentTimeTip)}"
        style="width:7.5rem;background:transparent;color:inherit;
        border:none;border-bottom:1px solid hsl(var(--border));font:inherit;
        font-size:.85em;padding:.2rem 0"/>
      <button class="btn btn-quiet ed-insert" id="ed-insert" type="button" hidden
        aria-label="${esc(COPY.ui.viewx.ins.open)}" data-tip="${esc(COPY.ui.viewx.ins.openTip)}">
        <span aria-hidden="true">+</span><span>${esc(COPY.ui.viewx.ins.open)}</span></button>
      <span class="hint" id="ed-status">${COPY.ui.viewx.edSaved}</span>
    </div>
    <textarea id="ed-src" spellcheck="false" style="width:100%;min-height:12rem;resize:vertical;
      background:transparent;color:inherit;border:1px solid hsl(var(--border));
      border-radius:6px;padding:.5rem;margin-top:.4rem;font:inherit;line-height:1.5"></textarea>
    <p id="ed-validation" class="hint" role="alert" hidden></p>
    <div id="ed-conflict"></div>
    <div id="ed-extract"></div>
    <div id="ed-prev" style="border-top:1px solid hsl(var(--border));
      margin-top:.4rem;padding-top:.4rem;font-size:.9em;line-height:1.5"></div>`;

  const ctimeInput = host.querySelector<HTMLInputElement>("#ed-ctime")!;
  const src = host.querySelector<HTMLTextAreaElement>("#ed-src")!;
  const prev = host.querySelector<HTMLElement>("#ed-prev")!;
  const status = host.querySelector<HTMLElement>("#ed-status")!;
  const conflictBox = host.querySelector<HTMLElement>("#ed-conflict")!;
  const extractBox = host.querySelector<HTMLElement>("#ed-extract")!;

  let lastSaved = initial;
  let lastCtime = contentTime;
  let timer: number | undefined;
  let inflight: Promise<boolean> | null = null;
  let savingPaused = false;
  let cm: import("./codemirror-editor").CmHandle | null = null;

  const setStatus = (t: string) => { status.textContent = t; opts.onStatus?.(t); };
  const getText = () => (cm ? cm.getValue() : src.value);
  const setText = (t: string) => { if (cm) cm.setValue(t); else { src.value = t; prev.innerHTML = renderMarkdown(t); } };
  const dirty = () => getText() !== lastSaved || ctimeInput.value.trim() !== lastCtime;
  const currentTitle = () => bodyTitle(getText()) || title;
  const schedule = () => {
    if (opts.manualSave) return;
    if (savingPaused) return;
    if (timer) window.clearTimeout(timer);
    timer = window.setTimeout(() => { timer = undefined; void save(); }, 2000);
  };
  const onEdited = () => {
    setStatus(COPY.ui.viewx.edDirty);
    if (!cm) { prev.innerHTML = renderMarkdown(src.value); hydrateRich(prev); }
    opts.onText?.(getText());
    schedule();
  };

  try {
    const mod = await import("./codemirror-editor");
    const cmHost = document.createElement("div");
    if (opts.hideBar) cmHost.style.marginTop = ".2rem";
    else cmHost.className = "doc-cm-box";
    src.replaceWith(cmHost);
    prev.remove();
    const A = COPY.author;
    cm = mod.mountEditor(cmHost, { initial, caret, onChange: onEdited, onSave: () => void save(false, true),
      insert: insertOpts(), readOnly: opts.readOnly, fmLabel: COPY.ui.viewx.edFmLabel,
      onDocLink: opts.onDocLink,
      mention: {
        search: async (q) => (await import("./authoring")).findNodes(q),
        create: (q) => createMentionConcept(q),
        createLabel: A.mentionCreate, noneLabel: A.mentionNone,
      },
      selection: {
        label: A.selLabel,
        actions: (["concept", "record", "decision"] as const)
          .map((k) => ({ key: k, label: A.kinds[k] })),
        run: (kind, text) => void composeFromText(kind, text),
      },
      onUrl: (url) => void (async () => {
        const invoke = await shellInvoke();
        if (invoke) await invoke("plugin:shell|open", { path: url });
        else window.open(url, "_blank", "noopener");
      })() });
    const insBtn = host.querySelector<HTMLButtonElement>("#ed-insert");
    if (insBtn && !opts.readOnly) {
      insBtn.hidden = false;
      insBtn.addEventListener("click", () => {
        const r = insBtn.getBoundingClientRect();
        cm?.openInsert({ x: r.left, y: r.bottom + 4 });
      });
    }
    if (opts.highlights?.length) {
      cm.setHighlights(opts.highlights);
      requestAnimationFrame(() => cm?.scrollToHighlight());
    }
  } catch {
    src.value = initial;
    if (caret !== undefined) src.setSelectionRange(caret, caret);
    src.readOnly = !!opts.readOnly;
    prev.innerHTML = renderMarkdown(initial); hydrateRich(prev);
    src.addEventListener("input", onEdited);
    src.addEventListener("keydown", (e) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "s") {
        e.preventDefault(); if (timer) window.clearTimeout(timer); void save(false, true);
      }
    });
  }

  ctimeInput.addEventListener("input", () => {
    setStatus(COPY.ui.viewx.edDirty);
    schedule();
  });

  function save(force = false, explicit = false, topicOnce = ""): Promise<boolean> {
    if (savingPaused) return Promise.resolve(false);
    if (inflight) return inflight.then(() => save(force, explicit, topicOnce));
    const run = doSave(force, topicOnce).finally(() => { inflight = null; });
    inflight = run;
    return run;
  }

  async function doSave(force: boolean, topicOnce: string): Promise<boolean> {
    const text = getText();
    const split = splitTitle(text);
    const t = split.title;
    const ct = ctimeInput.value.trim();
    const creating = !docId && !!opts.declareId;
    const validation = host.querySelector<HTMLElement>("#ed-validation")!;
    const needTitle = !docId && !t;
    const needBody = !docId ? !split.body.trim() : !!opts.manualSave && !text.trim();
    (host.querySelector<HTMLElement>(".cm-content") || src)
      .setAttribute("aria-invalid", String(needTitle || needBody));
    validation.hidden = !needTitle && !needBody;
    validation.textContent = [needTitle ? COPY.ui.viewx.edNeedHeading : "",
      needBody ? COPY.ui.tools.needBody : ""].filter(Boolean).join(" ");
    if (needTitle || needBody) {
      if (creating) setStatus(needTitle ? COPY.author.docNeedTitle : COPY.author.docNeedBody);
      return false;
    }
    if (!creating && !force && !topicOnce && !dirty()) return false;
    const topic = topicOnce || opts.topic?.() || "";
    if (creating && opts.topic && !topic) { setStatus(COPY.author.docNeedTopic); return false; }
    const showConflict = (cur: Awaited<ReturnType<typeof api.docGet>>): boolean => {
      setStatus(COPY.ui.viewx.edDirty);
      conflictBox.innerHTML = `
        <div class="error-banner" style="margin:.4rem 0">${COPY.ui.viewx.edConflict}
          <div style="margin-top:.3rem">
            <button class="btn" id="ed-ow">${COPY.ui.viewx.edOverwrite}</button>
            <button class="btn" id="ed-rl">${COPY.ui.viewx.edReload}</button>
          </div></div>`;
      conflictBox.querySelector("#ed-ow")!.addEventListener("click", async () => {
        conflictBox.innerHTML = "";
        if (cur.text !== undefined && cur.text !== "") {
          try {
            const copyTitle = COPY.ui.viewx.edConflictCopy(cur.title || t || title);
            await api.docPut(opts.owner, retitle(cur.text, copyTitle), undefined, copyTitle);
          } catch (e) { logError("doc-editor.conflict-copy", e); }
        }
        void save(true, false, topicOnce);
      });
      conflictBox.querySelector("#ed-rl")!.addEventListener("click", () => {
        conflictBox.innerHTML = "";
        if (cur.text !== undefined) {
          setText(cur.text); lastSaved = cur.text; hash = cur.content_hash || "";
          title = (cur.title || "").trim();
          setStatus(COPY.ui.viewx.edSaved);
        }
      });
      return false;
    };
    setStatus(COPY.ui.viewx.edSaving);
    try {
      if (!force && docId) {
        const cur = await api.docGet(opts.owner, docId);
        if (cur.executed && cur.content_hash && cur.content_hash !== hash) return showConflict(cur);
      }
      let res: Awaited<ReturnType<typeof api.docPut>>;
      if (creating) {
        const skip: string[] = [];
        let id = "";
        do {
          id = await opts.declareId!(t, skip);
          res = await api.docPut(opts.owner, text, id, t, ct, undefined, topic || undefined);
          if (res.executed || !/unavailable/i.test(String(res.error || ""))) break;
          skip.push(id);
        } while (skip.length < 3);
        if (!res.executed) throw new Error(res.error || "put failed");
        if (res.created === false) throw new Error("doc id already in use");
        docId = res.doc_id || id;
      } else {
        res = await api.docPut(opts.owner, text, docId, t || undefined, ct, undefined, topicOnce || undefined,
                               force ? undefined : hash || undefined);
        if (!res.executed && res.error === "write_conflict") return showConflict(await api.docGet(opts.owner, docId!));
        if (!res.executed) throw new Error(res.error || "put failed");
      }
      if (res.doc_id) docId = res.doc_id;
      lastSaved = text; lastCtime = ct; hash = res.content_hash || hash;
      if (t) title = t;
      if (topicOnce) knownTopic = topicOnce;
      if (ct && res.content_time !== undefined && res.content_time !== ct) {
        ctimeInput.value = res.content_time || "";
        lastCtime = ctimeInput.value;
      }
      if (dirty()) { setStatus(COPY.ui.viewx.edDirty); if (!timer) schedule(); }
      else setStatus(COPY.ui.viewx.edSaved);
      opts.onSaved?.(docId || "", title, hash);
      if (creating && docId) opts.onCreated?.(docId, res.topic || topic);
      if (!res.skipped && docId) { void offerExtract(); void reindex(res.needs_embed); }
      return true;
    } catch {
      setStatus(COPY.ui.viewx.edSaveFail);
      return false;
    }
  }

  async function reindex(needsEmbed?: boolean): Promise<void> {
    if (!needsEmbed || !docId) return;
    setStatus(COPY.ui.viewx.edReindexing);
    try {
      const res = await api.docReembed(opts.owner, docId);
      setStatus(res?.queued ? COPY.ui.viewx.edQueued : COPY.ui.viewx.edSaved);
    } catch { setStatus(COPY.ui.viewx.edSaved); }
  }

  async function offerExtract(): Promise<void> {
    if (!docId) return;
    const { offerExtraction } = await import("./extract-list");
    await offerExtraction(extractBox, {
      owner: opts.owner, docId,
      setTopic: saveTopic,
    });
  }

  async function saveTopic(tp: string): Promise<boolean> {
    if (!docId || !tp) return false;
    return save(false, true, tp);
  }

  let knownTopic = "";
  async function docTopic(): Promise<string> {
    const t = opts.topic?.() || knownTopic;
    if (t || !docId) return t;
    try {
      const r = await api.nodeContext(opts.owner, `concept:doc.${docId}`, 1) as { domain?: string };
      knownTopic = r?.domain || "";
      if (!knownTopic) {
        const c = await api.docContext(opts.owner, docId);
        knownTopic = (c.concepts || []).find((x) => x.domain)?.domain || "";
      }
    } catch (e) { logError("doc-editor.context", e); }
    return knownTopic;
  }

  async function createMentionConcept(q: string): Promise<string | null> {
    const title = q.trim();
    if (!title) return null;
    const { openComposer } = await import("./node-composer");
    const made = await openComposer({ kind: "concept", title, topic: await docTopic(),
                                      sourceDoc: docId });
    return made ? made.title : null;
  }

  async function composeFromText(kind: string, text: string) {
    const t = text.trim();
    if (!t) return;
    const short = t.length <= 80 && !t.includes("\n");
    const { openComposer } = await import("./node-composer");
    const k = kind === "record" || kind === "decision" ? kind : "concept";
    await openComposer({ kind: k, title: short ? t : "", oneLiner: short ? "" : t.slice(0, 400),
                         topic: await docTopic(), sourceDoc: docId });
  }

  if (!opts.readOnly && opts.autoFocus !== false) (cm ? { focus: () => cm!.focus() } : src).focus();
  const handle: DocEditorHandle = {
    pauseSaving: async (pause) => {
      savingPaused = pause;
      if (pause && timer) { window.clearTimeout(timer); timer = undefined; }
      if (pause && inflight) await inflight;
    },
    dispose: async (discard = false) => {
      LIVE.delete(host);
      if (timer) { window.clearTimeout(timer); timer = undefined; if (!discard) await save(); }
      else if (inflight) await inflight;
      if (!docId && opts.declareId && getText().trim() !== newDocText().trim() && getText().trim())
        opts.onUnsaved?.({ title: bodyTitle(getText()), text: getText(), contentTime: ctimeInput.value });
      cm?.destroy();
      cm = null;
    },
    scrollToOffset: (pos: number, align?: "center" | "start") => cm?.scrollToOffset(pos, align),
    lineTop: (pos: number) => cm?.lineTop(pos) ?? 0,
    highlight: (ranges) => { if (!cm) return; cm.setHighlights(ranges); cm.scrollToHighlight(); },
    getText,
    saveTopic,
    saveNow: async () => {
      await new Promise<void>((resolve) => window.setTimeout(resolve, 0));
      if (timer) { window.clearTimeout(timer); timer = undefined; }
      await save(false, true);
      return !!docId && !dirty();
    },
    getTitle: currentTitle,
  };
  LIVE.set(host, handle);
  setStatus(!docId ? "" : COPY.ui.viewx.edSaved);
  return handle;
}

export async function openDocSheet(opts: {
  owner: string; docId?: string; onSaved?: (docId: string, title: string) => void; readOnly?: boolean;
}): Promise<void> {
  const { openSheet, sheetActions, confirmDestructive: confirmD } = await import("./components");
  const { deleteDocument, checkDocumentDeletion } = await import("./doc-delete");
  let handle: DocEditorHandle | null = null;
  let pendingScope: { team: string | null } | null = null;
  let deleting = false;
  const sheet = openSheet({
    title: opts.docId ? COPY.ui.viewx.readerTitle : COPY.ui.viewx.edNew,
    bare: true, size: "write",
    onClose: () => {
      window.removeEventListener("vinc:account-reachable", retryOutcome);
      return handle?.dispose();
    },
  });
  sheet.body.innerHTML = `<div id="ed-host"></div>`;
  handle = await mountDocEditor(sheet.body.querySelector<HTMLElement>("#ed-host")!, {
    owner: opts.owner, docId: opts.docId, onSaved: opts.onSaved, readOnly: opts.readOnly,
  });
  sheet.foot.innerHTML = sheetActions(
    { id: "ed-close", label: COPY.ui.viewx.edDone },
    undefined,
    opts.docId && !opts.readOnly ? { id: "ed-del", label: COPY.ui.viewx.del } : undefined);
  sheet.foot.querySelector("#ed-close")!.addEventListener("click", sheet.close);
  const reconcile = async (outcome: "deleted" | "present" | "unknown") => {
    if (outcome === "deleted") {
      pendingScope = null;
      await handle?.dispose(true);
      handle = null;
      sheet.close();
      opts.onSaved?.(opts.docId!, "");
    } else {
      const button = sheet.foot.querySelector<HTMLElement>("#ed-del");
      if (button) button.textContent = outcome === "present"
        ? COPY.ui.viewx.delDocPresent : COPY.ui.viewx.delDocUnknown;
      if (outcome === "present") {
        pendingScope = null;
        sheet.body.inert = false;
        await handle?.pauseSaving(false);
      }
    }
    const { refreshLnb } = await import("./lnb");
    await refreshLnb({ quiet: true });
  };
  async function retryOutcome() {
    if (!pendingScope || deleting) return;
    deleting = true;
    try { await reconcile(await checkDocumentDeletion(opts.owner, opts.docId!, pendingScope)); }
    finally { deleting = false; }
  }
  window.addEventListener("vinc:account-reachable", retryOutcome);
  sheet.foot.querySelector("#ed-del")?.addEventListener("click", async () => {
    if (deleting) return;
    deleting = true;
    const button = sheet.foot.querySelector<HTMLButtonElement>("#ed-del")!;
    const title = docTitle(handle?.getTitle?.());
    try {
      if (!await confirmD(COPY.ui.viewx.delDocAsk(title),
                          COPY.ui.viewx.delConfirm, COPY.ui.viewx.delCancel)) return;
      button.disabled = true;
      sheet.body.inert = true;
      await handle?.pauseSaving(true);
      pendingScope = { team: cfg.team || null };
      await reconcile(await deleteDocument(opts.owner, opts.docId!, pendingScope));
    } finally { deleting = false; button.disabled = false; }
  });
}
